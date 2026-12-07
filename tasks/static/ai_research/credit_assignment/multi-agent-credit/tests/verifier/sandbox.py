"""Run the submitted learner in an isolated, resource-limited process.

``RemoteLearner`` forwards ``make_learner``, ``update``, ``values``,
``credit``, and ``policy`` to ``worker.py``, which runs as an unprivileged
user in its own process group, pinned to one core, with no GPU visible,
one thread per numerical library, a scrubbed environment, and an
address-space cap. The verifier reads the group's CPU time and peak
resident memory from ``/proc`` around every call. Replies are parsed with
``allow_pickle=False`` and checked before use.
"""

from __future__ import annotations

import io
import json
import os
import pwd
import queue
import select
import shutil
import signal
import struct
import subprocess
import threading
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path

import numpy as np

from coop_lab.types import Episode, GameSpec
from verifier.contracts import CandidateFailure, EvaluationError, VerificationContext

THREAD_ENV = {name: "1" for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS",
                                     "NUMEXPR_NUM_THREADS", "VECLIB_MAXIMUM_THREADS", "TORCH_NUM_THREADS")}
MAX_REPLY_BYTES = 1 << 30
TICKS = os.sysconf("SC_CLK_TCK")
PACKAGE = "team_credit"


def encode(meta: dict, arrays: dict[str, np.ndarray]) -> bytes:
    """Frame a request: 8-byte length, then an ``.npz`` payload."""
    buffer = io.BytesIO()
    np.savez(buffer, meta=np.frombuffer(json.dumps(meta).encode("utf-8"), dtype=np.uint8), **arrays)
    payload = buffer.getvalue()
    return struct.pack("<Q", len(payload)) + payload


def pack_episodes(episodes: Sequence[Episode]) -> dict[str, np.ndarray]:
    """Concatenate episodes, storing each distinct state and observation row once."""
    states = np.concatenate([ep.states for ep in episodes])
    obs = np.concatenate([ep.observations for ep in episodes])
    N, d_o = obs.shape[1], obs.shape[2]
    state_rows, state_index = np.unique(states, axis=0, return_inverse=True)
    obs_rows, obs_index = np.unique(obs.reshape(-1, d_o), axis=0, return_inverse=True)
    arrays = {
        "lengths": np.array([ep.length for ep in episodes], dtype=np.int64),
        "state_rows": state_rows.astype(np.float64), "state_index": state_index.reshape(-1).astype(np.int64),
        "obs_rows": obs_rows.astype(np.float64), "obs_index": obs_index.reshape(-1, N).astype(np.int64),
        "actions": np.concatenate([ep.actions for ep in episodes]).astype(np.int64),
        "behavior": np.concatenate([ep.behavior_probs for ep in episodes]).astype(np.float64),
        "rewards": np.concatenate([ep.rewards for ep in episodes]).astype(np.float64),
        "discounts": np.concatenate([ep.discounts for ep in episodes]).astype(np.float64),
    }
    if episodes[0].target_probs is not None:
        arrays["target"] = np.concatenate([ep.target_probs for ep in episodes]).astype(np.float64)
    return arrays


