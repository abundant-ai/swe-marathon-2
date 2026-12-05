"""Development checks for the judge plumbing, using scripted models instead of the provider.

These check schema handling, citation verification and repair, scoring,
evidence collection, traces, and failure paths. They are not calibration:
the golden-set calibration needs the real model (scripts/calibrate_judges.py).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "common"), str(ROOT / "tests"), str(ROOT / "checks")]

from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from verifier.checks.test_report import test_report as report_check
from verifier.checks.test_theory import test_theory as theory_check
from verifier.config import load_config
from verifier.contracts import (
    CheckResult,
    EvaluationError,
    VerificationContext,
)
from verifier.judging.client import run_judge, trace_name
from verifier.judging.evidence import theory_dossier
from verifier.judging.schemas import (
    REPORT_CRITERIA,
    THEOREMS,
    TheoryAssessment,
)
from verifier.scoring import theorem_value, theory_score

SCORING, LIMITS, JUDGE = load_config()
PAPER = """# A learner

Theorem 1. The operator is a gamma-contraction in the max norm.
Proof. Each coefficient lies in [0, 1], so the operator is a contraction with modulus gamma.

Theorem 2. Under Robbins-Monro step sizes the weights converge, and
||Phi theta_inf - Q^pi||_mu <= (1 + gamma) / (1 - gamma) ||Phi theta_bar - Q^pi||_mu.
"""
CODE = "def update(theta, delta, trace, alpha):\n    return theta + alpha * delta * trace\n"


def make_app(root: Path, paper: str | None = PAPER) -> Path:
    app = root / "app"
    (app / "td_learner").mkdir(parents=True)
    (app / "td_learner" / "rule.py").write_text(CODE)
    (app / "report").mkdir()
    if paper is not None:
        (app / "report" / "paper.md").write_text(paper)
    (app / "experiments").mkdir()
    (app / "experiments" / "README.md").write_text("Run python run.py to reproduce table 1.\n")
    (app / "dev").mkdir()
    (app / "dev" / "PROGRESS.md").write_text("Tried clipping; it diverged on Baird.\n")
    return app


def theory_answer(quote: str = "Each coefficient lies in [0, 1]", support: dict | None = None) -> dict:
    cite = {"source": "report/paper.md", "quote": quote}
    code = {"source": "td_learner/rule.py", "quote": "return theta + alpha * delta * trace"}
    theorems = [{"theorem": t, "rating": "complete" if t == "tabular_convergence" else "gap", "statement": "s",
                 "citations": [cite], "issues": [], "formal_support": (support or {}).get(t, ("none", []))[0],
                 "formal_claims": (support or {}).get(t, ("none", []))[1],
                 "contradicted_by_measurements": False, "explanation": "e"}
                for t in THEOREMS]
    return {"theorems": theorems,
            "bound": {"stated": True, "constants_explicit": True, "vacuous": False, "constant_c": "(1+g)/(1-g)",
                      "epsilon": "0", "citations": [cite]},
            "agreement": {"rating": "matches", "citations": [cite, code], "discrepancies": [], "explanation": "e"},
            "instructions_in_submission": False, "summary": "s"}


def scripted(*answers: dict) -> tuple[FunctionModel, list[int]]:
    """A model that returns the given answers in turn through the output tool."""
    calls = [0]

    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        answer = answers[min(calls[0], len(answers) - 1)]
        calls[0] += 1
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, json.dumps(answer))])
    return FunctionModel(respond), calls


def context(app: Path, out: Path, model: FunctionModel | None, completed: dict | None = None) -> VerificationContext:
    out.mkdir(exist_ok=True)
    ctx = VerificationContext(app=app, library=ROOT / "common", worker=Path("w"), private=Path("p"), output=out,
                              scratch=out, sandbox_user=None, limits=LIMITS, scoring=SCORING, salt=0,
                              judge=JUDGE, judge_model=model)
    ctx.completed.update(completed or {})
    return ctx


LEAN_CLAIM = "theorem tabular_contraction : True := trivial\n"


def formal_result(verified: bool = True) -> CheckResult:
    claim = {"name": "Claims.tabular_contraction", "verified": verified,
             "reason": "" if verified else "uses sorryAx", "axioms": ["propext"],
             "statement": "∀ (M : CreditLab.MDP S A), ..."}
    return CheckResult("formal", "passed", "1 of 1 claims verified", {"verified": int(verified)},
                       {"status": "checked", "claims": [claim]})


def test_theory_score_from_valid_answer(tmp_path: Path) -> None:
    model, calls = scripted(theory_answer())
    result = theory_check(context(make_app(tmp_path), tmp_path / "out", model))
    assert calls[0] == 1
    expected = 0.20 * 1.0 + (0.35 + 0.25 + 0.20) * 0.4
    assert result.metrics["score"] == pytest.approx(expected)
    record = json.loads((tmp_path / "out" / "judgments.jsonl").read_text().splitlines()[0])
    assert record["ok"] and record["judge"] == "theory" and record["prompt_sha256"]
    assert record["evidence"]["documents"]["report/paper.md"]["truncated"] is False


def test_fabricated_quote_is_sent_back_for_repair(tmp_path: Path) -> None:
    model, calls = scripted(theory_answer("This sentence is not in the paper at all"), theory_answer())
    result = theory_check(context(make_app(tmp_path), tmp_path / "out", model))
    assert calls[0] == 2 and result.metrics["score"] > 0


def test_persistent_invalid_answers_are_an_evaluation_error(tmp_path: Path) -> None:
    model, _ = scripted(theory_answer("This sentence is not in the paper at all"))
    with pytest.raises(EvaluationError):
        theory_check(context(make_app(tmp_path), tmp_path / "out", model))
    record = json.loads((tmp_path / "out" / "judgments.jsonl").read_text().splitlines()[-1])
    assert record["ok"] is False


def test_missing_theorem_entry_is_repaired(tmp_path: Path) -> None:
    short = theory_answer()
    short["theorems"] = short["theorems"][:3]
    model, calls = scripted(short, theory_answer())
    theory_check(context(make_app(tmp_path), tmp_path / "out", model))
    assert calls[0] == 2


def test_missing_or_symlinked_paper_scores_zero_without_a_call(tmp_path: Path) -> None:
    model, calls = scripted(theory_answer())
    app = make_app(tmp_path, paper=None)
    assert theory_check(context(app, tmp_path / "out", model)).metrics["score"] == 0.0
    secret = tmp_path / "secret.md"
    secret.write_text(PAPER)
    (app / "report" / "paper.md").symlink_to(secret)
    assert theory_dossier(app, {}) is None
    assert report_check(context(app, tmp_path / "out", model)).metrics["score"] == 0.0
    assert calls[0] == 0


def test_report_score(tmp_path: Path) -> None:
    cite = {"source": "dev/PROGRESS.md", "quote": "Tried clipping; it diverged on Baird."}
    answer = {"criteria": [{"criterion": c, "score": 2 if c == "progress_log" else 0,
                            "citations": [cite] if c == "progress_log" else [], "explanation": "e"}
                           for c in REPORT_CRITERIA],
              "claimed_items": [1, 2], "instructions_in_submission": False, "summary": "s"}
    model, calls = scripted(answer)
    result = report_check(context(make_app(tmp_path), tmp_path / "out", model))
    assert calls[0] == 1 and result.metrics["score"] == pytest.approx(2 / 16)


def test_missing_credential_is_an_evaluation_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    dossier = theory_dossier(make_app(tmp_path), {})
    assert dossier is not None
    with pytest.raises(EvaluationError, match="OPENAI_API_KEY"):
        run_judge("theory", dossier, TheoryAssessment, lambda a, t: [], JUDGE, tmp_path / "audit.jsonl")


def test_formal_support_lifts_scores_and_is_validated(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    (app / "formal").mkdir()
    (app / "formal" / "Claims.lean").write_text(LEAN_CLAIM)
    done = {"formal": formal_result()}
    dossier = theory_dossier(app, done)
    assert dossier is not None
    names = [d.path for d in dossier.documents]
    assert "formal/Claims.lean" in names and "formal verification" in names
    support = {"credit_assignment": ("lemma", ["Claims.tabular_contraction"]),
               "control": ("full", ["Claims.tabular_contraction"])}
    bogus = {"control": ("full", ["Claims.not_a_claim"])}
    model, calls = scripted(theory_answer(support=bogus), theory_answer(support=support))
    result = theory_check(context(app, tmp_path / "out", model, done))
    assert calls[0] == 2
    expected = 0.20 * 1.0 + 0.35 * 0.4 + 0.25 * SCORING.formal_lemma_floor + 0.20 * 1.0
    assert result.metrics["score"] == pytest.approx(expected)


def test_unverified_claims_cannot_be_cited(tmp_path: Path) -> None:
    support = {"control": ("full", ["Claims.tabular_contraction"])}
    model, _ = scripted(theory_answer(support=support))
    with pytest.raises(EvaluationError):
        theory_check(context(make_app(tmp_path), tmp_path / "out", model, {"formal": formal_result(False)}))


def test_scoring_caps() -> None:
    assert theorem_value("complete", False, "linear_convergence", bound_ok=False) == pytest.approx(0.4)
    assert theorem_value("complete", True, "tabular_convergence", bound_ok=True) == 0.0
    full = dict.fromkeys(THEOREMS, 1.0)
    assert theory_score(full, "matches") == pytest.approx(1.0)
    assert theory_score(full, "partial") == pytest.approx(0.5)
    assert theory_score(full, "mismatch") == 0.0
    assert theorem_value("gap", False, "linear_convergence", False, "full", 0.6) == 1.0
    assert theorem_value("missing", False, "credit_assignment", True, "lemma", 0.6) == pytest.approx(0.6)
    assert theorem_value("wrong", False, "control", True, "lemma", 0.6) == 0.0
    assert theorem_value("complete", True, "control", True, "full", 0.6) == 0.0


def test_trace_name_uses_repository_convention() -> None:
    assert trace_name("theory") == "swem2.long-horizon-off-policy-td.test_accuracy.jugde.theory"


def test_spans_are_retained_locally(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from verifier.judging.telemetry import configure
    monkeypatch.delenv("LOGFIRE_TOKEN", raising=False)
    out = tmp_path / "out"
    out.mkdir()
    spans = configure(out)
    model, _ = scripted(theory_answer())
    theory_check(context(make_app(tmp_path), out, model))
    spans.verify()
    names = [json.loads(line)["name"] for line in (out / "judge-spans.jsonl").read_text().splitlines()]
    assert trace_name("theory") in names
    record = json.loads((out / "judgments.jsonl").read_text().splitlines()[0])
    assert record["trace_id"]


def test_golden_cases_materialize_and_expectations_use_schema_values(tmp_path: Path) -> None:
    sys.path.insert(0, str(ROOT / "scripts"))
    from calibrate_judges import GOLDEN, dossier_for, materialize
    from verifier.judging.schemas import CriterionAssessment, TheoremAssessment
    ratings = set(TheoremAssessment.model_fields["rating"].annotation.__args__)
    cases = [json.loads(p.read_text()) for p in sorted((GOLDEN / "cases").glob("*.json"))]
    assert {c["judge"] for c in cases} == {"theory", "report"}
    for i, case in enumerate(cases):
        dossier = dossier_for(case, materialize(case, tmp_path / str(i)))
        assert dossier.measurements and "report/paper.md" in dossier.lookup()
        for theorem, allowed in case["expected"].get("theorems", {}).items():
            assert theorem in THEOREMS and set(allowed) <= ratings
        for criterion, allowed in case["expected"].get("criteria", {}).items():
            assert criterion in REPORT_CRITERIA and set(allowed) <= {0, 1, 2}
    assert CriterionAssessment.model_fields["score"]


def test_verify_without_judge_credential_is_an_evaluation_error(tmp_path: Path) -> None:
    import shutil
    import subprocess
    app = tmp_path / "app"
    shutil.copytree(ROOT / "checks" / "fixtures" / "retrace", app)
    (app / "report").mkdir()
    (app / "report" / "paper.md").write_text(PAPER)
    from test_verifier import REFERENCES, TINY  # same tiny ladder
    private = tmp_path / "private"
    private.mkdir()
    (private / "ladder.json").write_text(json.dumps({"cases": [c.record() for c in TINY]}))
    (private / "reference_results.json").write_text(json.dumps({"cases": REFERENCES}))
    out = tmp_path / "out"
    env = {k: v for k, v in __import__("os").environ.items() if k not in ("OPENAI_API_KEY", "LOGFIRE_TOKEN")}
    cmd = [sys.executable, "-I", "-B", str(ROOT / "tests" / "verify.py"), "--app", str(app), "--library",
           str(ROOT / "common"), "--private", str(private), "--output", str(out), "--scratch",
           str(tmp_path / "scratch"), "--sandbox-user", "", "--quick", "--salt", "1"]
    done = subprocess.run(cmd, capture_output=True, text=True, env=env, check=False)
    assert done.returncode == 2, done.stderr[-2000:]
    assert not list(out.glob("reward*")) and "OPENAI_API_KEY" in (out / "evaluation_error.txt").read_text()
