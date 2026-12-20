"""Runs the registered checks in order and aggregates the reward."""
from __future__ import annotations

from .checks.test_build import test_build
from .checks.test_library import test_library
from .checks.test_recorded_runs import family_scores, test_recorded_runs
from .contracts import CheckResult, VerificationContext, VerificationResult

# (requirement, check, prerequisites, applies). The library check runs when the C library is in
# scope; until it passes, the C API tests replay with no program and fail.
CHECKS = (
    ("build", test_build, (), lambda c: True),
    ("library", test_library, ("build",), lambda c: c.library),
    ("recorded_runs", test_recorded_runs, ("build",), lambda c: True),
)
ALMOST = 0.95


def verify(context: VerificationContext) -> VerificationResult:
    """Reward: the mean over the test families (proj, geod, cct, cs2cs, projinfo-crs,
    projinfo-ops, c-api-coordinates, c-api-objects, c-api-database, network) of the share of that
    family's checks that pass, so that no family outweighs the others by its number of runs. A
    failed build passes nothing."""
    results: dict[str, CheckResult] = {}
    for name, function, requires, applies in CHECKS:
        if not applies(context):
            continue
        unmet = [r for r in requires if results[r].status != "passed"]
        results[name] = (CheckResult(name, "skipped", f"needs {', '.join(unmet)}") if unmet
                         else function(context))
    fam = family_scores(context.tests, context.outcomes)
    shares = [p / n for p, n in fam.values() if n]
    reward = sum(shares) / len(shares) if shares else 0.0
    passed = sum(p for p, _ in fam.values())
    total = sum(n for _, n in fam.values())
    metrics = {"reward": reward, "checks": float(total), "checks_passed": float(passed),
               "families": float(len(shares)), "resolved": float(passed == total and total > 0),
               "almost": float(reward >= ALMOST)}
    return VerificationResult(passed == total and total > 0, tuple(results.values()), metrics)
