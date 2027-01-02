"""Deterministic live A/B differential suite check for solidcraft-rebuild."""
from __future__ import annotations

import json

from ..contracts import CheckResult, VerificationContext
from ..grade import grade_all


def test_cases(context: VerificationContext) -> CheckResult:
    """Grade all deterministic multi-domain families live against stock SolidCraft gold."""
    summary = grade_all(context)
    det = float(summary["deterministic"])
    context.report["cases_summary"] = {
        "total_cases": summary["total_cases"],
        "deterministic": det,
        "family_scores": summary["family_scores"],
    }
    (context.output / "cases_report.json").write_text(
        json.dumps(summary, indent=1),
        encoding="utf-8",
    )
    metrics = {"deterministic": det, **summary["family_scores"]}
    return CheckResult(
        requirement="cases",
        status="passed" if det == 1.0 else "failed",
        explanation=f"deterministic={det:.4f} ({summary['total_cases']} cases across {len(summary['family_scores'])} families)",
        metrics=metrics,
    )
