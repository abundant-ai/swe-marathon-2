"""Each recorded OpenFOAM run, replayed with the submitted programs, gives the recorded result."""

from __future__ import annotations

import os
from concurrent.futures import ProcessPoolExecutor

from .. import recorded as R
from ..contracts import CheckResult, EvaluationError, Test, VerificationContext

SLOWDOWN = (
    30  # a run may take thirty times as long as OpenFOAM's (stated in the instruction)
)
MIN_SECONDS = 10  # and at least ten seconds
GATES = ("exit", "files")  # what every check of a run also requires


def time_limit(test: Test) -> float:
    return max(SLOWDOWN * test.seconds, MIN_SECONDS)


def replay(
    test: Test, dataset: str, app: str, uid: int | None, gid: int | None, work: str
) -> dict[str, tuple[bool, str]]:
    """Score the kept checks for a run that demonstrates recorded behaviour.

    Args:
        test: Record identifier, kept checks and numeric tolerances.
        dataset: Trusted dataset root.
        app: Submission root containing the built programs.
        uid: Execution user, or None during local regression checks.
        gid: Execution group for that user.
        work: Parent for isolated case directories.

    Returns:
        Outcome and first mismatch per kept check. Infrastructure errors propagate.
    """
    rec = R.Record.load(
        os.path.join(dataset, test.record), os.path.join(dataset, "files")
    )
    # a missing content file is the dataset's fault: no reward, rather than failed checks
    for part in ("input", "output"):
        for rel, blob in rec.files(part).items():
            if not os.path.isfile(blob):
                raise EvaluationError(f"dataset incomplete: {test.record} {part} {rel}")
    env = {
        "PATH": f"{app}/bin:/usr/local/bin:/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "USER": "dev",
        "LOGNAME": "dev",
        "PMIX_MCA_psec": "none",
    }  # as in the candidate's environment (environment/Dockerfile)
    run = R.Run(
        rec,
        R.Limits(env=env, timeout=time_limit(test), uid=uid, gid=gid),
        work_root=work,
    )
    try:
        res = R.check(run, test.tolerances, test.masked)
    finally:
        run.close()
    # A check counts only if the run also exits and changes files as OpenFOAM did: the dataset
    # drops the exit and files checks a do-nothing program passes, not the requirement.
    gate = next((f"{n}: {res[n].mismatches[0]}" for n in GATES if not res[n].ok), None)
    out = {}
    for n in test.checks:
        if n not in res:
            out[n] = (False, "not produced")
        elif gate:
            out[n] = (False, gate)
        else:
            out[n] = (res[n].ok, res[n].mismatches[0] if res[n].mismatches else "")
    return out


def test_recorded_runs(context: VerificationContext) -> CheckResult:
    total = sum(len(t.checks) for t in context.tests)
    # longest first, so a long run does not start last; a parallel run gets the processors it uses
    order = sorted(context.tests, key=lambda t: -t.seconds)
    jobs = [
        (
            t.processes,
            replay,
            t,
            str(context.dataset),
            str(context.app),
            context.uid,
            context.gid,
            str(context.work),
        )
        for t in order
    ]
    with ProcessPoolExecutor(max_workers=context.workers) as pool:
        for i, out in R.run_packed(pool, jobs, context.workers):
            context.outcomes[order[i].record] = out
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
