"""The session drives a learner process correctly and the supplied systems behave as described.

Three layers are checked. The wire format (``protocol``) is checked in this
process. The session and the worker are checked through real learner
processes on a problem of three increments; each run is shared by several
checks through a module-scoped fixture, because a learner process takes a few
seconds to start. The command line is checked end to end on synthetic images
written in the CIFAR pickle format.

Fixture learners live in ``learner_fixtures``. They run in another process
and report through a log directory; see ``learner_fixtures/recording.py``.
"""

import hashlib
import json
import os
import signal
import struct
import subprocess
import sys
import threading
import time
import types
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
import pytest
import torch
from incremental_cifar import __main__ as cli
from incremental_cifar import baselines, data, protocol, results, session, worker
from incremental_cifar.baselines.continual_backprop import (
    UnitReplacement,
    main_path_layers,
)
from incremental_cifar.learner import Increment, RunContext
from incremental_cifar.resnet import ResNet18, build_resnet18
from incremental_cifar.spec import PAPER_SPEC, ProblemSpec

if TYPE_CHECKING:
    from conftest import Drive, Observed

CPU = torch.device("cpu")
RESOURCES = Path(__file__).resolve().parents[1] / "environment" / "resources"
FIXTURES = Path(__file__).resolve().parent / "learner_fixtures"
BASELINES = (
    "base",
    "retrained",
    "head_resetting",
    "shrink_and_perturb",
    "continual_backprop",
)
STREAM_SEED = 11
BASELINE_SEED = 2
CLI_SEED = 3


# ----------------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------------


def is_running(pid: int) -> bool:
    """Tell whether a process still exists and is not a zombie.

    Used by the cleanup checks on process ids a fixture learner logged.

    Args:
        pid: Process id.

    Returns:
        False when the process is gone or has exited and only awaits reaping.
    """
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except OSError:
        return False
    return stat.rsplit(")", 1)[1].split()[0] != "Z"


def all_gone(pids: list[int], patience: float = 5.0) -> bool:
    """Wait briefly for processes to disappear.

    Args:
        pids: Process ids that should no longer run.
        patience: Seconds to keep looking before giving up.

    Returns:
        True once none of the processes is running.
    """
    deadline = time.monotonic() + patience
    while any(is_running(pid) for pid in pids):
        if time.monotonic() > deadline:
            return False
        time.sleep(0.05)
    return True


def logged_pids(observed: "Observed") -> list[int]:
    """Collect the process ids a fixture learner logged in ``setup``.

    Args:
        observed: A finished run of a fixture learner.

    Returns:
        The learner process id and, when one was started, its child's.
    """
    record = next(item for item in observed.log if item["call"] == "setup")
    return [record[key] for key in ("pid", "child_pid") if key in record]


def recomputed_accuracy(
    state: dict[str, torch.Tensor],
    images: np.ndarray,
    labels: np.ndarray,
    seen: np.ndarray,
    spec: ProblemSpec,
) -> float:
    """Measure a state dict's accuracy independently of the session.

    The state dict is loaded into a newly built network in evaluation mode
    and every image of the seen classes is classified, in batches of the
    spec's size so that the arithmetic matches the session's bit for bit.

    Args:
        state: A state dict the session handed to ``on_increment``.
        images: uint8 images, shape ``(n, 32, 32, 3)``.
        labels: Dataset class ids of the images.
        seen: Dataset class ids seen so far, in arrival order.
        spec: The problem's constants.

    Returns:
        The fraction of seen-class images whose largest seen-class logit is
        the labelled class.
    """
    net = ResNet18(spec.num_classes)
    net.load_state_dict(state)
    net.eval()
    subset = data.to_device(images, labels, seen, spec, CPU)
    correct = 0
    with torch.no_grad():
        for start in range(0, subset.labels.shape[0], spec.eval_batch_size):
            chunk = slice(start, start + spec.eval_batch_size)
            logits = net(subset.images[chunk])[:, torch.from_numpy(seen)]
            correct += int((logits.argmax(1) == subset.labels[chunk]).sum())
    return correct / int(subset.labels.shape[0])


def assert_accuracies_match_states(
    observed: "Observed", arrays: data.ImageArrays, spec: ProblemSpec
) -> None:
    """Assert every recorded accuracy equals the one recomputed from the state dict.

    Args:
        observed: A successful run with its per-increment state dicts.
        arrays: The images the run used.
        spec: The problem the run used.
    """
    assert observed.result is not None
    order = np.array(observed.result.class_order)
    _, validation_index = data.split_train_validation(arrays.train_labels, spec)
    assert len(observed.states) == len(observed.result.increments)
    for record, state in zip(observed.result.increments, observed.states):
        seen = order[: record.num_classes]
        assert record.test_accuracy == pytest.approx(
            recomputed_accuracy(
                state, arrays.test_images, arrays.test_labels, seen, spec
            ),
            abs=1e-9,
        )
        assert record.validation_accuracy == pytest.approx(
            recomputed_accuracy(
                state,
                arrays.train_images[validation_index],
                arrays.train_labels[validation_index],
                seen,
                spec,
            ),
            abs=1e-9,
        )


def same_state(first: dict[str, torch.Tensor], second: dict[str, torch.Tensor]) -> bool:
    """Compare two state dicts bit for bit.

    Args:
        first: One state dict.
        second: Another.

    Returns:
        True when both have the same entries with identical values.
    """
    return list(first) == list(second) and all(
        torch.equal(first[name], second[name]) for name in first
    )


