"""Length-prefixed JSON transport for the local runtime socket."""

from __future__ import annotations

import json
import socket
import struct
from typing import Any

MAX_MESSAGE_BYTES = 30_000_000


def receive_exact(connection: socket.socket, size: int) -> bytes:
    """Read a complete bounded frame from an already connected socket.

    Args:
        connection: Socket with a deadline set by its owner.
        size: Required number of bytes, already validated against the wire limit.

    Returns:
        Exactly size bytes.

    Raises:
        ConnectionError: The peer closes before completing the frame.
    """
    chunks = bytearray()
    while len(chunks) < size:
        part = connection.recv(min(size - len(chunks), 65536))
        if not part:
            raise ConnectionError("Incomplete runtime message")
        chunks.extend(part)
    return bytes(chunks)


def receive(connection: socket.socket) -> dict[str, Any]:
    """Read one JSON object, rejecting oversized frames before allocation.

    Args:
        connection: Authenticated local connection with a receive timeout.

    Returns:
        Decoded request or response object.

    Raises:
        ValueError: The payload is too large or is not a JSON object.
    """
    size = struct.unpack("!I", receive_exact(connection, 4))[0]
    if size > MAX_MESSAGE_BYTES:
        raise ValueError("Runtime message exceeds 30 MB")
    value = json.loads(receive_exact(connection, size))
    if not isinstance(value, dict):
        raise TypeError("Runtime message must be an object")
    return value


def send(connection: socket.socket, value: dict[str, Any]) -> None:
    """Send a single bounded JSON object without interpreting its contents.

    Args:
        connection: Connected local socket.
        value: JSON-compatible request or result.

    Raises:
        ValueError: Serialization exceeds the wire limit.
    """
    body = json.dumps(value, ensure_ascii=False).encode()
    if len(body) > MAX_MESSAGE_BYTES:
        raise ValueError("Runtime message exceeds 30 MB")
    connection.sendall(struct.pack("!I", len(body)) + body)
