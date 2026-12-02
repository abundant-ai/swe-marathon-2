"""The training session: data, schedule and measurement around a learner process.

The session owns the images, the class order, the shuffling, the
augmentation and every accuracy measurement. The learner runs in a separate
process (:mod:`incremental_cifar.worker`) that holds the network. It receives
the initial weights, the classes of each increment and one augmented
mini-batch at a time, and hands back the network's state dict.
"""

import hashlib
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path

import torch
from torch import Tensor

from incremental_cifar import data, protocol
from incremental_cifar.resnet import ResNet18, initialize
from incremental_cifar.spec import ProblemSpec

PACKAGE_ROOT = Path(__file__).resolve().parents[1]


class LearnerError(Exception):
    """The learner process failed, ran out of time or returned unusable weights."""


@dataclass(frozen=True)
class IncrementRecord:
    """What was measured at the end of one increment.

    Attributes:
        index: Zero-based increment index.
        num_classes: Classes seen during the increment.
        test_accuracy: Accuracy in [0, 1] on the test images of the seen
            classes, or ``None`` when the run had no test images.
        validation_accuracy: Accuracy in [0, 1] on the validation images of
            the seen classes.
        seconds: Wall-clock time from announcing the increment to receiving
            its final state dict.
    """

    index: int
    num_classes: int
    test_accuracy: float | None
    validation_accuracy: float
    seconds: float


@dataclass(frozen=True)
class RunResult:
    """The outcome of one run.

    Attributes:
        seed: Seed of the run.
        class_order: Dataset class ids in arrival order.
        increments: One record per completed increment, in order.
    """

    seed: int
    class_order: tuple[int, ...]
    increments: tuple[IncrementRecord, ...]


@dataclass(frozen=True)
class LearnerProcess:
    """How to start the learner process.

    Attributes:
        learner: ``module:factory`` reference resolved inside the process.
        paths: Directories put first on the process's import path, for
            example the parent directory of the learner package.
        device: Device for the network inside the process, such as ``cuda:0``.
        command_prefix: Arguments placed before the Python command, for
            example ``("nice", "-n", "5")`` or ``("taskset", "-c", "0-7")``.
        env: Environment of the process; ``None`` inherits the session's.
            The harness's own location is always added to ``PYTHONPATH``.
        cwd: Working directory of the process; ``None`` inherits.
    """

    learner: str
    paths: tuple[str, ...] = ()
    device: str = "cpu"
    command_prefix: tuple[str, ...] = ()
    env: Mapping[str, str] | None = None
    cwd: Path | None = None


def derived_seed(seed: int, purpose: str) -> int:
    """Derive an independent 63-bit seed for one purpose of a run.

    Args:
        seed: The run's seed.
        purpose: A short label such as ``"stream"`` or ``"learner"``.

    Returns:
        A non-negative integer below 2**63 that differs between purposes: a
        hash of the run's seed and the purpose.
    """
    digest = hashlib.sha256(f"incremental_cifar:{seed}:{purpose}".encode()).digest()
    return int.from_bytes(digest[:8], "big") >> 1


def accuracy(
    net: ResNet18, images: data.LabelledImages, class_ids: Tensor, batch_size: int
) -> float | None:
    """Measure classification accuracy among the seen classes.

    Args:
        net: A network in evaluation mode on the images' device.
        images: Unaugmented images and their positions in the seen order.
        class_ids: Output index of each seen class, in arrival order.
        batch_size: Images per forward pass.

    Returns:
        The fraction of images whose largest seen-class logit is the labelled
        class, or ``None`` when ``images`` is empty.
    """
    total = int(images.labels.shape[0])
    if total == 0:
        return None
    correct = torch.zeros((), dtype=torch.int64, device=images.labels.device)
    with torch.no_grad():
        for start in range(0, total, batch_size):
            logits = net(images.images[start : start + batch_size])[:, class_ids]
            correct += (
                logits.argmax(1) == images.labels[start : start + batch_size]
            ).sum()
    return int(correct) / total


def _batches(
    train: data.LabelledImages, spec: ProblemSpec, stream: torch.Generator
) -> Iterator[tuple[int, bytes | None]]:
    """Yield the messages of one increment's training stream, in order.

    Args:
        train: Unaugmented training images of the seen classes, on the CPU.
        spec: Supplies the epoch count, the batch size and the augmentation.
        stream: CPU generator for shuffling and augmentation.

    Yields:
        ``(epoch, payload)`` pairs: one packed mini-batch per training step,
        and ``(epoch, None)`` after the last mini-batch of each epoch.
    """
    count = int(train.labels.shape[0])
    for epoch in range(spec.epochs_per_increment):
        shuffled = torch.randperm(count, generator=stream)
        for start in range(0, count, spec.batch_size):
            batch = shuffled[start : start + spec.batch_size]
            images = data.augment(train.images[batch], spec, stream)
            yield epoch, protocol.pack_batch(images, train.labels[batch])
        yield epoch, None