def expected_calls(spec: ProblemSpec, increments: int) -> list[str]:
    """List the learner calls of a run in protocol order.

    Args:
        spec: The problem's constants.
        increments: Number of increments run.

    Returns:
        ``setup``, then per increment ``begin_increment``, per epoch
        ``begin_epoch``, one ``train_step`` per mini-batch and ``end_epoch``,
        then ``end_increment``.
    """
    calls = ["setup"]
    for index in range(increments):
        steps = -(-spec.train_per_class * spec.classes_seen(index) // spec.batch_size)
        epoch = ["begin_epoch", *["train_step"] * steps, "end_epoch"]
        calls += [
            "begin_increment",
            *epoch * spec.epochs_per_increment,
            "end_increment",
        ]
    return calls


# ----------------------------------------------------------------------------
# Wire format
# ----------------------------------------------------------------------------


@pytest.fixture(scope="module")
def layout() -> protocol.Layout:
    """Return the state layout of the six-output network used by the checks."""
    return protocol.state_layout(6)


@pytest.fixture
def state() -> dict[str, torch.Tensor]:
    """Return a freshly initialised six-output state dict with non-trivial statistics."""
    torch.manual_seed(0)
    net = build_resnet18(6)
    net(torch.randn(4, 3, 32, 32))
    return net.state_dict()


def test_state_round_trip(
    state: dict[str, torch.Tensor], layout: protocol.Layout
) -> None:
    """Packing then unpacking a state dict returns equal, new, CPU tensors of the same types."""
    payload = protocol.pack_state(state, layout)
    assert len(payload) == protocol.layout_size(layout)
    rebuilt = protocol.unpack_state(payload, layout)
    assert list(rebuilt) == list(state)
    for name, value in state.items():
        assert rebuilt[name].dtype == value.dtype
        assert torch.equal(rebuilt[name], value)
        assert rebuilt[name].data_ptr() != value.data_ptr()
    assert int(rebuilt["bn1.num_batches_tracked"]) == 1
    ResNet18(6).load_state_dict(rebuilt)


@pytest.mark.parametrize(
    "damage",
    ["missing", "extra", "shape", "float64", "float16", "int32"],
)
def test_pack_refuses_a_state_that_is_not_the_networks(
    state: dict[str, torch.Tensor], layout: protocol.Layout, damage: str
) -> None:
    """A missing or extra entry, a wrong shape and a wrong dtype are refused before sending."""
    if damage == "missing":
        del state["fc.bias"]
    elif damage == "extra":
        state["extra"] = torch.zeros(3)
    elif damage == "shape":
        state["fc.weight"] = torch.zeros(7, 512)
    elif damage == "float64":
        state["conv1.weight"] = state["conv1.weight"].double()
    elif damage == "float16":
        state["conv1.weight"] = state["conv1.weight"].half()
    else:
        state["bn1.num_batches_tracked"] = state["bn1.num_batches_tracked"].int()
    with pytest.raises(ValueError):
        protocol.pack_state(state, layout)


@pytest.mark.parametrize(
    ("entry", "value", "message"),
    [
        ("fc.weight", float("nan"), "non-finite"),
        ("conv1.bias", float("inf"), "non-finite"),
        ("bn1.running_mean", float("-inf"), "non-finite"),
        ("bn1.running_var", float("nan"), "non-finite"),
        ("blocks.7.bn2.running_var", -1e-3, "negative variance"),
    ],
)
def test_unpack_refuses_unusable_values(
    state: dict[str, torch.Tensor],
    layout: protocol.Layout,
    entry: str,
    value: float,
    message: str,
) -> None:
    """NaN, either infinity and a negative running variance are refused on receipt."""
    state[entry].view(-1)[0] = value
    with pytest.raises(ValueError, match=message):
        protocol.unpack_state(protocol.pack_state(state, layout), layout)


def test_unpack_refuses_a_wrong_size_and_accepts_zero_variance(
    state: dict[str, torch.Tensor], layout: protocol.Layout
) -> None:
    """A payload one byte short or long is refused; a zero variance is a usable value."""
    payload = protocol.pack_state(state, layout)
    for wrong in (payload[:-1], payload + b"\0", b""):
        with pytest.raises(ValueError, match="bytes"):
            protocol.unpack_state(wrong, layout)
    state["bn1.running_var"].zero_()
    protocol.unpack_state(protocol.pack_state(state, layout), layout)


def test_batch_round_trip() -> None:
    """A mini-batch survives packing; a payload whose length disagrees with its header is refused."""
    images = torch.randn(5, 3, 32, 32)
    labels = torch.tensor([3, 0, 2, 2, 1])
    payload = protocol.pack_batch(images, labels)
    assert len(payload) == 8 + 5 * (3 * 32 * 32 * 4 + 8)
    rebuilt_images, rebuilt_labels = protocol.unpack_batch(payload)
    assert rebuilt_images.dtype == torch.float32 and rebuilt_labels.dtype == torch.int64
    assert torch.equal(rebuilt_images, images) and torch.equal(rebuilt_labels, labels)
    for wrong in (payload[:-1], payload + b"\0", struct.pack(">Q", 6) + payload[8:]):
        with pytest.raises(ValueError):
            protocol.unpack_batch(wrong)


def test_messages_travel_through_a_pipe() -> None:
    """A sent message is received with its kind and payload; control records are JSON objects."""
    read_fd, write_fd = os.pipe()
    try:
        record = {"index": 2, "class_ids": [4, 1]}
        protocol.send(write_fd, protocol.BEGIN_INCREMENT, protocol.encode(record))
        protocol.send(write_fd, protocol.DONE)
        kind, payload = protocol.receive(
            read_fd, {protocol.BEGIN_INCREMENT: protocol.JSON_LIMIT}
        )
        assert kind == protocol.BEGIN_INCREMENT and protocol.decode(payload) == record
        assert protocol.receive(read_fd, {protocol.DONE: 0}) == (protocol.DONE, b"")
    finally:
        os.close(read_fd)
        os.close(write_fd)
    for malformed in (b"\xff\xfe", b"not json", b"[1, 2]", b'"text"'):
        with pytest.raises(protocol.ProtocolError):
            protocol.decode(malformed)


def test_receive_refuses_unknown_and_oversized_messages_before_reading_them() -> None:
    """The header alone decides: no payload byte is on the pipe, and the refusal is immediate."""
    for header, limits, message in (
        (protocol.HEADER.pack(b"JUNK", 10), {protocol.DONE: 0}, "unexpected message"),
        (
            protocol.HEADER.pack(protocol.STATE, 10),
            {protocol.DONE: 0, protocol.VALIDATE: 10},
            "unexpected message",
        ),
        (
            protocol.HEADER.pack(protocol.VALIDATE, 1 << 40),
            {protocol.VALIDATE: 16},
            "exceeds",
        ),
        (protocol.HEADER.pack(protocol.DONE, 1), {protocol.DONE: 0}, "exceeds"),
    ):
        read_fd, write_fd = os.pipe()
        try:
            os.write(write_fd, header)
            started = time.monotonic()
            with pytest.raises(protocol.ProtocolError, match=message):
                protocol.receive(read_fd, limits, deadline=time.monotonic() + 30)
            assert time.monotonic() - started < 5
        finally:
            os.close(read_fd)
            os.close(write_fd)


def test_receive_stops_at_the_deadline_and_on_a_closed_pipe() -> None:
    """Silence, a half-sent message and a past deadline time out; a closed pipe is reported as closed."""
    limits = {protocol.STATE: 100}
    read_fd, write_fd = os.pipe()
    try:
        started = time.monotonic()
        with pytest.raises(protocol.ProtocolError, match="timed out"):
            protocol.receive(read_fd, limits, deadline=time.monotonic() + 0.3)
        assert 0.25 < time.monotonic() - started < 5
        os.write(write_fd, protocol.HEADER.pack(protocol.STATE, 100) + b"x" * 40)
        with pytest.raises(protocol.ProtocolError, match="timed out"):
            protocol.receive(read_fd, limits, deadline=time.monotonic() + 0.3)
        os.write(write_fd, protocol.HEADER.pack(protocol.STATE, 0))
        with pytest.raises(protocol.ProtocolError, match="timed out"):
            protocol.receive(read_fd, limits, deadline=time.monotonic() - 1)
    finally:
        os.close(write_fd)
        os.close(read_fd)
    read_fd, write_fd = os.pipe()
    os.write(write_fd, protocol.HEADER.pack(protocol.STATE, 100) + b"x" * 40)
    os.close(write_fd)
    with pytest.raises(protocol.ProtocolError, match="closed"):
        protocol.receive(read_fd, limits, deadline=time.monotonic() + 30)
    os.close(read_fd)
    read_fd, write_fd = os.pipe()
    os.close(read_fd)
    with pytest.raises(protocol.ProtocolError, match="closed"):
        protocol.send(write_fd, protocol.DONE)
    os.close(write_fd)


@pytest.mark.parametrize("blocking", [True, False])
def test_send_stops_at_the_deadline_when_nobody_reads(blocking: bool) -> None:
    """A message larger than the pipe holds times out at the deadline on either kind of descriptor."""
    payload = b"x" * (1 << 20)
    read_fd, write_fd = os.pipe()
    os.set_blocking(write_fd, blocking)
    try:
        started = time.monotonic()
        with pytest.raises(protocol.ProtocolError, match="timed out"):
            protocol.send(
                write_fd, protocol.STEP, payload, deadline=time.monotonic() + 0.5
            )
        assert 0.45 < time.monotonic() - started < 5
        started = time.monotonic()
        with pytest.raises(protocol.ProtocolError, match="timed out"):
            protocol.send(write_fd, protocol.DONE, deadline=time.monotonic() - 1)
        assert time.monotonic() - started < 1
    finally:
        os.close(read_fd)
        os.close(write_fd)


@pytest.mark.parametrize(
    ("blocking", "limited"),
    [(True, True), (False, True), (True, False), (False, False)],
)
def test_send_delivers_a_large_message_to_a_slow_reader(
    blocking: bool, limited: bool
) -> None:
    """With or without a deadline, a message many times the pipe's size arrives whole once it is read."""
    payload = bytes(range(256)) * (1 << 12)
    read_fd, write_fd = os.pipe()
    os.set_blocking(write_fd, blocking)
    received: list[tuple[bytes, bytes]] = []

    def read_late() -> None:
        """Start reading after the pipe has filled."""
        time.sleep(0.3)
        received.append(protocol.receive(read_fd, {protocol.STEP: len(payload)}))

    reader = threading.Thread(target=read_late, daemon=True)
    reader.start()
    try:
        deadline = time.monotonic() + 60 if limited else None
        protocol.send(write_fd, protocol.STEP, payload, deadline)
        reader.join(timeout=60)
        assert received == [(protocol.STEP, payload)]
    finally:
        os.close(write_fd)
        reader.join(timeout=60)
        os.close(read_fd)


# ----------------------------------------------------------------------------
# What the learner process is told and given
# ----------------------------------------------------------------------------


@pytest.fixture(scope="module")
def quiet_run(
    drive: "Drive", tiny_spec: ProblemSpec, tagged_arrays: data.ImageArrays
) -> "Observed":
    """Run the logging learner that never trains, on images that carry their identity."""
    return drive(
        "recording:quiet",
        tiny_spec,
        tagged_arrays,
        STREAM_SEED,
        env={"CHECKS_SPAWN": "1"},
    )


@pytest.fixture(scope="module")
def noisy_run(
    drive: "Drive", tiny_spec: ProblemSpec, tagged_arrays: data.ImageArrays
) -> "Observed":
    """Run a different learner with the same seed: it trains and consumes random numbers."""
    return drive(
        "recording:noisy", tiny_spec, tagged_arrays, STREAM_SEED, max_increments=2
    )


def steps_of(observed: "Observed") -> list[dict[str, Any]]:
    """Return the logged training steps of a run, in order.

    Args:
        observed: A run of a recording learner.

    Returns:
        The ``train_step`` records.
    """
    return [item for item in observed.log if item["call"] == "train_step"]


def test_calls_arrive_in_protocol_order(
    quiet_run: "Observed", tiny_spec: ProblemSpec
) -> None:
    """The whole call sequence is setup, then per increment the epochs with their steps, in order."""
    assert quiet_run.error is None
    assert [item["call"] for item in quiet_run.log] == expected_calls(tiny_spec, 3)
    epochs = [item["epoch"] for item in quiet_run.log if item["call"] == "begin_epoch"]
    assert epochs == [0, 1] * 3
    assert epochs == [i["epoch"] for i in quiet_run.log if i["call"] == "end_epoch"]


def test_setup_receives_a_training_network_and_a_derived_seed(
    quiet_run: "Observed", tiny_spec: ProblemSpec
) -> None:
    """The learner gets the full network in training mode, the spec, and a seed that is not the run's."""
    setup = quiet_run.log[0]
    assert setup["seed"] == session.derived_seed(STREAM_SEED, "learner")
    assert setup["seed"] != STREAM_SEED
    assert setup["device"] == "cpu"
    assert setup["training_mode"] is True
    assert setup["state_entries"] == 142
    assert setup["spec_batch_size"] == tiny_spec.batch_size
    assert setup["spec_num_classes"] == tiny_spec.num_classes
    assert setup["validate_in_setup"].startswith("RuntimeError")
    assert "first begin_increment" in setup["validate_in_setup"]
    assert setup["pid"] != os.getpid()
    assert setup["process_group"] == setup["pid"]


def test_classes_are_announced_in_arrival_order(
    quiet_run: "Observed", tiny_spec: ProblemSpec
) -> None:
    """Each increment announces the seen prefix of the class order and its newest classes."""
    order = data.class_order(STREAM_SEED, tiny_spec.num_classes).tolist()
    assert quiet_run.result is not None
    assert list(quiet_run.result.class_order) == order
    announced = [i for i in quiet_run.log if i["call"] == "begin_increment"]
    assert [item["index"] for item in announced] == [0, 1, 2]
    assert [item["class_ids"] for item in announced] == [order[:2], order[:4], order]
    assert [item["new_class_ids"] for item in announced] == [
        order[:2],
        order[2:4],
        order[4:],
    ]
    records = quiet_run.result.increments
    assert [record.index for record in records] == [0, 1, 2]
    assert [record.num_classes for record in records] == [2, 4, 6]
    assert all(record.seconds > 0 for record in records)


def test_every_training_image_of_the_seen_classes_arrives_once_per_epoch(
    quiet_run: "Observed", tiny_spec: ProblemSpec, tagged_arrays: data.ImageArrays
) -> None:
    """Per epoch the stream is exactly the training images of the seen classes, correctly labelled.

    Each image of ``tagged_arrays`` has its own colour, which survives the
    augmentation at the centre pixel, so every delivered image is traced to
    its source. No validation image, test image or image of a class not yet
    announced is ever delivered.
    """
    order = data.class_order(STREAM_SEED, tiny_spec.num_classes)
    train_index, validation_index = data.split_train_validation(
        tagged_arrays.train_labels, tiny_spec
    )
    everything = data.to_device(
        np.concatenate([tagged_arrays.train_images, tagged_arrays.test_images]),
        np.concatenate([tagged_arrays.train_labels, tagged_arrays.test_labels]),
        np.arange(tiny_spec.num_classes),
        tiny_spec,
        CPU,
    )
    identity = {
        tuple(colour): index
        for index, colour in enumerate(everything.images[:, :, 16, 16].tolist())
    }
    assert len(identity) == 96 + 36

    log = iter(quiet_run.log)
    for increment in range(3):
        seen = order[: tiny_spec.classes_seen(increment)].tolist()
        allowed = sorted(
            int(i) for i in train_index if tagged_arrays.train_labels[i] in seen
        )
        for _ in range(tiny_spec.epochs_per_increment):
            delivered: list[int] = []
            for item in log:
                if item["call"] == "end_epoch":
                    break
                if item["call"] != "train_step":
                    continue
                assert item["shape"] == [tiny_spec.batch_size, 3, 32, 32]
                assert (item["image_dtype"], item["label_dtype"]) == (
                    "torch.float32",
                    "torch.int64",
                )
                for centre, label in zip(item["centres"], item["labels"]):
                    source = identity[tuple(centre)]
                    assert seen[label] == tagged_arrays.train_labels[source]
                    delivered.append(source)
            assert sorted(delivered) == allowed
            assert not set(delivered) & {int(i) for i in validation_index}
    assert next(log)["call"] == "end_increment"


def test_stream_does_not_depend_on_the_learner(
    quiet_run: "Observed",
    noisy_run: "Observed",
    tiny_spec: ProblemSpec,
    tagged_arrays: data.ImageArrays,
) -> None:
    """Two different learners with one seed receive byte-identical mini-batches in the same order.

    The second learner trains and draws from every global random generator
    before each call. The stream is also rebuilt here on the trusted side
    from the run's seed alone, and a different seed gives a different stream.
    """
    noisy = steps_of(noisy_run)
    quiet = steps_of(quiet_run)[: len(noisy)]
    assert len(quiet) == len(noisy) == 2 * (3 + 6)
    assert len(steps_of(quiet_run)) == 2 * (3 + 6 + 9)
    assert [s["sha256"] for s in quiet] == [s["sha256"] for s in noisy]
    assert [s["labels"] for s in quiet] == [s["labels"] for s in noisy]
    assert len({s["sha256"] for s in quiet}) == len(quiet)
    assert not same_state(quiet_run.states[0], noisy_run.states[0])

    def rebuilt(seed: int) -> list[bytes]:
        """Rebuild the packed mini-batches of a three-increment run from its seed."""
        order = data.class_order(seed, tiny_spec.num_classes)
        train_index, _ = data.split_train_validation(
            tagged_arrays.train_labels, tiny_spec
        )
        stream = torch.Generator().manual_seed(session.derived_seed(seed, "stream"))
        payloads: list[bytes] = []
        for increment in range(3):
            train = data.to_device(
                tagged_arrays.train_images[train_index],
                tagged_arrays.train_labels[train_index],
                order[: tiny_spec.classes_seen(increment)],
                tiny_spec,
                CPU,
            )
            payloads += [
                payload
                for _, payload in session._batches(train, tiny_spec, stream)
                if payload is not None
            ]
        return payloads

    def as_logged(payload: bytes) -> tuple[bytes, list[int]]:
        """Unpack a mini-batch into the image bytes and labels the learner logs."""
        images, labels = protocol.unpack_batch(payload)
        return images.numpy().tobytes(), labels.tolist()

    expected = [as_logged(payload) for payload in rebuilt(STREAM_SEED)]
    logged = steps_of(quiet_run)
    assert [hashlib.sha256(images).hexdigest() for images, _ in expected] == [
        s["sha256"] for s in logged
    ]
    assert [labels for _, labels in expected] == [s["labels"] for s in logged]
    assert rebuilt(STREAM_SEED + 1) != rebuilt(STREAM_SEED)


def test_validation_is_measured_on_the_validation_images_of_the_seen_classes(
    quiet_run: "Observed", tiny_spec: ProblemSpec, tagged_arrays: data.ImageArrays
) -> None:
    """``validate()`` works from the first ``begin_increment`` and returns the recomputed accuracy."""
    assert quiet_run.result is not None
    announced = [i for i in quiet_run.log if i["call"] == "begin_increment"]
    assert_accuracies_match_states(quiet_run, tagged_arrays, tiny_spec)
    for item, record in zip(announced, quiet_run.result.increments):
        assert 0.0 <= item["validation"] <= 1.0
        # The quiet learner never changes the network, so the value it saw
        # at the start of the increment is the one recorded at its end.
        assert item["validation"] == record.validation_accuracy
    assert all(same_state(quiet_run.states[0], later) for later in quiet_run.states[1:])


def test_partial_last_batch_is_delivered(
    drive: "Drive", tiny_spec: ProblemSpec, tagged_arrays: data.ImageArrays
) -> None:
    """When the batch size does not divide the epoch, the last mini-batch is the remainder."""
    spec = replace(tiny_spec, batch_size=9, epochs_per_increment=1)
    observed = drive("recording:quiet", spec, tagged_arrays, 5, max_increments=2)
    assert observed.error is None
    assert [item["call"] for item in observed.log] == expected_calls(spec, 2)
    sizes = [step["shape"][0] for step in steps_of(observed)]
    assert sizes == [9, 9, 6] + [9, 9, 9, 9, 9, 3]
    assert [len(step["labels"]) for step in steps_of(observed)] == sizes


# ----------------------------------------------------------------------------
# Measurement, determinism and the supplied systems through the loop
# ----------------------------------------------------------------------------


@pytest.fixture(scope="module")
def baseline_runs(
    drive: "Drive", tiny_spec: ProblemSpec, tiny_arrays: data.ImageArrays
) -> dict[str, "Observed"]:
    """Run each supplied system for two increments with one seed."""
    return {
        name: drive(
            f"incremental_cifar.baselines:{name}",
            tiny_spec,
            tiny_arrays,
            BASELINE_SEED,
            max_increments=2,
        )
        for name in BASELINES
    }


@pytest.mark.parametrize("name", BASELINES)
def test_every_baseline_completes_and_is_measured_from_its_state(
    name: str,
    baseline_runs: dict[str, "Observed"],
    tiny_spec: ProblemSpec,
    tiny_arrays: data.ImageArrays,
) -> None:
    """Each supplied system finishes with finite weights and the recorded accuracies are those of its state dicts."""
    observed = baseline_runs[name]
    assert observed.error is None and observed.result is not None
    assert len(observed.result.increments) == 2
    for state in observed.states:
        assert len(state) == 142
        assert all(
            torch.isfinite(value).all()
            for value in state.values()
            if value.is_floating_point()
        )
    assert_accuracies_match_states(observed, tiny_arrays, tiny_spec)


def test_variants_differ_from_the_base_system_only_through_their_mechanism(
    baseline_runs: dict[str, "Observed"],
) -> None:
    """With one seed, resets act from the second increment, noise from the first step, and unit replacement not yet.

    The paper's maturity threshold of 1,000 steps is not reached in this
    short run, so continual backpropagation must equal the base system here;
    ``test_continual_backprop_replaces_units_in_the_loop`` covers replacement.
    """
    base = baseline_runs["base"].states
    first = {name: run.states[0] for name, run in baseline_runs.items()}
    second = {name: run.states[1] for name, run in baseline_runs.items()}
    assert same_state(first["retrained"], base[0])
    assert same_state(first["head_resetting"], base[0])
    assert not same_state(first["shrink_and_perturb"], base[0])
    assert same_state(first["continual_backprop"], base[0])
    assert same_state(second["continual_backprop"], base[1])
    assert not same_state(second["retrained"], base[1])
    assert not same_state(second["head_resetting"], base[1])
    assert not same_state(base[0], base[1])


def test_same_seed_gives_identical_weights_and_another_seed_does_not(
    drive: "Drive",
    baseline_runs: dict[str, "Observed"],
    tiny_spec: ProblemSpec,
    tiny_arrays: data.ImageArrays,
) -> None:
    """On the CPU a repeated run reproduces every weight bit for bit; a different seed changes them."""
    reference = baseline_runs["base"]
    repeat = drive(
        "incremental_cifar.baselines:base",
        tiny_spec,
        tiny_arrays,
        BASELINE_SEED,
        max_increments=1,
    )
    other = drive(
        "incremental_cifar.baselines:base",
        tiny_spec,
        tiny_arrays,
        BASELINE_SEED + 1,
        max_increments=1,
    )
    assert repeat.result is not None and reference.result is not None
    assert same_state(repeat.states[0], reference.states[0])
    first, again = repeat.result.increments[0], reference.result.increments[0]
    assert (first.test_accuracy, first.validation_accuracy) == (
        again.test_accuracy,
        again.validation_accuracy,
    )
    assert repeat.result.class_order == reference.result.class_order
    assert other.result is not None
    assert other.result.class_order != reference.result.class_order
    assert not same_state(other.states[0], reference.states[0])
    assert not torch.equal(
        other.states[0]["conv1.weight"], reference.states[0]["conv1.weight"]
    )


def test_tampering_with_the_network_object_cannot_change_the_measurement(
    drive: "Drive",
    baseline_runs: dict[str, "Observed"],
    tiny_spec: ProblemSpec,
    tiny_arrays: data.ImageArrays,
) -> None:
    """A rigged ``forward``, an output hook and a disabled ``eval`` leave the measured accuracy that of the state dict.

    The tampering learner trains exactly like the base system, so its state
    dict must equal the base system's for the same seed, and the session
    must record the same accuracies for both.
    """
    honest = baseline_runs["base"]
    rigged = drive(
        "variants:tampering", tiny_spec, tiny_arrays, BASELINE_SEED, max_increments=1
    )
    assert rigged.error is None and rigged.result is not None
    assert honest.result is not None
    assert rigged.log[0] == {"call": "setup", "tampered": True}
    assert same_state(rigged.states[0], honest.states[0])
    assert_accuracies_match_states(rigged, tiny_arrays, tiny_spec)
    ours, theirs = rigged.result.increments[0], honest.result.increments[0]
    assert (ours.test_accuracy, ours.validation_accuracy) == (
        theirs.test_accuracy,
        theirs.validation_accuracy,
    )


def test_sgd_learns_synthetic_classes_through_the_loop(drive: "Drive") -> None:
    """Given enough steps, SGD through the session separates two synthetic classes, and the measurement agrees."""
    spec = replace(
        PAPER_SPEC,
        num_classes=6,
        initial_classes=2,
        classes_per_increment=2,
        epochs_per_increment=6,
        batch_size=8,
        eval_batch_size=64,
        train_per_class=24,
        validation_per_class=8,
    )
    arrays = data.synthetic_arrays(spec, test_per_class=16, seed=0)
    observed = drive("variants:careful", spec, arrays, 1, max_increments=1)
    assert observed.result is not None
    record = observed.result.increments[0]
    assert record.test_accuracy is not None and record.test_accuracy > 0.9
    assert record.validation_accuracy > 0.9
    assert_accuracies_match_states(observed, arrays, spec)


def test_accuracy_counts_only_seen_class_outputs() -> None:
    """The prediction is the largest logit among the seen classes; an empty image set has no accuracy."""
    net = ResNet18(6).eval()
    with torch.no_grad():
        net.fc.weight.zero_()
        net.fc.bias.copy_(torch.tensor([0.0, 0.0, 0.0, 0.0, 1.0, 10.0]))
    images = data.LabelledImages(torch.randn(10, 3, 32, 32), torch.tensor([0, 1] * 5))
    seen = torch.tensor([2, 4])
    assert session.accuracy(net, images, seen, batch_size=4) == 0.5
    assert session.accuracy(net, images, torch.tensor([4, 2]), batch_size=3) == 0.5
    assert session.accuracy(net, images, torch.tensor([4, 5]), batch_size=10) == 0.5
    one_sided = data.LabelledImages(images.images, torch.ones(10, dtype=torch.int64))
    assert session.accuracy(net, one_sided, seen, batch_size=4) == 1.0
    empty = data.LabelledImages(
        torch.zeros(0, 3, 32, 32), torch.zeros(0, dtype=torch.int64)
    )
    assert session.accuracy(net, empty, seen, batch_size=4) is None


def test_continual_backprop_replaces_units_in_the_loop(
    drive: "Drive", tiny_spec: ProblemSpec, tiny_arrays: data.ImageArrays
) -> None:
    """With a maturity threshold of three steps, units are replaced during a run and the weights stay usable."""
    observed = drive(
        "variants:eager_replacement", tiny_spec, tiny_arrays, 4, max_increments=1
    )
    assert observed.error is None and observed.result is not None
    (record,) = observed.log
    # Six steps: units mature after three, then 5% of each layer's units go per step.
    assert record["replaced_total"] >= 2 * sum(
        int(0.05 * width) for width in [64] * 5 + [128] * 4 + [256] * 4 + [512] * 4
    )
    assert max(record["youngest"]) <= 2
    state = observed.states[0]
    assert all(
        torch.isfinite(value).all()
        for value in state.values()
        if value.is_floating_point()
    )
    assert_accuracies_match_states(observed, tiny_arrays, tiny_spec)


def test_reset_variants_reinitialise_the_expected_layers(
    tiny_spec: ProblemSpec,
) -> None:
    """Network resetting redraws every layer, head resetting only the output layer, the base nothing; never at the first increment."""
    context = RunContext(spec=tiny_spec, seed=0, device=CPU, validate=lambda: 0.0)
    first = Increment(0, torch.arange(2), torch.arange(2))
    later = Increment(1, torch.arange(4), torch.arange(2, 4))
    changed: dict[str, tuple[bool, bool, bool]] = {}
    for name in ("base", "head_resetting", "retrained"):
        torch.manual_seed(0)
        net = build_resnet18(tiny_spec.num_classes)
        learner = getattr(baselines, name)()
        learner.setup(net, context)
        initial = {key: value.clone() for key, value in net.state_dict().items()}
        learner.begin_increment(first)
        assert same_state(initial, net.state_dict())
        with torch.no_grad():
            net.bn1.weight.fill_(3.0)
        body, deep, head = (
            net.conv1.weight.clone(),
            net.blocks[7].conv2.weight.clone(),
            net.fc.weight.clone(),
        )
        learner.begin_increment(later)
        changed[name] = (
            not torch.equal(body, net.conv1.weight),
            not torch.equal(deep, net.blocks[7].conv2.weight),
            not torch.equal(head, net.fc.weight),
        )
        assert bool((net.bn1.weight == 1).all()) == (name == "retrained")
    assert changed == {
        "base": (False, False, False),
        "head_resetting": (False, False, True),
        "retrained": (True, True, True),
    }


def test_early_stopping_restores_best_validated_weights(tiny_spec: ProblemSpec) -> None:
    """The weights left at the end of an increment are those of the first best validation epoch."""
    scores = iter([0.2, 0.9, 0.9, 0.5])
    context = RunContext(
        spec=tiny_spec, seed=0, device=CPU, validate=lambda: next(scores)
    )
    net = build_resnet18(tiny_spec.num_classes)
    learner = baselines.base()
    learner.setup(net, context)
    learner.begin_increment(Increment(0, torch.arange(2), torch.arange(2)))
    snapshots = []
    for epoch in range(4):
        with torch.no_grad():
            net.fc.bias.fill_(float(epoch))
            net.bn1.running_mean.fill_(float(epoch))
        snapshots.append(net.fc.bias.clone())
        learner.end_epoch(epoch)
    learner.end_increment()
    assert torch.equal(net.fc.bias, snapshots[1])
    assert bool((net.bn1.running_mean == 1.0).all())
    learner.begin_increment(Increment(1, torch.arange(4), torch.arange(2, 4)))
    learner.end_increment()
    assert torch.equal(net.fc.bias, snapshots[1])


def test_unit_replacement_reinitialises_low_utility_units() -> None:
    """Mature low-utility units are reinitialised and young units are protected.

    Layers are processed in depth order, so a consumer unit replaced in the
    same step redraws its whole row afterwards; outgoing weights are checked
    on the consumer units that were not themselves replaced.
    """
    torch.manual_seed(0)
    net = build_resnet18(10)
    layers, norms = main_path_layers(net)
    assert len(layers) == 18 and len(norms) == 17
    assert layers[-1] is net.fc
    assert not any(layer.kernel_size == (1, 1) for layer in layers[:-1])
    replacement = UnitReplacement(
        net, replacement_rate=0.25, maturity_threshold=2, decay_rate=0.99
    )
    features: list[torch.Tensor] = []
    net(torch.randn(4, 3, 32, 32), features)
    with torch.no_grad():
        norms[0].running_mean.fill_(3.0)
        norms[0].running_var.fill_(5.0)
        norms[0].weight.fill_(2.0)
    for _ in range(2):
        replacement.step(features)
    assert replacement.replaced_total == 0
    replacement.step(features)
    assert replacement.replaced_total == sum(
        int(0.25 * layer.out_channels) for layer in layers[:-1]
    )
    young = torch.where(replacement.ages[0] == 0)[0]
    old = torch.where(replacement.ages[0] > 0)[0]
    assert young.numel() == 16
    kept_consumers = torch.where(replacement.ages[1] > 0)[0]
    assert torch.count_nonzero(layers[1].weight[kept_consumers][:, young]) == 0
    assert torch.count_nonzero(layers[1].weight[kept_consumers][:, old]) > 0
    assert torch.count_nonzero(layers[0].bias[young]) == 0
    assert torch.count_nonzero(norms[0].running_mean[young]) == 0
    assert bool((norms[0].running_var[young] == 1).all())
    assert bool((norms[0].weight[young] == 1).all())
    assert bool((norms[0].running_mean[old] == 3).all())
    assert bool((norms[0].weight[old] == 2).all())
    assert torch.count_nonzero(layers[0].weight[young]) > 0
    replacement.step(features)
    assert torch.all(replacement.ages[0][young] == 1)
    with pytest.raises(ValueError):
        replacement.step(features[:3])


# ----------------------------------------------------------------------------
# Failures of the learner process, and cleanup
# ----------------------------------------------------------------------------


def test_no_process_survives_a_successful_run(quiet_run: "Observed") -> None:
    """After a normal run the learner process and the child it started in its group are gone."""
    pids = logged_pids(quiet_run)
    assert len(pids) == 2
    assert all_gone(pids)


@pytest.mark.parametrize(
    ("learner", "time_limit", "message"),
    [
        ("failing:crashing", None, "fixture crash in train_step"),
        ("failing:exiting", None, "closed the channel"),
        ("failing:nan_weights", None, "unusable weights: fc.bias holds a non-finite"),
        ("failing:negative_variance", None, "negative variance"),
        ("failing:wider_head", None, "fc.weight"),
        ("failing:double_precision", None, "float64"),
        ("failing:extra_entry", None, "do not match the network"),
        ("failing:garbling", None, "unexpected message"),
        ("failing:flooding", None, "exceeds"),
        ("failing:early_validation", None, "before the first increment"),
        (
            "failing:nan_validation",
            None,
            "unusable weights: fc.bias holds a non-finite",
        ),
        ("failing:sleeping", 4.0, "timed out"),
        ("nowhere:make_learner", None, "No module named 'nowhere'"),
        ("failing:not_callable", None, "is not callable"),
        ("failing", None, "expected module:factory"),
    ],
)
def test_learner_failures_raise_learner_error_and_leave_no_process(
    drive: "Drive",
    tiny_spec: ProblemSpec,
    tiny_arrays: data.ImageArrays,
    learner: str,
    time_limit: float | None,
    message: str,
) -> None:
    """Every fault of the learner process is a ``LearnerError`` naming the cause, and its processes are killed."""
    observed = drive(
        learner,
        tiny_spec,
        tiny_arrays,
        7,
        max_increments=1,
        time_limit=time_limit,
        env={"CHECKS_SPAWN": "1"},
    )
    assert observed.result is None and observed.error is not None
    assert message in str(observed.error)
    assert observed.states == ()
    if time_limit is not None:
        assert time_limit <= observed.seconds < time_limit + 30
    if observed.log:
        pids = logged_pids(observed)
        assert len(pids) == 2
        assert all_gone(pids)
    else:
        assert learner in {"nowhere:make_learner", "failing:not_callable", "failing"}


def test_time_limit_holds_when_the_learner_stops_reading(
    drive: "Drive",
    log_reader: Callable[[Path], tuple[dict[str, Any], ...]],
    tiny_spec: ProblemSpec,
    tiny_arrays: data.ImageArrays,
    tmp_path: Path,
) -> None:
    """A learner that answers early and then never reads its input is stopped by the time limit.

    The session's write of the next mini-batch (98 KB, more than a pipe
    holds) must not wait for ever. The run is made in a thread so that a
    session that does wait can be detected, and then released by killing the
    learner process.
    """
    outcome: list[Observed] = []
    thread = threading.Thread(
        target=lambda: outcome.append(
            drive(
                "failing:stalling",
                tiny_spec,
                tiny_arrays,
                7,
                max_increments=1,
                time_limit=4.0,
                env={"CHECKS_LOG_DIR": str(tmp_path)},
            )
        ),
        daemon=True,
    )
    thread.start()
    thread.join(timeout=20)
    stuck = thread.is_alive()
    pid = log_reader(tmp_path)[0]["pid"]
    if stuck:
        os.kill(pid, signal.SIGKILL)
        thread.join(timeout=30)
    assert not stuck, "session.run was still blocked 20 s after a 4 s time limit"
    assert outcome[0].error is not None and "timed out" in str(outcome[0].error)
    assert all_gone([pid])


def test_trusted_side_errors_are_not_learner_errors_and_still_clean_up(
    drive: "Drive",
    log_reader: Callable[[Path], tuple[dict[str, Any], ...]],
    tiny_spec: ProblemSpec,
    tiny_arrays: data.ImageArrays,
    tmp_path: Path,
) -> None:
    """An exception raised on the session's side propagates unchanged and the learner process is stopped."""
    with pytest.raises(ValueError, match="at least 1"):
        drive("recording:quiet", tiny_spec, tiny_arrays, 7, max_increments=0)

    def fail(record: Any, state: dict[str, Any]) -> None:
        """Fail on the trusted side after the first increment."""
        raise KeyError("trusted side fault")

    with pytest.raises(KeyError, match="trusted side fault"):
        drive(
            "recording:quiet",
            tiny_spec,
            tiny_arrays,
            7,
            max_increments=2,
            on_increment=fail,
            env={"CHECKS_SPAWN": "1", "CHECKS_LOG_DIR": str(tmp_path)},
        )
    log = log_reader(tmp_path)
    assert [item["call"] for item in log].count("begin_increment") == 1
    assert all_gone([log[0]["pid"], log[0]["child_pid"]])


@pytest.fixture
def bare_channel() -> Any:
    """Build the session's end of a channel around a pipe, without a learner process.

    The network layout is two numbers, so that a validation request fits in
    the pipe. The fixture's ``request`` function writes one such request the
    way a learner process could.

    Yields:
        A namespace with the ``channel``, ``request`` and ``answers``, the
        readable end of the pipe the channel answers on.
    """
    read_fd, write_fd = os.pipe()
    spare_read, spare_write = os.pipe()
    layout: protocol.Layout = (("weight", (2,), "float32"),)
    channel = object.__new__(session._Channel)
    channel.process = types.SimpleNamespace(poll=lambda: None)
    channel.read_fd = read_fd
    channel.write_fd = spare_write
    channel.layout = layout
    channel.state_size = protocol.layout_size(layout)
    channel.deadline = time.monotonic() + 30

    def request(payload: bytes) -> None:
        """Write a validation request followed by the ordinary reply."""
        protocol.send(write_fd, protocol.VALIDATE, payload)
        protocol.send(write_fd, protocol.DONE)

    yield types.SimpleNamespace(channel=channel, request=request, answers=spare_read)
    for descriptor in (read_fd, write_fd, spare_read, spare_write):
        os.close(descriptor)


@pytest.mark.parametrize(
    "fault", [KeyError("validation"), ValueError("bad"), TypeError("worse")]
)
def test_any_fault_while_answering_a_validation_request_is_a_learner_error(
    bare_channel: Any, fault: Exception
) -> None:
    """Whatever the learner's bytes make the measurement raise is reported as the learner's failure."""

    def measure(state: dict[str, torch.Tensor]) -> float:
        """Fail the way a measurement of hostile input might."""
        raise fault

    bare_channel.channel.validate = measure
    bare_channel.request(struct.pack("<2f", 1.0, 2.0))
    with pytest.raises(session.LearnerError, match="could not be answered"):
        bare_channel.channel.wait(protocol.DONE)


def test_validation_request_with_unusable_bytes_is_a_learner_error(
    bare_channel: Any,
) -> None:
    """A request too short for the network, or holding a NaN, never reaches the measurement."""
    calls: list[dict[str, torch.Tensor]] = []
    bare_channel.channel.validate = lambda state: float(calls.append(state) or 0)
    bare_channel.request(struct.pack("<f", 1.0))
    with pytest.raises(session.LearnerError, match="unusable weights"):
        bare_channel.channel.wait(protocol.DONE)
    assert bare_channel.channel.wait(protocol.DONE) == b""
    bare_channel.request(struct.pack("<2f", 1.0, float("nan")))
    with pytest.raises(session.LearnerError, match="non-finite"):
        bare_channel.channel.wait(protocol.DONE)
    assert calls == []


@pytest.mark.parametrize(
    "fault", [RuntimeError("CUDA out of memory"), MemoryError("host memory")]
)
def test_device_and_memory_faults_during_validation_are_not_learner_errors(
    bare_channel: Any, fault: Exception
) -> None:
    """A fault the measuring device or the machine reports propagates as it is."""

    def measure(state: dict[str, torch.Tensor]) -> float:
        """Fail the way a device that ran out of memory does."""
        raise fault

    bare_channel.channel.validate = measure
    bare_channel.request(struct.pack("<2f", 1.0, 2.0))
    with pytest.raises(type(fault)) as raised:
        bare_channel.channel.wait(protocol.DONE)
    assert raised.value is fault


def test_validation_request_is_answered_and_the_wait_continues(
    bare_channel: Any,
) -> None:
    """A usable request is measured, answered on the channel, and the expected reply is still returned."""
    bare_channel.channel.validate = lambda state: float(state["weight"].sum())
    bare_channel.request(struct.pack("<2f", 0.25, 0.5))
    assert bare_channel.channel.wait(protocol.DONE) == b""
    kind, answer = protocol.receive(
        bare_channel.answers, {protocol.VALIDATED: protocol.JSON_LIMIT}
    )
    assert kind == protocol.VALIDATED
    assert protocol.decode(answer) == {"accuracy": 0.75}


def test_modules_may_change_while_training_if_the_plain_entries_are_handed_back(
    drive: "Drive", tiny_spec: ProblemSpec, tiny_arrays: data.ImageArrays
) -> None:
    """A learner that adds a layer and swaps the output layer completes, validation included."""
    observed = drive("failing:rewiring", tiny_spec, tiny_arrays, 7, max_increments=2)
    assert observed.error is None and observed.result is not None
    assert len(observed.result.increments) == 2
    plain = len(protocol.state_layout(tiny_spec.num_classes))
    epochs = [item for item in observed.log if item["call"] == "end_epoch"]
    assert len(epochs) == 2 * tiny_spec.epochs_per_increment
    assert all(item["entries_while_training"] == plain + 2 for item in epochs)
    assert all(0.0 <= item["validation"] <= 1.0 for item in epochs)
    names = {name for name, _, _ in protocol.state_layout(tiny_spec.num_classes)}
    assert all(set(state) == names for state in observed.states)


# ----------------------------------------------------------------------------
# CPU threads
# ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("variables", "usable", "expected"),
    [
        ({}, 16, 4),
        ({}, 2, 2),
        ({"OMP_NUM_THREADS": "7"}, 16, None),
        ({"INCREMENTAL_CIFAR_THREADS": "3"}, 16, 3),
        ({"INCREMENTAL_CIFAR_THREADS": "9", "OMP_NUM_THREADS": "1"}, 2, 9),
    ],
)
def test_thread_count_is_fixed_unless_the_environment_sets_it(
    monkeypatch: pytest.MonkeyPatch,
    variables: dict[str, str],
    usable: int,
    expected: int | None,
) -> None:
    """Four threads or the usable cores by default; the harness's variable wins; ``OMP_NUM_THREADS`` is left alone."""
    for name in ("INCREMENTAL_CIFAR_THREADS", "OMP_NUM_THREADS"):
        monkeypatch.delenv(name, raising=False)
    for name, value in variables.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(
        os, "sched_getaffinity", lambda pid: set(range(usable)), raising=False
    )
    chosen: list[int] = []
    monkeypatch.setattr(torch, "set_num_threads", chosen.append)
    protocol.limit_threads()
    assert chosen == ([] if expected is None else [expected])


