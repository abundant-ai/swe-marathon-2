"""Runs the registered checks in order and aggregates the reward."""

from __future__ import annotations

from .checks.test_build import test_build
from .checks.test_recorded_runs import test_recorded_runs
from .checks.test_stdin import STDIN_CHECK_COUNT, test_stdin
from .contracts import CheckResult, VerificationContext, VerificationResult

# (requirement, check, prerequisites)
CHECKS = (
    ("build", test_build, ()),
    ("recorded_runs", test_recorded_runs, ("build",)),
    ("stdin", test_stdin, ("build",)),
)
ALMOST = 0.95


def verify(context: VerificationContext) -> VerificationResult:
    """Run the checks and apply the linear reward ramp to their aggregate.

    Args:
        context: Submission, test inputs, and working directories for this run.

    Returns:
        Check outcomes, the unscaled task score, and the final reward.
    """
    results: dict[str, CheckResult] = {}
    for name, function, requires in CHECKS:
        unmet = [r for r in requires if results[r].status != "passed"]
        results[name] = (
            CheckResult(name, "skipped", f"needs {', '.join(unmet)}")
            if unmet
            else function(context)
        )
    has_stdin = "stdin" in results
    total = sum(len(t.checks) for t in context.tests) + (
        STDIN_CHECK_COUNT if has_stdin else 0
    )
    passed = results["recorded_runs"].metrics.get("checks_passed", 0.0) + (
        results["stdin"].metrics.get("checks_passed", 0.0) if has_stdin else 0.0
    )
    raw_score = passed / total if total else 0.0
    metrics = {
        "raw_score": raw_score,
        "reward": max(0.0, min(1.0, round(10.0 * raw_score - 9.0, 14))),
        "checks": float(total),
        "checks_passed": float(passed),
        "resolved": float(raw_score == 1.0),
        "almost": float(raw_score >= ALMOST),
    }
    return VerificationResult(raw_score == 1.0, tuple(results.values()), metrics)
