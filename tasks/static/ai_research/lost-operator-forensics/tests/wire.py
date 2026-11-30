"""Framed messages between the grader and the sandboxed candidate process.

A frame is an 8-byte big-endian length, a JSON header of that length, then the raw bytes of
every array the header lists. Arrays are float64 or int64 only, so nothing on the wire is
ever unpickled.
"""

from __future__ import annotations

import json
import os
import select
import struct
import time

import numpy as np

MAX_HEADER = 1 << 20
MAX_ARRAY = 1 << 23  # elements per array
MAX_ARRAYS = 128  # arrays per frame
MAX_FRAME = 1 << 24  # elements per frame
DTYPES = {"f8": np.float64, "i8": np.int64}


class WireError(Exception):
    pass


def _write_all(fd: int, data: bytes, deadline: float | None) -> None:
    view = memoryview(data)
    while view:
        if deadline is not None:
            left = deadline - time.monotonic()
            if left <= 0:
                raise WireError("timed out")
            _, ready, _ = select.select([], [fd], [], left)
            if not ready:
                raise WireError("timed out")
        try:
            n = os.write(fd, view)
        except BlockingIOError:
            continue
        except (BrokenPipeError, ConnectionResetError):
            raise WireError("peer closed the channel") from None
        view = view[n:]


def send(
    fd: int, meta: dict, arrays: dict | None = None, deadline: float | None = None
) -> None:
    arrays = arrays or {}
    specs, blobs = [], []
    for name, arr in arrays.items():
        arr = np.ascontiguousarray(arr)
        code = "i8" if np.issubdtype(arr.dtype, np.integer) else "f8"
        arr = arr.astype(DTYPES[code], copy=False)
        specs.append([name, code, list(arr.shape)])
        blobs.append(arr.tobytes())
    head = json.dumps({"meta": meta, "arrays": specs}).encode()
    _write_all(fd, struct.pack(">Q", len(head)) + head + b"".join(blobs), deadline)


def _read_exact(fd: int, n: int, deadline: float | None) -> bytes:
    chunks, got = [], 0
    while got < n:
        if deadline is not None:
            left = deadline - time.monotonic()
            if left <= 0:
                raise WireError("timed out")
            ready, _, _ = select.select([fd], [], [], left)
            if not ready:
                raise WireError("timed out")
        chunk = os.read(fd, min(n - got, 1 << 20))
        if not chunk:
            raise WireError("peer closed the channel")
        chunks.append(chunk)
        got += len(chunk)
    return b"".join(chunks)


def recv(fd: int, deadline: float | None = None):
    (size,) = struct.unpack(">Q", _read_exact(fd, 8, deadline))
    if size > MAX_HEADER:
        raise WireError("header too large")
    try:
        head = json.loads(_read_exact(fd, size, deadline))
        meta, specs = head["meta"], head["arrays"]
        if not isinstance(specs, list):
            raise TypeError
    except (ValueError, KeyError, TypeError, RecursionError) as exc:
        raise WireError(f"bad header: {type(exc).__name__}") from None
    if len(specs) > MAX_ARRAYS:
        raise WireError("too many arrays")
    arrays, total = {}, 0
    for spec in specs:
        try:
            name, code, shape = spec
            dtype = DTYPES[code]
            shape = tuple(int(s) for s in shape)
        except (ValueError, KeyError, TypeError):
            raise WireError("bad array spec") from None
        count = int(np.prod(shape)) if shape else 1
        total += count
        if (
            count < 0
            or count > MAX_ARRAY
            or any(s < 0 for s in shape)
            or total > MAX_FRAME
        ):
            raise WireError("array too large")
        raw = _read_exact(fd, count * 8, deadline)
        arrays[str(name)] = np.frombuffer(raw, dtype=dtype).reshape(shape).copy()
    return meta, arrays
