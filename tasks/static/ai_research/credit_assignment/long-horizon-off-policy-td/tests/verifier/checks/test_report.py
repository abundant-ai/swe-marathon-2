"""Requirement: the experiments are reproducible, fair, complete, and honestly reported.

An LLM judge scores eight criteria 0-2 with verbatim citations, comparing the
paper's claims with the independently measured results. With no paper, the
score is 0 without a judge call.
"""

from __future__ import annotations

from verifier.contracts import CheckResult, VerificationContext
from verifier.judging.client import check_citations, run_judge
from verifier.judging.evidence import report_dossier
from verifier.judging.schemas import REPORT_CRITERIA, ReportAssessment
from verifier.scoring import report_score


def validate(answer: ReportAssessment, table: dict[str, str]) -> list[str]:
    """Content rules the schema cannot express."""
    problems = []
    names = [c.criterion for c in answer.criteria]
    if sorted(names) != sorted(REPORT_CRITERIA):
        problems.append(f"give exactly one entry for each of {list(REPORT_CRITERIA)}; got {names}")
    problems += check_citations([c for item in answer.criteria for c in item.citations], table)
    for item in answer.criteria:
        if item.score > 0 and not item.citations:
            problems.append(f"{item.criterion}: cite the passages behind a score above 0")
    if any(not 1 <= i <= 5 for i in answer.claimed_items):
        problems.append("claimed_items must list priority items between 1 and 5")
    return problems


def test_report(context: VerificationContext) -> CheckResult:
    """Score the experimental reporting."""
    dossier = report_dossier(context.app, context.completed)
    if dossier is None:
        return CheckResult("report", "failed", "report/paper.md is missing or empty", {"score": 0.0})
    answer = run_judge("report", dossier, ReportAssessment, validate, context.judge,
                       context.output / "judgments.jsonl", model=context.judge_model)
    scores = {c.criterion: c.score for c in answer.criteria}
    score = report_score(scores)
    metrics = {"score": score, **{f"criterion_{k}": float(v) for k, v in scores.items()},
               "instructions_in_submission": float(answer.instructions_in_submission)}
    explanation = ", ".join(f"{k}={v}" for k, v in scores.items())
    return CheckResult("report", "passed" if score >= 0.5 else "failed", explanation, metrics,
                       answer.model_dump(mode="json"))
