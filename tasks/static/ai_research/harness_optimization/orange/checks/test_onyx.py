"""Check upstream parity, typed judge transport, failure isolation, and native rewards."""

from __future__ import annotations

import ast
import asyncio
import hashlib
import json
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx2
import pytest
import verifier.onyx.transport as transport_module
from anthropic import AsyncAnthropic
from pydantic_ai.messages import (
    ModelRequest,
    ModelResponse,
    NativeToolCallPart,
    TextPart,
    ThinkingPart,
    ToolCallPart,
    UserPromptPart,
)
from task_paths import TASK_ROOT
from verifier.checks.accuracy_inputs import validate_accuracy_answers
from verifier.config import load_scoring_config
from verifier.contracts import (
    CheckResult,
    EvaluationError,
    HeldOutCase,
    ProviderFailure,
    VerificationContext,
)
from verifier.onyx.evaluation import (
    OnyxJudge,
    aggregate_onyx,
    grade_questions,
)
from verifier.onyx.prompts import JudgeRequest
from verifier.onyx.transport import JudgeConfig, ModelTransport, require_single_shot
from verifier.scoring import aggregate_results


class ControlledTransport:
    """Deterministic responses to the three exact upstream prompt shapes."""

    def __init__(self, aligned: str = "yes", failure: str | None = None) -> None:
        """Set correctness and an optional exhausted provider failure.

        Args:
            aligned: Native yes/no holistic output.
            failure: Prompt kind whose requests always fail.
        """
        self.aligned = aligned
        self.failure = failure
        self.calls: list[str] = []
        self.lock = threading.Lock()

    def complete(self, request: JudgeRequest) -> tuple[str, dict[str, Any]]:
        """Render controlled wire outputs without changing upstream scoring logic.

        Args:
            prompt: Unmodified prompt with rendered inputs.

        Returns:
            Native text response and minimal diagnostics.

        Raises:
            TimeoutError: For the explicitly configured failed prompt kind.
        """
        prompt = request.upstream_prompt
        kind = (
            "strip"
            if prompt.startswith("Strip all citations")
            else "correctness"
            if prompt.startswith("You are a wholistic")
            else "fact"
        )
        with self.lock:
            self.calls.append(kind)
        if self.failure == kind:
            raise ProviderFailure("Controlled exhausted outage")
        if kind == "strip":
            answer = (
                prompt.split("String to strip:\n```\n", 1)[1]
                .split("\n```", 1)[0]
                .replace("[1]", "")
            )
        elif kind == "correctness":
            answer = json.dumps(
                {"reason": "Controlled alignment", "aligned": self.aligned}
            )
        else:
            answer = "no" if "missing fact" in prompt else "yes"
        return answer, {"kind": kind, "output": answer}


def fixture_case() -> HeldOutCase:
    """Return a three-fact case with one omitted fact and two gold documents.

    Returns:
        A synthetic question retaining native Onyx identity and fact fields.
    """
    return HeldOutCase(
        "qst_test",
        "Who and when?",
        "Ada on Friday.",
        answer_facts=("Ada owns it.", "It ships Friday.", "missing fact"),
        expected_doc_ids=("doc-a", "doc-b"),
        documents=tuple(
            {
                "doc_id": identity,
                "source_type": "fixture",
                "title": "Release",
                "content": "Ada owns it. It ships Friday.",
            }
            for identity in ("doc-a", "doc-b")
        ),
    )


