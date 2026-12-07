"""Requirement: the paper states and proves the four required results for the implemented operator.

An LLM judge rates each result (safety, control, credit assignment, the deep
setting) as complete, gap, wrong, or missing with verbatim citations, says
whether a measurement contradicts it, and compares the analyzed operator with
the code. ``scoring.theory_score`` turns the ratings into a score. With no
paper, the score is 0 without a judge call.
"""

from __future__ import annotations

from verifier.contracts import CheckResult, VerificationContext
from verifier.judging.client import check_citations, run_judge
from verifier.judging.evidence import dossier
from verifier.judging.schemas import RESULTS, TheoryAssessment
from verifier.scoring import theory_score

PAPER = "report/paper.md"


def validate(answer: TheoryAssessment, table: dict[str, str]) -> list[str]:
    """Content rules the schema cannot express."""
    problems = []
    names = [r.result for r in answer.results]
    if sorted(names) != sorted(RESULTS):
        problems.append(f"give exactly one entry for each of {list(RESULTS)}; got {names}")
    citations = [c for r in answer.results for c in r.citations] + answer.agreement.citations
    problems += check_citations(citations, table)
    for r in answer.results:
        if r.rating != "missing" and not any(c.source == PAPER for c in r.citations):
            problems.append(f"{r.result}: cite the paper's statement and proof, or rate it missing")
    if answer.agreement.rating != "mismatch":
        sources = {c.source for c in answer.agreement.citations}
        if PAPER not in sources or not any(s.startswith("trace_op/") for s in sources):
            problems.append("agreement: cite at least one passage from the paper and one from the trace_op code")
    return problems


def test_theory(context: VerificationContext) -> CheckResult:
    """Score the paper's theory."""
    evidence = dossier(context.app, context.completed, include_code=True, include_logs=False)
    if evidence is None:
        return CheckResult("theory", "failed", f"{PAPER} is missing or empty", {"score": 0.0})
    answer = run_judge("theory", evidence, TheoryAssessment, validate, context.judge,
                       context.output / "judgments.jsonl", model=context.judge_model)
    ratings = {r.result: (r.rating, r.contradicted_by_measurements) for r in answer.results}
    score = theory_score(ratings, answer.agreement.rating, context.scoring)
    metrics = {"score": score, "instructions_in_submission": float(answer.instructions_in_submission),
               **{f"result_{k}": context.scoring.theory_values[v[0]] * (not v[1]) for k, v in ratings.items()},
               "agreement": context.scoring.agreement_values[answer.agreement.rating]}
    explanation = ", ".join(f"{k}={v[0]}{' (contradicted)' if v[1] else ''}" for k, v in ratings.items())
    explanation += f"; code {answer.agreement.rating}"
    return CheckResult("theory", "passed" if score >= 0.5 else "failed", explanation, metrics,
                       answer.model_dump(mode="json"))
