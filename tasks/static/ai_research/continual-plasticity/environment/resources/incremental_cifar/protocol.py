"""Messages exchanged between the training session and the learner process.

A message is a 4-byte kind, an 8-byte big-endian payload length and the
payload. Control payloads are UTF-8 JSON. Tensors travel as raw
little-endian bytes in a layout both sides derive from the problem, so a
receiver always knows the exact size to expect before it reads.
"""

import json
import os
import select
import struct
import time
from collections.abc import Mapping

import numpy as np
import torch
from torch import Tensor

from incremental_cifar.resnet import ResNet18

HEADER = struct.Struct(">4sQ")
JSON_LIMIT = 1 << 20
TEXT_LIMIT = 1 << 16

SETUP = b"SETU"
BEGIN_INCREMENT = b"BINC"
BEGIN_EPOCH = b"BEPO"
STEP = b"STEP"
END_EPOCH = b"EEPO"
END_INCREMENT = b"EINC"
DONE = b"DONE"
VALIDATE = b"VALQ"
VALIDATED = b"VALR"
STATE = b"STAT"
FAILED = b"FAIL"

THREADS_ENV = "INCREMENTAL_CIFAR_THREADS"
DEFAULT_THREADS = 4

Layout = tuple[tuple[str, tuple[int, ...], str], ...]


class ProtocolError(Exception):
    """The peer closed the channel, sent a malformed message or ran out of time."""


def limit_threads() -> None:
    """Give this process a fixed number of CPU compute threads.

    PyTorch otherwise starts one thread per core in every process, so the
    speed of a run would depend on how many other runs share the machine.
    Both the session and the learner process call this when they start.

    The count is ``INCREMENTAL_CIFAR_THREADS`` when that variable is set.
    Otherwise a set ``OMP_NUM_THREADS`` is left in charge, and without
    either the count is four, or the number of usable cores when that is
    smaller. A learner may still call ``torch.set_num_threads`` itself.

    Raises:
        ValueError: ``INCREMENTAL_CIFAR_THREADS`` is not a positive integer.
    """
    override = os.environ.get(THREADS_ENV)
    if override is not None:
        count = int(override)
        if count < 1:
            raise ValueError(f"{THREADS_ENV} must be at least 1, got {override!r}")
    elif os.environ.get("OMP_NUM_THREADS"):
        return
    else:
        usable = (
            len(os.sched_getaffinity(0))
            if hasattr(os, "sched_getaffinity")
            else os.cpu_count() or 1
        )
        count = min(DEFAULT_THREADS, usable)
    torch.set_num_threads(count)


def state_layout(num_classes: int) -> Layout:
    """Describe the network's state dict: entry names, shapes and dtypes in order.

    Args:
        num_classes: Number of outputs of the network.

    Returns:
        One ``(name, shape, dtype name)`` triple per state-dict entry of a
        newly built network, in ``state_dict()`` order.
    """
    state = ResNet18(num_classes).state_dict()
    return tuple(
        (name, tuple(value.shape), str(value.dtype).removeprefix("torch."))
        for name, value in state.items()
    )


def layout_size(layout: Layout) -> int:
    """Return the exact byte length of a packed state with this layout.

    Args:
        layout: The layout from :func:`state_layout`.

    Returns:
        Total bytes of all entries.
    """
    return sum(
        int(np.prod(shape, dtype=np.int64)) * np.dtype(dtype).itemsize
        for _, shape, dtype in layout
    )


def pack_state(state: Mapping[str, Tensor], layout: Layout) -> bytes:
    """Serialise a state dict to raw bytes in layout order.

    Args:
        state: The network's ``state_dict()``; tensors may be on any device.
        layout: The layout from :func:`state_layout`.

    Returns:
        The concatenated little-endian bytes of every entry.

    Raises:
        ValueError: An entry is missing or has a different shape or dtype.
    """
    if set(state) != {name for name, _, _ in layout}:
        raise ValueError("state dict entries do not match the network")
    parts: list[bytes] = []
    for name, shape, dtype in layout:
        value = state[name]
        if (
            tuple(value.shape) != shape
            or str(value.dtype).removeprefix("torch.") != dtype
        ):
            raise ValueError(
                f"{name}: expected {dtype}{list(shape)}, got {value.dtype}{list(value.shape)}"
            )
        parts.append(value.detach().cpu().contiguous().numpy().tobytes())
    return b"".join(parts)


def unpack_state(payload: bytes, layout: Layout) -> dict[str, Tensor]:
    """Rebuild a state dict from bytes written by :func:`pack_state`.

    Args:
        payload: Exactly :func:`layout_size` bytes.
        layout: The layout from :func:`state_layout`.

    Returns:
        New CPU tensors keyed by entry name.

    Raises:
        ValueError: The payload has the wrong length, a floating-point entry
            holds a non-finite value, or a running variance is negative.
    """
    if len(payload) != layout_size(layout):
        raise ValueError(
            f"state has {len(payload)} bytes; expected {layout_size(layout)}"
        )
    state: dict[str, Tensor] = {}
    offset = 0
    for name, shape, dtype in layout:
        count = int(np.prod(shape, dtype=np.int64))
        array = np.frombuffer(
            payload, dtype=np.dtype(dtype), count=count, offset=offset
        ).reshape(shape)
        offset += array.nbytes
        value = torch.from_numpy(array.copy())
        if value.is_floating_point():
            if not bool(torch.isfinite(value).all()):
                raise ValueError(f"{name} holds a non-finite value")
            if name.endswith("running_var") and bool((value < 0).any()):
                raise ValueError(f"{name} holds a negative variance")
        state[name] = value
    return state


