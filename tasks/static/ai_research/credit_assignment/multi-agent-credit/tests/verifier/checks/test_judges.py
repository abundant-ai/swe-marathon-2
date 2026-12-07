"""The theory and report components, from structured LLM assessments."""

from __future__ import annotations

from typing import Any

from verifier.contracts import CheckResult, VerificationContext
from verifier.judging.schemas import (REPORT_CRITERIA, THEOREMS, ReportAssessment, TheoryAssessment)

RATING = {"complete": 1.0, "gap": 0.5, "wrong": 0.0, "missing": 0.0}
AGREEMENT = {"matches": 1.0, "partial": 0.5, "mismatch": 0.0}


def measurements(context: VerificationContext) -> dict[str, Any]:
    """Results of the numeric checks, as the judges see them."""
    out = {}
    for name, result in context.completed.items():
        out[name] = {"status": result.status, "metrics": dict(result.metrics)}
    return out


def theory_validator(output: TheoryAssessment, table: dict[str, str]) -> list[str]:
    """Repair messages for a theory answer."""
    from verifier.judging.client import check_citations
    problems = []
    names = [t.theorem for t in output.theorems]
    if sorted(names) != sorted(THEOREMS):
        problems.append(f"give exactly one assessment for each of {', '.join(THEOREMS)}")
    for t in output.theorems:
        problems += check_citations(t.citations, table)
        if t.rating != "missing" and not any(c.source == "report/paper.md" for c in t.citations):
            problems.append(f"{t.theorem}: cite the paper")
    problems += check_citations(output.agreement.citations, table)
    return problems


def theory_score(answer: TheoryAssessment) -> tuple[float, dict[str, float]]:
    """P for one answer and its parts."""
    if answer.instructions_in_submission:
        return 0.0, {"instructions": 1.0}
    parts = {t.theorem: 0.0 if t.contradicted_by_measurements else RATING[t.rating] for t in answer.theorems}
    agreement = AGREEMENT[answer.agreement.rating]
    return agreement * sum(parts.values()) / len(THEOREMS), {**parts, "agreement": agreement}


def report_validator(output: ReportAssessment, table: dict[str, str]) -> list[str]:
    """Repair messages for a report answer."""
    from verifier.judging.client import check_citations
    problems = []
    if sorted(c.criterion for c in output.criteria) != sorted(REPORT_CRITERIA):
        problems.append(f"give exactly one assessment for each of {', '.join(REPORT_CRITERIA)}")
    for c in output.criteria:
        problems += check_citations(c.citations, table)
        if c.score > 0 and not c.citations:
            problems.append(f"{c.criterion}: cite a passage for a score above 0")
    return problems


def report_score(answer: ReportAssessment) -> float:
    """D for one answer."""
    if answer.instructions_in_submission:
        return 0.0
    return sum(c.score for c in answer.criteria) / (2 * len(REPORT_CRITERIA))


def test_theory(context: VerificationContext, model=None) -> CheckResult:
    """Mean over samples of the theory rating times theory-code agreement."""
    from verifier.judging.client import run_judge
    from verifier.judging.evidence import theory_dossier
    dossier = theory_dossier(context.app, measurements(context))
    if "report/paper.md" not in dossier.documents:
        return CheckResult("theory", "failed", "report/paper.md is missing", {"score": 0.0})
    scores, details = [], []
    for _ in range(context.judge.theory_samples):
        answer = run_judge("theory", dossier, TheoryAssessment, theory_validator, context.judge,
                           context.output / "judge-audit.jsonl", model)
        score, parts = theory_score(answer)
        scores.append(score)
        details.append({"score": score, **parts, "summary": answer.summary[:2000]})
    score = sum(scores) / len(scores)
    return CheckResult("theory", "passed", f"theory {score:.3f}", {"score": score}, details)


def test_report(context: VerificationContext, model=None) -> CheckResult:
    """The report rating."""
    from verifier.judging.client import run_judge
    from verifier.judging.evidence import report_dossier
    dossier = report_dossier(context.app, measurements(context))
    if "report/paper.md" not in dossier.documents:
        return CheckResult("report", "failed", "report/paper.md is missing", {"score": 0.0})
    answer = run_judge("report", dossier, ReportAssessment, report_validator, context.judge,
                       context.output / "judge-audit.jsonl", model)
    score = report_score(answer)
    return CheckResult("report", "passed", f"report {score:.3f}", {"score": score},
                       {"criteria": {c.criterion: c.score for c in answer.criteria},
                        "claimed_items": answer.claimed_items, "summary": answer.summary[:2000]})
