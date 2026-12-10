"""Requirements: the learner compiles for every task shape and meets the size and cost limits."""

from __future__ import annotations

from verifier.contracts import CheckResult
from verifier.evidence import Evidence


def test_builds_for_every_task(evidence: Evidence) -> CheckResult:
    """Check that every planned run's learner was exported to programs."""
    failures = evidence.build_failures
    if failures:
        first = next(iter(failures.values()))
        return CheckResult(
            "builds_for_every_task",
            "failed",
            first,
            {"failed": len(failures), "planned": len(evidence.plans)},
        )
    return CheckResult(
        "builds_for_every_task",
        "passed",
        "compiled for every run",
        {"planned": len(evidence.plans)},
    )


def test_size_limits(evidence: Evidence) -> CheckResult:
    """Check the parameter, state, constant, operation and cost limits and that the state layout is fixed."""
    problems = sorted(
        {problem for outcome in evidence.outcomes for problem in outcome.limit_problems}
    )
    if problems:
        return CheckResult(
            "size_limits",
            "failed",
            "; ".join(problems[:5]),
            {"problems": len(problems)},
        )
    return CheckResult(
        "size_limits",
        "passed",
        "within the parameter, state, constant, operation and cost limits",
    )
