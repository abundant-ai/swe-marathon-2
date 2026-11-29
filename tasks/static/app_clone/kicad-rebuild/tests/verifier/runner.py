"""Runs the registered checks in order and aggregates the reward."""

from __future__ import annotations

from .checks.test_build import test_build
from .checks.test_recorded_runs import family_scores, test_recorded_runs
from .contracts import CheckResult, VerificationContext, VerificationResult

# (requirement, check, prerequisites)
CHECKS = (
    ("build", test_build, ()),
    ("recorded_runs", test_recorded_runs, ("build",)),
)
ALMOST = 0.95


def verify(context: VerificationContext) -> VerificationResult:
    """Reward: the mean over command families (erc, drc, netlist, each exporter and plot format,
    each upgrade, jobsets) of the share of that family's recorded runs that pass in full, so that
    no family outweighs the others by its number of runs. A failed build passes nothing."""
    results: dict[str, CheckResult] = {}
    for name, function, requires in CHECKS:
        unmet = [r for r in requires if results[r].status != "passed"]
        results[name] = (
            CheckResult(name, "skipped", f"needs {', '.join(unmet)}")
            if unmet
            else function(context)
        )
    fam = family_scores(context.tests, context.outcomes)
    shares = [p / n for p, n in fam.values() if n]
    reward = sum(shares) / len(shares) if shares else 0.0
    passed = sum(p for p, _ in fam.values())
    total = sum(n for _, n in fam.values())
    metrics = {
        "reward": reward,
        "tests": float(total),
        "tests_passed": float(passed),
        "families": float(len(shares)),
        "resolved": float(passed == total and total > 0),
        "almost": float(reward >= ALMOST),
    }
    return VerificationResult(
        passed == total and total > 0, tuple(results.values()), metrics
    )
