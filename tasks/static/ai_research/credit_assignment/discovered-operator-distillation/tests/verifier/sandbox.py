"""Run the submitted package in an isolated, resource-limited process.

``RemoteRules`` starts ``worker.py`` as an unprivileged user in its own
process group, under the solver image's Python, with one thread per numerical
library and an address-space cap the worker sets on itself. Replies are
parsed with ``allow_pickle=False`` and validated before use, so the
submission cannot run code in the verifier. CPU time and peak resident memory
are read from ``/proc`` by the verifier, never reported by the worker.
"""

from __future__ import annotations

import io
import json
import os
import pwd
import secrets
import select
import shutil
import signal
import struct
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from rulelab.types import StepInputs

from verifier.contracts import CandidateFailure, EvaluationError, VerificationContext

THREAD_ENV = {name: "1" for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS",
                                     "NUMEXPR_NUM_THREADS", "VECLIB_MAXIMUM_THREADS")}
EXTRA_ENV = {"JAX_PLATFORMS": "cpu", "XLA_FLAGS": "--xla_cpu_multi_thread_eigen=false",
             "TF_CPP_MIN_LOG_LEVEL": "3", "CUDA_VISIBLE_DEVICES": ""}
MAX_REPLY_BYTES = 1 << 30
TICKS = os.sysconf("SC_CLK_TCK")


def encode(meta: dict, arrays: dict[str, np.ndarray]) -> bytes:
    """Frame a request: 8-byte little-endian length, then an ``.npz`` payload."""
    buffer = io.BytesIO()
    np.savez(buffer, meta=np.frombuffer(json.dumps(meta).encode("utf-8"), dtype=np.uint8), **arrays)
    payload = buffer.getvalue()
    return struct.pack("<Q", len(payload)) + payload


def _usage(pgid: int, uid: int | None) -> tuple[int, int]:
    """CPU clock ticks (own plus waited children) and summed peak RSS of the group's or user's processes."""
    ticks, peak = 0, 0
    for entry in os.scandir("/proc"):
        if not entry.name.isdigit():
            continue
        try:
            stat = Path(f"/proc/{entry.name}/stat").read_text()
            fields = stat[stat.rindex(")") + 2:].split()
            in_group = int(fields[2]) == pgid
            status = Path(f"/proc/{entry.name}/status").read_text().splitlines()
            if not in_group:
                if uid is None:
                    continue
                owner = next((int(line.split()[1]) for line in status if line.startswith("Uid:")), None)
                if owner != uid:
                    continue
            ticks += int(fields[11]) + int(fields[12]) + int(fields[13]) + int(fields[14])
            peak += sum(int(line.split()[1]) * 1024 for line in status if line.startswith("VmHWM:"))
        except (OSError, ValueError, IndexError):
            continue
    return ticks, peak


@dataclass(frozen=True)
class LoadReply:
    """What the package's factories produced.

    Attributes:
        faithful, safe: ``{"rule": description}`` or ``{"error": text}``.
        learned: ``{"type": name}`` or ``{"error": text}``.
    """

    faithful: dict
    safe: dict
    learned: dict


