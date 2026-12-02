"""Serve the game on a local port: levels and inputs in, frames and rewards out."""

import json
import os
import secrets
import socketserver
import struct
import threading
from collections import OrderedDict
from typing import Any

import numpy as np

from .game import ACTIONS, ROLLS, Game

HEADER = struct.Struct(">II")
LIMIT = 64 << 20
OPEN_GAMES = 256
MOST_TURNS = 5000

_games: "OrderedDict[str, Game]" = OrderedDict()
_lock = threading.Lock()


def _game(token: Any) -> Game:
    """Look up an open game and mark it as recently used."""
    if not isinstance(token, str) or token not in _games:
        raise ValueError("unknown or closed game")
    _games.move_to_end(token)
    return _games[token]


def answer(request: dict) -> tuple[dict, bytes]:
    """Carry out one request.

    Args:
        request: Decoded request header.

    Returns:
        The reply header and any frame bytes.

    Raises:
        ValueError: The request, level, action or rolls are invalid.
    """
    op = request.get("op")
    if op == "ping":
        return {"ok": True, "actions": ACTIONS, "rolls": ROLLS}, b""
    if op == "open":
        game = Game(request.get("level"))
        token = secrets.token_hex(8)
        _games[token] = game
        while len(_games) > OPEN_GAMES:
            _games.popitem(last=False)
        return {"ok": True, "game": token}, b""
    if op == "step":
        reward, done = _game(request.get("game")).step(
            request.get("action"), request.get("rolls")
        )
        return {"ok": True, "reward": reward, "done": done}, b""
    if op == "frame":
        return {"ok": True}, _game(request.get("game")).frame().tobytes()
    if op == "close":
        _games.pop(request.get("game"), None)
        return {"ok": True}, b""
    if op == "play":
        actions, rolls = request.get("actions"), request.get("rolls")
        if (
            not isinstance(actions, list)
            or not isinstance(rolls, list)
            or len(actions) != len(rolls)
        ):
            raise ValueError("actions and rolls must be lists of the same length")
        if len(actions) > MOST_TURNS:
            raise ValueError(f"at most {MOST_TURNS} turns per request")
        game = Game(request.get("level"))
        frames = [game.frame()]
        rewards, dones = [], []
        for action, numbers in zip(actions, rolls):
            reward, done = game.step(action, numbers)
            rewards.append(reward)
            dones.append(done)
            frames.append(game.frame())
        return {
            "ok": True,
            "rewards": rewards,
            "dones": dones,
            "frames": len(frames),
        }, np.stack(frames).tobytes()
    raise ValueError("unknown request")


class Handler(socketserver.StreamRequestHandler):
    """One client connection: framed requests answered in order."""

    def handle(self) -> None:
        while True:
            prefix = self.rfile.read(HEADER.size)
            if len(prefix) != HEADER.size:
                return
            head_size, payload_size = HEADER.unpack(prefix)
            if head_size > LIMIT or payload_size:
                return
            raw = self.rfile.read(head_size)
            if len(raw) != head_size:
                return
            try:
                request = json.loads(raw)
                if not isinstance(request, dict):
                    raise ValueError("a request is a JSON object")  # noqa: TRY004
                with _lock:
                    reply, payload = answer(request)
            except ValueError as exc:
                reply, payload = (
                    {"ok": False, "error": "ValueError", "message": str(exc)[:300]},
                    b"",
                )
            except Exception:  # noqa: BLE001 - never describe internals to the client
                reply, payload = (
                    {
                        "ok": False,
                        "error": "error",
                        "message": "the request could not be served",
                    },
                    b"",
                )
            head = json.dumps(reply).encode()
            self.wfile.write(HEADER.pack(len(head), len(payload)) + head + payload)
            self.wfile.flush()


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def main() -> None:
    """Warm the compiled game, then serve until stopped."""
    from . import authoring, levels

    warm = Game(levels.dump(authoring.blank()))
    warm.step(0, [0.5] * ROLLS)
    warm.frame()
    port = int(os.environ.get("NINEFLOORS_PORT", "7340"))
    with Server(("127.0.0.1", port), Handler) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
