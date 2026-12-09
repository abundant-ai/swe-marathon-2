"""Host process for a td_learner instance.

Started as ``python -I -B worker.py <library> <app> <read_fd> <write_fd> <memory_bytes> <cpu>``.
It first caps its own address space (soft and hard limits, so the learner
cannot raise them) and, when ``cpu`` is not negative, pins itself to that
one core, then loads ``td_learner`` from the application directory
and serves ``make_learner``, ``update``, and ``q_values`` requests over two
pipe file descriptors. The feature map is sent once at start-up; batches
arrive as observation packets (never state ids) and are expanded into ``Episode`` objects here.
Messages are length-prefixed NumPy ``.npz`` archives with a JSON header under
the key ``meta``; nothing is unpickled. Resource use is not reported from
here: the verifier reads this process group's CPU time and peak memory from
``/proc`` itself. ``snapshot`` replies a digest of the pickled learner, used
to check that ``q_values`` leaves its state unchanged. Return types are checked
before anything is sent: ``update`` must return ``None`` and ``q_values`` a
NumPy array of floats. Standard output and error are discarded.
"""

from __future__ import annotations

import io
import json
import os
import resource
import hashlib
import pickle
import struct
import sys
import time
import traceback

import numpy as np


def read_message(stream: io.BufferedReader) -> tuple[dict, dict[str, np.ndarray]] | None:
    """Read one framed message; return ``None`` at end of stream."""
    head = stream.read(8)
    if len(head) < 8:
        return None
    (size,) = struct.unpack("<Q", head)
    data = stream.read(size)
    with np.load(io.BytesIO(data), allow_pickle=False) as archive:
        arrays = {k: archive[k] for k in archive.files}
    meta = json.loads(bytes(arrays.pop("meta")).decode("utf-8"))
    return meta, arrays


def write_message(stream: io.BufferedWriter, meta: dict, arrays: dict[str, np.ndarray]) -> None:
    """Write one framed message."""
    buffer = io.BytesIO()
    np.savez(buffer, meta=np.frombuffer(json.dumps(meta).encode("utf-8"), dtype=np.uint8), **arrays)
    payload = buffer.getvalue()
    stream.write(struct.pack("<Q", len(payload)) + payload)
    stream.flush()


def episodes_from(arrays: dict[str, np.ndarray], episode_type: type) -> list:
    """Rebuild episodes from concatenated packet ids and the batch's packet table."""
    index, value = arrays["packet_index"], arrays["packet_value"]
    behavior = arrays["packet_behavior"]
    target = arrays.get("packet_target")
    noise = arrays.get("noise")  # sensor noise per stored row, added to every action's row
    out, row, step = [], 0, 0
    for T in arrays["lengths"].tolist():
        packets = arrays["packets"][row:row + T + 1]
        values = value[packets]
        if noise is not None:
            values = values + noise[row:row + T + 1, None, :]
        out.append(episode_type(
            feature_index=index[packets],
            feature_value=values,
            behavior_probs=behavior[packets],
            target_probs=None if target is None else target[packets],
            actions=arrays["actions"][step:step + T].copy(),
            rewards=arrays["rewards"][step:step + T].copy(),
            discounts=arrays["discounts"][step:step + T].copy(),
        ))
        row += T + 1
        step += T
    return out


def checked_q(q: object) -> np.ndarray:
    """``q_values``'s reply as float64, if it is a NumPy array of floats."""
    if not isinstance(q, np.ndarray) or q.dtype.kind != "f":
        kind = type(q).__name__ if not isinstance(q, np.ndarray) else f"array of {q.dtype}"
        raise TypeError(f"q_values must return a NumPy array of floats, not {kind}")
    return q.astype(np.float64, copy=False)


def state_digest(learner: object) -> tuple[str | None, float]:
    """SHA-256 of the learner pickled with the default protocol, and the seconds pickling took.

    The digest is ``None`` if the learner cannot be pickled. The pickle is hashed as it is written,
    so its bytes are never held in memory at once; the timing covers pickling and hashing together,
    not the reply. The bytes are those ``pickle.dumps`` would return.
    """
    digest = hashlib.sha256()

    class _HashWriter:  # streams the pickle into the hash, so the bytes are never held in memory at once
        def write(self, chunk) -> int:
            digest.update(chunk)
            return len(chunk)

    start = time.perf_counter()
    try:
        pickle.Pickler(_HashWriter()).dump(learner)
    except Exception:  # noqa: BLE001 - any learner that cannot be pickled
        return None, time.perf_counter() - start
    return digest.hexdigest(), time.perf_counter() - start


def become_subreaper() -> None:
    """Make orphaned descendants of the learner reparent to this process instead of init.

    The worker never waits for them, so each stays a zombie, with its CPU time
    readable in ``/proc``, until the run's processes are killed.
    """
    import ctypes
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(36, 1, 0, 0, 0) != 0:  # PR_SET_CHILD_SUBREAPER
        raise OSError(ctypes.get_errno(), "could not become a child subreaper")


def main() -> int:
    """Serve requests until the input stream closes."""
    library, app, read_fd, write_fd = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
    memory, cpu = int(sys.argv[5]), int(sys.argv[6])
    resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if cpu >= 0:
        os.sched_setaffinity(0, {cpu})
    become_subreaper()
    sys.path[:0] = [library, app]
    reader = os.fdopen(read_fd, "rb")
    writer = os.fdopen(write_fd, "wb")
    from credit_lab.types import EnvSpec, Episode
    learner, index, value, episodes = None, None, None, None
    retired = None  # the last update batch, kept until the next request
    while True:
        message = read_message(reader)
        if message is None:
            return 0
        meta, arrays = message
        try:
            op = meta["op"]
            if op != "update":
                retired = None
            if op == "init":
                index, value = arrays["index"], arrays["value"]
                import td_learner
                learner = td_learner.make_learner(EnvSpec(**meta["spec"]), meta["mode"])
                write_message(writer, {"ok": True}, {})
            elif op == "episodes":
                # Built in its own request so that the timed "update" request covers only the learner.
                episodes = episodes_from(arrays, Episode)
                write_message(writer, {"ok": True}, {})
            elif op == "update":
                if episodes is None:
                    raise RuntimeError("update requested before its episodes")
                batch, episodes = episodes, None
                returned = learner.update(batch)
                retired = batch  # freed at the next request, so freeing it is not timed as the update
                if returned is not None:
                    raise TypeError(f"update must return None, not {type(returned).__name__}")
                write_message(writer, {"ok": True}, {})
            elif op == "q_all":
                write_message(writer, {"ok": True}, {"q": checked_q(learner.q_values(index.copy(), value.copy()))})
            elif op == "q_values":
                q = learner.q_values(arrays["feature_index"], arrays["feature_value"])
                write_message(writer, {"ok": True}, {"q": checked_q(q)})
            elif op == "snapshot":
                digest, seconds = state_digest(learner)
                write_message(writer, {"ok": True, "digest": digest, "pickle_seconds": seconds}, {})
            else:
                write_message(writer, {"ok": False, "error": "unknown request"}, {})
        except BaseException:  # report the learner's failure and keep serving
            write_message(writer, {"ok": False, "error": traceback.format_exc(limit=8)[-4000:]}, {})


if __name__ == "__main__":
    raise SystemExit(main())
