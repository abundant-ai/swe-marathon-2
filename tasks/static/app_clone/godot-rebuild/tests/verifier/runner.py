"""Orchestrate registered checks and compute the final ramped reward.

    raw_score = 0.8 * deterministic + 0.2 * cua
    reward    = max(0.0, min(1.0, round(10.0 * raw_score - 9.0, 14)))
"""
from __future__ import annotations

import json
import math
import time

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
    """Return (raw_score, ramped_reward) under the SWE-Marathon v2 top-10% ramp."""
    if not (math.isfinite(deterministic) and 0.0 <= deterministic <= 1.0):
        raise EvaluationError(f"invalid deterministic score: {deterministic!r}")
    if not (math.isfinite(cua) and 0.0 <= cua <= 1.0):
        raise EvaluationError(f"invalid CUA score: {cua!r}")
    raw_score = W_DETERMINISTIC * deterministic + W_UX * cua
    reward = max(0.0, min(1.0, round(10.0 * raw_score - 9.0, 14)))
    return raw_score, reward


def _persist_stage_progress(context: VerificationContext, results: dict[str, CheckResult]) -> None:
    """Persist per-stage completion state so outer interrupts retain prior stage diagnostics."""
    stages = {
        k: {
            "status": r.status,
            "explanation": r.explanation,
            "metrics": dict(r.metrics),
        }
        for k, r in results.items()
    }
    context.report["stages"] = stages
    try:
        context.output.mkdir(parents=True, exist_ok=True)
        tmp = context.output / ".stage_progress.tmp"
        tmp.write_text(json.dumps({"stages": stages}, indent=1))
        tmp.replace(context.output / "stage_progress.json")
    except OSError:
        pass


def verify(context: VerificationContext) -> VerificationResult:
    """Run all registered checks with prerequisite enforcement and aggregate the reward."""
    results: dict[str, CheckResult] = {}
    for name, fn, requires in CHECKS:
        unmet = [r for r in requires if results[r].status != "passed"]
        if unmet:
            results[name] = CheckResult(name, "skipped", f"needs {', '.join(unmet)}")
        else:
            if context.overall_deadline is not None and time.monotonic() >= context.overall_deadline:
                raise EvaluationError(f"verifier overall deadline exceeded before stage {name!r}")
            results[name] = fn(context)
        _persist_stage_progress(context, results)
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
