"""Each recorded kicad-cli run, replayed with the submitted program, gives the recorded result."""

from __future__ import annotations

import os
import pwd
import time
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait

from .. import recorded as R
from ..contracts import CheckResult, EvaluationError, Test, VerificationContext

SLOWDOWN = 30  # time allowed, as a multiple of KiCad's recorded run time
MIN_SECONDS = 10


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
    deadline: float,
):
    """{check: (passed, message)} for the checks of one test that count. A run does not start
    after the deadline and is stopped at it."""
    left = deadline - time.time()
    if left <= 0:
        return {n: (False, "not run in time") for n in test.checks}
    rec = R.Record.load(
        os.path.join(dataset, test.record), os.path.join(dataset, "files")
    )
    user = _worker_name(uid)
    env = {
        "PATH": f"{app}/bin:/usr/local/bin:/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "USER": user,
        "LOGNAME": user,
    }
    run = R.Run(
        rec,
        R.Limits(env=env, timeout=min(time_limit(test), left), uid=uid, gid=gid),
        work_root=work,
        program=f"{app}/bin/kicad-cli",
    )
    try:
        res = R.check(run, invariants=frozenset(test.invariants))
    except EvaluationError:
        raise  # the recorded side failed: no reward may be published
    except Exception as e:  # noqa: BLE001 - a run that breaks the comparison fails its checks
        return {
            n: (False, f"output could not be compared: {type(e).__name__}")
            for n in test.checks
        }
    finally:
        run.close()
    return {n: (res.get(n) is None and n in res, res.get(n) or "") for n in test.checks}


def family_scores(tests, outcomes) -> dict[str, tuple[int, int]]:
    """{family: (tests passed, tests)}. A test is one recorded run; it passes only if every one of
    its checks does (exit code, stdout, stderr, the files written and each file's content)."""
    out: dict[str, list[int]] = {}
    for t in tests:
        s = out.setdefault(t.family, [0, 0])
        s[1] += 1
        o = outcomes.get(t.record, {})
        s[0] += bool(o) and all(ok for ok, _ in o.values())
    return {f: (p, n) for f, (p, n) in out.items()}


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
    return [(context.uid + 100 + i, context.gid + 100 + i) for i in range(n)]


def test_recorded_runs(context: VerificationContext) -> CheckResult:
    order = sorted(context.tests, key=lambda t: -t.seconds)  # long runs first
    slots = _worker_slots(context)
    free_slots = list(slots)
    pending = iter(order)
    in_flight: dict = {}  # Future -> (Test, (uid, gid))
    pool = ProcessPoolExecutor(max_workers=len(slots))
    try:

        def fill() -> None:
            while free_slots:
                if time.time() >= context.deadline:
                    return
                try:
                    t = next(pending)
                except StopIteration:
                    return
                slot = free_slots.pop(0)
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
                in_flight[fut] = (t, slot)

        fill()
        while in_flight:
            left = context.deadline - time.time()
            if left <= 0:
                break
            done, _ = wait(in_flight, timeout=left, return_when=FIRST_COMPLETED)
            if not done:
                break
            for fut in done:
                t, slot = in_flight.pop(fut)
                free_slots.append(slot)
                context.outcomes[t.record] = fut.result()
            fill()

        # Any remaining unsubmitted tests missed the overall deadline.
        for t in pending:
            context.outcomes[t.record] = {
                n: (False, "not run in time") for n in t.checks
            }
        if in_flight:
            # Stop every active worker UID cleanly so no candidate process outlives the deadline.
            active_uids = {uid for _, (uid, _) in in_flight.values() if uid is not None}
            for fut in list(in_flight):
                fut.cancel()
            if os.geteuid() == 0:
                for uid in active_uids:
                    R.kill_user(uid)
            for fut, (t, _) in in_flight.items():
                if t.record in context.outcomes:
                    continue
                if fut.cancelled():
                    context.outcomes[t.record] = {
                        n: (False, "not run in time") for n in t.checks
                    }
                else:
                    context.outcomes[t.record] = fut.result()
    finally:
        pool.shutdown(wait=True, cancel_futures=True)
        if os.geteuid() == 0:
            for uid, _ in slots:
                if uid is not None:
                    R.kill_user(uid)
                    R.clean_user_temp(uid)
    fam = family_scores(context.tests, context.outcomes)
    passed = sum(p for p, _ in fam.values())
    total = sum(n for _, n in fam.values())
    checks = sum(len(t.checks) for t in context.tests)
    checks_passed = sum(ok for o in context.outcomes.values() for ok, _ in o.values())
    metrics = {
        "tests": float(total),
        "tests_passed": float(passed),
        "checks": float(checks),
        "checks_passed": float(checks_passed),
    }
    metrics |= {f"family {f}": p / n for f, (p, n) in fam.items() if n}
    return CheckResult(
        "recorded_runs",
        "passed" if passed == total else "failed",
        f"{passed} of {total} recorded runs pass",
        metrics,
    )
