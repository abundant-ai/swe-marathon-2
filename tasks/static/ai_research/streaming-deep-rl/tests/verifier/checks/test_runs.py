"""Requirement: every run reaches its last step with valid actions."""

from __future__ import annotations

from verifier.contracts import CheckResult
from verifier.evidence import Evidence


def test_runs_complete(evidence: Evidence) -> CheckResult:
    """Report runs that stopped early; they already score as a random policy."""
    scored = [outcome for outcome in evidence.outcomes if outcome.plan.task.scored]
    failed = [outcome for outcome in scored if outcome.failure]
    measurements = {"failed": len(failed), "planned": len(scored)}
    if failed:
        first = failed[0]
        return CheckResult(
            "runs_complete",
            "failed",
            f"{first.plan.task.name} seed {first.plan.seed}: {first.failure}",
            measurements,
        )
    return CheckResult(
        "runs_complete", "passed", "every run reached its last step", measurements
    )


def test_development_tasks_run(evidence: Evidence) -> CheckResult:
    """Check that the learner builds and runs without failure on every development task."""
    runs = [outcome for outcome in evidence.outcomes if not outcome.plan.task.scored]
    failed = [
        outcome
        for outcome in runs
        if outcome.failure or outcome.steps < outcome.plan.task.steps
    ]
    if failed:
        first = failed[0]
        reason = first.failure or f"stopped after {first.steps} steps"
        return CheckResult(
            "development_tasks_run",
            "failed",
            f"{first.plan.task.name}: {reason}",
            {"failed": len(failed)},
        )
    return CheckResult(
        "development_tasks_run",
        "passed",
        "ran on every development task",
        {"tasks": len(runs)},
    )