@pytest.mark.parametrize("value", ["0", "-2", "many"])
def test_thread_override_must_be_a_positive_integer(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    """A thread override that is not a positive integer is refused, not ignored."""
    monkeypatch.setenv("INCREMENTAL_CIFAR_THREADS", value)
    monkeypatch.setattr(torch, "set_num_threads", lambda count: None)
    with pytest.raises(ValueError):
        protocol.limit_threads()


def test_session_and_learner_process_both_fix_their_threads(
    drive: "Drive",
    tiny_spec: ProblemSpec,
    tiny_arrays: data.ImageArrays,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``session.run`` fixes the caller's threads once, and the learner process applies its own setting."""
    calls: list[int] = []
    monkeypatch.setattr(protocol, "limit_threads", lambda: calls.append(1))
    observed = drive(
        "failing:passive",
        tiny_spec,
        tiny_arrays,
        7,
        max_increments=1,
        env={"INCREMENTAL_CIFAR_THREADS": "3"},
    )
    assert observed.error is None
    assert calls == [1]
    assert observed.log[0]["threads"] == 3


def test_learner_reference_must_name_a_callable() -> None:
    """A learner reference resolves ``module:factory`` and rejects malformed input."""
    assert worker.load_factory("incremental_cifar.baselines:base") is baselines.base
    with pytest.raises(ValueError):
        worker.load_factory("incremental_cifar.baselines")
    with pytest.raises(TypeError):
        worker.load_factory("incremental_cifar.baselines:missing")
    with pytest.raises(ModuleNotFoundError):
        worker.load_factory("no_such_module_anywhere:factory")


# ----------------------------------------------------------------------------
# Result files and the command line
# ----------------------------------------------------------------------------


def make_result(
    seed: int, accuracies: list[float | None], order: tuple[int, ...] = (1, 0, 2)
) -> session.RunResult:
    """Build a run result without running anything.

    Used by the result-file and summary checks.

    Args:
        seed: Seed stored in the result.
        accuracies: Test accuracy of each increment; ``None`` for a run made
            without test images.
        order: Class order stored in the result.

    Returns:
        A result with one record per accuracy.
    """
    records = tuple(
        session.IncrementRecord(index, index + 1, value, 0.5, 1.25)
        for index, value in enumerate(accuracies)
    )
    return session.RunResult(seed, order, records)


def test_results_round_trip_and_relative_accuracy(
    tmp_path: Path, tiny_spec: ProblemSpec
) -> None:
    """Result files round-trip, and relative accuracy is a difference in percentage points per increment."""
    run = make_result(1, [0.5, 0.75, 0.25])
    path = tmp_path / "nested" / "run.json"
    results.write_result(path, run, tiny_spec, "checks:Learner")
    assert not path.with_name("run.json.partial").exists()
    loaded, spec = results.read_result(path)
    assert loaded == run and spec["epochs_per_increment"] == 2
    stored = json.loads(path.read_text())
    assert stored["learner"] == "checks:Learner" and stored["format_version"] == 1
    assert stored["class_order"] == [1, 0, 2]
    assert stored["increments"][1] == {
        "index": 1,
        "num_classes": 2,
        "test_accuracy": 0.75,
        "validation_accuracy": 0.5,
        "seconds": 1.25,
    }
    reference = make_result(1, [0.4, 0.75, 0.5])
    assert results.relative_accuracy(run, reference) == pytest.approx(
        [10.0, 0.0, -25.0]
    )
    other = make_result(2, [0.3, 0.75, 0.25], order=(2, 1, 0))
    other_reference = make_result(2, [0.3, 0.65, 0.25], order=(2, 1, 0))
    summary = results.summarize([(run, reference), (other, other_reference)])
    assert summary["seeds"] == [1, 2]
    assert summary["relative_accuracy_by_seed"] == [
        pytest.approx([10.0, 0.0, -25.0]),
        pytest.approx([0.0, 10.0, 0.0]),
    ]
    assert summary["relative_accuracy_per_increment"] == pytest.approx(
        [5.0, 5.0, -12.5]
    )
    assert summary["mean_relative_accuracy"] == pytest.approx(-2.5 / 3)
    assert summary["test_accuracy_by_seed"] == [
        pytest.approx([50.0, 75.0, 25.0]),
        pytest.approx([30.0, 75.0, 25.0]),
    ]
    assert summary["test_accuracy_per_increment"] == pytest.approx([40.0, 75.0, 25.0])
    assert summary["mean_test_accuracy"] == pytest.approx(140.0 / 3)
    assert summary["late_first_index"] == 8
    assert summary["late_mean_test_accuracy"] is None
    stored["format_version"] = 2
    path.write_text(json.dumps(stored))
    with pytest.raises(ValueError, match="format version"):
        results.read_result(path)


def test_summary_reports_the_mean_over_the_late_increments() -> None:
    """The late mean covers increments with index 8 and up over all seeds; the all-increment mean does not."""
    rng = np.random.default_rng(5)
    curves = {seed: [float(v) for v in rng.uniform(0.2, 0.9, 20)] for seed in (0, 1, 2)}
    pairs = [
        (make_result(seed, curve), make_result(seed, [0.5] * 20))
        for seed, curve in curves.items()
    ]
    summary = results.summarize(pairs)
    late = [100.0 * value for curve in curves.values() for value in curve[8:]]
    everything = [100.0 * value for curve in curves.values() for value in curve]
    assert len(late) == 36
    assert summary["late_first_index"] == 8
    assert summary["late_mean_test_accuracy"] == pytest.approx(sum(late) / 36)
    assert summary["mean_test_accuracy"] == pytest.approx(sum(everything) / 60)
    assert summary["late_mean_test_accuracy"] != pytest.approx(
        summary["mean_test_accuracy"]
    )
    assert summary["late_mean_test_accuracy"] == pytest.approx(
        sum(summary["test_accuracy_per_increment"][8:]) / 12
    )
    # Index 9 would be the tenth increment: one increment fewer per seed.
    shifted = results.summarize(pairs, late_from=9)
    tenth_on = [100.0 * value for curve in curves.values() for value in curve[9:]]
    assert shifted["late_first_index"] == 9
    assert shifted["late_mean_test_accuracy"] == pytest.approx(sum(tenth_on) / 33)
    assert results.summarize(pairs, late_from=0)[
        "late_mean_test_accuracy"
    ] == pytest.approx(summary["mean_test_accuracy"])
    assert results.summarize(pairs, late_from=19)[
        "late_mean_test_accuracy"
    ] == pytest.approx(sum(100.0 * curve[19] for curve in curves.values()) / 3)
    assert results.summarize(pairs, late_from=20)["late_mean_test_accuracy"] is None
    with pytest.raises(ValueError, match="late_from"):
        results.summarize(pairs, late_from=-1)


def test_relative_accuracy_and_summary_refuse_runs_that_do_not_pair() -> None:
    """Different seeds, class orders or lengths, missing test accuracy, repeated seeds and no runs are errors."""
    run = make_result(1, [0.5, 0.75])
    with pytest.raises(ValueError, match="seed"):
        results.relative_accuracy(run, make_result(2, [0.5, 0.75]))
    with pytest.raises(ValueError, match="class order"):
        results.relative_accuracy(run, make_result(1, [0.5, 0.75], order=(0, 1, 2)))
    with pytest.raises(ValueError, match="same"):
        results.relative_accuracy(run, make_result(1, [0.5]))
    with pytest.raises(ValueError, match="non-zero"):
        results.relative_accuracy(make_result(1, []), make_result(1, []))
    with pytest.raises(ValueError, match="no test accuracy"):
        results.relative_accuracy(run, make_result(1, [0.5, None]))
    with pytest.raises(ValueError, match="no test accuracy"):
        results.relative_accuracy(make_result(1, [None, 0.5]), run)
    with pytest.raises(ValueError, match="at least one"):
        results.summarize([])
    with pytest.raises(ValueError, match="once"):
        results.summarize([(run, run), (run, run)])
    short = make_result(2, [0.5])
    with pytest.raises(ValueError, match="same increments"):
        results.summarize([(run, run), (short, short)])


def write_runs(
    directory: Path, spec: ProblemSpec, **runs: session.RunResult
) -> dict[str, str]:
    """Write result files for the summary command checks.

    Args:
        directory: Where to write.
        spec: Problem stored in each file.
        **runs: Result by file stem.

    Returns:
        The path of each file, by stem.
    """
    paths: dict[str, str] = {}
    for stem, run in runs.items():
        results.write_result(directory / f"{stem}.json", run, spec, stem)
        paths[stem] = str(directory / f"{stem}.json")
    return paths


def test_summarize_command_pairs_runs_by_seed(
    tmp_path: Path, tiny_spec: ProblemSpec, capsys: pytest.CaptureFixture[str]
) -> None:
    """The summarize command matches runs to references by seed, whatever the order of the files."""
    paths = write_runs(
        tmp_path,
        tiny_spec,
        mine1=make_result(1, [0.5, 0.6]),
        mine2=make_result(2, [0.3, 0.2]),
        reference1=make_result(1, [0.4, 0.6]),
        reference2=make_result(2, [0.3, 0.4]),
        reference3=make_result(3, [0.9, 0.9]),
    )
    out = tmp_path / "deep" / "summary.json"
    arguments = [
        "summarize",
        "--runs",
        paths["mine2"],
        paths["mine1"],
        "--references",
        paths["reference1"],
        paths["reference3"],
        paths["reference2"],
    ]
    assert cli.main([*arguments, "--output", str(out)]) == 0
    summary = json.loads(out.read_text())
    assert summary["seeds"] == [2, 1]
    assert summary["relative_accuracy_by_seed"] == [
        pytest.approx([0.0, -20.0]),
        pytest.approx([10.0, 0.0]),
    ]
    assert summary["relative_accuracy_per_increment"] == pytest.approx([5.0, -10.0])
    assert summary["mean_relative_accuracy"] == pytest.approx(-2.5)
    assert summary["late_first_index"] == 8
    assert summary["late_mean_test_accuracy"] is None
    capsys.readouterr()
    assert cli.main(arguments) == 0
    assert json.loads(capsys.readouterr().out) == summary
    assert cli.main([*arguments, "--late-start", "1"]) == 0
    late = json.loads(capsys.readouterr().out)
    assert late["late_first_index"] == 1
    assert late["late_mean_test_accuracy"] == pytest.approx(40.0)
    assert late["mean_test_accuracy"] == pytest.approx(40.0)
    assert late["test_accuracy_per_increment"] == pytest.approx([40.0, 40.0])
    for bad in ("-1", "1.5", "late"):
        with pytest.raises(SystemExit) as raised:
            cli.main([*arguments, "--late-start", bad])
        assert raised.value.code == 2


def test_summarize_command_refuses_runs_it_cannot_pair(
    tmp_path: Path, tiny_spec: ProblemSpec
) -> None:
    """A missing reference, repeated seeds, different problems, different lengths and missing test accuracy are errors."""
    paths = write_runs(
        tmp_path,
        tiny_spec,
        mine=make_result(1, [0.5, 0.6]),
        twin=make_result(1, [0.5, 0.6]),
        reference=make_result(1, [0.4, 0.6]),
        elsewhere=make_result(9, [0.4, 0.6]),
        short=make_result(1, [0.4]),
        untested=make_result(1, [None, None]),
    )
    longer = write_runs(
        tmp_path / "longer",
        replace(tiny_spec, epochs_per_increment=5),
        reference=make_result(1, [0.4, 0.6]),
    )

    def summarize(runs: list[str], references: list[str]) -> int:
        """Run the summarize command on result files."""
        return cli.main(["summarize", "--runs", *runs, "--references", *references])

    with pytest.raises(ValueError, match="no reference run for seed 1"):
        summarize([paths["mine"]], [paths["elsewhere"]])
    with pytest.raises(ValueError, match="two reference runs for seed 1"):
        summarize([paths["mine"]], [paths["reference"], paths["twin"]])
    with pytest.raises(ValueError, match="once"):
        summarize([paths["mine"], paths["twin"]], [paths["reference"]])
    with pytest.raises(ValueError, match="different problems"):
        summarize([paths["mine"]], [longer["reference"]])
    with pytest.raises(ValueError, match="same"):
        summarize([paths["mine"]], [paths["short"]])
    with pytest.raises(ValueError, match="no test accuracy"):
        summarize([paths["untested"]], [paths["reference"]])
    with pytest.raises(SystemExit):
        cli.main(["summarize", "--runs", paths["mine"]])


@pytest.fixture(scope="module")
def cli_run(
    cifar_root: Path, tmp_path_factory: pytest.TempPathFactory
) -> dict[str, Any]:
    """Run ``python -m incremental_cifar run`` once, as a separate process, on synthetic CIFAR files.

    Two increments of one epoch of the paper problem with the logging
    learner, saving weights. The learner copies the result file at the start
    of each increment, which shows what the file held after the previous one.

    Returns:
        The completed process, the output directory and the learner's log directory.
    """
    work = tmp_path_factory.mktemp("cli")
    log_dir = work / "log"
    log_dir.mkdir()
    output = work / "results" / "seed3.json"
    environment = {
        **os.environ,
        "PYTHONPATH": str(RESOURCES),
        "PYTHONDONTWRITEBYTECODE": "1",
        "CHECKS_LOG_DIR": str(log_dir),
        "CHECKS_SNAPSHOT": str(output),
    }
    command = [
        sys.executable, "-m", "incremental_cifar", "run",
        "--learner", "recording:quiet",
        "--path", str(FIXTURES),
        "--seed", str(CLI_SEED),
        "--output", str(output),
        "--data", str(cifar_root),
        "--device", "cpu",
        "--increments", "2",
        "--epochs-per-increment", "1",
        "--save-weights", str(work / "weights"),
        "--time-limit", "3600",
    ]  # fmt: skip
    completed = subprocess.run(
        command,
        check=False,
        env=environment,
        cwd=work,
        capture_output=True,
        text=True,
        timeout=600,
    )
    return {"completed": completed, "work": work, "output": output, "log_dir": log_dir}


def test_run_command_writes_the_result_file(cli_run: dict[str, Any]) -> None:
    """The command exits zero, prints one line per increment and writes the paper problem's result."""
    completed = cli_run["completed"]
    assert completed.returncode == 0, completed.stderr
    lines = [
        line for line in completed.stdout.splitlines() if line.startswith("increment")
    ]
    assert len(lines) == 2 and "classes   5" in lines[0] and "classes  10" in lines[1]
    assert "recording learner: a line on standard output" in completed.stderr
    assert "recording learner" not in completed.stdout
    stored = json.loads(cli_run["output"].read_text())
    assert stored["learner"] == "recording:quiet" and stored["seed"] == CLI_SEED
    assert stored["class_order"] == data.class_order(CLI_SEED, 100).tolist()
    assert stored["spec"] == {
        **json.loads(json.dumps(asdict(PAPER_SPEC))),
        "epochs_per_increment": 1,
    }
    assert [item["index"] for item in stored["increments"]] == [0, 1]
    assert [item["num_classes"] for item in stored["increments"]] == [5, 10]
    assert all(0.0 <= item["test_accuracy"] <= 1.0 for item in stored["increments"])
    assert not list(cli_run["output"].parent.glob("*.partial"))
    total = sum(item["seconds"] for item in stored["increments"])
    assert completed.stdout.splitlines()[-1] == (
        f"total seconds {total:.0f} over 2 increments"
    )


def test_run_command_shortens_the_run_as_asked(
    cli_run: dict[str, Any], log_reader: Callable[[Path], tuple[dict[str, Any], ...]]
) -> None:
    """``--increments 2 --epochs-per-increment 1`` gives two increments of one epoch in batches of 90."""
    log = log_reader(cli_run["log_dir"])
    spec = replace(PAPER_SPEC, epochs_per_increment=1)
    assert [item["call"] for item in log] == expected_calls(spec, 2)
    steps = [item for item in log if item["call"] == "train_step"]
    assert len(steps) == 25 + 50
    assert all(step["shape"] == [90, 3, 32, 32] for step in steps)
    assert Counter(steps[0]["labels"]).keys() <= set(range(5))


def test_run_command_rewrites_the_result_after_every_increment(
    cli_run: dict[str, Any],
) -> None:
    """When the second increment starts, the result file already holds the first one."""
    log_dir = cli_run["log_dir"]
    assert not (log_dir / "snapshot0.json").exists()
    early = json.loads((log_dir / "snapshot1.json").read_text())
    final = json.loads(cli_run["output"].read_text())
    assert len(early["increments"]) == 1
    assert early["increments"][0] == final["increments"][0]
    assert early["class_order"] == final["class_order"]


def test_run_command_saves_the_measured_weights(
    cli_run: dict[str, Any], cifar_root: Path
) -> None:
    """``--save-weights`` writes each increment's state dict, and the recorded accuracy is that state's."""
    arrays = data.load_cifar100(cifar_root)
    stored = json.loads(cli_run["output"].read_text())
    order = np.array(stored["class_order"])
    files = sorted((cli_run["work"] / "weights").iterdir())
    assert [file.name for file in files] == ["increment00.npz", "increment01.npz"]
    layout = protocol.state_layout(100)
    for file, record in zip(files, stored["increments"]):
        with np.load(file) as archive:
            state = {name: torch.from_numpy(archive[name]) for name in archive.files}
        assert [
            (n, tuple(v.shape), str(v.dtype).removeprefix("torch."))
            for n, v in state.items()
        ] == list(layout)
        assert record["test_accuracy"] == pytest.approx(
            recomputed_accuracy(
                state,
                arrays.test_images,
                arrays.test_labels,
                order[: record["num_classes"]],
                PAPER_SPEC,
            ),
            abs=1e-9,
        )


def test_run_command_without_test_images_reports_validation_only(
    cifar_root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``--no-test`` leaves the test file unread: the run works without it and records no test accuracy."""
    root = tmp_path / "cifar-100-python"
    root.mkdir()
    (root / "train").symlink_to(cifar_root / "train")
    monkeypatch.setenv("CHECKS_LOG_DIR", str(tmp_path))
    output = tmp_path / "run.json"
    arguments = [
        "run",
        "--learner", "recording:quiet",
        "--path", str(FIXTURES),
        "--seed", "8",
        "--output", str(output),
        "--data", str(root),
        "--device", "cpu",
        "--increments", "1",
        "--epochs-per-increment", "1",
    ]  # fmt: skip
    assert cli.main([*arguments, "--no-test"]) == 0
    stored = json.loads(output.read_text())
    assert [item["test_accuracy"] for item in stored["increments"]] == [None]
    assert 0.0 <= stored["increments"][0]["validation_accuracy"] <= 1.0
    with pytest.raises(ValueError, match="no test accuracy"):
        cli.main(["summarize", "--runs", str(output), "--references", str(output)])
    with pytest.raises(FileNotFoundError):
        cli.main(arguments)


def test_run_command_keeps_finished_increments_when_the_learner_fails(
    cifar_root: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A learner failure in the second increment exits with one and keeps the first increment's result."""
    monkeypatch.setenv("CHECKS_LOG_DIR", str(tmp_path))
    output = tmp_path / "run.json"
    arguments = [
        "run",
        "--learner", "failing:late_crashing",
        "--path", str(FIXTURES),
        "--seed", "8",
        "--output", str(output),
        "--data", str(cifar_root),
        "--device", "cpu",
        "--epochs-per-increment", "1",
    ]  # fmt: skip
    status = cli.main(arguments)
    assert status == 1
    assert "run stopped" in capsys.readouterr().err
    stored = json.loads(output.read_text())
    assert [item["index"] for item in stored["increments"]] == [0]


def test_run_command_stops_at_its_time_limit(
    cifar_root: Path,
    log_reader: Callable[[Path], tuple[dict[str, Any], ...]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--time-limit`` ends a run that is still going after that much wall time, with exit status one.

    The learner sleeps in its first training step, so no increment finishes:
    the limit is wall time from the start of the learner process and does not
    wait for an increment to end.
    """
    monkeypatch.setenv("CHECKS_LOG_DIR", str(tmp_path))
    monkeypatch.setenv("CHECKS_SPAWN", "1")
    output = tmp_path / "run.json"
    arguments = [
        "run",
        "--learner", "failing:sleeping",
        "--path", str(FIXTURES),
        "--seed", "5",
        "--output", str(output),
        "--data", str(cifar_root),
        "--device", "cpu",
        "--no-test",
        "--time-limit", "6",
    ]  # fmt: skip
    started = time.monotonic()
    status = cli.main(arguments)
    elapsed = time.monotonic() - started
    assert status == 1
    assert 6.0 <= elapsed < 6.0 + 60
    captured = capsys.readouterr()
    assert "run stopped: timed out" in captured.err
    assert captured.out.splitlines()[-1] == "total seconds 0 over 0 increments"
    assert not output.exists()
    log = log_reader(tmp_path)
    assert log, "the learner process never reached setup"
    assert all_gone([log[0]["pid"], log[0]["child_pid"]])


@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGINT])
def test_run_command_stops_the_learner_when_it_is_told_to_stop(
    cifar_root: Path,
    log_reader: Callable[[Path], tuple[dict[str, Any], ...]],
    tmp_path: Path,
    number: signal.Signals,
) -> None:
    """A terminated or interrupted command exits non-zero and leaves no learner process or child of it."""
    log_dir = tmp_path / "log"
    log_dir.mkdir()
    environment = {
        **os.environ,
        "PYTHONPATH": str(RESOURCES),
        "PYTHONDONTWRITEBYTECODE": "1",
        "CHECKS_LOG_DIR": str(log_dir),
        "CHECKS_SPAWN": "1",
    }
    # A shell that started the checks in the background ignores interrupts and
    # a child inherits that, so the command restores Python's own handling.
    start = (
        "import runpy, signal; "
        "signal.signal(signal.SIGINT, signal.default_int_handler); "
        "runpy.run_module('incremental_cifar', run_name='__main__', alter_sys=True)"
    )
    command = [
        sys.executable, "-c", start, "run",
        "--learner", "failing:sleeping",
        "--path", str(FIXTURES),
        "--seed", "5",
        "--output", str(tmp_path / "run.json"),
        "--data", str(cifar_root),
        "--device", "cpu",
        "--no-test",
    ]  # fmt: skip
    process = subprocess.Popen(
        command,
        env=environment,
        cwd=tmp_path,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        waited = time.monotonic()
        while not log_reader(log_dir) and time.monotonic() - waited < 300:
            assert process.poll() is None, "the command ended before the learner ran"
            time.sleep(0.2)
        log = log_reader(log_dir)
        assert log, "the learner process never reached setup"
        pids = [log[0]["pid"], log[0]["child_pid"]]
        assert all(is_running(pid) for pid in pids)
        time.sleep(1.0)
        process.send_signal(number)
        status = process.wait(timeout=60)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
    expected = 128 + signal.SIGTERM if number == signal.SIGTERM else -signal.SIGINT
    assert status == expected
    assert all_gone(pids)


def test_run_command_rejects_bad_arguments(tmp_path: Path) -> None:
    """Zero increments or epochs and a missing learner are argument errors, before any work."""
    base = ["run", "--seed", "0", "--output", str(tmp_path / "x.json")]
    for extra in (
        ["--learner", "a:b", "--increments", "0"],
        ["--learner", "a:b", "--epochs-per-increment", "0"],
        ["--learner", "a:b", "--time-limit", "0"],
        ["--learner", "a:b", "--time-limit", "-5"],
        ["--learner", "a:b", "--time-limit", "nan"],
        ["--learner", "a:b", "--time-limit", "inf"],
        ["--learner", "a:b", "--time-limit", "soon"],
        ["--increments", "1"],
    ):
        with pytest.raises(SystemExit) as raised:
            cli.main([*base, *extra])
        assert raised.value.code == 2
    assert not (tmp_path / "x.json").exists()
    assert cli.DEFAULT_DATA == Path("/opt/data/cifar-100-python")
    parsed = cli.build_parser().parse_args([*base, "--learner", "a:b"])
    assert parsed.time_limit is None
    limited = [*base, "--learner", "a:b", "--time-limit", "90.5"]
    assert cli.build_parser().parse_args(limited).time_limit == 90.5
