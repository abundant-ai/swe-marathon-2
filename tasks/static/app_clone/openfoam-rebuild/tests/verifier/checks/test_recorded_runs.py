"""Each recorded OpenFOAM run, replayed with the submitted programs, gives the recorded result."""

from __future__ import annotations

import os
from concurrent.futures import ProcessPoolExecutor

from .. import normalise as N
from .. import recorded as R
from ..contracts import CheckResult, Test, VerificationContext

SLOWDOWN = (
    30  # a run may take thirty times as long as OpenFOAM's (stated in the instruction)
)
MIN_SECONDS = 10  # and at least ten seconds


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
    # Silence, exit zero and an untouched case are reproducible without implementing a program.
    # A matching diagnostic, a real file effect, or a nonzero-only contract can establish behaviour.
    effects = set()
    for name in ("stdout", "stderr"):
        if N.normalise(getattr(rec, name)):
            effects.add(name)
    effects.update(
        f"file {name}"
        for name, digest in rec.output.items()
        if digest and not digest.startswith("link:") and rec.input.get(name) != digest
    )
    if rec.removed or any(
        name not in rec.input
        or (
            isinstance(value, str)
            and value.startswith("link:")
            and rec.input[name] != value
        )
        for name, value in rec.output.items()
        if value is not None
    ):
        effects.add("files")
    if rec.exit and not effects.intersection(test.checks):
        effects.add("exit")
    if not any(res[name].ok for name in effects.intersection(test.checks)):
        return {
            name: (False, "no recorded behaviour reproduced") for name in test.checks
        }
    return {
        n: (res[n].ok, res[n].mismatches[0] if res[n].mismatches else "")
        for n in test.checks
    }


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
