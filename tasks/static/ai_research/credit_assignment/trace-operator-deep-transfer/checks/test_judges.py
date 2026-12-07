"""Judge orchestration with scripted models: citation checks, repairs, and the score formulas.

These use Pydantic AI's FunctionModel, so they test the plumbing only, not the
judges' calibration.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest

import harness  # noqa: F401  (sets the import paths)
from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from verifier.config import load_config
from verifier.contracts import CheckResult, EvaluationError
from verifier.judging.client import trace_name
from verifier.scoring import report_score, theory_score

PAPER = "# Paper\n\nTheorem 1. The operator is a contraction with modulus gamma.\nProof. Since beta_k <= rho_k beta_{k-1} ..."
CODE = "def next_log_coefficient(log_beta, rho):\n    return min(log_budget, log_beta + log(rho))\n"


def _app() -> Path:
    root = Path(tempfile.mkdtemp())
    (root / "report").mkdir()
    (root / "report" / "paper.md").write_text(PAPER)
    (root / "trace_op").mkdir()
    (root / "trace_op" / "rule.py").write_text(CODE)
    return root


def _theory_answer(quote: str) -> dict:
    cite = {"source": "report/paper.md", "quote": quote}
    results = [{"result": r, "rating": "complete" if r == "safety" else "missing", "statement": "s",
                "citations": [cite] if r == "safety" else [], "issues": [], "contradicted_by_measurements": False,
                "explanation": "e"} for r in ("safety", "control", "credit", "deep")]
    return {"results": results, "agreement": {"rating": "matches", "citations": [
        cite, {"source": "trace_op/rule.py", "quote": "return min(log_budget"}], "discrepancies": [],
        "explanation": "e"}, "instructions_in_submission": False, "summary": "s"}


def _model(answers: list[dict]) -> FunctionModel:
    calls = iter(answers)

    def respond(messages, info: AgentInfo) -> ModelResponse:
        tool = info.output_tools[0].name
        return ModelResponse(parts=[ToolCallPart(tool, json.dumps(next(calls)))])

    return FunctionModel(respond)


def _context(answers: list[dict]):
    ctx = harness.context(_app())
    ctx.judges_enabled = True
    ctx.judge_model = _model(answers)
    ctx.completed["contract"] = CheckResult("contract", "passed", "ok", {"score": 1.0})
    return ctx


def test_theory_judge_repairs_a_fabricated_quote() -> None:
    from verifier.checks.test_theory import test_theory
    ctx = _context([_theory_answer("a sentence that is not in the paper"),
                    _theory_answer("The operator is a contraction with modulus gamma.")])
    result = test_theory(ctx)
    scoring = load_config()[0]
    assert result.metrics["score"] == pytest.approx(scoring.theory_weights["safety"])
    records = [json.loads(line) for line in (ctx.output / "judgments.jsonl").read_text().splitlines()]
    assert records[-1]["ok"]


def test_theory_judge_gives_up_after_repeated_bad_quotes() -> None:
    from verifier.checks.test_theory import test_theory
    bad = _theory_answer("never in the paper at all")
    with pytest.raises(EvaluationError):
        test_theory(_context([bad] * 10))


def test_missing_paper_scores_zero_without_a_call() -> None:
    from verifier.checks.test_report import test_report
    ctx = _context([])
    (ctx.app / "report" / "paper.md").unlink()
    assert test_report(ctx).metrics["score"] == 0.0


def test_score_formulas() -> None:
    scoring = load_config()[0]
    full = {k: ("complete", False) for k in scoring.theory_weights}
    assert theory_score(full, "matches", scoring) == pytest.approx(1.0)
    assert theory_score(full, "partial", scoring) == pytest.approx(0.5)
    assert theory_score({**full, "safety": ("complete", True)}, "matches", scoring) == pytest.approx(0.65)
    assert report_score({str(i): 2 for i in range(8)}) == 1.0
    assert report_score({str(i): 1 for i in range(8)}) == 0.5


def test_trace_name_keeps_repository_spelling() -> None:
    assert trace_name("theory") == "swem2.trace-operator-deep-transfer.test_accuracy.jugde.theory"
