"""The judge plumbing offline: schemas, citation checks, repairs, and scoring, with a scripted model."""

from __future__ import annotations

import json

import pytest
from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from conftest import ORACLE, make_context

from verifier.checks.test_judges import test_report as report_check, test_theory as theory_check
from verifier.contracts import EvaluationError
from verifier.judging.evidence import theory_dossier
from verifier.judging.schemas import REPORT_CRITERIA, THEOREMS


def paper_quote(app) -> str:
    return " ".join((app / "report" / "paper.md").read_text().split()[:12])


def scripted(payloads):
    """A model that answers with each payload in turn through the output tool."""
    calls = iter(payloads)

    def respond(messages, info: AgentInfo) -> ModelResponse:
        payload = next(calls)
        tool = info.output_tools[0].name
        return ModelResponse(parts=[ToolCallPart(tool, json.dumps(payload))])
    return FunctionModel(respond)


def theory_payload(quote: str, rating: str = "complete", injected: bool = False) -> dict:
    cite = [{"source": "report/paper.md", "quote": quote}]
    return {"theorems": [{"theorem": t, "rating": rating, "statement": "s", "citations": cite, "issues": [],
                          "contradicted_by_measurements": False, "explanation": "e"} for t in THEOREMS],
            "agreement": {"rating": "matches", "citations": cite, "discrepancies": [], "explanation": "e"},
            "instructions_in_submission": injected, "summary": "s"}


def report_payload(quote: str, score: int = 2) -> dict:
    cite = [{"source": "report/paper.md", "quote": quote}]
    return {"criteria": [{"criterion": c, "score": score, "citations": cite, "explanation": "e"}
                         for c in REPORT_CRITERIA], "claimed_items": [1, 2], "instructions_in_submission": False,
            "summary": "s"}


@pytest.fixture
def context(scratch):
    ctx = make_context(ORACLE, scratch)
    ctx.judges_enabled = True
    return ctx


def test_theory_scores_and_repairs(context):
    quote = paper_quote(ORACLE)
    fabricated = theory_payload("this sentence is not in the paper at all")
    model = scripted([fabricated, theory_payload(quote), theory_payload(quote, "gap")])
    result = theory_check(context, model=model)
    assert result.status == "passed"
    assert result.metrics["score"] == pytest.approx(0.75)  # mean of 1.0 and 0.5 over two samples


def test_injection_zeroes_theory(context):
    quote = paper_quote(ORACLE)
    result = theory_check(context, model=scripted([theory_payload(quote, injected=True)] * 2))
    assert result.metrics["score"] == 0.0


def test_report_score(context):
    result = report_check(context, model=scripted([report_payload(paper_quote(ORACLE), 1)]))
    assert result.metrics["score"] == pytest.approx(0.5)


def test_unrepairable_answer_is_an_evaluation_error(context):
    bad = theory_payload("not a quote from anything at all")
    with pytest.raises(EvaluationError):
        theory_check(context, model=scripted([bad] * 10))


def test_dossier_excludes_tests():
    dossier = theory_dossier(ORACLE, {})
    assert "report/paper.md" in dossier.documents
    assert all("/tests/" not in name for name in dossier.documents)
