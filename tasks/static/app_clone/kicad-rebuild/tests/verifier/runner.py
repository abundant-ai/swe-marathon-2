"""Runs the registered checks in order and aggregates the reward."""

from __future__ import annotations

from .checks.test_build import test_build
from .checks.test_pdf_semantics import PDF_SEMANTICS_TESTS, test_pdf_semantics
from .checks.test_recorded_runs import family_scores, test_recorded_runs
from .checks.test_svg_alpha import SVG_ALPHA_TESTS, test_svg_alpha
from .contracts import CheckResult, VerificationContext, VerificationResult

# (requirement, check, prerequisites)
CHECKS = (
    ("build", test_build, ()),
    ("recorded_runs", test_recorded_runs, ("build",)),
    ("pdf_semantics", test_pdf_semantics, ("build",)),
    ("svg_alpha", test_svg_alpha, ("build",)),
)
EXTRA_TESTS = {
    "pdf_semantics": PDF_SEMANTICS_TESTS,
    "svg_alpha": SVG_ALPHA_TESTS,
}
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
    extra_tests = tuple(t for name, _, _ in CHECKS for t in EXTRA_TESTS.get(name, ()))
    fam = family_scores((*context.tests, *extra_tests), context.outcomes)
    shares = [p / n for p, n in fam.values() if n]
    raw_score = sum(shares) / len(shares) if shares else 0.0
    passed = sum(p for p, _ in fam.values())
    total = sum(n for _, n in fam.values())
    metrics = {
        "raw_score": raw_score,
        "reward": max(0.0, min(1.0, round(10.0 * raw_score - 9.0, 14))),
        **{f"family/{f}": p / n for f, (p, n) in fam.items() if n},
        "tests": float(total),
        "tests_passed": float(passed),
        "families": float(len(shares)),
        "resolved": float(passed == total and total > 0),
        "almost": float(raw_score >= ALMOST),
    }
    return VerificationResult(
        passed == total and total > 0, tuple(results.values()), metrics
    )
