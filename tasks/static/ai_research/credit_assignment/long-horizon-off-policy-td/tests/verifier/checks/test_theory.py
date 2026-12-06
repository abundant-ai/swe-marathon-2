"""Requirement: the paper states and proves the four required results for the implemented algorithm.

An LLM judge (``theory_samples`` independent times, averaged) rates each result as complete, gap, wrong, or missing, with
verbatim citations, assesses the approximation bound, compares the analyzed
algorithm with the learner code, and says whether verified Lean claims
formalize each result. Python turns the ratings into a
score. With no paper, the score is 0 without a judge call.
"""

from __future__ import annotations

from verifier.contracts import CheckResult, VerificationContext
from verifier.judging.client import check_citations, run_judge
from verifier.judging.evidence import formal_summary, theory_dossier
from verifier.judging.schemas import THEOREMS, TheoryAssessment
from verifier.scoring import theorem_value, theory_score


def validate(answer: TheoryAssessment, table: dict[str, str], verified: tuple[str, ...] = ()) -> list[str]:
    """Content rules the schema cannot express."""
    problems = []
    for t in answer.theorems:
        unknown = [c for c in t.formal_claims if c not in verified]
        if unknown:
            problems.append(f"{t.theorem}: {unknown} are not verified claims; verified: {list(verified)}")
        if t.formal_support != "none" and not t.formal_claims:
            problems.append(f"{t.theorem}: name the verified claims behind formal_support")
        if t.formal_support == "full" and t.rating == "wrong":
            problems.append(f"{t.theorem}: a verified claim cannot fully support a result rated wrong; "
                            "revisit the rating or the formal support")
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
    _, verified = formal_summary(context.completed)
    samples = [_assess(context, dossier, verified) for _ in range(context.judge.theory_samples)]
    score = sum(sample["score"] for sample in samples) / len(samples)
    values = {t: sum(sample["values"][t] for sample in samples) / len(samples) for t in THEOREMS}
    bound_ok = sum(sample["bound_ok"] for sample in samples) / len(samples)
    flagged = float(any(sample["answer"].instructions_in_submission for sample in samples))
    metrics = {"score": score, **{f"theorem_{k}": v for k, v in values.items()}, "bound_ok": bound_ok,
               "instructions_in_submission": flagged, "samples": float(len(samples)),
               **{f"sample_{i + 1}_score": sample["score"] for i, sample in enumerate(samples)}}
    explanation = " | ".join(f"assessment {i + 1}: {sample['explanation']} (score {sample['score']:.3f})"
                             for i, sample in enumerate(samples))
    details = samples[0]["answer"].model_dump(mode="json")
    details["assessments"] = [sample["answer"].model_dump(mode="json") for sample in samples]
    return CheckResult("theory", "passed" if score >= 0.5 else "failed", explanation, metrics, details)


def _assess(context: VerificationContext, dossier, verified: tuple[str, ...]) -> dict:
    """One independent theory assessment and its score."""
    answer = run_judge("theory", dossier, TheoryAssessment, lambda a, t: validate(a, t, verified), context.judge,
                       context.output / "judgments.jsonl", model=context.judge_model)
    bound_ok = answer.bound.stated and answer.bound.constants_explicit and not answer.bound.vacuous
    lemma, full = context.scoring.formal_lemma_floor, context.scoring.formal_full_floor
    values = {t.theorem: theorem_value(t.rating, t.contradicted_by_measurements, t.theorem, bound_ok,
                                       t.formal_support, lemma, full) for t in answer.theorems}
    ratings = ", ".join(f"{t.theorem}={t.rating}{' (contradicted)' if t.contradicted_by_measurements else ''}"
                        f"{'' if t.formal_support == 'none' else ' +lean ' + t.formal_support}"
                        for t in answer.theorems)
    explanation = f"{ratings}; bound {'ok' if bound_ok else 'not acceptable'}; code {answer.agreement.rating}"
    return {"answer": answer, "values": values, "bound_ok": float(bound_ok), "explanation": explanation,
            "score": theory_score(values, answer.agreement.rating)}