class RemoteRules:
    """The submitted package, loaded in a sandboxed worker process.

    Create one per parallel lane and call ``close`` when done (or use it as a
    context manager). Every call has a wall-clock limit; exceeding it, a crash,
    a reply that breaks the protocol, or peak memory at or above the limit
    raises ``CandidateFailure`` and stops the worker.
    """

    def __init__(self, context: VerificationContext, user: str | None, cpu: int = -1) -> None:
        """Start the worker.

        Raises:
            EvaluationError: The worker could not be started.
        """
        self.context = context
        self.scratch = context.scratch / secrets.token_hex(16)
        self.scratch.mkdir(mode=0o700)
        identity: dict = {}
        self.uid = None
        if user is not None:
            entry = pwd.getpwnam(user)
            shutil.chown(self.scratch, user=user)
            identity = {"user": entry.pw_uid, "group": entry.pw_gid, "extra_groups": []}
            self.uid = entry.pw_uid
        to_child_r, to_child_w = os.pipe()
        from_child_r, from_child_w = os.pipe()
        env = {"PATH": "/usr/bin:/bin", "HOME": str(self.scratch), "TMPDIR": str(self.scratch),
               "PYTHONDONTWRITEBYTECODE": "1", **THREAD_ENV, **EXTRA_ENV}
        try:
            self.process = subprocess.Popen(
                [str(context.rule_python), "-I", "-B", str(context.worker), str(context.library), str(context.app),
                 str(to_child_r), str(from_child_w), str(context.limits.address_bytes), str(cpu)],
                pass_fds=(to_child_r, from_child_w), process_group=0, cwd=self.scratch, env=env,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **identity)
        except OSError as exc:
            raise EvaluationError(f"could not start the rule process: {exc}") from exc
        finally:
            os.close(to_child_r)
            os.close(from_child_w)
        self.send_fd, self.recv_fd = to_child_w, from_child_r
        self.alive = True
        self.peak_rss = 0
        self.last_cpu_seconds = 0.0
        self.last_wall_seconds = 0.0
        self.wall_seconds = 0.0
        self.steps_seen = 0
        self.last_uses_operator = False

    def _call(self, meta: dict, arrays: dict[str, np.ndarray], seconds: float) -> tuple[dict, dict[str, np.ndarray]]:
        if not self.alive:
            raise CandidateFailure("the rule process is not running")
        before, peak0 = _usage(self.process.pid, self.uid)
        self.peak_rss = max(self.peak_rss, peak0)
        try:
            self._write_all(encode(meta, arrays))
            deadline = time.monotonic() + seconds
            (size,) = struct.unpack("<Q", self._read_exact(8, deadline))
            if size > MAX_REPLY_BYTES:
                raise CandidateFailure("reply too large")
            with np.load(io.BytesIO(self._read_exact(size, deadline)), allow_pickle=False) as archive:
                reply = {k: archive[k] for k in archive.files}
            header = json.loads(bytes(reply.pop("meta")).decode("utf-8"))
            if not isinstance(header, dict):
                raise CandidateFailure("malformed reply")
        except CandidateFailure:
            self.close()
            raise
        except (OSError, ValueError, KeyError, TypeError, struct.error) as exc:
            self.close()
            raise CandidateFailure(f"the rule process failed: {type(exc).__name__}") from exc
        after, peak = _usage(self.process.pid, self.uid)
        self.peak_rss = max(self.peak_rss, peak)
        self.last_cpu_seconds = max(after - before, 0) / TICKS
        if self.peak_rss >= self.context.limits.rss_bytes:
            self.close()
            raise CandidateFailure(f"the rule process used {self.peak_rss / 2**30:.2f} GiB, above the "
                                   f"{self.context.limits.rss_bytes / 2**30:.0f} GiB limit")
        if header.get("ok") is not True:
            raise CandidateFailure(str(header.get("error", "the rule raised an error"))[-3000:])
        return header, reply

    def _write_all(self, data: bytes) -> None:
        view = memoryview(data)
        try:
            while view:
                view = view[os.write(self.send_fd, view):]
        except BrokenPipeError as exc:
            raise CandidateFailure("the rule process exited") from exc

    def _read_exact(self, size: int, deadline: float) -> bytes:
        chunks, remaining = [], size
        while remaining:
            left = deadline - time.monotonic()
            if left <= 0 or not select.select([self.recv_fd], [], [], left)[0]:
                raise CandidateFailure("a rule call exceeded its time limit")
            chunk = os.read(self.recv_fd, min(remaining, 1 << 22))
            if not chunk:
                raise CandidateFailure("the rule process exited")
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)

    def load(self) -> LoadReply:
        """Import the package and call its factories."""
        header, _ = self._call({"op": "load"}, {}, self.context.limits.load_seconds)
        parts = [header.get(k) for k in ("faithful", "safe", "learned")]
        if not all(isinstance(p, dict) for p in parts):
            raise CandidateFailure("malformed load reply")
        return LoadReply(*parts)

    def call_limit(self, steps: StepInputs) -> float:
        """Wall-clock limit of one call: the published per-call time scaled by batch size, times slack."""
        B, T = steps.shape
        lim = self.context.limits
        return max(lim.min_call_seconds, lim.slack * lim.rule_seconds * B * max(T, 1) / 16000.0)

    def charge(self, steps: int, seconds: float) -> None:
        """Add one call to the running wall-clock account and stop the rule if it is over budget.

        Single calls are limited by ``call_limit``, whose floor lets small batches carry fixed overhead. Over
        a worker's lifetime the calls may take at most the published rate (``slack * rule_seconds`` per 16,000
        steps) plus ``load_seconds`` of fixed overhead, so a rule that sleeps or idles cannot stretch a run.
        """
        lim = self.context.limits
        self.steps_seen += steps
        self.wall_seconds += seconds
        allowance = lim.slack * lim.rule_seconds * self.steps_seen / 16000.0 + lim.load_seconds
        if self.wall_seconds > allowance:
            self.close()
            raise CandidateFailure(f"the rule's calls took {self.wall_seconds:.0f} s of wall-clock time for "
                                   f"{self.steps_seen} steps, above the {allowance:.0f} s allowed")

    def targets(self, steps: StepInputs, seconds: float | None = None) -> tuple[np.ndarray, np.ndarray]:
        """The learned rule's raw ``(G, w)`` for a batch (shapes are checked by the caller)."""
        started = time.monotonic()
        header, reply = self._call({"op": "targets"}, steps.to_arrays(),
                                   self.call_limit(steps) if seconds is None else seconds)
        self.last_wall_seconds = time.monotonic() - started
        self.charge(steps.shape[0] * max(steps.shape[1], 1), self.last_wall_seconds)
        self.last_uses_operator = bool(header.get("uses_operator"))
        if "G" not in reply or "w" not in reply:
            raise CandidateFailure("malformed targets reply")
        return reply["G"], reply["w"]

    def close(self) -> None:
        """Stop the worker, its process group, and the user's other processes; remove the scratch directory."""
        if self.alive:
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
            if self.uid is not None:
                subprocess.run(["pkill", "-KILL", "-U", str(self.uid)], check=False, capture_output=True)
        shutil.rmtree(self.scratch, ignore_errors=True)

    def __enter__(self) -> RemoteRules:
        """Return self."""
        return self

    def __exit__(self, *exc: object) -> None:
        """Stop the worker."""
        self.close()


class LearnedRule:
    """``TargetRule`` adapter that forwards calls to a ``RemoteRules`` worker.

    Records whether any call evaluated one of the submitted operators.
    """

    def __init__(self, remote: RemoteRules) -> None:
        self.remote = remote
        self.used_operator = False

    def targets(self, steps: StepInputs) -> tuple[np.ndarray, np.ndarray]:
        """Forward one batch."""
        G, w = self.remote.targets(steps)
        self.used_operator |= self.remote.last_uses_operator
        return G, w
