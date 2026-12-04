"""Running a learner on a stream and measuring what its network can do."""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import numpy as np
import torch

from plasticity_retention_runtime.checkpoint import (
    CheckpointError,
    load_checkpoint,
    network_options,
    network_state,
)
from plasticity_retention_runtime.networks import build_network
from plasticity_retention_runtime.spec import StreamSpec
from plasticity_retention_runtime.streams import Stream, spec_for


class LearnerLike(Protocol):
    """The methods run_stream calls on a learner."""

    def observe(self, inputs: torch.Tensor, labels: torch.Tensor) -> None:
        """Learn from one mini-batch."""

    def save(self, path: Path) -> None:
        """Write the network and all learner state to one file."""


@dataclass(frozen=True)
class ReadPlan:
    """When the network is saved and what is measured at each save.

    Attributes:
        save_every: The learner is saved before the first batch, after every
            save_every batches, and after the last batch. The interval does
            not depend on where tasks change.
        current: Tasks whose accuracy on incoming examples is reported.
        online_batches: Largest number of upcoming batches each saved network
            is asked to predict.
        earlier: For a number of batches observed, the completed tasks whose
            held-out accuracy is measured as retained knowledge.
    """

    save_every: int
    current: tuple[int, ...]
    earlier: dict[int, tuple[int, ...]]
    online_batches: int = 8


@dataclass
class StreamMeasurement:
    """What was measured while a learner observed a stream.

    Attributes:
        current_task_accuracy: For each measured task, the accuracy on its
            training examples as they arrive: every saved network predicts
            a sample of the batches delivered before the next save.
        online_counts: Correct and total predictions behind each entry.
        earlier_task_accuracy: For each retention read, the batch count and
            the mean held-out accuracy over the earlier tasks measured there.
            Empty for streams whose tasks contradict each other.
        observe_seconds: Total wall-clock time spent in observe().
        largest_checkpoint_bytes: Size of the largest file save() wrote.
        time_limit_seconds: The stream's time allowance.
        state_limit_bytes: The stream's state allowance.
    """

    current_task_accuracy: dict[int, float] = field(default_factory=dict)
    online_counts: dict[int, list[int]] = field(default_factory=dict)
    earlier_task_accuracy: list[tuple[int, float]] = field(default_factory=list)
    observe_seconds: float = 0.0
    largest_checkpoint_bytes: int = 0
    time_limit_seconds: float = 0.0
    state_limit_bytes: int = 0


