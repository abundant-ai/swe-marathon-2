"""Execute registered verification checks and compute the final reward.

    raw_score = 0.8 * deterministic + 0.2 * cua
    reward    = max(0, 10 * raw_score - 9)

A failed build skips downstream checks and yields reward 0.
"""
from __future__ import annotations

from .checks.test_build import test_build
from .checks.test_cases import test_cases
from .checks.test_gui_rubric import test_gui_rubric
from .contracts import CheckResult, VerificationContext, VerificationResult

W_DETERMINISTIC = 0.8
W_UX = 0.2

CHECKS = (
    ("build", test_build, ()),
    ("cases", test_cases, ("build",)),
    ("gui_rubric", test_gui_rubric, ("build",)),
)


def compute_reward(deterministic: float, cua: float) -> tuple[float, float]:
    """Compute (raw_score, ramped_reward) from [0, 1] deterministic and CUA scores."""
    raw_score = W_DETERMINISTIC * deterministic + W_UX * cua
    reward = max(0.0, min(1.0, round(10.0 * raw_score - 9.0, 14)))
    return raw_score, reward


def verify(context: VerificationContext) -> VerificationResult:
    """Run all registered checks respecting prerequisites and aggregate the reward."""
    results: dict[str, CheckResult] = {}
    for name, fn, requires in CHECKS:
        unmet = [r for r in requires if results[r].status != "passed"]
        results[name] = (
            CheckResult(name, "skipped", f"needs {', '.join(unmet)}")
            if unmet
            else fn(context)
        )
    det = float(results["cases"].metrics.get("deterministic", 0.0))
    ux = float(results["gui_rubric"].metrics.get("cua", 0.0))
    raw_score, reward = compute_reward(det, ux)
    metrics = {
        "reward": reward,
        "raw_score": raw_score,
        "deterministic": det,
        "cua": ux,
        **{k: v for k, v in results["cases"].metrics.items() if k.startswith("family/")},
    }
    return VerificationResult(
        all(r.status == "passed" for r in results.values()),
        tuple(results.values()),
        metrics,
    )