def test_vendored_functions_are_verbatim() -> None:
    """Authenticate each vendored definition and both complete generated files."""
    directory = TASK_ROOT / "tests/verifier/onyx/vendor"
    provenance = json.loads((directory / "provenance.json").read_text())
    source = (directory / "scoring.py").read_text()
    nodes = {
        node.name: node
        for node in ast.parse(source).body
        if isinstance(node, ast.FunctionDef)
    }
    for name, record in provenance["functions"].items():
        definition = ast.get_source_segment(source, nodes[name])
        assert hashlib.sha256(definition.encode()).hexdigest() == record["sha256"]
        upstream_path = TASK_ROOT / "experiment/onyx-upstream" / record["path"]
        if upstream_path.is_file():
            original = upstream_path.read_text()
            node = next(
                node
                for node in ast.parse(original).body
                if isinstance(node, ast.FunctionDef) and node.name == name
            )
            assert definition == ast.get_source_segment(original, node)
    assert hashlib.sha256(source.encode()).hexdigest() == provenance["scoring_sha256"]
    assert (
        hashlib.sha256((directory / "prompts.py").read_bytes()).hexdigest()
        == provenance["prompts_sha256"]
    )


@pytest.mark.parametrize("aligned,expected", [("yes", 66.67), ("no", 0.0)])
def test_exact_upstream_functions_determine_reward(
    aligned: str, expected: float
) -> None:
    """Multiply holistic correctness by fact completeness using upstream rounding.

    Args:
        aligned: Controlled yes/no holistic decision.
        expected: Native overall percentage for two of three satisfied facts.
    """
    transport = ControlledTransport(aligned)
    result = OnyxJudge(transport).evaluate(
        fixture_case(),
        {
            "answer": "Ada Friday [1]",
            "citations": [
                {"doc_id": "doc-a", "quote": "Ada"},
                {"doc_id": "doc-a", "quote": "Friday"},
                {"doc_id": "extra", "quote": "Other"},
            ],
        },
    )
    assert result["completeness_pct"] == 66.67
    assert result["document_recall_pct"] == 50.0
    assert result["invalid_extra_docs"] == 1
    assert "[1]" not in result["stripped_answer"]
    assert (
        aggregate_onyx([result])["combined_correctness_completeness_score"] == expected
    )
    assert sorted(transport.calls) == ["correctness", "fact", "fact", "fact", "strip"]


@pytest.mark.parametrize("kind", ["correctness", "fact", "strip"])
def test_swallowed_upstream_failures_invalidate_evaluation(kind: str) -> None:
    """Propagate exhausted provider failures without multiplying transport retries.

    Args:
        kind: Upstream call whose transport has already exhausted its attempts.
    """
    transport = ControlledTransport(failure=kind)
    with pytest.raises(ProviderFailure):
        OnyxJudge(transport).evaluate(
            fixture_case(), {"answer": "Ada Friday", "citations": []}
        )
    assert transport.calls.count(kind) == (3 if kind == "fact" else 1)


def test_missing_answer_scores_zero_without_model_calls() -> None:
    """Retain missing questions in the denominator without wasting judge requests."""
    transport = ControlledTransport()
    judge = OnyxJudge(transport)
    missing = judge.evaluate(fixture_case(), {})
    assert not transport.calls
    valid = judge.evaluate(fixture_case(), {"answer": "Ada Friday", "citations": []})
    assert (
        aggregate_onyx([valid, missing])["combined_correctness_completeness_score"]
        == 33.34
    )


@pytest.mark.parametrize("status", ["passed", "failed", "skipped"])
def test_contract_status_gates_native_reward(status: str) -> None:
    """Withhold reward on failed contracts while preserving the diagnostic raw score.

    Args:
        status: An interface outcome controlling submission validity.
    """
    config = load_scoring_config({"ORANGE_EVAL_QUESTION_CONCURRENCY": "10"})
    results = [
        CheckResult(
            "holdout_accuracy",
            "passed",
            "native",
            {
                "combined_correctness_completeness_score": 66.67,
                "holdout_questions": 3,
                "scored_questions": 3,
            },
        ),
        CheckResult("interfaces", status, "controlled"),
        CheckResult("development_artifacts", "passed", "controlled"),
        CheckResult("progress_file", "passed", "controlled"),
    ]
    metrics = aggregate_results(results, config).metrics
    assert metrics["raw_onyx_reward"] == pytest.approx(0.6667)
    assert metrics["reward"] == pytest.approx(0.6667 if status == "passed" else 0)
    assert aggregate_results(results[1:], config).metrics["reward"] == 0.0


