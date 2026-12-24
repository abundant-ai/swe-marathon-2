"""Each recorded OpenFOAM run, replayed with the submitted programs, gives the recorded result."""

from __future__ import annotations

import contextlib
import os
import pwd
import time
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from concurrent.futures.process import BrokenProcessPool

from .. import normalise as N
from .. import recorded as R
from ..contracts import CheckResult, EvaluationError, Test, VerificationContext

SLOWDOWN = (
    30  # a run may take thirty times as long as OpenFOAM's (stated in the instruction)
)
MIN_SECONDS = 10  # and at least ten seconds
GATES = ("exit", "files")  # what every check of a run also requires
WORKER_UID_BASE = 10100
DEADLINE_GRACE = 5.0  # bounded post-deadline wait before force-killing pool workers


def time_limit(test: Test) -> float:
    return max(SLOWDOWN * test.seconds, MIN_SECONDS)


def _worker_name(uid: int | None) -> str:
    if uid is None:
        return "dev"
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return f"worker{uid}"


def replay(
    test: Test,
    dataset: str,
    app: str,
    uid: int | None,
    gid: int | None,
    work: str,
    deadline: float | None = None,
) -> dict[str, tuple[bool, str]]:
    """Score the kept checks for a run that demonstrates recorded behaviour.

    Args:
        test: Record identifier, kept checks and numeric tolerances.
        dataset: Trusted dataset root.
        app: Submission root containing the built programs.
        uid: Execution user, or None during local regression checks.
        gid: Execution group for that user.
        work: Parent for isolated case directories.
        deadline: Optional overall verifier cutoff (epoch seconds).

    Returns:
        Outcome and first mismatch per kept check. Infrastructure errors propagate.
    """
    full_timeout = time_limit(test)
    timeout = full_timeout
    deadline_clamped = False
    if deadline is not None:
        left = deadline - time.time()
        if left <= 0:
            raise EvaluationError(
                f"verifier deadline reached before starting {test.record}"
            )
        if left < full_timeout:
            timeout = left
            deadline_clamped = True
    rec = R.Record.load(
        os.path.join(dataset, test.record), os.path.join(dataset, "files")
    )
    # a missing content file is the dataset's fault: no reward, rather than failed checks
    for part in ("input", "output"):
        for rel, blob in rec.files(part).items():
            if not os.path.isfile(blob):
                raise EvaluationError(f"dataset incomplete: {test.record} {part} {rel}")
    user = _worker_name(uid)
    env = {
        "PATH": f"{app}/bin:/usr/local/bin:/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "USER": user,
        "LOGNAME": user,
        "PMIX_MCA_psec": "none",
    }  # as in the candidate's environment (environment/Dockerfile)
    run = R.Run(
        rec,
        R.Limits(env=env, timeout=timeout, uid=uid, gid=gid),
        work_root=work,
    )
    try:
        if run.timed_out and deadline_clamped:
            raise EvaluationError(
                f"verifier deadline reached while running {test.record}"
            )
        res = R.check(run, test.tolerances, test.masked)
    finally:
        run.close()
    # Gate every retained check on GATES (`exit`, `files`) plus checks omitted solely because
    # a do-nothing program passes them (empty normalized stdout/stderr, or unchanged files with
    # identical input/output content hashes). Do NOT gate on non-empty streams or modified/new
    # files omitted as nondeterministic by `unstable_checks.json` / `parallel_races.py`.
    kept = set(test.checks)
    cmd = rec.command
    gate_order = list(GATES)
    for stream in ("stdout", "stderr"):
        if stream not in kept and stream in res:
            norm = N.normalise(
                getattr(rec, stream),
                case_dir=cmd["root"],
                host=cmd["host"],
                home=cmd.get("home", R.RECORDING_HOME),
                install=(N.RECORDED_INSTALL,),
            )
            if not norm:
                gate_order.append(stream)
    for n in res:
        if n in kept or not n.startswith("file "):
            continue
        rel = n[len("file ") :]
        out_hash = rec.output.get(rel)
        if (
            out_hash
            and not out_hash.startswith("link:")
            and rec.input.get(rel) == out_hash
        ):
            gate_order.append(n)
    gate = next(
        (f"{n}: {res[n].mismatches[0]}" for n in gate_order if not res[n].ok), None
    )
    out = {}
    for n in test.checks:
        if n not in res:
            out[n] = (False, "not produced")
        elif gate:
            out[n] = (False, gate)
        else:
            out[n] = (res[n].ok, res[n].mismatches[0] if res[n].mismatches else "")
    return out


def _worker_slots(context: VerificationContext) -> list[tuple[int | None, int | None]]:
    """Distinct (uid, gid) execution identities, one per concurrent replay worker slot."""
    n = max(1, context.workers)
    if context.worker_uids:
        slots = list(context.worker_uids[:n])
        if len({uid for uid, _ in slots}) != len(slots):
            raise EvaluationError(
                "duplicate worker UIDs configured for parallel replay"
            )
        return slots
    if os.geteuid() != 0:
        return [(None, None)] * n
    return [(WORKER_UID_BASE + i, WORKER_UID_BASE + i) for i in range(n)]


