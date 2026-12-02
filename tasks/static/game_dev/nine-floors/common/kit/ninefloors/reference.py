"""Client for the original game, which runs as a local service.

`Reference` has the same three calls as the `Game` class you are writing, so one
script can drive either. `play` runs a whole session in one request, and `compare`
reports the first place where a `Game` class and the original disagree.
"""

import json
import os
import socket
import struct
from collections.abc import Sequence
from typing import Any

import numpy as np

from .names import FRAME_SHAPE

_HEADER = struct.Struct(">II")
_FRAME_BYTES = FRAME_SHAPE[0] * FRAME_SHAPE[1] * FRAME_SHAPE[2]
_link: socket.socket | None = None


def _read(link: socket.socket, size: int) -> bytes:
    """Read exactly `size` bytes."""
    parts = []
    while size:
        part = link.recv(min(size, 1 << 20))
        if not part:
            raise ConnectionError("the original game closed the connection")
        parts.append(part)
        size -= len(part)
    return b"".join(parts)


def _ask(request: dict) -> tuple[dict, bytes]:
    """Send one request and return the reply header and its bytes.

    Raises:
        ValueError: The original game rejected the level, action or rolls.
        RuntimeError: The request could not be served.
    """
    global _link
    head = json.dumps(request).encode()
    for attempt in (0, 1):
        try:
            if _link is None:
                port = int(os.environ.get("NINEFLOORS_PORT", "7340"))
                _link = socket.create_connection(("127.0.0.1", port), timeout=600)
            _link.sendall(_HEADER.pack(len(head), 0) + head)
            head_size, payload_size = _HEADER.unpack(_read(_link, _HEADER.size))
            reply = json.loads(_read(_link, head_size))
            payload = _read(_link, payload_size)
            break
        except (OSError, ConnectionError):
            if _link is not None:
                _link.close()
            _link = None
            if attempt:
                raise
    if reply.get("ok"):
        return reply, payload
    if reply.get("error") == "ValueError":
        raise ValueError(reply.get("message", "invalid request"))
    raise RuntimeError(reply.get("message", "the request could not be served"))


def _plain(rolls: Any) -> list[float]:
    """Rolls as plain numbers for the wire."""
    return [float(v) for v in np.asarray(rolls, dtype=np.float64).reshape(-1)]


def ping() -> bool:
    """Report whether the original game is answering."""
    try:
        _ask({"op": "ping"})
    except (OSError, ConnectionError, RuntimeError, ValueError):
        return False
    return True


class Reference:
    """The original game, behind the same calls as `Game`."""

    def __init__(self, level: dict) -> None:
        """Start from a level.

        Raises:
            ValueError: The level is malformed.
        """
        reply, _ = _ask({"op": "open", "level": level})
        self._game = reply["game"]

    def step(self, action: int, rolls: Sequence[float]) -> tuple[float, bool]:
        """Play one turn and return its reward and whether the game has ended.

        Raises:
            ValueError: The action or the rolls are invalid.
        """
        if isinstance(action, bool) or not isinstance(action, (int, np.integer)):
            raise ValueError("action must be an integer")  # noqa: TRY004
        reply, _ = _ask(
            {
                "op": "step",
                "game": self._game,
                "action": int(action),
                "rolls": _plain(rolls),
            }
        )
        return float(reply["reward"]), bool(reply["done"])

    def frame(self) -> np.ndarray:
        """Return the current view as a new (208, 176, 3) uint8 array."""
        _, payload = _ask({"op": "frame", "game": self._game})
        return np.frombuffer(payload, dtype=np.uint8).reshape(FRAME_SHAPE).copy()

    def close(self) -> None:
        """Release the game on the service."""
        _ask({"op": "close", "game": self._game})


def play(
    level: dict, actions: Sequence[int], rolls: Sequence[Sequence[float]]
) -> tuple[np.ndarray, list[float], list[bool]]:
    """Play a whole session on the original game in one request.

    Args:
        level: Starting level.
        actions: One action ID per turn.
        rolls: One list of rolls per turn.

    Returns:
        Frames (the opening view, then one after each turn), rewards and endings.

    Raises:
        ValueError: The level, an action or some rolls are invalid.
    """
    request = {
        "op": "play",
        "level": level,
        "actions": [int(a) for a in actions],
        "rolls": [_plain(r) for r in rolls],
    }
    reply, payload = _ask(request)
    frames = (
        np.frombuffer(payload, dtype=np.uint8)
        .reshape((reply["frames"], *FRAME_SHAPE))
        .copy()
    )
    return (
        frames,
        [float(r) for r in reply["rewards"]],
        [bool(d) for d in reply["dones"]],
    )


def compare(
    game: type,
    level: dict,
    actions: Sequence[int],
    rolls: Sequence[Sequence[float]],
    tolerance: int = 2,
) -> dict | None:
    """Play one session on a `Game` class and on the original, and find the first difference.

    Args:
        game: Your Game class.
        level: Starting level.
        actions: One action ID per turn.
        rolls: One list of rolls per turn.
        tolerance: Largest accepted difference in any colour channel.

    Returns:
        None when every frame, reward and ending agrees. Otherwise the turn (0 is the
        opening view), what differed, and both sides' values.
    """
    frames, rewards, dones = play(level, actions, rolls)
    mine = game(level)

    def look(turn: int) -> dict | None:
        picture = np.asarray(mine.frame())
        if picture.shape != frames[turn].shape or picture.dtype != np.uint8:
            return {
                "turn": turn,
                "what": "frame",
                "yours": picture,
                "original": frames[turn],
            }
        gap = np.abs(picture.astype(np.int16) - frames[turn].astype(np.int16))
        if int(gap.max()) > tolerance:
            return {
                "turn": turn,
                "what": "frame",
                "yours": picture,
                "original": frames[turn],
            }
        return None

    found = look(0)
    if found:
        return found
    for turn, (action, numbers) in enumerate(zip(actions, rolls), start=1):
        reward, done = mine.step(action, numbers)
        if abs(reward - rewards[turn - 1]) > 1e-4:
            return {
                "turn": turn,
                "what": "reward",
                "yours": reward,
                "original": rewards[turn - 1],
            }
        if bool(done) != dones[turn - 1]:
            return {
                "turn": turn,
                "what": "done",
                "yours": done,
                "original": dones[turn - 1],
            }
        found = look(turn)
        if found:
            return found
    return None