@pytest.mark.parametrize(
    ("artifacts", "progress", "share", "factor"),
    [
        ("passed", "passed", 1.0, 1.0),
        ("passed", "failed", 0.5, 0.95),
        ("failed", "passed", 0.5, 0.95),
        ("failed", "failed", 0.0, 0.9),
        ("skipped", "failed", 0.0, 0.9),
    ],
)
def test_missing_development_record_lowers_reward_by_at_most_a_tenth(
    artifacts: str, progress: str, share: float, factor: float
) -> None:
    """Publish K x Q x (0.9 + 0.1 x R): the record discounts, the interface gates.

    Args:
        artifacts: Outcome of the saved development test data check.
        progress: Outcome of the progress file check.
        share: Expected share of the two record checks passed.
        factor: Expected multiplier on answer quality.
    """
    from verifier.functional_registry import FUNCTIONAL_CHECKS
    from verifier.scoring import RECORD_CHECKS

    assert set(RECORD_CHECKS) < {check.name for check in FUNCTIONAL_CHECKS}
    config = load_scoring_config({"ORANGE_EVAL_QUESTION_CONCURRENCY": "10"})
    quality = CheckResult(
        "holdout_accuracy",
        "passed",
        "native",
        {
            "combined_correctness_completeness_score": 80.0,
            "holdout_questions": 5,
            "scored_questions": 5,
        },
    )
    record = [
        CheckResult("development_artifacts", artifacts, "controlled"),
        CheckResult("progress_file", progress, "controlled"),
    ]
    metrics = aggregate_results(
        [quality, CheckResult("interfaces", "passed", "controlled"), *record], config
    ).metrics
    assert metrics["record_share"] == share and metrics["contract_passed"] == 1.0
    assert metrics["reward"] == pytest.approx(0.8 * factor)
    assert metrics["raw_onyx_reward"] == 0.8
    # A full record earns nothing when an interface check fails, or with no quality.
    broken = aggregate_results(
        [quality, CheckResult("interfaces", "failed", "controlled"), *record], config
    ).metrics
    assert broken["reward"] == 0.0 and broken["record_share"] == share
    # The record checks alone never open the gate.
    assert aggregate_results([quality, *record], config).metrics["reward"] == 0.0


def test_fifty_concurrent_questions_and_local_malformed_failure(
    context: VerificationContext,
) -> None:
    """Run fifty question workers while one bad citation only zeros its own question.

    Args:
        context: Isolated fixture with a trusted diagnostics directory.
    """

    class CountingJudge(OnyxJudge):
        """Track concurrent evaluations without any network requests."""

        def __init__(self) -> None:
            """Initialize shared counters and the controlled upstream transport."""
            super().__init__(ControlledTransport())
            self.active = 0
            self.maximum = 0
            self.lock = threading.Lock()
            self.barrier = threading.Barrier(50)

        def evaluate(self, case: HeldOutCase, answer: dict[str, Any]) -> dict[str, Any]:
            """Measure bounded worker overlap before running the unchanged functions.

            Args:
                case: Synthetic original question.
                answer: Valid CLI output or the intentionally failed record.

            Returns:
                Native metrics for this question.
            """
            with self.lock:
                self.active += 1
                self.maximum = max(self.maximum, self.active)
            if int(case.question_id[1:]) < 50:
                self.barrier.wait(timeout=10)
            time.sleep(0.05)
            try:
                return super().evaluate(case, answer)
            finally:
                with self.lock:
                    self.active -= 1

    context.cases = tuple(
        replace(fixture_case(), question_id=f"q{index}") for index in range(103)
    )
    context.scoring = load_scoring_config({"ORANGE_EVAL_QUESTION_CONCURRENCY": "50"})
    context.judge = CountingJudge()
    raw = [
        {
            "question_id": index,
            "question": case.question,
            "answer": "Ada Friday",
            "citations": [{"doc_id": "private-0", "quote": "Release 0 is Friday."}],
        }
        for index, case in enumerate(context.cases)
    ]
    raw[1]["citations"] = [{}]
    answers = validate_accuracy_answers(
        raw, {index: case.question for index, case in enumerate(context.cases)}
    )
    results = asyncio.run(grade_questions(context, answers))
    assert context.judge.maximum == 50
    assert len(results) == 103 and results[1]["completeness_pct"] == 0
    assert all(
        row["completeness_pct"] == 66.67
        for index, row in enumerate(results)
        if index != 1
    )


