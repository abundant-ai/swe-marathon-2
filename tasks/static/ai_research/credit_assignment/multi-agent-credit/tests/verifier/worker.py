"""Host process for one submitted learner.

Started as ``python -I -B worker.py <library> <code> <read_fd> <write_fd> <address_bytes> <cpu>``.
It caps its own address space, pins itself to one core when ``cpu`` is not
negative, puts the trusted library and the submitted code on ``sys.path``,
and serves requests over two pipes. Messages are an 8-byte little-endian
length followed by a NumPy ``.npz`` archive with a JSON header under the key
``meta``; nothing is unpickled. Episodes arrive as packed arrays and are
rebuilt as ``coop_lab.types.Episode`` objects here. Replies are checked for
type before they are sent. CPU time and memory are read by the parent from
``/proc``, never reported from here. Standard output and error are
discarded by the parent.
"""

from __future__ import annotations

import ctypes
import hashlib
import io
import json
import os
import pickle
import resource
import struct
import sys
import time
import traceback

import numpy as np


def read_message(stream: io.BufferedReader) -> tuple[dict, dict[str, np.ndarray]] | None:
    """One framed message, or ``None`` at end of stream."""
    head = stream.read(8)
    if len(head) < 8:
        return None
    (size,) = struct.unpack("<Q", head)
    with np.load(io.BytesIO(stream.read(size)), allow_pickle=False) as archive:
        arrays = {k: archive[k] for k in archive.files}
    return json.loads(bytes(arrays.pop("meta")).decode("utf-8")), arrays


def write_message(stream: io.BufferedWriter, meta: dict, arrays: dict[str, np.ndarray]) -> None:
    """Write one framed message."""
    buffer = io.BytesIO()
    np.savez(buffer, meta=np.frombuffer(json.dumps(meta).encode("utf-8"), dtype=np.uint8), **arrays)
    payload = buffer.getvalue()
    stream.write(struct.pack("<Q", len(payload)) + payload)
    stream.flush()


def unpack_episodes(arrays: dict[str, np.ndarray], episode_type: type) -> list:
    """Rebuild episodes from the packed arrays (see ``verifier.sandbox.pack_episodes``)."""
    lengths = arrays["lengths"].tolist()
    states = arrays["state_rows"][arrays["state_index"]]
    observations = arrays["obs_rows"][arrays["obs_index"]]
    target = arrays.get("target")
    out, row, step = [], 0, 0
    for T in lengths:
        out.append(episode_type(
            states=states[row:row + T + 1].copy(),
            observations=observations[row:row + T + 1].copy(),
            actions=arrays["actions"][step:step + T].copy(),
            behavior_probs=arrays["behavior"][row:row + T + 1].copy(),
            target_probs=None if target is None else target[row:row + T + 1].copy(),
            rewards=arrays["rewards"][step:step + T].copy(),
            discounts=arrays["discounts"][step:step + T].copy(),
        ))
        row += T + 1
        step += T
    return out


def as_floats(value: object, shape: tuple[int, ...], what: str) -> np.ndarray:
    """``value`` as a float64 array of ``shape``, or ``TypeError``/``ValueError``."""
    if not isinstance(value, np.ndarray) or value.dtype.kind not in "fiu":
        kind = type(value).__name__ if not isinstance(value, np.ndarray) else f"array of {value.dtype}"
        raise TypeError(f"{what} must return a NumPy array of numbers, not {kind}")
    if value.shape != shape:
        raise ValueError(f"{what} returned shape {value.shape}, expected {shape}")
    return value.astype(np.float64)


def state_digest(learner: object) -> tuple[str | None, float]:
    """SHA-256 of the pickled learner (``None`` if it cannot be pickled) and the seconds it took."""
    digest = hashlib.sha256()

    class _Writer:
        def write(self, chunk) -> int:
            digest.update(chunk)
            return len(chunk)

    start = time.perf_counter()
    try:
        pickle.Pickler(_Writer()).dump(learner)
    except Exception:  # noqa: BLE001 - any learner that cannot be pickled
        return None, time.perf_counter() - start
    return digest.hexdigest(), time.perf_counter() - start


def become_subreaper() -> None:
    """Keep orphaned helper processes as zombies under this process, so their CPU time stays visible."""
    libc = ctypes.CDLL(None, use_errno=True)
    libc.prctl(36, 1, 0, 0, 0)  # PR_SET_CHILD_SUBREAPER


def serve(reader: io.BufferedReader, writer: io.BufferedWriter) -> int:
    """Answer requests until the input closes."""
    from coop_lab.types import Episode, GameSpec
    learner, pending, spec = None, None, None
    while True:
        message = read_message(reader)
        if message is None:
            return 0
        meta, arrays = message
        try:
            op = meta["op"]
            if op == "init":
                import team_credit
                spec = GameSpec(**meta["spec"])
                learner = team_credit.make_learner(spec, meta["mode"])
                write_message(writer, {"ok": True}, {})
            elif op == "episodes":
                pending = unpack_episodes(arrays, Episode)
                write_message(writer, {"ok": True}, {})
            elif op == "update":
                batch, pending = pending, None
                returned = learner.update(batch)
                if returned is not None:
                    raise TypeError(f"update must return None, not {type(returned).__name__}")
                write_message(writer, {"ok": True}, {})
            elif op == "query":
                episodes = unpack_episodes(arrays, Episode)
                reply = {}
                N = spec.num_agents
                for what in meta["what"]:
                    parts = []
                    for ep in episodes:
                        if what == "values":
                            parts.append(as_floats(learner.values(ep), (ep.length + 1,), "values"))
                        else:
                            parts.append(as_floats(learner.credit(ep, what), (ep.length, N), "credit"))
                    reply[what] = np.concatenate(parts) if parts else np.zeros(0)
                write_message(writer, {"ok": True}, reply)
            elif op == "policy":
                obs = arrays["observations"]
                rows = [as_floats(learner.policy(obs[k].copy()), (spec.num_agents, spec.num_actions), "policy")
                        for k in range(len(obs))]
                write_message(writer, {"ok": True}, {"probs": np.stack(rows) if rows else np.zeros((0,))})
            elif op == "snapshot":
                digest, seconds = state_digest(learner)
                write_message(writer, {"ok": True, "digest": digest, "pickle_seconds": seconds}, {})
            else:
                write_message(writer, {"ok": False, "error": "unknown request"}, {})
        except BaseException:  # report the learner's failure and keep serving
            write_message(writer, {"ok": False, "error": traceback.format_exc(limit=6)[-3000:]}, {})


def main() -> int:
    """Set limits, then serve."""
    library, code, read_fd, write_fd = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
    address, cpu = int(sys.argv[5]), int(sys.argv[6])
    resource.setrlimit(resource.RLIMIT_AS, (address, address))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if cpu >= 0:
        os.sched_setaffinity(0, {cpu})
    become_subreaper()
    sys.path[:0] = [library, code]
    return serve(os.fdopen(read_fd, "rb"), os.fdopen(write_fd, "wb"))


if __name__ == "__main__":
    raise SystemExit(main())
