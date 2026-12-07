"""Length-prefixed frames of a JSON header plus numpy arrays, read with ``allow_pickle=False``.

The verifier and the sandboxed worker exchange only these frames over pipes,
so no Python object from the submission is ever unpickled by the verifier.
"""

from __future__ import annotations

import io
import json
import struct
from typing import Any, BinaryIO

import numpy as np

MAX_FRAME = 1 << 28  # 256 MB


class ProtocolError(RuntimeError):
    """A malformed or oversized frame, or a closed pipe."""


def send(stream: BinaryIO, header: dict[str, Any], arrays: dict[str, np.ndarray] | None = None) -> None:
    """Write one frame."""
    head = json.dumps(header).encode()
    body = b""
    if arrays:
        buffer = io.BytesIO()
        np.savez(buffer, **{k: np.ascontiguousarray(v) for k, v in arrays.items()})
        body = buffer.getvalue()
    stream.write(struct.pack("<II", len(head), len(body)) + head + body)
    stream.flush()


def _read_exact(stream: BinaryIO, n: int) -> bytes:
    data = b""
    while len(data) < n:
        chunk = stream.read(n - len(data))
        if not chunk:
            raise ProtocolError("pipe closed")
        data += chunk
    return data


def receive(stream: BinaryIO) -> tuple[dict[str, Any], dict[str, np.ndarray]]:
    """Read one frame.

    Raises:
        ProtocolError: Closed pipe, oversized frame, or undecodable content.
    """
    head_len, body_len = struct.unpack("<II", _read_exact(stream, 8))
    if head_len > MAX_FRAME or body_len > MAX_FRAME:
        raise ProtocolError("frame too large")
    try:
        header = json.loads(_read_exact(stream, head_len))
        arrays: dict[str, np.ndarray] = {}
        if body_len:
            with np.load(io.BytesIO(_read_exact(stream, body_len)), allow_pickle=False) as data:
                arrays = {k: data[k] for k in data.files}
    except (ValueError, OSError) as exc:
        raise ProtocolError(f"bad frame: {exc}") from exc
    if not isinstance(header, dict):
        raise ProtocolError("header is not an object")
    return header, arrays
