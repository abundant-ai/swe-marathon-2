"""Run scripted sessions against a Game class and report what each call returned.

A session is a list of operations on numbered game slots. The same runner records the
expected results and drives a delivered game, so both sides see identical calls.
"""

import contextlib
import copy
import json
import os
import struct
import sys
from typing import Any

import numpy as np

FRAME_SHAPE = (208, 176, 3)
HEADER = struct.Struct(">II")


def failure(exc: BaseException) -> dict[str, str]:
    """Describe a raised exception by the only distinction the interface makes.

    Args:
        exc: Exception raised by a call.

    Returns:
        A result naming ValueError, or any other error.
    """
    return {"error": "ValueError" if isinstance(exc, ValueError) else "error"}


def shaped(action: int, rolls: list[float], form: str) -> tuple[Any, Any]:
    """Present one turn's arguments in one of the accepted argument types.

    Args:
        action: Action ID.
        rolls: The turn's random numbers.
        form: Name of the presentation.

    Returns:
        The action and rolls as the caller would pass them.
    """
    if form == "tuple":
        return action, tuple(rolls)
    if form == "array":
        return np.int64(action), np.asarray(rolls, dtype=np.float64)
    if form == "array32":
        return np.int32(action), np.asarray(rolls, dtype=np.float32)
    return action, list(rolls)


def run(
    game: type, levels: list[dict], ops: list[list]
) -> tuple[list[dict], list[np.ndarray]]:
    """Perform a session.

    Args:
        game: The Game class under test.
        levels: Levels the session can load.
        ops: Operations in order.

    Returns:
        One result per operation, and the frames those results refer to.
    """
    games: dict[int, Any] = {}
    given: dict[int, tuple[dict, dict]] = {}
    held: dict[int, Any] = {}
    results: list[dict] = []
    frames: list[np.ndarray] = []
    for op in ops:
        name, slot = op[0], op[1]
        try:
            if name == "new":
                original = levels[op[2]]
                passed = copy.deepcopy(original)
                given[slot] = (original, passed)
                games.pop(slot, None)
                games[slot] = game(passed)
                results.append({"ok": True})
            elif name == "step":
                action, rolls = shaped(op[2], op[3], op[4] if len(op) > 4 else "list")
                out = games[slot].step(action, rolls)
                reward, done = out
                typed = (
                    isinstance(out, tuple)
                    and type(reward) is float
                    and type(done) is bool
                )
                results.append(
                    {"reward": float(reward), "done": bool(done), "typed": typed}
                )
            elif name == "frame":
                out = games[slot].frame()
                typed = (
                    isinstance(out, np.ndarray)
                    and out.dtype == np.uint8
                    and out.shape == FRAME_SHAPE
                )
                held[slot] = out
                frames.append(
                    np.array(out, dtype=np.uint8)
                    if typed
                    else np.zeros(FRAME_SHAPE, np.uint8)
                )
                results.append({"frame": len(frames) - 1, "typed": bool(typed)})
            elif name == "scribble":
                held[slot][...] = 255 - held[slot]
                results.append({"ok": True})
            elif name == "untouched":
                original, passed = given[slot]
                results.append({"same": original == passed})
            else:
                raise RuntimeError(f"unknown operation {name}")
        except Exception as exc:  # noqa: BLE001 - every failure of a call is a result
            results.append(failure(exc))
    return results, frames


def send(stream: Any, header: dict, payload: bytes = b"") -> None:
    """Write one framed message.

    Args:
        stream: Binary stream open for writing.
        header: JSON-compatible header.
        payload: Raw bytes that follow the header.
    """
    head = json.dumps(header).encode()
    stream.write(HEADER.pack(len(head), len(payload)))
    stream.write(head)
    stream.write(payload)
    stream.flush()


def receive(stream: Any, limit: int = 1 << 31) -> tuple[dict, bytes]:
    """Read one framed message.

    Args:
        stream: Binary stream open for reading.
        limit: Largest header or payload accepted, in bytes.

    Returns:
        The header and payload.

    Raises:
        EOFError: The stream ended before a whole message arrived.
        ValueError: A declared size exceeds the limit.
    """
    prefix = stream.read(HEADER.size)
    if len(prefix) != HEADER.size:
        raise EOFError("stream closed")
    head_size, payload_size = HEADER.unpack(prefix)
    if head_size > limit or payload_size > limit:
        raise ValueError("message too large")
    head = stream.read(head_size)
    payload = stream.read(payload_size)
    if len(head) != head_size or len(payload) != payload_size:
        raise EOFError("stream closed")
    return json.loads(head), payload


def serve(source: str, module: str, inbound: int, outbound: int) -> None:
    """Load the delivered game and answer session requests until the stream closes.

    Args:
        source: Directory that holds the delivered module.
        module: Module name inside that directory.
        inbound: File descriptor carrying requests.
        outbound: File descriptor carrying replies.
    """
    requests = os.fdopen(inbound, "rb")
    replies = os.fdopen(outbound, "wb")
    sys.stdout = sys.stderr
    problem = ""
    game: type | None = None
    try:
        sys.path.insert(0, source)
        game = __import__(module).Game
    except BaseException as exc:  # noqa: BLE001 - reported as the reason nothing can run
        problem = f"{type(exc).__name__}: {exc}"[:500]
    send(replies, {"ready": game is not None, "problem": problem})
    while True:
        try:
            header, _ = receive(requests)
        except EOFError:
            return
        if game is None:
            send(replies, {"results": None, "problem": problem})
            continue
        with contextlib.redirect_stdout(sys.stderr):
            results, frames = run(game, header["levels"], header["ops"])
        send(
            replies,
            {"results": results, "frames": len(frames)},
            b"".join(f.tobytes() for f in frames),
        )


if __name__ == "__main__":
    serve(sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4]))
