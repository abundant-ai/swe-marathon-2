"""Start the worker as an unprivileged user in one slot and police its time, memory, and CPU.

A slot is a set of cores, a thread count, a GPU share (CUDA MPS limits) or no
GPU, and, when the verifier runs as root, a dedicated system user. Memory and
CPU time are summed over every process of that user (or, without a sandbox
user, of the worker's session) by reading ``/proc``, so work forked into the
background is counted and killed with the run.
"""

from __future__ import annotations

import os
import pwd
import queue
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from verifier.protocol import ProtocolError, receive, send

CLOCK_TICKS = os.sysconf("SC_CLK_TCK")
PAGE = os.sysconf("SC_PAGE_SIZE")


@dataclass
class Slot:
    """Where and as whom a worker runs."""

    index: int
    cores: tuple[int, ...]
    user: str  # "" runs as the verifier's own user (development only)
    gpu: bool
    gpu_percent: int
    gpu_memory: str


def make_slots(workers: int, cores_per_slot: int, users: list[str], gpu: bool, gpu_percent: int,
               gpu_memory: str) -> list[Slot]:
    """Split the available cores into ``workers`` slots (sharing cores when there are too few)."""
    available = sorted(os.sched_getaffinity(0))
    slots = []
    for i in range(workers):
        cores = tuple(available[(i * cores_per_slot + j) % len(available)] for j in range(cores_per_slot))
        user = users[i % len(users)] if users else ""
        slots.append(Slot(i, tuple(sorted(set(cores))), user, gpu, gpu_percent, gpu_memory))
    return slots


def resolve_user(name: str) -> tuple[int, int]:
    """uid and gid of a slot user: an account name, or ``#<uid>`` for a bare numeric id (local checks)."""
    if name.startswith("#"):
        uid = int(name[1:])
        return uid, uid
    entry = pwd.getpwnam(name)
    return entry.pw_uid, entry.pw_gid


def _processes(uid: int | None, sid: int | None) -> list[int]:
    pids = []
    for entry in os.scandir("/proc"):
        if not entry.name.isdigit():
            continue
        try:
            if uid is not None:
                if entry.stat().st_uid != uid:
                    continue
            else:
                stat = Path(f"/proc/{entry.name}/stat").read_text()
                if int(stat[stat.rindex(")") + 2:].split()[3]) != sid:
                    continue
            pids.append(int(entry.name))
        except (OSError, ValueError, IndexError):
            continue
    return pids


def _usage(pids: list[int]) -> tuple[int, float]:
    """Resident bytes and CPU seconds (including reaped children) of ``pids``."""
    rss, cpu = 0, 0.0
    for pid in pids:
        try:
            fields = Path(f"/proc/{pid}/stat").read_text()
            parts = fields[fields.rindex(")") + 2:].split()
            cpu += sum(int(parts[i]) for i in (11, 12, 13, 14)) / CLOCK_TICKS
            rss += int(Path(f"/proc/{pid}/statm").read_text().split()[1]) * PAGE
        except (OSError, ValueError, IndexError):
            continue
    return rss, cpu


@dataclass
class Usage:
    """Peaks and totals observed by the monitor."""

    peak_rss: int = 0
    cpu_seconds: float = 0.0
    killed: str = ""  # "", "timeout", "memory"
    samples: int = 0
    extra: dict[str, Any] = field(default_factory=dict)


