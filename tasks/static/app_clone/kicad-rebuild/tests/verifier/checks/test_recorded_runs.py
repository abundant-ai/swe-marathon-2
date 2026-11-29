"""Each recorded kicad-cli run, replayed with the submitted program, gives the recorded result."""

from __future__ import annotations

import os
from concurrent.futures import ProcessPoolExecutor, as_completed

from .. import recorded as R
from ..contracts import CheckResult, EvaluationError, Test, VerificationContext

SLOWDOWN = 30  # time allowed, as a multiple of KiCad's recorded run time
MIN_SECONDS = 10


def time_limit(test: Test) -> float:
    return max(SLOWDOWN * test.seconds, MIN_SECONDS)


def replay(test: Test, dataset: str, app: str, uid: int, gid: int, work: str):
    """{check: (passed, message)} for the checks of one test that count."""
    rec = R.Record.load(
        os.path.join(dataset, test.record), os.path.join(dataset, "files")
    )
    env = {
        "PATH": f"{app}/bin:/usr/local/bin:/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "USER": "dev",
        "LOGNAME": "dev",
    }
    run = R.Run(
        rec,
        R.Limits(env=env, timeout=time_limit(test), uid=uid, gid=gid),
        work_root=work,
        program=f"{app}/bin/kicad-cli",
    )
    try:
        res = R.check(run)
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


def test_recorded_runs(context: VerificationContext) -> CheckResult:
    order = sorted(context.tests, key=lambda t: -t.seconds)  # long runs first
    with ProcessPoolExecutor(max_workers=context.workers) as pool:
        futures = {
            pool.submit(
                replay,
                t,
                str(context.dataset),
                str(context.app),
                context.uid,
                context.gid,
                str(context.work),
            ): t
            for t in order
        }
        for f in as_completed(futures):
            context.outcomes[futures[f].record] = f.result()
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
