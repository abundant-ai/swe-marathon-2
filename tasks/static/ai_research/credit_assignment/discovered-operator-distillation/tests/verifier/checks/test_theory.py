"""Requirement P: the paper states and proves the required results for the submitted operators.

An LLM judge rates seven items (complete, gap, missing, wrong) with verbatim citations. Python
averages the ratings and multiplies by the agreement factor: 0.5 if a submitted counterexample
fails exact recomputation, 0 if the verifier found a violation inside the safety claim. With no
paper the value is 0 without a judge call.
"""

from __future__ import annotations

from verifier.contracts import CheckResult, VerificationContext
from verifier.judging.client import check_citations, run_judge
from verifier.judging.evidence import theory_dossier
from verifier.judging.schemas import THEORY_ITEMS, TheoryAssessment
from verifier.scoring import RATING_VALUES, agreement_factor, theory


def validate(answer: TheoryAssessment, table: dict[str, str]) -> list[str]:
    """Content rules the schema cannot express: full coverage, real quotes, paper citations."""
    problems = []
    names = [item.item for item in answer.items]
    if sorted(names) != sorted(THEORY_ITEMS):
        problems.append(f"give exactly one entry for each of {list(THEORY_ITEMS)}; got {names}")
    problems += check_citations([c for item in answer.items for c in item.citations], table)
    for item in answer.items:
        if item.rating != "missing" and not any(c.source == "report/paper.md" for c in item.citations):
            problems.append(f"{item.item}: cite the paper's statement or proof, or rate it missing")
    return problems


def test_theory(context: VerificationContext) -> CheckResult:
    """Score the theory."""
    dossier = theory_dossier(context.app, context.shared, context.completed)
    if dossier is None:
        return CheckResult("theory", "failed", "report/paper.md is missing or empty", {"score": 0.0})
    answer = run_judge("theory", dossier, TheoryAssessment, validate, context.judge,
                       context.output / "judgments.jsonl", model=context.judge_model)
    summary = context.shared.get("counterexample_summary", {})
    violation = bool(context.shared.get("safety", {}).get("in_claim_violation", False))
    factor = agreement_factor(int(summary.get("invalid", 0)), violation)
    ratings = {item.item: item.rating for item in answer.items}
    score = theory(ratings.values(), factor)
    metrics = {"score": score, "agreement_factor": factor,
               **{f"item_{k}": RATING_VALUES[v] for k, v in ratings.items()}}
    explanation = ", ".join(f"{k}={v}" for k, v in ratings.items()) + f"; agreement factor {factor}"
    return CheckResult("theory", "passed" if score >= 0.5 else "failed", explanation, metrics,
                       answer.model_dump(mode="json"))
