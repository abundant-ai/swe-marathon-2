"""Orchestrates build, deterministic GIS suite, and CUA GUI stages and computes final reward."""

from __future__ import annotations

import math

from .checks.test_build import test_build
from .checks.test_cua import test_cua
from .checks.test_deterministic import test_deterministic
from .contracts import CheckResult, EvaluationError, VerificationContext, VerificationResult

W_DETERMINISTIC = 0.8
W_CUA = 0.2

# (stage name, callable, prerequisites)
CHECKS = (
    ("build", test_build, ()),
    ("deterministic", test_deterministic, ("build",)),
    ("cua", test_cua, ("build",)),
)


def compute_reward(raw_score: float) -> float:
    """Linear ramp on [0.9, 1.0] clamped to [0.0, 1.0]."""
    if not math.isfinite(raw_score):
        raise EvaluationError(f"non-finite raw_score: {raw_score!r}")
    return max(0.0, min(1.0, round(10.0 * raw_score - 9.0, 14)))


def verify(context: VerificationContext) -> VerificationResult:
    """Run all stages in order and aggregate deterministic + CUA metrics into the final reward."""
    results: dict[str, CheckResult] = {}
    for name, fn, requires in CHECKS:
        unmet = [r for r in requires if results[r].status != "passed"]
        if unmet:
            results[name] = CheckResult(name, "skipped", f"needs {', '.join(unmet)}")
        else:
            results[name] = fn(context)

    build_ok = results["build"].status == "passed"
    det_res = results["deterministic"]
    cua_res = results["cua"]

    if not build_ok:
        det_score = 0.0
        cua_score = 0.0 if context.run_cua else None
        raw_score = 0.0
    else:
        det_score = float(det_res.metrics.get("deterministic", 0.0))
        if context.run_cua:
            if context.cua_score is None:
                raise EvaluationError("CUA stage completed without setting cua_score")
            cua_score = float(context.cua_score)
            raw_score = W_DETERMINISTIC * det_score + W_CUA * cua_score
        else:
            cua_score = None
            raw_score = det_score

    reward = compute_reward(raw_score)
    metrics: dict[str, float] = {
        "raw_score": raw_score,
        "deterministic": det_score,
        "reward": reward,
    }
    if cua_score is not None:
        metrics["cua"] = cua_score
    for fam, info in sorted(context.family_scores.items()):
        metrics[f"family/{fam}"] = float(info["share"])
    if "cases_total" in det_res.metrics:
        metrics["cases_total"] = float(det_res.metrics["cases_total"])
        metrics["cases_passed"] = float(det_res.metrics["cases_passed"])

    all_passed = (
        build_ok
        and det_res.status == "passed"
        and (cua_res.status == "passed" if context.run_cua else True)
    )
    return VerificationResult(
        passed=all_passed,
        checks=tuple(results.values()),
        metrics=metrics,
    )