def anthropic_reply(text: str) -> dict[str, Any]:
    """Build a Messages API reply carrying one text block.

    Args:
        text: The model's visible output, JSON for the structured judges.

    Returns:
        A complete successful Messages response body.
    """
    return {
        "id": "msg_test",
        "type": "message",
        "role": "assistant",
        "model": "claude-sonnet-5-5",
        "content": [{"type": "text", "text": text}],
        "stop_reason": "end_turn",
        "stop_sequence": None,
        "usage": {"input_tokens": 10, "output_tokens": 5},
    }


@pytest.mark.parametrize("bad_outputs", [0, 3, 100])
@pytest.mark.parametrize("defect", ["schema", "api"])
def test_real_sdk_uses_native_schemas_and_approved_credential(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    bad_outputs: int,
    defect: str,
) -> None:
    """Exercise actual PydanticAI/Messages serialization against an offline HTTP peer.

    Args:
        monkeypatch: Redirect only the verifier's Anthropic client to a fake provider.
        tmp_path: Receives the saved judge calls.
        bad_outputs: Invalid correctness replies before recovery; 100 exhausts retries.
        defect: Invalid enum in the reply, or a provider outage.
    """
    calls: list[dict[str, Any]] = []
    correctness_calls = 0

    def respond(request: httpx2.Request) -> httpx2.Response:
        """Capture native output schemas and return matching replies.

        Args:
            request: Actual SDK request without a real credential.

        Returns:
            A Messages-compatible successful provider message.
        """
        nonlocal correctness_calls
        assert request.headers["authorization"] == "Bearer judge-only"
        assert request.url.host == "api.anthropic.com"
        body = json.loads(request.content)
        if request.url.path.endswith("/count_tokens"):
            return httpx2.Response(200, json={"input_tokens": 10})
        calls.append(body)
        prompt = json.dumps(body["messages"])
        if "Decide whether the candidate gives" in prompt:
            correctness_calls += 1
            if defect == "api" and correctness_calls <= bad_outputs:
                return httpx2.Response(
                    503,
                    json={
                        "type": "error",
                        "error": {"type": "api_error", "message": "Controlled outage"},
                    },
                )
        output = (
            json.dumps(
                {
                    "reason": "Correct",
                    "aligned": "invalid"
                    if defect == "schema" and correctness_calls <= bad_outputs
                    else "yes",
                    # Quotations are informational: nothing checks them against the inputs.
                    "candidate_quotes": ["not in the answer"],
                    "source_evidence": [],
                    "additional_claims": [],
                    "reference_conflicts": [],
                }
            )
            if "Decide whether the candidate gives" in prompt
            else json.dumps({"reason": "Matches", "verdict": "yes"})
            if "Decide whether the candidate answer contains" in prompt
            else "Ada Friday"
        )
        return httpx2.Response(200, json=anthropic_reply(output))

    def client(**kwargs: Any) -> AsyncAnthropic:
        """Build a real SDK client with an offline HTTP transport.

        Args:
            kwargs: Production client constructor arguments.

        Returns:
            SDK client with no external network route.
        """
        assert kwargs["timeout"] == 600
        return AsyncAnthropic(
            **kwargs,
            http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(respond)),
        )

    monkeypatch.setattr("verifier.onyx.transport.AsyncAnthropic", client)
    calls_path = tmp_path / "judge-calls.jsonl"
    transport = ModelTransport(
        JudgeConfig("claude-sonnet-5-5", "high", 3, 10, 600, 3, 32768),
        api_key="judge-only",
        calls_path=calls_path,
    )
    try:
        if bad_outputs == 100:
            with pytest.raises(ProviderFailure, match="Judge API/output failure"):
                OnyxJudge(transport).evaluate(
                    fixture_case(), {"answer": "Ada Friday [1]", "citations": []}
                )
        else:
            row = OnyxJudge(transport).evaluate(
                fixture_case(), {"answer": "Ada Friday [1]", "citations": []}
            )
            assert row["answer_correct"] and row["completeness_pct"] == 100
            # Every judge call records the model name the provider reported
            # and the raw reply it was parsed from.
            assert all(
                call["model_names"] == ["claude-sonnet-5-5"]
                for call in row["model_calls"]
            )
            assert all(call["reply"]["parts"] for call in row["model_calls"])
    finally:
        transport.close()
    assert correctness_calls == (4 if bad_outputs == 100 else bad_outputs + 1)
    assert len(calls) == 4 + correctness_calls
    structured = [
        call
        for call in calls
        if call.get("output_config", {}).get("format", {}).get("type") == "json_schema"
    ]
    assert len(structured) == 3 + correctness_calls
    assert all(call["output_config"]["effort"] == "high" for call in calls)
    assert all(
        call["thinking"] == {"type": "adaptive", "display": "summarized"}
        for call in calls
    )
    assert all(call["model"] == "claude-sonnet-5-5" for call in calls)
    # Each judgment is a single shot: no tools offered, and a retry resends the
    # original prompt alone, without the rejected reply or any feedback.
    assert all(not call.get("tools") for call in calls)
    correctness = [
        call
        for call in calls
        if "Decide whether the candidate gives" in json.dumps(call["messages"])
    ]
    assert all(call["messages"] == correctness[0]["messages"] for call in correctness)
    assert all(len(call["messages"]) == 1 for call in calls)
    # A completeness statement is judged without the documents or the reference.
    facts = [
        call
        for call in calls
        if "Decide whether the candidate answer contains"
        in json.dumps(call["messages"])
    ]
    assert facts and all(
        "Original documents" not in json.dumps(call["messages"]) for call in facts
    )
    # Every call is saved with its prompt, each attempt's raw reply or error,
    # and the parsed decision, including a call that never succeeded.
    saved = [json.loads(line) for line in calls_path.read_text().splitlines()]
    assert len(saved) == 5
    assert {record["kind"] for record in saved} == {"strip", "correctness", "fact"}
    assert all(
        record["question_id"] == fixture_case().question_id and record["prompt"]
        for record in saved
    )
    judged = next(record for record in saved if record["kind"] == "correctness")
    assert len(judged["attempts"]) == correctness_calls
    if bad_outputs == 100:
        assert (
            judged["status"] == "failed"
            and judged["output"] is None
            and judged["error"]
        )
    else:
        assert judged["status"] == "completed" and judged["output"]["aligned"] == "yes"
        assert (
            judged["attempts"][-1]["error"] is None
            and judged["attempts"][-1]["reply"]["parts"]
        )
    if defect == "schema" and bad_outputs:
        assert "invalid" in json.dumps(judged["attempts"][0]["reply"])
        assert judged["attempts"][0]["error_type"] == "UnexpectedModelBehavior"


