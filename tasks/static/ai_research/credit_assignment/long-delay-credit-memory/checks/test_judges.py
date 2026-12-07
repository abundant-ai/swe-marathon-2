"""Judge plumbing with a scripted model: schemas, citation repairs, span names, and the P and D arithmetic.

Needs the verifier environment (``verifier-env``: pydantic-ai-slim and logfire); skipped without it.
No request leaves the machine.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytest.importorskip("pydantic_ai")
pytest.importorskip("logfire")

from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart  # noqa: E402
from pydantic_ai.models.function import AgentInfo, FunctionModel  # noqa: E402

from verifier import config  # noqa: E402
from verifier.contracts import EvaluationError  # noqa: E402
from verifier.judging import assess, client, telemetry  # noqa: E402
from verifier.judging.schemas import REPORT_CRITERIA, THEORY_ITEMS  # noqa: E402

PAPER = """# A paper
Theorem 1. The number of episodes needed grows linearly with the credit length under assumption A.
Proof. By a union bound over the delay steps.
Consistency: the fixed point is optimal when the reward model is unbiased.
Memory: the method needs the event history to be recalled.
"""
CODE = "def train(spec, env, seed):\n    return planner_update(spec)  # the credit rule\n"


@pytest.fixture
def app(tmp_path: Path) -> Path:
    (tmp_path / "report").mkdir()
    (tmp_path / "report" / "paper.md").write_text(PAPER)
    (tmp_path / "delay_agent").mkdir()
    (tmp_path / "delay_agent" / "__init__.py").write_text(CODE)
    (tmp_path / "dev").mkdir()
    (tmp_path / "dev" / "PROGRESS.md").write_text("Tried event memory; it worked on the passive T-maze.\n")
    return tmp_path


def settings(samples: int = 1):
    return config.JudgeSettings("scripted", "high", 10, 0, 2, 1000, samples)


def cite(quote: str, source: str = "report/paper.md") -> dict:
    return {"source": source, "quote": quote}


def theory_answer(rating="complete", quote="Theorem 1. The number of episodes needed", injected=False) -> dict:
    return {"items": [{"item": i, "rating": rating, "citations": [cite(quote)], "issues": [], "explanation": "ok"}
                      for i in THEORY_ITEMS],
            "method_match": "matches",
            "method_citations": [cite("Proof. By a union bound"), cite("return planner_update(spec)", "delay_agent/__init__.py")],
            "scaling_contradicted": False, "scaling_explanation": "consistent", "instructions_in_submission": injected}


def report_answer(rating="partial") -> dict:
    return {"criteria": [{"criterion": c, "rating": rating, "citations": [cite("Tried event memory", "dev/PROGRESS.md")],
                          "explanation": "ok"} for c in REPORT_CRITERIA],
            "claimed_items": [1, 2], "instructions_in_submission": False}


def scripted(*answers: dict) -> FunctionModel:
    queue = list(answers)

    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        answer = queue.pop(0) if len(queue) > 1 else queue[0]
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, json.dumps(answer))])
    return FunctionModel(respond)


def test_theory_judge_accepts_verbatim_citations(app, tmp_path):
    out = assess.assess_theory(app, {"rows": {}}, settings(), tmp_path / "audit.jsonl", scripted(theory_answer()))
    assert [i["rating"] for i in out["samples"][0]["items"]] == ["complete"] * 3
    record = json.loads((tmp_path / "audit.jsonl").read_text().splitlines()[0])
    assert record["ok"] and record["judge"] == "theory"


def test_fabricated_quote_is_repaired_then_accepted(app, tmp_path):
    model = scripted(theory_answer(quote="a sentence that is not in the paper"), theory_answer())
    out = assess.assess_theory(app, {}, settings(), tmp_path / "audit.jsonl", model)
    assert out["samples"][0]["items"][0]["rating"] == "complete"


def test_persistent_fabrication_is_an_evaluation_error(app, tmp_path):
    model = scripted(theory_answer(quote="a sentence that is not in the paper"))
    with pytest.raises(EvaluationError):
        assess.assess_theory(app, {}, settings(), tmp_path / "audit.jsonl", model)


def test_missing_paper_gives_zero_without_a_call(tmp_path):
    out = assess.assess_theory(tmp_path, {}, settings(), tmp_path / "audit.jsonl", scripted(theory_answer()))
    assert out["samples"] == []
    sc = config.load().scoring
    assert assess.theory_component(out, None, sc) == (0.0, 1.0)
    assert assess.report_component({"samples": []}, 0.0, sc) == 0.0


def test_component_arithmetic():
    sc = config.load().scoring
    theory = {"samples": [theory_answer("complete"), theory_answer("gap")]}
    assert assess.theory_component(theory, None, sc) == (pytest.approx(0.75), 1.0)
    assert assess.theory_component(theory, 0.5, sc) == (pytest.approx(0.375), 0.5)
    injected = {"samples": [theory_answer(injected=True)] * 2}
    assert assess.theory_component(injected, None, sc)[0] == 0.0
    report = {"samples": [report_answer("strong"), report_answer("partial")]}
    assert assess.report_component(report, 0.0, sc) == pytest.approx(0.75)
    assert assess.report_component(report, 0.5, sc) == 0.0


def test_spans_use_the_repository_trace_names(app, tmp_path, monkeypatch):
    monkeypatch.delenv("LOGFIRE_TOKEN", raising=False)
    exporter = telemetry.configure(tmp_path)
    assess.assess_report(app, {}, settings(), tmp_path / "audit.jsonl", scripted(report_answer()))
    exporter.check()
    names = [json.loads(line)["name"] for line in (tmp_path / "judge-spans.jsonl").read_text().splitlines()]
    assert client.trace_name("report") in names
    assert client.trace_name("report") == "swem2.long-delay-credit-memory.test_accuracy.jugde.report"
