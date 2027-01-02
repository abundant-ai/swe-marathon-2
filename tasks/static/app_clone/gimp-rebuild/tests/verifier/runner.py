"""Registered verification check pipeline and reward aggregation for gimp-rebuild.

Reward formula:
    raw_score = 0.8 * deterministic + 0.2 * cua
    reward    = max(0.0, min(1.0, round(10.0 * raw_score - 9.0, 14)))

`deterministic` is the unweighted mean across all 12 deterministic capability families.
`cua` is the weighted desktop CUA rubric score (0.0 on display isolation violation).
A failed build skips dependent checks and yields 0.0 reward.
"""

from __future__ import annotations

import math
from collections.abc import Callable

from .checks.test_build import test_build
from .checks.test_cases import test_cases
from .checks.test_gui_rubric import test_gui_rubric
from .contracts import (
    CheckResult,
    EvaluationError,
    VerificationContext,
    VerificationResult,
)

W_DETERMINISTIC = 0.8
W_UX = 0.2

CHECKS = (
    ("build", test_build, ()),
    ("cases", test_cases, ("build",)),
    ("gui_rubric", test_gui_rubric, ("build",)),
)


def compute_reward(deterministic: float, cua: float) -> tuple[float, float]:
    """Compute (raw_score, reward) under the SWE-Marathon v2 top-10% ramp."""
    if not (math.isfinite(deterministic) and 0.0 <= deterministic <= 1.0):
        raise EvaluationError(f"invalid deterministic score: {deterministic!r}")
    if not (math.isfinite(cua) and 0.0 <= cua <= 1.0):
        raise EvaluationError(f"invalid CUA score: {cua!r}")
    raw_score = round(W_DETERMINISTIC * deterministic + W_UX * cua, 14)
    reward = max(0.0, min(1.0, round(10.0 * raw_score - 9.0, 14)))
    return raw_score, reward


def verify(
    context: VerificationContext,
    on_stage_complete: Callable[[str, dict[str, CheckResult]], None] | None = None,
) -> VerificationResult:
    """Execute registered checks in dependency order and aggregate scores."""
    results: dict[str, CheckResult] = {}
    for name, fn, requires in CHECKS:
        unmet = [r for r in requires if results[r].status != "passed"]
        results[name] = (
            CheckResult(name, "skipped", f"needs {', '.join(unmet)}")
            if unmet
            else fn(context)
        )
        if on_stage_complete is not None:
            on_stage_complete(name, dict(results))

    det = float(results["cases"].metrics.get("deterministic", 0.0))
    ux = float(results["gui_rubric"].metrics.get("cua", 0.0))
    raw_score, reward = compute_reward(det, ux)

    metrics: dict[str, float] = {
        "reward": reward,
        "raw_score": raw_score,
        "deterministic": det,
        "cua": ux,
        **{
            k: float(v)
            for k, v in results["cases"].metrics.items()
            if k.startswith("family/")
        },
    }
    overall_passed = all(r.status == "passed" for r in results.values())
    return VerificationResult(overall_passed, tuple(results.values()), metrics)
