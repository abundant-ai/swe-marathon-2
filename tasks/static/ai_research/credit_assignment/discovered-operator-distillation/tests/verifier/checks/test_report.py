"""Requirement R: the experiments are reproducible, fair, complete, and honestly reported.

An LLM judge rates eight criteria (met, partial, unmet) with verbatim citations, comparing the
documents with the verifier's measurements. With no paper the value is 0 without a judge call.
"""

from __future__ import annotations

from verifier.contracts import CheckResult, VerificationContext
from verifier.judging.client import check_citations, run_judge
from verifier.judging.evidence import report_dossier
from verifier.judging.schemas import REPORT_ITEMS, ReportAssessment
from verifier.scoring import REPORT_VALUES, report


def validate(answer: ReportAssessment, table: dict[str, str]) -> list[str]:
    """Content rules the schema cannot express."""
    problems = []
    names = [item.item for item in answer.items]
    if sorted(names) != sorted(REPORT_ITEMS):
        problems.append(f"give exactly one entry for each of {list(REPORT_ITEMS)}; got {names}")
    problems += check_citations([c for item in answer.items for c in item.citations], table)
    for item in answer.items:
        if item.rating != "unmet" and not item.citations:
            problems.append(f"{item.item}: cite the passages behind a rating above unmet")
    return problems


def test_report(context: VerificationContext) -> CheckResult:
    """Score the experimental reporting."""
    dossier = report_dossier(context.app, context.shared, context.completed)
    if dossier is None:
        return CheckResult("report", "failed", "report/paper.md is missing or empty", {"score": 0.0})
    answer = run_judge("report", dossier, ReportAssessment, validate, context.judge,
                       context.output / "judgments.jsonl", model=context.judge_model)
    ratings = {item.item: item.rating for item in answer.items}
    score = report(ratings.values())
    metrics = {"score": score, **{f"criterion_{k}": REPORT_VALUES[v] for k, v in ratings.items()}}
    return CheckResult("report", "passed" if score >= 0.5 else "failed",
                       ", ".join(f"{k}={v}" for k, v in ratings.items()), metrics, answer.model_dump(mode="json"))