def last_save_at_or_before(batches: int, save_every: int) -> int:
    """Return the latest save point that is not after a batch count."""
    return max(save_every, (batches // save_every) * save_every)


def plan_reads(
    stream: Stream,
    current_tasks: Sequence[int],
    saves_per_task: int = 20,
    retention_reads: int = 5,
    earlier_tasks_per_read: int = 20,
) -> ReadPlan:
    """Decide the save interval and what is measured at each save.

    Called by run_stream before the first batch. Saves fall on a regular grid
    of batch counts, so no learner call is tied to a task change.

    Args:
        stream: The stream to be observed.
        current_tasks: Tasks whose accuracy on incoming examples is reported.
        saves_per_task: Approximate number of saves during an average task.
        retention_reads: Number of evenly spaced reads of earlier tasks.
        earlier_tasks_per_read: Largest number of earlier tasks measured at
            one read; more are sampled down with the stream's seed.

    Returns:
        The plan. Retention reads are empty for a stream whose tasks
        contradict each other.
    """
    config = stream.config
    mean_batches = stream.n_batches / config.n_tasks
    save_every = max(1, round(mean_batches / saves_per_task))
    earlier: dict[int, tuple[int, ...]] = {}
    if stream.compatible:
        rng = np.random.default_rng([config.seed, 6])
        for read in range(1, retention_reads + 1):
            target = round(stream.n_batches * read / retention_reads)
            point = min(last_save_at_or_before(target, save_every), stream.n_batches)
            if read == retention_reads:
                point = stream.n_batches
            ended = [
                task.index
                for task in stream.tasks
                if stream.batches_until_task_ends(task.index) <= point
            ]
            # The most recently completed task counts as current, not earlier.
            done = ended[:-1]
            if len(done) > earlier_tasks_per_read:
                done = sorted(
                    rng.choice(done, earlier_tasks_per_read, replace=False).tolist()
                )
            if done:
                earlier[point] = tuple(done)
    return ReadPlan(save_every, tuple(current_tasks), earlier)


def save_points(plan: ReadPlan, n_batches: int) -> list[int]:
    """List the batch counts after which the learner is saved, starting at 0."""
    points = list(range(0, n_batches + 1, plan.save_every))
    if not points or points[-1] != n_batches:
        points.append(n_batches)
    return points


class NetworkReader:
    """Measures held-out accuracy of saved parameters on a network of its own."""

    def __init__(self, stream: Stream, spec: StreamSpec) -> None:
        """Create a separate copy of the stream's network for measurement.

        Args:
            stream: The stream whose held-out sets are measured.
            spec: The stream's specification.
        """
        self.stream = stream
        self.spec = spec
        self.network: torch.nn.Module | None = None
        self.options: tuple[str, str] | None = None

    def read_state(self, path: Path) -> dict[str, torch.Tensor]:
        """Read and validate the network a saved file holds.

        The first file read fixes the activation and normalisation; the
        measuring network is built with them.

        Args:
            path: A file written by save().

        Returns:
            The validated network state.

        Raises:
            CheckpointError: The file breaks the checkpoint format, declares
                options off the menu, or declares options that differ from
                those of an earlier file of this stream.
        """
        saved = load_checkpoint(path, self.spec.state_limit_bytes)
        options = network_options(saved)
        if self.options is None:
            try:
                self.network = build_network(self.spec, *options)
            except ValueError as error:
                raise CheckpointError(str(error)) from error
            self.options = options
        elif options != self.options:
            raise CheckpointError("The network options changed during the stream")
        return network_state(saved, self.network.state_dict())

    @torch.no_grad()
    def accuracy(self, state: dict[str, torch.Tensor], task_index: int) -> float:
        """Return the held-out accuracy of saved parameters on one task.

        Args:
            state: Network state as returned by read_state.
            task_index: The task whose held-out set is classified.

        Returns:
            The fraction of held-out examples whose largest output is the
            correct unit. Outputs that are not finite count as wrong.
        """
        self.network.load_state_dict(state)
        self.network.eval()
        inputs, labels = self.stream.test_set(task_index)
        correct = 0
        for start in range(0, len(labels), 512):
            logits = self.network(inputs[start : start + 512].to(self.spec.device))
            finite = torch.isfinite(logits).all(dim=1).cpu()
            predicted = logits.argmax(dim=1).cpu()
            correct += int(((predicted == labels[start : start + 512]) & finite).sum())
        return correct / max(1, len(labels))

    @torch.no_grad()
    def predict_incoming(
        self,
        state: dict[str, torch.Tensor],
        plan: ReadPlan,
        batches: int,
        result: StreamMeasurement,
    ) -> None:
        """Score saved parameters on batches the learner has not seen yet.

        The batches are a regular sample of those delivered between this
        save and the next one. Each prediction is counted for the task its
        example belongs to.

        Args:
            state: Network parameters read from the save.
            plan: The stream's read plan.
            batches: Number of batches observed when the file was written.
            result: The measurement to add to.
        """
        last = min(batches + plan.save_every, self.stream.n_batches)
        if last <= batches:
            return
        count = min(plan.online_batches, last - batches)
        chosen = sorted({int(i) for i in np.linspace(batches, last - 1, count)})
        wanted = set(plan.current)
        self.network.load_state_dict(state)
        self.network.eval()
        parts = [self.stream.batch(index) for index in chosen]
        tasks = np.concatenate([self.stream.tasks_of_batch(i) for i in chosen])
        logits = self.network(torch.cat([p[0] for p in parts]).to(self.spec.device))
        labels = torch.cat([p[1] for p in parts])
        right = (
            (logits.argmax(dim=1).cpu() == labels)
            & torch.isfinite(logits).all(dim=1).cpu()
        ).numpy()
        for task in np.unique(tasks):
            if int(task) not in wanted:
                continue
            counts = result.online_counts.setdefault(int(task), [0, 0])
            counts[0] += int(right[tasks == task].sum())
            counts[1] += int((tasks == task).sum())
            result.current_task_accuracy[int(task)] = counts[0] / counts[1]

    def read(
        self, path: Path, plan: ReadPlan, batches: int, result: StreamMeasurement
    ) -> None:
        """Record a save's size and take the measurements planned at it.

        Args:
            path: The file save() wrote after batches batches.
            plan: The stream's read plan.
            batches: Number of batches observed when the file was written.
            result: The measurement to add to.

        Raises:
            CheckpointError: The file breaks the checkpoint format or the
                state allowance.
        """
        size = path.stat().st_size if path.is_file() else 0
        result.largest_checkpoint_bytes = max(result.largest_checkpoint_bytes, size)
        if size > self.spec.state_limit_bytes:
            raise CheckpointError(
                f"Checkpoint is {size} bytes; the allowance is {self.spec.state_limit_bytes}"
            )
        state = self.read_state(path)
        self.predict_incoming(state, plan, batches, result)
        if batches in plan.earlier:
            scores = [self.accuracy(state, task) for task in plan.earlier[batches]]
            result.earlier_task_accuracy.append((batches, float(np.mean(scores))))


def run_stream(
    make_learner: Callable[[StreamSpec, int], LearnerLike],
    load_learner: Callable[[Path, StreamSpec], LearnerLike],
    stream: Stream,
    work_dir: Path,
    device: str = "cuda",
    seed: int = 0,
    current_tasks: Sequence[int] | None = None,
    reload_every_saves: int = 0,
) -> StreamMeasurement:
    """Run a learner over a whole stream in this process and measure it.

    The learner is saved on a regular grid of batch counts. The network is
    read from those files, never from the live learner.

    Args:
        make_learner: Creates a learner from a specification and a seed.
        load_learner: Restores a learner from a saved file.
        stream: The stream to observe.
        work_dir: Existing directory for the saved file.
        device: Torch device string for the learner and the measurement.
        seed: Seed passed to make_learner.
        current_tasks: Tasks whose accuracy on incoming examples is reported.
            Defaults to every task that has more than one class.
        reload_every_saves: If positive, the learner is discarded and restored
            from its file after every that many saves.

    Returns:
        The measurements. Raises CheckpointError if a saved file breaks the
        checkpoint format or the state allowance.
    """
    spec = spec_for(stream, device)
    if current_tasks is None:
        current_tasks = stream.measured_tasks
    plan = plan_reads(stream, current_tasks)
    points = set(save_points(plan, stream.n_batches))
    reader = NetworkReader(stream, spec)
    result = StreamMeasurement(
        time_limit_seconds=spec.time_limit_seconds,
        state_limit_bytes=spec.state_limit_bytes,
    )
    path = work_dir / "learner.pt"
    learner = make_learner(spec, seed)
    learner.save(path)
    reader.read(path, plan, 0, result)
    saves = 0
    for count, (inputs, labels) in enumerate(stream.batches(), start=1):
        inputs, labels = inputs.to(device), labels.to(device)
        started = time.perf_counter()
        learner.observe(inputs, labels)
        result.observe_seconds += time.perf_counter() - started
        if count in points:
            learner.save(path)
            saves += 1
            reader.read(path, plan, count, result)
            if reload_every_saves and saves % reload_every_saves == 0:
                learner = load_learner(path, spec)
    return result