class _Channel:
    """The session's end of the conversation with one learner process."""

    def __init__(
        self,
        options: LearnerProcess,
        layout: protocol.Layout,
        deadline: float | None,
        validate: Callable[[dict[str, Tensor]], float],
    ) -> None:
        """Start the learner process.

        Args:
            options: How to start it.
            layout: State-dict layout of the network.
            deadline: ``time.monotonic()`` value at which the run is abandoned.
            validate: Measures validation accuracy of a state dict for the
                current increment; called when the learner asks.
        """
        env = dict(os.environ if options.env is None else options.env)
        env["PYTHONPATH"] = os.pathsep.join(
            filter(None, [str(PACKAGE_ROOT), env.get("PYTHONPATH", "")])
        )
        self.process = subprocess.Popen(
            [*options.command_prefix, sys.executable, "-m", "incremental_cifar.worker"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            env=env,
            cwd=options.cwd,
            start_new_session=True,
        )
        self.write_fd = self.process.stdin.fileno()
        os.set_blocking(self.write_fd, False)
        self.read_fd = self.process.stdout.fileno()
        self.layout = layout
        self.state_size = protocol.layout_size(layout)
        self.deadline = deadline
        self.validate = validate

    def send(self, kind: bytes, payload: bytes = b"") -> None:
        """Send one message to the learner process.

        Args:
            kind: Message kind.
            payload: Message body.

        Raises:
            LearnerError: The process is gone, or it did not read the message
                before the deadline.
        """
        try:
            protocol.send(self.write_fd, kind, payload, self.deadline)
        except protocol.ProtocolError as error:
            raise LearnerError(self._describe(str(error))) from error

    def wait(self, expected: bytes) -> bytes:
        """Wait for the reply to the last message, answering validation requests.

        Args:
            expected: ``protocol.DONE`` or ``protocol.STATE``.

        Returns:
            The payload of the expected reply.

        A validation request carries bytes chosen by the learner process.
        Whatever goes wrong while they are decoded and measured is the
        learner's failure, except ``RuntimeError`` and ``MemoryError``, which
        is how a device or the machine reports its own trouble.

        Raises:
            LearnerError: The process failed, timed out, or sent something
                else, including an unusable state dict or a validation
                request that cannot be answered.
        """
        limits = {
            expected: self.state_size if expected == protocol.STATE else 0,
            protocol.VALIDATE: self.state_size,
            protocol.FAILED: protocol.TEXT_LIMIT,
        }
        while True:
            try:
                kind, payload = protocol.receive(self.read_fd, limits, self.deadline)
            except protocol.ProtocolError as error:
                raise LearnerError(self._describe(str(error))) from error
            if kind == protocol.FAILED:
                raise LearnerError(
                    "the learner raised an error:\n"
                    + payload.decode("utf-8", "replace")
                )
            if kind == expected:
                return payload
            state = self.state(payload)
            try:
                value = self.validate(state)
            except (LearnerError, RuntimeError, MemoryError):
                raise
            except Exception as error:
                raise LearnerError(
                    f"the validation request could not be answered: {error!r}"
                ) from error
            self.send(protocol.VALIDATED, protocol.encode({"accuracy": value}))

    def state(self, payload: bytes) -> dict[str, Tensor]:
        """Decode a state dict received from the learner process.

        Args:
            payload: The message payload.

        Returns:
            The state dict as CPU tensors.

        Raises:
            LearnerError: The weights are not usable.
        """
        try:
            return protocol.unpack_state(payload, self.layout)
        except MemoryError:
            raise
        except Exception as error:
            raise LearnerError(
                f"the learner returned unusable weights: {error}"
            ) from error

    def _describe(self, reason: str) -> str:
        """Explain a broken conversation, adding the exit status when known.

        Args:
            reason: What the transport reported.

        Returns:
            A message for the raised error.
        """
        status = self.process.poll()
        return f"{reason} (learner process exit status {status})"

    def close(self) -> None:
        """Stop the learner process and everything it started."""
        for pipe in (self.process.stdin, self.process.stdout):
            try:
                pipe.close()
            except OSError:
                pass
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        try:
            os.killpg(self.process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        self.process.wait()


def run(
    learner: LearnerProcess,
    arrays: data.ImageArrays,
    spec: ProblemSpec,
    seed: int,
    measure_device: torch.device,
    max_increments: int | None = None,
    time_limit: float | None = None,
    on_increment: Callable[[IncrementRecord, dict[str, Tensor]], None] | None = None,
) -> RunResult:
    """Train one network through the class-incremental sequence.

    The seed fixes the class order, the network's initial weights and the
    training stream, each through its own derived seed, so the stream is the
    same on every machine and for every learner.

    The calling process's CPU thread count is fixed first, and the learner
    process fixes its own; see :func:`incremental_cifar.protocol.limit_threads`.

    Only what the learner process causes is a ``LearnerError``. A fault of
    the session's own side, such as a device running out of memory while
    accuracy is measured, propagates as whatever it is.

    Args:
        learner: How to start the learner process.
        arrays: The image set. Empty test arrays skip test accuracy.
        spec: Constants of the problem.
        seed: Seed of the run.
        measure_device: Device on which the session measures accuracy.
        max_increments: Stop after this many increments; ``None`` runs all.
        time_limit: Seconds of wall-clock time after which the run is
            abandoned, counted from just before the learner process is
            started. Start-up, moving data and measuring accuracy all count,
            so this is more than the sum of the increments' ``seconds``.
            ``None`` for no limit.
        on_increment: Called after each increment with its record and the
            network's state dict as CPU tensors.

    Returns:
        The class order and one record per completed increment.

    Raises:
        LearnerError: The learner process failed, exceeded the time limit,
            returned unusable weights or asked for validation before the
            first increment.
        ValueError: ``max_increments`` is not positive.
    """
    if max_increments is not None and max_increments < 1:
        raise ValueError("max_increments must be at least 1")
    protocol.limit_threads()
    order = data.class_order(seed, spec.num_classes)
    train_index, validation_index = data.split_train_validation(
        arrays.train_labels, spec
    )
    stream = torch.Generator()
    stream.manual_seed(derived_seed(seed, "stream"))
    layout = protocol.state_layout(spec.num_classes)

    torch.manual_seed(derived_seed(seed, "weights"))
    measured = ResNet18(spec.num_classes)
    measured.apply(initialize)
    initial = protocol.pack_state(measured.state_dict(), layout)
    measured.to(measure_device).eval()

    current: dict[str, object] = {}

    def validation_accuracy(state: dict[str, Tensor]) -> float:
        if not current:
            raise LearnerError("validation was requested before the first increment")
        measured.load_state_dict(state)
        value = accuracy(
            measured, current["validation"], current["class_ids"], spec.eval_batch_size
        )  # type: ignore[arg-type]
        return float("nan") if value is None else value

    deadline = None if time_limit is None else time.monotonic() + time_limit
    channel = _Channel(learner, layout, deadline, validation_accuracy)
    records: list[IncrementRecord] = []
    try:
        setup = {
            "spec": asdict(spec),
            "seed": derived_seed(seed, "learner"),
            "device": learner.device,
            "learner": learner.learner,
            "paths": list(learner.paths),
        }
        channel.send(protocol.SETUP, protocol.encode(setup))
        channel.send(protocol.STATE, initial)
        channel.wait(protocol.DONE)

        total = (
            spec.num_increments
            if max_increments is None
            else min(max_increments, spec.num_increments)
        )
        for index in range(total):
            seen = order[: spec.classes_seen(index)]
            class_ids = torch.from_numpy(seen).to(measure_device)
            cpu = torch.device("cpu")
            train = data.to_device(
                arrays.train_images[train_index],
                arrays.train_labels[train_index],
                seen,
                spec,
                cpu,
            )
            current["validation"] = data.to_device(
                arrays.train_images[validation_index],
                arrays.train_labels[validation_index],
                seen,
                spec,
                measure_device,
            )
            current["class_ids"] = class_ids
            test = data.to_device(
                arrays.test_images, arrays.test_labels, seen, spec, measure_device
            )
            new_count = spec.classes_seen(index) - (
                spec.classes_seen(index - 1) if index else 0
            )

            started = time.perf_counter()
            announce = {
                "index": index,
                "class_ids": [int(c) for c in seen],
                "new": new_count,
            }
            channel.send(protocol.BEGIN_INCREMENT, protocol.encode(announce))
            channel.wait(protocol.DONE)
            epoch_open = -1
            messages = _batches(train, spec, stream)
            pending = next(messages, None)
            while pending is not None:
                epoch, payload = pending
                if epoch != epoch_open:
                    channel.send(
                        protocol.BEGIN_EPOCH, protocol.encode({"epoch": epoch})
                    )
                    channel.wait(protocol.DONE)
                    epoch_open = epoch
                if payload is None:
                    channel.send(protocol.END_EPOCH, protocol.encode({"epoch": epoch}))
                else:
                    channel.send(protocol.STEP, payload)
                pending = next(
                    messages, None
                )  # prepare the next mini-batch while the learner works
                channel.wait(protocol.DONE)
            channel.send(protocol.END_INCREMENT)
            state = channel.state(channel.wait(protocol.STATE))
            seconds = time.perf_counter() - started

            measured.load_state_dict(state)
            record = IncrementRecord(
                index=index,
                num_classes=int(seen.size),
                test_accuracy=accuracy(measured, test, class_ids, spec.eval_batch_size),
                validation_accuracy=validation_accuracy(state),
                seconds=seconds,
            )
            records.append(record)
            if on_increment is not None:
                on_increment(record, state)
    finally:
        channel.close()
    return RunResult(
        seed=seed, class_order=tuple(int(c) for c in order), increments=tuple(records)
    )