def _terminate_pool_workers(pool: ProcessPoolExecutor) -> None:
    """Best-effort termination of any lingering worker processes after the overall deadline."""
    procs = getattr(pool, "_processes", None)
    if not isinstance(procs, dict):
        return
    for proc in list(procs.values()):
        with contextlib.suppress(OSError, ValueError):
            if proc.is_alive():
                proc.terminate()
    deadline = time.time() + 1.0
    for proc in list(procs.values()):
        with contextlib.suppress(OSError, ValueError):
            if proc.is_alive():
                proc.join(timeout=max(0.0, deadline - time.time()))
            if proc.is_alive():
                proc.kill()
                proc.join(timeout=0.5)


def test_recorded_runs(context: VerificationContext) -> CheckResult:
    total = sum(len(t.checks) for t in context.tests)
    # longest first, so a long run does not start last; a parallel run gets the processors it uses
    order = sorted(context.tests, key=lambda t: -t.seconds)
    slots = _worker_slots(context)
    cpus = max(1, context.workers)
    free_slots = list(slots)
    free_cpus = cpus
    nxt = 0
    in_flight: dict = {}  # Future -> (Test, (uid, gid), cpu_need)
    force_stop = False
    pool = ProcessPoolExecutor(max_workers=len(slots))
    try:

        def fill() -> None:
            nonlocal nxt, free_cpus
            while nxt < len(order) and free_slots:
                if context.deadline is not None and time.time() >= context.deadline:
                    return
                need = min(max(1, order[nxt].processes), cpus)
                if need > free_cpus:
                    return
                t = order[nxt]
                nxt += 1
                slot = free_slots.pop(0)
                free_cpus -= need
                uid, gid = slot
                fut = pool.submit(
                    replay,
                    t,
                    str(context.dataset),
                    str(context.app),
                    uid,
                    gid,
                    str(context.work),
                    context.deadline,
                )
                in_flight[fut] = (t, slot, need)

        fill()
        while in_flight:
            if context.deadline is not None:
                left = context.deadline - time.time()
                if left <= 0:
                    done = {f for f in in_flight if f.done()}
                    if not done:
                        force_stop = True
                        break
                else:
                    done, _ = wait(in_flight, timeout=left, return_when=FIRST_COMPLETED)
                    if not done:
                        force_stop = True
                        break
            else:
                done, _ = wait(in_flight, return_when=FIRST_COMPLETED)
            for fut in done:
                t, slot, need = in_flight.pop(fut)
                free_slots.append(slot)
                free_cpus += need
                try:
                    context.outcomes[t.record] = fut.result()
                except BrokenProcessPool as exc:
                    raise EvaluationError(
                        f"replay worker terminated unexpectedly while running {t.record}: {exc}"
                    ) from exc
            fill()

        if in_flight:
            force_stop = True
            # Reap unfinished in-flight workers within a bounded grace window so
            # EvaluationError and report.json can be written before the container timeout.
            active_uids = {
                uid for _, (uid, _), _ in in_flight.values() if uid is not None
            }
            for fut in in_flight:
                fut.cancel()
            if os.geteuid() == 0:
                for uid in active_uids:
                    try:
                        R.kill_user(uid)
                    except EvaluationError:
                        pass
            _, still_running = wait(in_flight, timeout=DEADLINE_GRACE)
            if still_running:
                _terminate_pool_workers(pool)

        unmeasured = len(order) - len(context.outcomes)
        if unmeasured > 0:
            raise EvaluationError(
                f"verifier deadline reached with {unmeasured} of {len(order)} recorded runs unmeasured"
            )
    except BaseException:
        force_stop = True
        raise
    finally:
        if force_stop:
            _terminate_pool_workers(pool)
            pool.shutdown(wait=False, cancel_futures=True)
        else:
            pool.shutdown(wait=True, cancel_futures=True)
        if os.geteuid() == 0:
            for uid, _ in slots:
                if uid is not None:
                    try:
                        R.kill_user(uid)
                    except EvaluationError:
                        pass
                    R.clean_user_temp(uid)
    passed = sum(ok for out in context.outcomes.values() for ok, _ in out.values())
    resolved_tests = sum(
        all(ok for ok, _ in out.values()) for out in context.outcomes.values()
    )
    metrics = {
        "checks": float(total),
        "checks_passed": float(passed),
        "recorded_runs": float(len(context.tests)),
        "recorded_runs_passed": float(resolved_tests),
    }
    status = "passed" if passed == total else "failed"
    return CheckResult(
        "recorded_runs", status, f"{passed} of {total} checks pass", metrics
    )
