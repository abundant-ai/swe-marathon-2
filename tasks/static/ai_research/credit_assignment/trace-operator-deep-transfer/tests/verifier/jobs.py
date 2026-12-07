"""Run trusted computations in spawned child processes with time limits.

Every job that executes the operator programs runs in its own process, pinned
to one core, so a program that hangs or exhausts memory ends that job only.
A job whose programs come from the submission reports a failure of the
submission; a failing reference job is an evaluation error.
"""

from __future__ import annotations

import importlib
import multiprocessing as mp
import os
import sys
import time
import traceback
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from verifier.contracts import EvaluationError


@dataclass(frozen=True)
class Job:
    """One unit of trusted work.

    Attributes:
        name: Label for reports.
        target: ``module:function`` inside the verifier package; the function
            takes the payload and returns a picklable result.
        payload: Arguments for the function.
        timeout: Seconds before the job is killed.
        submitted: Whether the job runs the submission's programs.
    """

    name: str
    target: str
    payload: dict
    timeout: float
    submitted: bool = True


@dataclass(frozen=True)
class JobResult:
    """Outcome of a job: ``ok`` with a value, or a failure message."""

    name: str
    ok: bool
    value: Any
    error: str
    seconds: float


def _child(conn, target: str, payload: dict, paths: list[str], cpu: int | None) -> None:
    if cpu is not None:
        try:
            os.sched_setaffinity(0, {cpu})
        except OSError:
            pass
    sys.path[:0] = paths
    try:
        import credit_lab  # noqa: F401  (64-bit mode before anything is traced)
        module, name = target.split(":")
        value = getattr(importlib.import_module(module), name)(payload)
        conn.send((True, value, ""))
    except BaseException as exc:  # noqa: BLE001 - reported to the parent
        kind = type(exc).__name__
        conn.send((False, None, f"{kind}: {exc}\n{traceback.format_exc(limit=6)[-3000:]}"))
    finally:
        conn.close()


def run_jobs(jobs: Sequence[Job], paths: list[str], workers: int, cpus: list[int] | None = None) -> list[JobResult]:
    """Run jobs, at most ``workers`` at a time, each in a fresh spawned process.

    Args:
        jobs: The jobs, in order.
        paths: Import paths for the child (the trusted library and the verifier).
        workers: Maximum concurrent jobs.
        cpus: Cores to pin jobs to, one each; ``None`` leaves affinity alone.

    Returns:
        One result per job, in input order.

    Raises:
        EvaluationError: A reference job failed.
    """
    ctx = mp.get_context("spawn")
    pending = list(enumerate(jobs))
    running: dict[int, tuple[Any, Any, float, int | None]] = {}
    results: dict[int, JobResult] = {}
    free = list(cpus) if cpus else [None] * workers
    while pending or running:
        while pending and len(running) < workers and free:
            i, job = pending.pop(0)
            cpu = free.pop(0)
            parent, child = ctx.Pipe(duplex=False)
            process = ctx.Process(target=_child, args=(child, job.target, job.payload, paths, cpu), daemon=True)
            process.start()
            child.close()
            running[i] = (process, parent, time.monotonic(), cpu)
        time.sleep(0.05)
        for i in list(running):
            process, parent, start, cpu = running[i]
            job, elapsed = jobs[i], time.monotonic() - start
            if parent.poll():
                try:
                    ok, value, error = parent.recv()
                except (EOFError, OSError):
                    ok, value, error = False, None, "the job exited without a result"
                process.join(timeout=30)
            elif not process.is_alive():
                ok, value, error = False, None, f"the job exited with code {process.exitcode}"
            elif elapsed > job.timeout:
                process.kill()
                ok, value, error = False, None, f"time limit of {job.timeout:.0f} s exceeded"
            else:
                continue
            process.join(timeout=30)
            parent.close()
            free.append(cpu)
            del running[i]
            if not ok and not job.submitted:
                raise EvaluationError(f"reference job {job.name} failed: {error}")
            results[i] = JobResult(job.name, ok, value, error, elapsed)
    return [results[i] for i in range(len(jobs))]