class Worker:
    """One sandboxed worker process.

    Args:
        python: Interpreter of the agent's runtime environment.
        script: Path to ``worker.py``.
        pythonpath: Directories put on the worker's ``PYTHONPATH`` (submission copy, reduced library).
        workdir: Writable working directory for the run (owned by the slot user).
        slot: Where it runs.
        rss_limit: Resident-memory limit in bytes, over all the slot's processes.
    """

    def __init__(self, python: str, script: Path, pythonpath: list[Path], workdir: Path, slot: Slot,
                 rss_limit: int) -> None:
        self.slot, self.rss_limit = slot, rss_limit
        self.uid, gid = resolve_user(slot.user) if slot.user else (None, None)
        env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(workdir), "TMPDIR": str(workdir),
               "PYTHONPATH": os.pathsep.join(str(p) for p in pythonpath), "PYTHONDONTWRITEBYTECODE": "1",
               "PYTHONHASHSEED": "0", "LC_ALL": "C.UTF-8", "LANG": "C.UTF-8", "MPLBACKEND": "Agg"}
        threads = str(len(slot.cores))
        for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
            env[name] = threads
        if slot.gpu:
            env["CUDA_MPS_ACTIVE_THREAD_PERCENTAGE"] = str(slot.gpu_percent)
            env["CUDA_MPS_PINNED_DEVICE_MEM_LIMIT"] = f"0={slot.gpu_memory}"
            # The MPS clients must find the daemon that test.sh started (the default /tmp is closed).
            for name in ("CUDA_MPS_PIPE_DIRECTORY", "CUDA_MPS_LOG_DIRECTORY"):
                if name in os.environ:
                    env[name] = os.environ[name]
        else:
            env["CUDA_VISIBLE_DEVICES"] = ""
            env["DELAY_LAB_DEVICE"] = "cpu"
        cores = set(slot.cores)

        def preexec() -> None:
            os.setsid()
            os.sched_setaffinity(0, cores)
            if self.uid is not None:
                os.setgroups([])
                os.setgid(gid)
                os.setuid(self.uid)
            os.umask(0o077)

        self.proc = subprocess.Popen([python, "-B", "-s", str(script)], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=workdir, env=env,
                                     preexec_fn=preexec, close_fds=True)
        self.sid = self.proc.pid
        self.usage = Usage()
        self._frames: queue.Queue[Any] = queue.Queue()
        self._stderr: list[bytes] = []
        self._deadline = float("inf")
        self._stop = threading.Event()
        threading.Thread(target=self._read_frames, daemon=True).start()
        threading.Thread(target=self._read_stderr, daemon=True).start()
        threading.Thread(target=self._monitor, daemon=True).start()

    # -- threads -----------------------------------------------------------------------------------------
    def _read_frames(self) -> None:
        try:
            while True:
                self._frames.put(receive(self.proc.stdout))
        except (ProtocolError, OSError, ValueError) as exc:
            self._frames.put(exc)

    def _read_stderr(self) -> None:
        total = 0
        for line in self.proc.stderr:
            if total < 200_000:
                self._stderr.append(line)
                total += len(line)

    def _monitor(self) -> None:
        while not self._stop.is_set():
            pids = _processes(self.uid, None if self.uid is not None else self.sid)
            rss, cpu = _usage(pids)
            self.usage.peak_rss = max(self.usage.peak_rss, rss)
            self.usage.cpu_seconds = max(self.usage.cpu_seconds, cpu)
            self.usage.samples += 1
            if rss > self.rss_limit:
                self.usage.killed = "memory"
                self.kill()
                return
            if time.monotonic() > self._deadline:
                self.usage.killed = "timeout"
                self.kill()
                return
            self._stop.wait(0.2)

    # -- control -----------------------------------------------------------------------------------------
    def set_deadline(self, seconds: float) -> None:
        """Kill the worker if it is still busy ``seconds`` from now."""
        self._deadline = time.monotonic() + seconds

    def clear_deadline(self) -> None:
        self._deadline = float("inf")

    def send(self, header: dict[str, Any], arrays: dict[str, np.ndarray] | None = None) -> None:
        try:
            send(self.proc.stdin, header, arrays)
        except (BrokenPipeError, OSError) as exc:
            raise ProtocolError(f"worker pipe closed: {exc}") from exc

    def receive(self, timeout: float | None = None) -> tuple[dict[str, Any], dict[str, np.ndarray]]:
        """The next frame from the worker.

        Raises:
            ProtocolError: The worker died, was killed, or sent garbage.
        """
        try:
            item = self._frames.get(timeout=timeout)
        except queue.Empty as exc:
            raise ProtocolError("worker did not answer in time") from exc
        if isinstance(item, Exception):
            raise ProtocolError(f"worker stopped: {item}") from item
        return item

    def request(self, header: dict[str, Any], arrays: dict[str, np.ndarray] | None = None,
                timeout: float | None = None) -> tuple[dict[str, Any], dict[str, np.ndarray]]:
        self.send(header, arrays)
        return self.receive(timeout)

    def stderr_tail(self, limit: int = 4000) -> str:
        return b"".join(self._stderr).decode(errors="replace")[-limit:]

    def kill(self) -> None:
        """Kill the worker and everything its user or session started."""
        for pid in _processes(self.uid, None if self.uid is not None else self.sid) + [self.proc.pid]:
            try:
                os.kill(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass

    def close(self) -> None:
        """Stop the worker politely, then kill whatever is left."""
        try:
            if self.proc.poll() is None:
                self.send({"cmd": "exit"})
                self.proc.wait(timeout=5)
        except (ProtocolError, subprocess.TimeoutExpired, OSError):
            pass
        self.kill()
        self._stop.set()
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