@pytest.mark.parametrize("mode", ["refusal", "outage", "both_fail", "credential"])
def test_fallback_model_answers_when_the_judge_cannot(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mode: str
) -> None:
    """Send a declined or failed judge request to the fallback provider.

    Args:
        monkeypatch: Redirect both provider clients to offline HTTP peers.
        tmp_path: Receives the saved judge calls.
        mode: The judge model declines, is unavailable, is unavailable together
            with the fallback, or rejects the judge credential.
    """
    judge_calls: list[str] = []
    fallback_calls: list[dict[str, Any]] = []

    def judge(request: httpx2.Request) -> httpx2.Response:
        """Decline, fail, or reject the credential, as the mode says."""
        if request.url.path.endswith("/count_tokens"):
            return httpx2.Response(200, json={"input_tokens": 10})
        judge_calls.append(json.loads(request.content)["model"])
        if mode == "refusal":
            return httpx2.Response(
                200,
                json=anthropic_reply("")
                | {
                    "content": [],
                    "stop_reason": "refusal",
                    "stop_details": {
                        "type": "refusal",
                        "category": "cyber",
                        "explanation": "declined",
                    },
                },
            )
        if mode == "credential":
            return httpx2.Response(
                401,
                json={
                    "type": "error",
                    "error": {"type": "authentication_error", "message": "bad key"},
                },
            )
        return httpx2.Response(
            503,
            json={"type": "error", "error": {"type": "api_error", "message": "down"}},
        )

    def fallback(request: httpx2.Request) -> httpx2.Response:
        """Answer with a valid decision unless both providers are down."""
        assert request.url.host == "generativelanguage.googleapis.com"
        assert request.headers["x-goog-api-key"] == "fallback-only"
        if str(request.url).endswith(":countTokens"):
            return httpx2.Response(200, json={"totalTokens": 10})
        assert str(request.url).endswith("/models/gemini-4-argon:generateContent")
        fallback_calls.append(json.loads(request.content))
        if mode == "both_fail":
            return httpx2.Response(
                503,
                json={
                    "error": {"code": 503, "message": "down", "status": "UNAVAILABLE"}
                },
            )
        text = json.dumps({"reason": "Stated.", "verdict": "yes"})
        return httpx2.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {"role": "model", "parts": [{"text": text}]},
                        "finishReason": "STOP",
                        "index": 0,
                    }
                ],
                "usageMetadata": {
                    "promptTokenCount": 10,
                    "candidatesTokenCount": 5,
                    "totalTokenCount": 15,
                },
                "modelVersion": "gemini-4-argon",
                "responseId": "resp-1",
            },
        )

    real_provider = transport_module.GoogleProvider
    monkeypatch.setattr(
        "verifier.onyx.transport.AsyncAnthropic",
        lambda **kwargs: AsyncAnthropic(
            **kwargs,
            http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(judge)),
        ),
    )
    monkeypatch.setattr(
        "verifier.onyx.transport.GoogleProvider",
        lambda **kwargs: real_provider(
            **kwargs,
            http_client=httpx2.AsyncClient(
                transport=httpx2.MockTransport(fallback), timeout=600
            ),
        ),
    )
    calls_path = tmp_path / "judge-calls.jsonl"
    transport = ModelTransport(
        JudgeConfig("claude-sonnet-5-5", "high", 3, 2, 600, 3, 32768, "gemini-4-argon"),
        api_key="judge-only",
        fallback_api_key="fallback-only",
        calls_path=calls_path,
    )
    request = JudgeRequest("fact", "Judge this statement.", "", "Ada", question_id=7)
    try:
        if mode == "credential":
            # A wrong judge key stops the run instead of moving every call to the fallback.
            with pytest.raises(EvaluationError, match="credential rejected"):
                transport.complete(request)
        elif mode == "both_fail":
            with pytest.raises(ProviderFailure, match="fallback"):
                transport.complete(request)
        else:
            text, diagnostic = transport.complete(request)
            assert text == "yes"
            assert diagnostic["fallback_used"] and diagnostic["model_names"] == [
                "gemini-4-argon"
            ]
    finally:
        transport.close()
    # A refusal is not retried; other failures use every attempt first.
    assert len(judge_calls) == (1 if mode == "refusal" else 4)
    assert (
        len(fallback_calls)
        == {"refusal": 1, "outage": 1, "both_fail": 4, "credential": 0}[mode]
    )
    for call in fallback_calls:
        assert call["generationConfig"]["thinkingConfig"]["thinking_level"] == "HIGH"
        assert call["generationConfig"]["responseJsonSchema"]["required"] == [
            "reason",
            "verdict",
        ]
        assert not call.get("tools")
        assert json.dumps(call["contents"]).count("Judge this statement.") == 1
    record = json.loads(calls_path.read_text().splitlines()[0])
    assert record["question_id"] == 7 and record["fallback_model"] == "gemini-4-argon"
    models = [attempt["model"] for attempt in record["attempts"]]
    assert models == ["claude-sonnet-5-5"] * len(judge_calls) + [
        "gemini-4-argon"
    ] * len(fallback_calls)
    if mode in {"refusal", "outage"}:
        assert (
            record["status"] == "completed" and record["served_by"] == "gemini-4-argon"
        )
    else:
        assert record["status"] == "failed" and record["error"]


