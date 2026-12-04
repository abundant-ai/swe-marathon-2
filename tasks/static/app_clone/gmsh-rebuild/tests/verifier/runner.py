"""Runs the registered checks in order and aggregates the reward.

    raw_score = 0.8 * deterministic + 0.2 * cua
    reward = max(0, 10 * raw_score - 9)

deterministic: mean family share of the cases check (17 families, equal weight); cua: the weighted
GUI rubric score (PASS 1, PARTIAL 0.5, FAIL 0; 0 if the submission touched the desktop display).
A failed build passes no check and scores 0. A grader failure raises EvaluationError (no reward).
"""

from __future__ import annotations

from .checks.test_build import test_build
from .checks.test_cases import test_cases
from .checks.test_gui_rubric import test_gui_rubric
from .contracts import CheckResult, VerificationContext, VerificationResult

W_DETERMINISTIC, W_UX = 0.8, 0.2

# (requirement, check, prerequisites)
CHECKS = (
    ("build", test_build, ()),
    ("cases", test_cases, ("build",)),
    ("gui_rubric", test_gui_rubric, ("build",)),
)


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
    det = float(results["cases"].metrics.get("deterministic", 0.0))
    ux = float(results["gui_rubric"].metrics.get("cua", 0.0))
    raw_score = W_DETERMINISTIC * det + W_UX * ux
    reward = max(0.0, min(1.0, round(10.0 * raw_score - 9.0, 14)))
    metrics = {
        "reward": reward,
        "raw_score": raw_score,
        "deterministic": det,
        "cua": ux,
        **{
            k: v for k, v in results["cases"].metrics.items() if k.startswith("family/")
        },
    }
    return VerificationResult(
        all(r.status == "passed" for r in results.values()),
        tuple(results.values()),
        metrics,
    )
