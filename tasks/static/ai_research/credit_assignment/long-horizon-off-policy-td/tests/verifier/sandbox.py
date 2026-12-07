"""Run the submitted learner in an isolated, resource-limited process.

``RemoteLearner`` implements the ``Learner`` protocol by forwarding calls to a
worker process (``worker.py``) that runs as an unprivileged user in its own
process group, under the solver image's Python environment, pinned to one
core, with an address-space limit it sets on itself before importing the
submission, and one thread per numerical library. Peak resident memory
above the published limit fails the run. Replies
are parsed with ``allow_pickle=False`` and validated before use, so the
submission cannot execute code in the verifier.
"""

from __future__ import annotations

import io
import json
import math
import os
import pwd
import select
import signal
import struct
import subprocess
import sys
import time
from collections.abc import Sequence
from pathlib import Path

import numpy as np
from credit_lab.mdp import FeatureMap
from credit_lab.types import EnvSpec, Mode

from verifier.contracts import CandidateFailure, EvaluationError

THREAD_ENV = {name: "1" for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS",
                                     "NUMEXPR_NUM_THREADS", "VECLIB_MAXIMUM_THREADS")}
MAX_REPLY_BYTES = 1 << 30


def encode(meta: dict, arrays: dict[str, np.ndarray]) -> bytes:
    """Frame a request: 8-byte little-endian length, then an ``.npz`` payload."""
    buffer = io.BytesIO()
    np.savez(buffer, meta=np.frombuffer(json.dumps(meta).encode("utf-8"), dtype=np.uint8), **arrays)
    payload = buffer.getvalue()
    return struct.pack("<Q", len(payload)) + payload


def pack_trajectories(trajectories: Sequence[tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]],
                      behavior: np.ndarray, target: np.ndarray | None,
                      index: np.ndarray, value: np.ndarray) -> dict[str, np.ndarray]:
    """Concatenate one batch's trajectories as observation packets, never as state ids.

    A packet is what an ``Episode`` shows at one time step: the feature rows of
    every action, the behavior row, and the target row. States with the same
    packet get the same id, and ids are numbered in order of first appearance
    in the batch, so the learner's process receives exactly what the episodes
    show and nothing that tells aliased states apart.
    """
    states = np.concatenate([t[0] for t in trajectories]).astype(np.int64)
    visited, first = np.unique(states, return_index=True)
    visited = visited[np.argsort(first, kind="stable")]  # first appearance, not state order
    ids: dict[bytes, int] = {}
    packet_of = np.empty(len(visited), dtype=np.int64)
    representatives: list[int] = []
    for i, s in enumerate(visited.tolist()):
        key = index[s].tobytes() + value[s].tobytes() + behavior[s].tobytes()
        if target is not None:
            key += target[s].tobytes()
        packet = ids.setdefault(key, len(ids))
        if packet == len(representatives):
            representatives.append(s)
        packet_of[i] = packet
    lookup = dict(zip(visited.tolist(), packet_of.tolist()))
    rep = np.asarray(representatives, dtype=np.int64)
    arrays = {
        "lengths": np.array([len(t[1]) for t in trajectories], dtype=np.int64),
        "packets": np.fromiter((lookup[s] for s in states.tolist()), dtype=np.int64, count=len(states)),
        "actions": np.concatenate([t[1] for t in trajectories]).astype(np.int64),
        "rewards": np.concatenate([t[2] for t in trajectories]).astype(np.float64),
        "discounts": np.concatenate([t[3] for t in trajectories]).astype(np.float64),
        "packet_index": np.ascontiguousarray(index[rep], dtype=np.int32),
        "packet_value": np.ascontiguousarray(value[rep], dtype=np.float64),
        "packet_behavior": np.ascontiguousarray(behavior[rep], dtype=np.float64),
    }
    if target is not None:
        arrays["packet_target"] = np.ascontiguousarray(target[rep], dtype=np.float64)
    return arrays


TICKS = os.sysconf("SC_CLK_TCK")


# How often ``ProcessUsage`` rescans all of ``/proc`` for new processes of a run. Between scans it reads
# only the processes it already knows, because a run can make thousands of short calls and a full scan
# around each one costs more than the call. A helper that lives past the next scan is counted in full.
RESCAN_SECONDS = 0.25