def test_fallback_is_optional_and_needs_its_own_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Run without a fallback when none is configured; demand a key when one is.

    Args:
        monkeypatch: Clears the fallback credential from the environment.
    """
    settings = {
        "ORANGE_JUDGE_MODEL": "claude-sonnet-5-5",
        "ORANGE_JUDGE_REASONING": "high",
        "ORANGE_JUDGE_OUTPUT_RETRIES": "3",
        "ORANGE_JUDGE_API_RETRIES": "3",
        "ORANGE_JUDGE_CONCURRENCY": "50",
        "ORANGE_JUDGE_REQUEST_TIMEOUT_SEC": "600",
        "ORANGE_JUDGE_MAX_OUTPUT_TOKENS": "32768",
    }
    assert JudgeConfig.from_environment(settings).fallback_model is None
    configured = JudgeConfig.from_environment(
        settings | {"ORANGE_JUDGE_FALLBACK_MODEL": "gemini-4-argon"}
    )
    assert configured.fallback_model == "gemini-4-argon"
    monkeypatch.delenv("ORANGE_JUDGE_FALLBACK_API_KEY", raising=False)
    with pytest.raises(KeyError):
        ModelTransport(configured, api_key="judge-only")


@pytest.mark.parametrize("shape", ["tool_call", "native_tool_call", "two_turns"])
def test_judge_rejects_anything_but_one_tool_free_reply(shape: str) -> None:
    """Fail a judgment whose run used a tool or more than one model round trip.

    Args:
        shape: The non-single-shot run to present to the guard.
    """
    request = ModelRequest(parts=[UserPromptPart(content="Judge this.")])
    reply = ModelResponse(
        parts=[ThinkingPart(content="..."), TextPart(content='{"verdict": "yes"}')]
    )
    require_single_shot([request, reply])
    if shape == "tool_call":
        messages = [
            request,
            ModelResponse(parts=[ToolCallPart(tool_name="search", args={})]),
        ]
    elif shape == "native_tool_call":
        messages = [
            request,
            ModelResponse(parts=[NativeToolCallPart(tool_name="web_search", args={})]),
        ]
    else:
        messages = [request, reply, request, reply]
    with pytest.raises(EvaluationError):
        require_single_shot(messages)


@pytest.mark.parametrize("value", [None, "0", "-1", "bad"])
def test_invalid_concurrency_rejected(value: str | None) -> None:
    """Reject missing or unusable trusted scheduling settings.

    Args:
        value: Invalid question concurrency, or None to omit it.
    """
    with pytest.raises(EvaluationError):
        load_scoring_config(
            {} if value is None else {"ORANGE_EVAL_QUESTION_CONCURRENCY": value}
        )


def test_prompt_the_model_refuses_for_size_fails_only_its_question(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Send the request with no configured ceiling; only the model can refuse its size.

    Args:
        monkeypatch: Replace only the HTTP transport; use the actual SDK/schema path.
    """
    counted: list[dict[str, Any]] = []

    def respond(request: httpx2.Request) -> httpx2.Response:
        """Refuse the inference request the way the provider does for an oversized prompt.

        Args:
            request: Serialized inference request, including its output schema.

        Returns:
            The provider's context-window rejection.
        """
        assert not request.url.path.endswith("/count_tokens"), "No token pre-count"
        counted.append(json.loads(request.content))
        return httpx2.Response(
            400,
            json={
                "type": "error",
                "error": {
                    "type": "invalid_request_error",
                    "message": "prompt is too long: 1200000 tokens > 1000000 maximum",
                },
            },
        )

    def client(**kwargs: Any) -> AsyncAnthropic:
        """Construct a real SDK client with a strictly offline HTTP peer.

        Args:
            kwargs: Production SDK settings.

        Returns:
            Transport-owned asynchronous client.
        """
        return AsyncAnthropic(
            **kwargs,
            http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(respond)),
        )

    monkeypatch.setattr("verifier.onyx.transport.AsyncAnthropic", client)
    transport = ModelTransport(
        JudgeConfig("claude-sonnet-5-5", "high", 3, 50, 600, 3, 32768), api_key="test"
    )
    try:
        with pytest.raises(EvaluationError, match="input capacity"):
            transport.complete(
                JudgeRequest(
                    "correctness", "Complete rendered source request.", "", "Ada"
                )
            )
    finally:
        transport.close()
    assert len(counted) == 1
    assert counted[0]["output_config"]["format"]["type"] == "json_schema"
    assert counted[0]["output_config"]["format"]["schema"]["properties"]
    assert counted[0]["messages"]