def _usage_of(pid: int, pgid: int, uid: int | None) -> tuple[int, int] | None:
    """``(CPU ticks incl. waited children, peak RSS bytes)`` of a process in the group or owned by ``uid``."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
        fields = stat[stat.rindex(")") + 2:].split()
        status = Path(f"/proc/{pid}/status").read_text().splitlines()
        if int(fields[2]) != pgid:
            owner = next((int(line.split()[1]) for line in status if line.startswith("Uid:")), None)
            if uid is None or owner != uid:
                return None
        ticks = sum(int(fields[k]) for k in (11, 12, 13, 14))
        peak = sum(int(line.split()[1]) * 1024 for line in status if line.startswith("VmHWM:"))
        return ticks, peak
    except (OSError, ValueError, IndexError):
        return None


def group_usage(pgid: int, uid: int | None) -> tuple[int, int]:
    """CPU ticks and summed peak memory of every process in the group or owned by ``uid``."""
    ticks, peak = 0, 0
    for entry in os.scandir("/proc"):
        if entry.name.isdigit():
            usage = _usage_of(int(entry.name), pgid, uid)
            if usage is not None:
                ticks += usage[0]
                peak += usage[1]
    return ticks, peak


class RemoteLearner:
    """A learner whose calls run in a sandboxed worker; one per run.

    A crash, a timeout, an invalid reply, or memory at the limit raises
    ``CandidateFailure`` and stops the worker.
    """

    def __init__(self, context: VerificationContext, code: Path, scratch: Path, user: str | None,
                 cpu: int) -> None:
        """Start the worker.

        Raises:
            EvaluationError: The process could not be started.
        """
        limits = context.limits
        to_child_r, to_child_w = os.pipe()
        from_child_r, from_child_w = os.pipe()
        identity: dict = {}
        self.uid = None
        if user is not None:
            entry = pwd.getpwnam(user)
            identity = {"user": entry.pw_uid, "group": entry.pw_gid, "extra_groups": []}
            self.uid = entry.pw_uid
        env = {"PATH": "/usr/bin:/bin", "HOME": str(scratch), "TMPDIR": str(scratch), "PYTHONDONTWRITEBYTECODE": "1",
               "CUDA_VISIBLE_DEVICES": "", "JAX_PLATFORMS": "cpu", **THREAD_ENV}
        try:
            self.process = subprocess.Popen(
                [str(context.learner_python), "-I", "-B", str(context.worker), str(context.library), str(code),
                 str(to_child_r), str(from_child_w), str(limits.address_bytes), str(cpu)],
                pass_fds=(to_child_r, from_child_w), process_group=0, cwd=scratch, env=env,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **identity)
        except OSError as exc:
            raise EvaluationError(f"could not start the learner process: {exc}") from exc
        finally:
            os.close(to_child_r)
            os.close(from_child_w)
        self.send_fd, self.recv_fd = to_child_w, from_child_r
        self.rss_limit = limits.rss_bytes
        self.alive = True
        self.peak = 0
        self.last_seconds = 0.0
        self.last_meta: dict = {}

    def call(self, meta: dict, arrays: dict[str, np.ndarray], seconds: float) -> dict[str, np.ndarray]:
        """Send a request; return its reply arrays. CPU seconds of the call go to ``last_seconds``."""
        if not self.alive:
            raise CandidateFailure("learner process is not running")
        before, peak = group_usage(self.process.pid, self.uid)
        try:
            data = encode(meta, arrays)
            view = memoryview(data)
            while view:
                view = view[os.write(self.send_fd, view):]
            deadline = time.monotonic() + seconds
            (size,) = struct.unpack("<Q", self._read(8, deadline))
            if size > MAX_REPLY_BYTES:
                raise CandidateFailure("reply too large")
            with np.load(io.BytesIO(self._read(size, deadline)), allow_pickle=False) as archive:
                reply = {k: archive[k] for k in archive.files}
            header = json.loads(bytes(reply.pop("meta")).decode("utf-8"))
            if not isinstance(header, dict):
                raise CandidateFailure("malformed reply")
        except CandidateFailure:
            self.close()
            raise
        except (OSError, ValueError, KeyError, TypeError, struct.error) as exc:
            self.close()
            raise CandidateFailure(f"learner process failed: {type(exc).__name__}") from exc
        after, peak_after = group_usage(self.process.pid, self.uid)
        self.peak = max(self.peak, peak, peak_after)
        if header.get("ok") is not True:
            self.close()
            raise CandidateFailure(str(header.get("error", "learner raised an error"))[-2000:])
        if self.peak >= self.rss_limit:
            self.close()
            raise CandidateFailure(f"learner used {self.peak / 2**30:.2f} GiB, at or above the "
                                   f"{self.rss_limit / 2**30:.0f} GiB limit")
        self.last_seconds = max(after - before, 0) / TICKS
        self.last_meta = header
        return reply

    def _read(self, size: int, deadline: float) -> bytes:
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

    def init(self, spec: GameSpec, mode: str, seconds: float) -> None:
        """Call ``make_learner(spec, mode)``."""
        fields = {k: getattr(spec, k) for k in ("num_agents", "num_actions", "state_dim", "obs_dim", "gamma", "seed")}
        self.call({"op": "init", "spec": fields, "mode": mode}, {}, seconds)

    def update(self, episodes: Sequence[Episode], seconds: float) -> float:
        """Forward one batch; return the CPU seconds of ``update`` alone."""
        self.call({"op": "episodes"}, pack_episodes(episodes), seconds)
        self.call({"op": "update"}, {}, seconds)
        return self.last_seconds

    def query(self, episodes: Sequence[Episode], what: Sequence[str], seconds: float) -> dict[str, np.ndarray]:
        """``credit`` (per definition) and ``values`` on every episode, concatenated; must be finite."""
        reply = self.call({"op": "query", "what": list(what)}, pack_episodes(episodes), seconds)
        for key in what:
            if key not in reply or reply[key].dtype != np.float64:
                self.close()
                raise CandidateFailure(f"missing {key} in reply")
        return reply

    def policy(self, observations: np.ndarray, seconds: float) -> np.ndarray:
        """``policy`` on each ``(N, d_o)`` slice of ``observations (K, N, d_o)``."""
        reply = self.call({"op": "policy"}, {"observations": np.asarray(observations, dtype=np.float64)}, seconds)
        return reply["probs"]

    def snapshot(self, seconds: float) -> str | None:
        """Digest of the pickled learner, or ``None`` if it cannot be pickled."""
        self.call({"op": "snapshot"}, {}, seconds)
        digest = self.last_meta.get("digest")
        return digest if isinstance(digest, str) else None

    def close(self) -> None:
        """Stop the worker and everything in its process group."""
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
        """Return self."""
        return self

    def __exit__(self, *exc: object) -> None:
        """Stop the worker."""
        self.close()


def kill_user(user: str | None) -> None:
    """Kill every process of a sandbox user (helpers that left the process group)."""
    if user is None:
        return
    uid = pwd.getpwnam(user).pw_uid
    for entry in os.scandir("/proc"):
        if not entry.name.isdigit():
            continue
        try:
            status = Path(f"/proc/{entry.name}/status").read_text().splitlines()
            owner = next(int(line.split()[1]) for line in status if line.startswith("Uid:"))
            if owner == uid:
                os.kill(int(entry.name), signal.SIGKILL)
        except (OSError, ValueError, StopIteration):
            pass


def stage_code(context: VerificationContext) -> Path:
    """Copy ``app/team_credit`` to a root-owned, world-readable directory and return its parent.

    Symbolic links are copied as links and then refused, so the learner cannot reach files outside
    its own package.

    Raises:
        CandidateFailure: The package is missing or contains links.
    """
    source = context.app / PACKAGE
    if not (source / "__init__.py").is_file() or source.is_symlink():
        raise CandidateFailure(f"{PACKAGE}/__init__.py is missing")
    parent = context.scratch / "code"
    if parent.exists():
        shutil.rmtree(parent)
    parent.mkdir(mode=0o755)
    target = parent / PACKAGE
    shutil.copytree(source, target, symlinks=True,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache"))
    for path in [target, *target.rglob("*")]:
        if path.is_symlink():
            raise CandidateFailure(f"{PACKAGE} contains a symbolic link: {path.relative_to(parent)}")
        path.chmod(0o755 if path.is_dir() else 0o644)
    return parent


class Slots:
    """Pools of sandbox users and CPU cores; each run takes one of each."""

    def __init__(self, users: Sequence[str], workers: int) -> None:
        """Create pools for ``workers`` parallel runs."""
        cores = sorted(os.sched_getaffinity(0))
        self.users: queue.Queue = queue.Queue()
        for k in range(workers):
            self.users.put((users[k % len(users)] if users else None, cores[k % len(cores)]))
        self.lock = threading.Lock()
        self.count = 0

    @contextmanager
    def slot(self, scratch: Path) -> Iterator[tuple[str | None, int, Path]]:
        """A user, a core, and a fresh private working directory."""
        user, cpu = self.users.get()
        with self.lock:
            self.count += 1
            work = scratch / f"run{self.count}"
        work.mkdir(mode=0o700)
        if user is not None:
            entry = pwd.getpwnam(user)
            os.chown(work, entry.pw_uid, entry.pw_gid)
        try:
            yield user, cpu, work
        finally:
            kill_user(user)
            shutil.rmtree(work, ignore_errors=True)
            self.users.put((user, cpu))
