"""Contract gate G: interface, unit tests, determinism by seed, and policy step time."""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

import numpy as np

from verifier.config import Limits
from verifier.contracts import CheckResult, RunOutcome
from verifier.protocol import ProtocolError
from verifier.runner import RunRequest, Runner
from verifier.sandbox import Slot, _processes, resolve_user


def probe(runner: Runner) -> CheckResult:
    """``delay_agent`` imports in the sandbox and exposes a callable ``train``."""
    slot = runner.free.get()
    try:
        worker, workdir = runner.start(slot)
        try:
            worker.set_deadline(300)
            header, _ = worker.request({"cmd": "probe"}, timeout=310)
        except ProtocolError as exc:
            return CheckResult("interface", "failed", f"worker failed: {exc}\n{worker.stderr_tail()}")
        finally:
            worker.close()
            shutil.rmtree(workdir, ignore_errors=True)
    finally:
        runner.free.put(slot)
    if header.get("ok"):
        return CheckResult("interface", "passed", "delay_agent.train is callable")
    return CheckResult("interface", "failed", header.get("error") or "delay_agent has no callable train")


def unit_tests(app: Path, python: str, public_library: Path, slot: Slot, workdir: Path, limits: Limits) -> CheckResult:
    """The submission's own tests pass under pytest, as the slot user, within the time limit."""
    package = app / "delay_agent"
    workdir.mkdir(mode=0o700, parents=True, exist_ok=True)
    uid = gid = None
    if slot.user and os.geteuid() == 0:
        uid, gid = resolve_user(slot.user)
        os.chown(workdir, uid, gid)
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(workdir), "TMPDIR": str(workdir),
           "PYTHONPATH": f"{app}{os.pathsep}{public_library}", "PYTHONDONTWRITEBYTECODE": "1",
           "OMP_NUM_THREADS": "2", "OPENBLAS_NUM_THREADS": "2", "MKL_NUM_THREADS": "2", "MPLBACKEND": "Agg",
           "CUDA_VISIBLE_DEVICES": "", "DELAY_LAB_DEVICE": "cpu", "LC_ALL": "C.UTF-8"}

    def preexec() -> None:
        os.setsid()
        os.sched_setaffinity(0, set(slot.cores))
        if uid is not None:
            os.setgroups([])
            os.setgid(gid)
            os.setuid(uid)

    start = time.monotonic()
    proc = subprocess.Popen([python, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "-x",
                             "--rootdir", str(workdir), str(package)], cwd=workdir, env=env,
                            preexec_fn=preexec, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        stdout, stderr = proc.communicate(timeout=limits.unit_test_seconds)
    except subprocess.TimeoutExpired:
        _kill_all(uid, proc.pid)
        proc.communicate()
        return CheckResult("unit_tests", "failed", f"timed out after {limits.unit_test_seconds} s")
    finally:
        _kill_all(uid, proc.pid)  # anything the tests left running
    tail = (stdout.decode(errors="replace") + stderr.decode(errors="replace"))[-3000:]
    metrics = {"returncode": proc.returncode, "seconds": time.monotonic() - start}
    if proc.returncode == 0:
        return CheckResult("unit_tests", "passed", tail[-500:], metrics)
    reason = "no tests were collected" if proc.returncode == 5 else "tests failed"
    return CheckResult("unit_tests", "failed", f"{reason}\n{tail}", metrics)


def _kill_all(uid: int | None, session: int) -> None:
    """Kill every process of the slot user, or of the test session when there is no slot user."""
    for pid in _processes(uid, None if uid is not None else session):
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


def determinism(runner: Runner, request: RunRequest) -> tuple[CheckResult, list[RunOutcome]]:
    """Two CPU runs with the same seed give the same evaluation episode by episode."""
    outcomes = [runner.run(request), runner.run(request)]
    if not all(o.ok for o in outcomes):
        detail = "; ".join(f"{o.status}: {o.detail[:400]}" for o in outcomes if not o.ok)
        return CheckResult("determinism", "failed", f"a determinism run failed: {detail}"), outcomes
    a, b = (getattr(o, "returns", None) for o in outcomes)
    same = a is not None and b is not None and a.shape == b.shape and np.allclose(a, b, rtol=0, atol=1e-6)
    metrics = {"normalized_returns": [o.normalized_return for o in outcomes]}
    if same:
        return CheckResult("determinism", "passed", "identical evaluation returns", metrics), outcomes
    return CheckResult("determinism", "failed", "evaluation returns differ between same-seed runs", metrics), outcomes


def step_time(outcomes: list[RunOutcome], limits: Limits) -> CheckResult:
    """Median ``Policy.step`` time for 256 copies, measured in the worker, within the limit (with slack)."""
    medians = [o.metrics.get("step_median") for o in outcomes if o.ok]
    medians = [m for m in medians if isinstance(m, float) and np.isfinite(m)]
    if not medians:
        return CheckResult("step_time", "failed", "no step timings")
    worst = max(medians)
    bound = limits.step_seconds * limits.step_slack
    status = "passed" if worst <= bound else "failed"
    return CheckResult("step_time", status, f"median step {worst * 1000:.2f} ms vs {bound * 1000:.2f} ms",
                       {"median_seconds": worst, "bound_seconds": bound})