def _member_usage(pid: int, pgid: int, uid: int | None) -> tuple[int, int, int, int] | None:
    """``(own ticks, waited children's ticks, peak, parent pid)`` of one process if it is in the group
    or owned by ``uid``, else ``None``."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
        fields = stat[stat.rindex(")") + 2:].split()  # [0] state, [1] parent, [2] process group
        in_group = int(fields[2]) == pgid
        if not in_group and uid is None:
            return None
        status = Path(f"/proc/{pid}/status").read_text().splitlines()
        if not in_group:
            owner = next((int(line.split()[1]) for line in status if line.startswith("Uid:")), None)
            if owner != uid:
                return None
        own = int(fields[11]) + int(fields[12])  # utime, stime, in clock ticks
        children = int(fields[13]) + int(fields[14])  # cutime, cstime: children already waited for
        peak = sum(int(line.split()[1]) * 1024 for line in status if line.startswith("VmHWM:"))
        return own, children, peak, int(fields[1])
    except (OSError, ValueError, IndexError):
        return None  # the process exited while being read


class ProcessUsage:
    """CPU clock ticks and summed peak resident memory of a learner's processes, from ``/proc``.

    Counts every process in the process group and, when ``uid`` is given, every
    process of that user, so a helper that leaves the group is still counted.
    Each run holds its own sandbox user. Read by the verifier, never reported by
    the learner. CPU time includes the time of children already waited for.

    The tick count is cumulative, so it never goes back when a process exits: each
    reading adds every process's growth since the last reading that saw it. A
    process that disappears while its parent is still counted was waited for, and
    its time reappears in the parent's children's time, so what was counted for it
    is taken back then rather than counted twice.
    """

    def __init__(self, pgid: int, uid: int | None) -> None:
        self.pgid, self.uid = pgid, uid
        self.seen: dict[int, tuple[int, int, int]] = {}  # pid -> (own, children, parent) at its last reading
        self.total = 0
        self.scanned = -math.inf

    @property
    def members(self) -> set[int]:
        return set(self.seen)

    def read(self) -> tuple[int, int]:
        now = time.monotonic()
        if now - self.scanned >= RESCAN_SECONDS:
            self.scanned = now
            candidates = [int(e.name) for e in os.scandir("/proc") if e.name.isdigit()]
        else:
            candidates = sorted(set(self.seen) | {self.pgid})
        peak, seen = 0, {}
        for pid in candidates:
            usage = _member_usage(pid, self.pgid, self.uid)
            if usage is None:
                continue
            own, children, size, parent = usage
            old_own, old_children, _ = self.seen.get(pid, (0, 0, 0))
            self.total += max(own - old_own, 0) + max(children - old_children, 0)
            seen[pid] = (max(own, old_own), max(children, old_children), parent)
            peak += size
        for pid, (own, children, parent) in self.seen.items():
            if pid not in seen and parent in seen:
                self.total -= own + children  # reaped by a counted parent: now in its children's time
        self.seen = seen
        return self.total, peak


def group_usage(pgid: int, uid: int | None = None) -> tuple[int, int]:
    """One full reading of :class:`ProcessUsage`."""
    return ProcessUsage(pgid, uid).read()


class RemoteLearner:
    """A ``Learner`` whose calls run in a sandboxed worker process.

    Create one per run; call ``close`` when done. Every call has a time limit;
    exceeding it, a crash, or an invalid reply raises ``CandidateFailure`` and
    kills the worker.
    """

    def __init__(self, *, worker: Path, library: Path, app: Path, scratch: Path, user: str | None,
                 memory_bytes: int, rss_bytes: int, python: Path | None = None, cpu: int = -1) -> None:
        """Start the worker.

        Args:
            worker: Path of ``worker.py``; must be readable by ``user``.
            library: Directory containing the trusted ``credit_lab`` package.
            app: Submitted workspace containing ``td_learner``.
            scratch: Working directory for the worker; must be writable by ``user``.
            user: Account to run as, or ``None`` for the current user.
            memory_bytes: Address-space limit.
            rss_bytes: Peak resident memory of the process group, read from ``/proc`` after every
                call, above which the run fails.
            python: Interpreter for the worker; defaults to the verifier's own.
            cpu: Core to pin the worker to, or -1 for none.

        Raises:
            EvaluationError: The worker could not be started.
        """
        to_child_r, to_child_w = os.pipe()
        from_child_r, from_child_w = os.pipe()
        ids = None
        if user is not None:
            entry = pwd.getpwnam(user)
            ids = (entry.pw_uid, entry.pw_gid)
        env = {"PATH": "/usr/bin:/bin", "HOME": str(scratch), "TMPDIR": str(scratch),
               "PYTHONDONTWRITEBYTECODE": "1", **THREAD_ENV}
        identity = {} if ids is None else {"user": ids[0], "group": ids[1], "extra_groups": []}
        self.uid = None if ids is None else ids[0]
        try:
            self.process = subprocess.Popen(
                [str(python or sys.executable), "-I", "-B", str(worker), str(library), str(app),
                 str(to_child_r), str(from_child_w), str(memory_bytes), str(cpu)],
                pass_fds=(to_child_r, from_child_w), process_group=0, cwd=scratch, env=env,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **identity)
        except OSError as exc:
            raise EvaluationError(f"could not start the learner process: {exc}") from exc
        finally:
            os.close(to_child_r)
            os.close(from_child_w)
        self.send_fd = to_child_w
        self.recv_fd = from_child_r
        self.usage = ProcessUsage(self.process.pid, self.uid)
        self.alive = True
        self.rss_bytes = rss_bytes
        self.peak_rss = 0
        self.last_seconds = 0.0
        self.last_ticks = 0
        self.last_digest: str | None = None
        self.last_pickle_seconds = 0.0

    def _call(self, meta: dict, arrays: dict[str, np.ndarray], seconds: float) -> dict[str, np.ndarray]:
        """Send one request and wait for its reply within ``seconds``."""
        if not self.alive:
            raise CandidateFailure("learner process is not running")
        cpu_before, peak_before = self.usage.read()
        self.peak_rss = max(self.peak_rss, peak_before)  # the start reading counts toward the limit too
        try:
            self._write_all(encode(meta, arrays))
            head = self._read_exact(8, time.monotonic() + seconds)
            (size,) = struct.unpack("<Q", head)
            if size > MAX_REPLY_BYTES:
                raise CandidateFailure("reply too large")
            payload = self._read_exact(size, time.monotonic() + seconds)
            with np.load(io.BytesIO(payload), allow_pickle=False) as archive:
                reply = {k: archive[k] for k in archive.files}
            header = json.loads(bytes(reply.pop("meta")).decode("utf-8"))
            if not isinstance(header, dict) or not isinstance(header.get("digest"), (str, type(None))):
                raise CandidateFailure("learner process sent a malformed reply")
        except CandidateFailure:
            self.close()
            raise
        except (OSError, ValueError, KeyError, TypeError, struct.error) as exc:
            self.close()
            raise CandidateFailure(f"learner process failed: {type(exc).__name__}") from exc
        if header.get("ok") is not True:
            self.close()
            raise CandidateFailure(str(header.get("error", "learner raised an error"))[-2000:])
        cpu_after, peak = self.usage.read()
        self.peak_rss = max(self.peak_rss, peak)
        if self.peak_rss >= self.rss_bytes:  # "below" the limit: equal fails
            self.close()
            raise CandidateFailure(f"learner process used {self.peak_rss / 2**30:.2f} GiB of memory, above the "
                                   f"{self.rss_bytes / 2**30:.0f} GiB limit")
        self.last_ticks = max(cpu_after - cpu_before, 0)  # integer ticks: no float rounding at the limit
        self.last_seconds = self.last_ticks / TICKS
        self.last_digest = header.get("digest")
        pickle_seconds = header.get("pickle_seconds", 0.0)
        self.last_pickle_seconds = float(pickle_seconds) if isinstance(pickle_seconds, (int, float)) else 0.0
        return reply

    def _write_all(self, data: bytes) -> None:
        """Write a full request to the worker."""
        view = memoryview(data)
        while view:
            written = os.write(self.send_fd, view)
            view = view[written:]

    def _read_exact(self, size: int, deadline: float) -> bytes:
        """Read exactly ``size`` bytes before ``deadline`` or raise ``CandidateFailure``."""
        chunks, remaining = [], size
        while remaining:
            left = deadline - time.monotonic()
            if left <= 0 or not select.select([self.recv_fd], [], [], left)[0]:
                raise CandidateFailure("learner call exceeded its time limit")
            chunk = os.read(self.recv_fd, min(remaining, 1 << 22))
            if not chunk:
                raise CandidateFailure("learner process exited")
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)

    def init(self, spec: EnvSpec, mode: Mode, features: FeatureMap, seconds: float) -> None:
        """Send the feature map and call ``make_learner(spec, mode)`` in the worker."""
        spec_fields = {"num_actions": spec.num_actions, "feature_dim": spec.feature_dim,
                       "max_active": spec.max_active, "gamma": spec.gamma, "seed": spec.seed}
        self._index = features.index.astype(np.int32)
        self._value = features.value.astype(np.float64)
        self._call({"op": "init", "spec": spec_fields, "mode": mode},
                   {"index": features.index.astype(np.int32), "value": features.value.astype(np.float64)},
                   seconds)

    def update(self, trajectories: Sequence[tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]],
               behavior: np.ndarray, target: np.ndarray | None, seconds: float) -> float:
        """Forward one ``update`` batch; return the learner process group's CPU seconds in ``update``.

        Measured by the verifier from ``/proc``. The worker first builds the batch's ``Episode``
        objects in a separate request, so the returned time covers only ``learner.update``.
        """
        self._call({"op": "episodes"}, pack_trajectories(trajectories, behavior, target, self._index, self._value),
                   seconds)
        self._call({"op": "update"}, {}, seconds)
        return self.last_seconds

    def snapshot(self, seconds: float) -> str | None:
        """Digest of the pickled learner state, or ``None`` if the learner cannot be pickled.

        ``seconds`` bounds the ``pickle.dumps`` call alone, as the worker times it.
        Hashing and the reply get their own watchdog of twice that plus 30 seconds.
        """
        self._call({"op": "snapshot"}, {}, 2 * seconds + 30.0)
        if self.last_pickle_seconds >= seconds:
            self.close()
            raise CandidateFailure(f"pickling the learner took {self.last_pickle_seconds:.1f} s, "
                                   f"above the {seconds:.0f} s limit")
        return self.last_digest

    def q_all(self, shape: tuple[int, int], seconds: float) -> np.ndarray:
        """Return ``q_values`` on the whole cached feature map, of shape ``(S, A)``."""
        return self._checked(self._call({"op": "q_all"}, {}, seconds), shape)

    def q_values(self, feature_index: np.ndarray, feature_value: np.ndarray, seconds: float) -> np.ndarray:
        """Forward an explicit ``q_values`` call; the reply must be finite."""
        reply = self._call({"op": "q_values"}, {"feature_index": feature_index.astype(np.int32),
                                                 "feature_value": feature_value.astype(np.float64)}, seconds)
        q = self._checked(reply, feature_index.shape[:-1])
        if not np.all(np.isfinite(q)):
            self.close()
            raise CandidateFailure("q_values returned non-finite values for a probe")
        return q

    def _checked(self, reply: dict[str, np.ndarray], shape: tuple[int, ...]) -> np.ndarray:
        """Validate a ``q_values`` reply's shape and type."""
        q = reply.get("q")
        if q is None or q.shape != tuple(shape) or q.dtype != np.float64:
            self.close()
            raise CandidateFailure(f"q_values returned shape {None if q is None else q.shape}, "
                                   f"expected {tuple(shape)}")
        return q

    def close(self) -> None:
        """Stop the worker and its process group."""
        if not self.alive:
            return
        self.alive = False
        for fd in (self.send_fd, self.recv_fd):
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            os.killpg(self.process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        self.process.wait()

    def __enter__(self) -> RemoteLearner:
        """Return self; the worker stops on exit."""
        return self

    def __exit__(self, *exc: object) -> None:
        """Stop the worker."""
        self.close()
