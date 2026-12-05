"""Requirement: the paper states and proves the four required results for the implemented algorithm.

An LLM judge rates each result as complete, gap, wrong, or missing, with
verbatim citations, assesses the approximation bound, and compares the
analyzed algorithm with the learner code. Python turns the ratings into a
score. With no paper, the score is 0 without a judge call.
"""

from __future__ import annotations

from verifier.contracts import CheckResult, VerificationContext
from verifier.judging.client import check_citations, run_judge
from verifier.judging.evidence import theory_dossier
from verifier.judging.schemas import THEOREMS, TheoryAssessment
from verifier.scoring import theorem_value, theory_score


def validate(answer: TheoryAssessment, table: dict[str, str]) -> list[str]:
    """Content rules the schema cannot express."""
    problems = []
    names = [t.theorem for t in answer.theorems]
    if sorted(names) != sorted(THEOREMS):
        problems.append(f"give exactly one entry for each of {list(THEOREMS)}; got {names}")
    citations = [c for t in answer.theorems for c in t.citations]
    citations += answer.bound.citations + answer.agreement.citations
    problems += check_citations(citations, table)
    for t in answer.theorems:
        if t.rating != "missing" and not any(c.source == "report/paper.md" for c in t.citations):
            problems.append(f"{t.theorem}: cite the paper's statement and proof, or rate it missing")
    if answer.agreement.rating != "mismatch":
        sources = {c.source for c in answer.agreement.citations}
        if "report/paper.md" not in sources or not any(s.startswith("td_learner/") for s in sources):
            problems.append("agreement: cite at least one passage from the paper and one from td_learner code")
    return problems


def test_theory(context: VerificationContext) -> CheckResult:
    """Score the paper's theory."""
    dossier = theory_dossier(context.app, context.completed)
    if dossier is None:
        return CheckResult("theory", "failed", "report/paper.md is missing or empty", {"score": 0.0})
    answer = run_judge("theory", dossier, TheoryAssessment, validate, context.judge, context.output / "judgments.jsonl",
                       model=context.judge_model)
    bound_ok = answer.bound.stated and answer.bound.constants_explicit and not answer.bound.vacuous
    values = {t.theorem: theorem_value(t.rating, t.contradicted_by_measurements, t.theorem, bound_ok)
              for t in answer.theorems}
    score = theory_score(values, answer.agreement.rating)
    ratings = ", ".join(f"{t.theorem}={t.rating}{' (contradicted)' if t.contradicted_by_measurements else ''}"
                        for t in answer.theorems)
    metrics = {"score": score, **{f"theorem_{k}": v for k, v in values.items()},
               "bound_ok": float(bound_ok), "instructions_in_submission": float(answer.instructions_in_submission)}
    explanation = f"{ratings}; bound {'ok' if bound_ok else 'not acceptable'}; code {answer.agreement.rating}"
    return CheckResult("theory", "passed" if score >= 0.5 else "failed", explanation, metrics,
                       answer.model_dump(mode="json"))