def coverage_checks(scored: int) -> list[CheckResult]:
    """Build a passing 500-question trial with some questions excluded.

    Args:
        scored: Questions remaining after provider exclusions.
    """
    return [
        CheckResult("interfaces", "passed", "ok"),
        CheckResult("development_artifacts", "passed", "ok"),
        CheckResult("progress_file", "passed", "ok"),
        CheckResult(
            "holdout_accuracy",
            "passed",
            "complete",
            {
                "combined_correctness_completeness_score": 80 if scored else 0,
                "holdout_questions": 500,
                "scored_questions": scored,
            },
        ),
    ]


@pytest.mark.parametrize("scored", [500, 475])
def test_reward_is_the_raw_score_at_or_above_minimum_coverage(scored: int) -> None:
    """Publish the mean over scored questions when at least 95% were scored.

    Args:
        scored: Questions remaining after provider exclusions from a 500-case trial.
    """
    config = load_scoring_config({"ORANGE_EVAL_QUESTION_CONCURRENCY": "50"})
    assert config.min_coverage_percent == 95
    result = aggregate_results(coverage_checks(scored), config)
    assert result.metrics["reward"] == result.metrics["raw_onyx_reward"] == 0.8
    assert result.metrics["coverage_percent"] == scored / 5
    assert result.passed


@pytest.mark.parametrize("scored", [474, 1, 0])
def test_run_below_minimum_coverage_cannot_be_evaluated(scored: int) -> None:
    """Fail the whole run, with no reward, when under 95% of questions were scored.

    Args:
        scored: Questions remaining after provider exclusions from a 500-case trial.
    """
    config = load_scoring_config({"ORANGE_EVAL_QUESTION_CONCURRENCY": "50"})
    with pytest.raises(
        EvaluationError, match=f"Could not evaluate: only {scored} of 500"
    ):
        aggregate_results(coverage_checks(scored), config)


def test_minimum_coverage_is_configurable_and_validated() -> None:
    """Accept a trusted override and reject thresholds outside (0, 100]."""
    settings = {
        "ORANGE_EVAL_QUESTION_CONCURRENCY": "50",
        "ORANGE_EVAL_MIN_COVERAGE_PERCENT": "90",
    }
    assert (
        aggregate_results(coverage_checks(450), load_scoring_config(settings)).metrics[
            "reward"
        ]
        == 0.8
    )
    for value in ("0", "101", "many"):
        with pytest.raises(EvaluationError):
            load_scoring_config(settings | {"ORANGE_EVAL_MIN_COVERAGE_PERCENT": value})
