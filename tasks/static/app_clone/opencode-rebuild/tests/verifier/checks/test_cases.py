"""Deterministic 16-family case grading check for opencode-rebuild."""
from __future__ import annotations

import json

from ..contracts import CheckResult, VerificationContext
from ..grade import grade_all_cases


def test_cases(context: VerificationContext) -> CheckResult:
    """Run strict 2-phase live A/B deterministic grading across all 16 OpenCode families.

    Args:
        context: VerificationContext with /data/cases/cases.json, /opt/gold/bin/opencode,
            and /app/rebuild/bin/opencode.

    Returns:
        CheckResult containing deterministic score and per-family metrics.
    """
    deterministic, family_metrics, report = grade_all_cases(
        cases_path=context.data / "cases" / "cases.json",
        gold_bin=context.gold / "bin" / "opencode",
        sub_bin=context.app / "bin" / "opencode",
        run_dir=context.run,
        uid=context.uid,
        workers=context.workers,
        grade_timeout=context.grade_timeout,
    )
    context.report["cases"] = report
    (context.output / "cases_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    explanation = (
        f"deterministic={deterministic:.4f} over {report['total_cases']} cases / "
        f"{len(family_metrics)} families (gold unstable={report['unstable_components']}/{report['total_components']})"
    )
    return CheckResult(
        requirement="cases",
        status="passed" if deterministic > 0.0 else "failed",
        explanation=explanation,
        metrics={"deterministic": deterministic, **family_metrics},
    )
