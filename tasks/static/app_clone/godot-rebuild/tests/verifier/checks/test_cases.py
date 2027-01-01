"""Deterministic live-differential case check."""
from __future__ import annotations

from ..contracts import CheckResult, VerificationContext
from ..grade import run_all_cases


def test_cases(context: VerificationContext) -> CheckResult:
    summary = run_all_cases(
        gold_bin=context.gold / "bin/godot",
        sub_bin=context.app / "bin/godot",
        data=context.data,
        run_root=context.run,
        uid=context.uid,
        workers=context.workers,
        deadline_s=context.grade_timeout,
        overall_deadline=context.overall_deadline,
    )
    context.report["cases"] = {k: v for k, v in summary.items() if k != "cases"}
    context.report["case_details"] = summary["cases"]
    det = float(summary["deterministic"])
    metrics = {
        "deterministic": det,
        **{f"family/{k}": float(v) for k, v in summary["families"].items()},
    }
    return CheckResult(
        requirement="cases",
        status="passed",
        explanation=f"deterministic={det:.4f} over {summary['graded_cases']}/{summary['total_cases']} cases in {len(summary['families'])} families",
        metrics=metrics,
    )
