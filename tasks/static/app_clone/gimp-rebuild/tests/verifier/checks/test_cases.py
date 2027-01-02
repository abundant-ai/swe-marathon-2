"""Deterministic 12-family live-gold grading check for gimp-rebuild."""

from __future__ import annotations

import json

from ..contracts import CheckResult, VerificationContext
from ..grade import grade_all_cases


def test_cases(context: VerificationContext) -> CheckResult:
    """Run all 12 deterministic GIMP families live against gold GIMP 3.0.8."""
    deterministic, family_metrics, report = grade_all_cases(context)
    context.report["cases"] = report
    (context.output / "cases_report.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8"
    )
    passed_cases = report["passed_cases"]
    total_cases = report["total_cases"]
    worst = sorted(family_metrics.items(), key=lambda kv: kv[1])[:3]
    worst_str = ", ".join(f"{k.removeprefix('family/')}={v:.3f}" for k, v in worst)
    explanation = (
        f"mean family share {deterministic:.4f} ({passed_cases}/{total_cases} cases across "
        f"{len(family_metrics)} families; lowest: {worst_str})"
    )
    return CheckResult(
        requirement="cases",
        status="passed" if deterministic == 1.0 else "failed",
        explanation=explanation,
        metrics={
            "deterministic": deterministic,
            "cases_passed": float(passed_cases),
            "cases_total": float(total_cases),
            **family_metrics,
        },
    )