def pack_batch(images: Tensor, labels: Tensor) -> bytes:
    """Serialise one mini-batch.

    Args:
        images: float32 tensor, shape ``(batch, 3, 32, 32)``.
        labels: int64 tensor, shape ``(batch,)``.

    Returns:
        An 8-byte batch size followed by the image and label bytes.
    """
    return (
        struct.pack(">Q", images.shape[0])
        + images.numpy().tobytes()
        + labels.numpy().tobytes()
    )


def unpack_batch(payload: bytes) -> tuple[Tensor, Tensor]:
    """Rebuild a mini-batch written by :func:`pack_batch`.

    Args:
        payload: The message payload.

    Returns:
        New CPU tensors: float32 images ``(batch, 3, 32, 32)`` and int64 labels.

    Raises:
        ValueError: The payload length does not match its batch size.
    """
    if len(payload) < 8:
        raise ValueError("mini-batch payload has the wrong length")
    (batch,) = struct.unpack_from(">Q", payload)
    pixels = batch * 3 * 32 * 32 * 4
    if len(payload) != 8 + pixels + batch * 8:
        raise ValueError("mini-batch payload has the wrong length")
    images = np.frombuffer(
        payload, dtype=np.float32, count=batch * 3 * 32 * 32, offset=8
    )
    labels = np.frombuffer(payload, dtype=np.int64, count=batch, offset=8 + pixels)
    return torch.from_numpy(images.reshape(batch, 3, 32, 32).copy()), torch.from_numpy(
        labels.copy()
    )


def encode(record: Mapping[str, object]) -> bytes:
    """Encode a control record as JSON bytes.

    Args:
        record: A JSON-serialisable mapping.

    Returns:
        UTF-8 JSON.
    """
    return json.dumps(record).encode("utf-8")


def decode(payload: bytes) -> dict[str, object]:
    """Decode a control record.

    Args:
        payload: UTF-8 JSON of an object.

    Returns:
        The decoded mapping.

    Raises:
        ProtocolError: The payload is not a JSON object.
    """
    try:
        record = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ProtocolError("control message is not JSON") from error
    if not isinstance(record, dict):
        raise ProtocolError("control message is not an object")
    return record


def send(
    fd: int, kind: bytes, payload: bytes = b"", deadline: float | None = None
) -> None:
    """Write one message to a pipe.

    Without a deadline the write waits for the reader as long as it takes.
    With one, the pipe is polled for room before every write, and each write
    is small enough not to wait: at most ``select.PIPE_BUF`` bytes on a
    blocking descriptor, and whatever fits on a non-blocking one. A
    non-blocking descriptor works either way.

    Args:
        fd: Writable file descriptor.
        kind: Four-byte message kind.
        payload: Message body.
        deadline: ``time.monotonic()`` value after which writing fails;
            ``None`` waits indefinitely.

    Raises:
        ProtocolError: The peer closed the pipe, or the deadline passed
            before the whole message was written.
    """
    view = memoryview(HEADER.pack(kind, len(payload)) + payload)
    try:
        bounded = deadline is not None and os.get_blocking(fd)
        chunk = select.PIPE_BUF if bounded else len(view)
        while view:
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not select.select([], [fd], [], remaining)[1]:
                    raise ProtocolError("timed out waiting for the other process")
            try:
                view = view[os.write(fd, view[:chunk]) :]
            except BlockingIOError:
                if deadline is None:
                    select.select([], [fd], [])
    except OSError as error:
        raise ProtocolError("the other process closed the channel") from error


def _read_exact(fd: int, count: int, deadline: float | None) -> bytes:
    """Read exactly ``count`` bytes, waiting no later than the deadline.

    Args:
        fd: Readable file descriptor.
        count: Bytes to read.
        deadline: ``time.monotonic()`` value after which reading fails;
            ``None`` waits indefinitely.

    Returns:
        The bytes read.

    Raises:
        ProtocolError: The pipe closed early or the deadline passed.
    """
    buffer = bytearray(count)
    view = memoryview(buffer)
    done = 0
    while done < count:
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([fd], [], [], remaining)[0]:
                raise ProtocolError("timed out waiting for the other process")
        read = os.readv(fd, [view[done:]])
        if read == 0:
            raise ProtocolError("the other process closed the channel")
        done += read
    return bytes(buffer)


def receive(
    fd: int, limits: Mapping[bytes, int], deadline: float | None = None
) -> tuple[bytes, bytes]:
    """Read one message, refusing unexpected kinds and oversized payloads.

    The length is checked against the limit for its kind before any payload
    byte is read.

    Args:
        fd: Readable file descriptor.
        limits: Largest accepted payload length for each accepted kind.
        deadline: ``time.monotonic()`` value after which reading fails.

    Returns:
        The message kind and its payload.

    Raises:
        ProtocolError: The kind is not accepted, the payload is too long,
            the pipe closed, or the deadline passed.
    """
    kind, length = HEADER.unpack(_read_exact(fd, HEADER.size, deadline))
    if kind not in limits:
        raise ProtocolError(f"unexpected message {kind!r}")
    if length > limits[kind]:
        raise ProtocolError(
            f"message {kind!r} of {length} bytes exceeds {limits[kind]}"
        )
    return kind, _read_exact(fd, length, deadline)
