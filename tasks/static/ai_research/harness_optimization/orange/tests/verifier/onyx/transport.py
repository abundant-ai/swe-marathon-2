"""Typed single-request judge transport feeding the upstream scoring functions."""

from __future__ import annotations

import asyncio
import json
import os
import re
import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from anthropic import APIConnectionError, APIStatusError, AsyncAnthropic
from google.genai.types import HttpRetryOptions
from pydantic import BaseModel
from pydantic_ai import (
    Agent,
    ModelRetry,
    NativeOutput,
    capture_run_messages,
)
from pydantic_ai.exceptions import (
    ContentFilterError,
    ModelAPIError,
    ToolRetryError,
    UnexpectedModelBehavior,
)
from pydantic_ai.messages import (
    ModelMessage,
    ModelMessagesTypeAdapter,
    ModelRequest,
    ModelResponse,
    TextPart,
    ThinkingPart,
)
from pydantic_ai.models import Model
from pydantic_ai.models.anthropic import AnthropicModel, AnthropicModelSettings
from pydantic_ai.models.google import GoogleModel, GoogleModelSettings
from pydantic_ai.providers.anthropic import AnthropicProvider
from pydantic_ai.providers.google import GoogleProvider

from verifier.contracts import EvaluationError, JudgeInputTooLarge, ProviderFailure
from verifier.onyx.prompts import EVALUATOR_VERSION, ROLES, JudgeRequest
from verifier.onyx.schemas import CorrectnessOutput, FactOutput
from verifier.onyx.tracing import configure_trace


@dataclass(frozen=True)
class Message:
    """The role/content subset of Onyx's message used by its evaluator."""

    role: str
    content: str


def output_repair_feedback(error: UnexpectedModelBehavior) -> str:
    """Recover the validation reason for a bounded structured-output repair.

    Args:
        error: PydanticAI failure after one attempt with internal retries disabled.

    Returns:
        The validator's concrete error when available, otherwise the model/parser
        failure. This changes neither the required schema nor the scoring policy.
    """
    cause: BaseException | None = error
    while cause is not None:
        if isinstance(cause, ToolRetryError):
            content = cause.tool_retry.content
            return content if isinstance(content, str) else json.dumps(content)
        if isinstance(cause, ModelRetry):
            return str(cause)
        cause = cause.__cause__
    return str(error)


@dataclass(frozen=True)
class JudgeConfig:
    """Explicit trusted model, retry, and concurrency settings."""

    model: str
    reasoning: Literal["low", "medium", "high"]
    output_retries: int
    concurrency: int
    request_timeout_sec: int
    api_retries: int
    max_output_tokens: int
    # Second judge, from another provider, used when the first declines a
    # request or runs out of attempts. None disables the fallback.
    fallback_model: str | None = None

    @classmethod
    def from_environment(cls, environment: Mapping[str, str]) -> JudgeConfig:
        """Parse the verifier's settings without looking at candidate configuration.

        Args:
            environment: Trusted runner variables, including a fixed model choice.

        Returns:
            Validated model configuration without any credentials.

        Raises:
            EvaluationError: A required setting is missing or invalid.
        """
        try:
            max_output = int(environment["ORANGE_JUDGE_MAX_OUTPUT_TOKENS"])
            model = environment["ORANGE_JUDGE_MODEL"]
            reasoning = environment["ORANGE_JUDGE_REASONING"]
            retries = int(environment["ORANGE_JUDGE_OUTPUT_RETRIES"])
            api_retries = int(environment["ORANGE_JUDGE_API_RETRIES"])
            concurrency = int(environment["ORANGE_JUDGE_CONCURRENCY"])
            request_timeout = int(environment["ORANGE_JUDGE_REQUEST_TIMEOUT_SEC"])
            fallback = environment.get("ORANGE_JUDGE_FALLBACK_MODEL") or None
            if (
                not model.strip()
                or (fallback is not None and not fallback.strip())
                or reasoning not in {"low", "medium", "high"}
                or retries < 0
                or api_retries < 0
                or concurrency < 1
                or request_timeout < 1
                or max_output < 1
            ):
                raise ValueError("Invalid judge configuration")
            return cls(
                model,
                reasoning,
                retries,
                concurrency,
                request_timeout,
                api_retries,
                max_output,
                fallback,
            )  # type: ignore[arg-type]
        except (KeyError, ValueError) as exc:
            raise EvaluationError(
                "Missing or invalid Onyx judge configuration"
            ) from exc


# Wording providers use when a prompt does not fit the model's context window.
PROMPT_TOO_LONG = re.compile(
    r"prompt is too long|too many tokens|context (window|length)|exceeds? the maximum number of tokens",
    re.IGNORECASE,
)


class ModelTransport:
    """Own one event loop and client while upstream functions use worker threads."""

    def __init__(
        self,
        config: JudgeConfig,
        api_key: str | None = None,
        model_factory: Callable[[AsyncAnthropic], Model] | None = None,
        calls_path: Path | None = None,
        fallback_api_key: str | None = None,
    ) -> None:
        """Start the shared transport without disclosing the credential to candidates.

        Args:
            config: Trusted model and request limits.
            api_key: Test injection; production reads only ORANGE_JUDGE_API_KEY.
            model_factory: Explicit author-run provider adapter; production uses
                the Anthropic Messages API.
            calls_path: Where every judge call is saved, one JSON line each.
                Production reads ORANGE_JUDGE_CALLS_PATH; no file when unset.
            fallback_api_key: Test injection for the fallback provider;
                production reads ORANGE_JUDGE_FALLBACK_API_KEY. Needed only
                when the configuration names a fallback model.
        """
        self.config = config
        self.model_factory = model_factory
        trace_path = os.environ.get("ORANGE_JUDGE_TRACE_PATH")
        self.tracer = configure_trace(Path(trace_path)) if trace_path else None
        if calls_path is None and os.environ.get("ORANGE_JUDGE_CALLS_PATH"):
            calls_path = Path(os.environ["ORANGE_JUDGE_CALLS_PATH"])
        self.calls_path = calls_path
        self.calls_lock = threading.Lock()
        if calls_path is not None:
            calls_path.parent.mkdir(parents=True, exist_ok=True)
            calls_path.write_text("")
        self.api_key = (
            api_key if api_key is not None else os.environ["ORANGE_JUDGE_API_KEY"]
        )
        self.fallback_api_key = None
        if config.fallback_model:
            self.fallback_api_key = (
                fallback_api_key
                if fallback_api_key is not None
                else os.environ["ORANGE_JUDGE_FALLBACK_API_KEY"]
            )
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        asyncio.run_coroutine_threadsafe(self.initialize(), self.loop).result()

    async def initialize(self) -> None:
        """Create all asynchronous resources on their owning event loop."""
        self.client = AsyncAnthropic(
            api_key=self.api_key,
            base_url="https://api.anthropic.com",
            timeout=self.config.request_timeout_sec,
            max_retries=0,
        )
        model = (
            self.model_factory(self.client)
            if self.model_factory
            else AnthropicModel(
                self.config.model,
                provider=AnthropicProvider(anthropic_client=self.client),
            )
        )
        self.model = model
        # Adaptive thinking at the configured effort; the effort level is the
        # only depth control these models accept. The summarized display puts
        # a readable reasoning summary in each saved reply.
        settings = AnthropicModelSettings(
            anthropic_thinking={"type": "adaptive", "display": "summarized"},
            anthropic_effort=self.config.reasoning,
            max_tokens=self.config.max_output_tokens,
        )
        self.agents = self.build_agents(model, settings)
        self.fallback_agents: dict[str, Agent[Any, Any]] | None = None
        if self.config.fallback_model:
            # The provider's own retries are off; this transport owns them.
            provider = GoogleProvider(
                api_key=self.fallback_api_key,
                retry_options=HttpRetryOptions(attempts=1),
            )
            self.fallback_agents = self.build_agents(
                GoogleModel(self.config.fallback_model, provider=provider),
                GoogleModelSettings(
                    thinking=self.config.reasoning,
                    max_tokens=self.config.max_output_tokens,
                    timeout=self.config.request_timeout_sec,
                ),
            )
        self.semaphore = asyncio.Semaphore(self.config.concurrency)

    def record_call(
        self,
        request: JudgeRequest,
        attempts: list[dict[str, Any]],
        output: Any,
        error: str | None,
    ) -> None:
        """Append one finished judge call, successful or not, to the calls file.

        Called by request once per call, after its last attempt. The record
        holds everything needed to read the call later: the prompt sent, every
        attempt's raw reply or error, and the parsed decision.

        Args:
            request: The request that was sent, with its question and statement.
            attempts: One entry per attempt, in order, from request.
            output: Parsed decision of the accepted attempt, or None on failure.
            error: Why the call failed after its last attempt, or None.
        """
        if self.calls_path is None:
            return
        line = json.dumps(
            {
                "question_id": request.question_id,
                "kind": request.kind,
                "statement": request.statement,
                "model": self.config.model,
                "fallback_model": self.config.fallback_model,
                # Model that produced the last attempt: the judge or its fallback.
                "served_by": attempts[-1]["model"] if attempts else None,
                "reasoning": self.config.reasoning,
                "evaluator_version": EVALUATOR_VERSION,
                "status": "failed" if error else "completed",
                "error": error,
                "prompt": request.prompt,
                "attempts": attempts,
                "output": output.model_dump()
                if isinstance(output, BaseModel)
                else output,
            },
            ensure_ascii=False,
        )
        with self.calls_lock, self.calls_path.open("a", encoding="utf-8") as stream:
            stream.write(line + "\n")

    @staticmethod
    def build_agents(model: Model, settings: Any) -> dict[str, Agent[Any, Any]]:
        """Create the three tool-free judge agents for one model.

        Called by initialize for the judge model and, when configured, for the
        fallback model, so both use the same roles and output schemas.

        Args:
            model: Provider model that will serve the requests.
            settings: That provider's effort, output and timeout settings.

        Returns:
            Agents keyed by request kind: correctness, fact and strip.
        """
        return {
            "correctness": Agent(
                model,
                output_type=NativeOutput(CorrectnessOutput, strict=True),
                deps_type=JudgeRequest,
                system_prompt=ROLES["correctness"],
                model_settings=settings,
                retries=0,
            ),
            "fact": Agent(
                model,
                output_type=NativeOutput(FactOutput, strict=True),
                deps_type=JudgeRequest,
                system_prompt=ROLES["fact"],
                model_settings=settings,
                retries=0,
            ),
            "strip": Agent(
                model,
                output_type=str,
                system_prompt=ROLES["strip"],
                model_settings=settings,
                retries=0,
            ),
        }

    async def request(self, request: JudgeRequest) -> tuple[str, dict[str, Any]]:
        """Run one judge request and adapt its structured output for upstream scoring.

        Every attempt is one independent request: the same prompt, no earlier
        turns, no feedback and no tools. An attempt is retried when the
        provider fails or the reply does not match the output schema. Each
        call, with every attempt's raw reply, is saved through record_call.

        Args:
            request: Fully rendered prompt and immutable per-question inputs.

        Returns:
            Upstream-compatible text plus response/usage diagnostics.

        Raises:
            EvaluationError: The request kind is unsupported, the provider
                rejected the request, or the run was not a single shot.
            JudgeInputTooLarge: The model refused the prompt as larger than its context window.
            ProviderFailure: Every attempt failed.
        """
        kind = request.kind
        if kind not in self.agents:
            raise EvaluationError("Unexpected judge request kind")
        attempts: list[dict[str, Any]] = []
        try:
            result = await self.attempt_request(request, attempts)
        except Exception as exc:
            self.record_call(request, attempts, None, f"{type(exc).__name__}: {exc}")
            raise
        output = result.output
        self.record_call(request, attempts, output, None)
        failures = [item["error_type"] for item in attempts if item["error_type"]]
        rejected = [
            item
            for item in attempts
            if item["error_type"] == UnexpectedModelBehavior.__name__
        ]
        text = (
            output.model_dump_json()
            if isinstance(output, CorrectnessOutput)
            else output.verdict
            if isinstance(output, FactOutput)
            else str(output)
        )
        return text, {
            "kind": kind,
            "attempts": len(attempts),
            "retried_failures": failures,
            "output_repair_reasons": [item["error"] for item in rejected],
            "rejected_outputs": [
                {"reason": item["error"], "response": item["reply"]}
                for item in rejected
            ],
            "retry_policy": "fresh-single-request-v1",
            # True when the fallback model produced the accepted reply.
            "fallback_used": attempts[-1]["model"] != self.config.model,
            "statement": request.statement,
            "evaluator_version": EVALUATOR_VERSION,
            "output": output.model_dump() if isinstance(output, BaseModel) else output,
            "reply": attempts[-1]["reply"],
            "response_ids": [
                message.provider_response_id
                for message in result.all_messages()
                if hasattr(message, "provider_response_id")
            ],
            # The model the provider reports having served, beside the configured alias.
            "model_names": [
                message.model_name
                for message in result.all_messages()
                if isinstance(message, ModelResponse)
            ],
            "input_tokens": result.usage.input_tokens,
            "output_tokens": result.usage.output_tokens,
        }

    async def attempt_request(
        self, request: JudgeRequest, attempts: list[dict[str, Any]]
    ) -> Any:
        """Ask the judge model, then the fallback model if the judge cannot answer.

        Called by request. The fallback is used when the judge model declines
        the request or fails every attempt for a reason other than a rejected
        credential. It receives the same prompt and has its own attempts.

        Args:
            request: Fully rendered prompt and immutable per-question inputs.
            attempts: Caller's list, filled in place so a failure keeps its history.

        Returns:
            The accepted agent run result, from either model.

        Raises:
            EvaluationError: The judge provider rejected the request or the
                credential, or a run was not a single tool-free request and reply.
            JudgeInputTooLarge: The model refused the prompt as larger than its context window.
            ProviderFailure: Neither model produced an accepted reply.
        """
        kind = request.kind
        async with self.semaphore:
            span_context = (
                self.tracer.span(
                    f"swem2.knowledge-work-assistant.test_accuracy.jugde.{kind}",
                    prompt=request.prompt,
                    model=self.config.model,
                    reasoning=self.config.reasoning,
                    evaluator_version=EVALUATOR_VERSION,
                )
                if self.tracer
                else nullcontext()
            )
            with span_context as span:
                try:
                    result = await self.run_model(
                        self.agents[kind],
                        self.config.model,
                        request,
                        attempts,
                        primary=True,
                    )
                except ProviderFailure as failure:
                    if span is not None:
                        span.set_attribute("failed_attempts", attempts)
                    if (
                        self.fallback_agents is None
                        or self.config.fallback_model is None
                    ):
                        raise
                    if span is not None:
                        span.set_attribute("fallback_model", self.config.fallback_model)
                    try:
                        result = await self.run_model(
                            self.fallback_agents[kind],
                            self.config.fallback_model,
                            request,
                            attempts,
                            primary=False,
                        )
                    except ProviderFailure as second:
                        if span is not None:
                            span.set_attribute("failed_attempts", attempts)
                        raise ProviderFailure(
                            f"{failure}; fallback: {second}"
                        ) from second
                if span is not None:
                    span.set_attribute("served_by", attempts[-1]["model"])
                    span.set_attribute(
                        "output",
                        result.output.model_dump()
                        if isinstance(result.output, BaseModel)
                        else result.output,
                    )
                return result

    async def run_model(
        self,
        agent: Agent[Any, Any],
        model: str,
        request: JudgeRequest,
        attempts: list[dict[str, Any]],
        *,
        primary: bool,
    ) -> Any:
        """Send the request to one model until an attempt is accepted or retries run out.

        Called by attempt_request, first for the judge model and then, if that
        raises ProviderFailure, for the fallback model. Appends one entry to
        attempts for every attempt made, holding the model, the raw reply when
        there is one, and the error when the attempt failed. A refusal is not
        retried: the same prompt would be declined again.

        Args:
            agent: Tool-free agent for this request kind and model.
            model: Model name recorded with each attempt.
            request: Fully rendered prompt and immutable per-question inputs.
            attempts: Caller's list, filled in place.
            primary: True for the judge model. Its rejected requests and
                credentials stop the evaluation; the fallback's only fail the call.

        Returns:
            The accepted agent run result.

        Raises:
            EvaluationError: The judge model's provider rejected the request or
                credential, or the run was not a single request and reply.
            JudgeInputTooLarge: The model refused the prompt as larger than its context window.
            ProviderFailure: This model declined or failed every attempt.
        """
        kind = request.kind

        def note(messages: Sequence[ModelMessage], error: BaseException | None) -> None:
            """Save this attempt's model, raw reply and failure, if any."""
            reply = next(
                (
                    message
                    for message in reversed(messages)
                    if isinstance(message, ModelResponse)
                ),
                None,
            )
            attempts.append(
                {
                    "attempt": len(attempts) + 1,
                    "model": model,
                    "error_type": type(error).__name__ if error else None,
                    "error": (
                        output_repair_feedback(error)
                        if isinstance(error, UnexpectedModelBehavior)
                        else str(error)
                    )
                    if error
                    else None,
                    "reply": ModelMessagesTypeAdapter.dump_python([reply], mode="json")[
                        0
                    ]
                    if reply is not None
                    else None,
                }
            )

        for attempt in range(
            max(self.config.api_retries, self.config.output_retries) + 1
        ):
            with capture_run_messages() as messages:
                try:
                    result = await agent.run(request.prompt, deps=request)
                    require_single_shot(result.all_messages())
                except ContentFilterError as exc:
                    note(messages, exc)
                    raise ProviderFailure(
                        f"Judge {kind} was declined by {model}"
                    ) from exc
                except (
                    APIConnectionError,
                    APIStatusError,
                    ModelAPIError,
                    UnexpectedModelBehavior,
                ) as exc:
                    note(messages, exc)
                    status = getattr(exc, "status_code", None)
                    if status == 413 or (
                        status == 400 and PROMPT_TOO_LONG.search(str(exc))
                    ):
                        # No configured ceiling: only the model's own context
                        # window can refuse a prompt for its size.
                        raise JudgeInputTooLarge(
                            "Answer and its cited documents exceed the judge's input capacity"
                        ) from exc
                    rejected = (
                        status is not None
                        and status not in {401, 403, 408, 429}
                        and status < 500
                    )
                    if rejected and primary:
                        raise EvaluationError(
                            f"Judge request rejected with HTTP {status}"
                        ) from exc
                    retries = (
                        self.config.output_retries
                        if isinstance(exc, UnexpectedModelBehavior)
                        else self.config.api_retries
                    )
                    if rejected or attempt >= retries:
                        if primary and status in {401, 403}:
                            # A wrong judge key must not turn every call into a fallback call.
                            raise EvaluationError(
                                f"Judge credential rejected with HTTP {status}"
                            ) from exc
                        raise ProviderFailure(
                            f"Judge {kind} exhausted {attempt + 1} attempts on {model}: {type(exc).__name__}"
                        ) from exc
                    continue
                except EvaluationError as exc:
                    note(messages, exc)
                    raise
            note(result.all_messages(), None)
            if result.usage.output_tokens > self.config.max_output_tokens:
                raise EvaluationError("Judge output exceeds its configured allowance")
            return result
        raise ProviderFailure(f"Judge {kind} produced no result on {model}")

    def complete(self, request: JudgeRequest) -> tuple[str, dict[str, Any]]:
        """Bridge an upstream worker to the shared asynchronous model client.

        Args:
            request: Rendered judge request with isolated question and source context.

        Returns:
            Text in the upstream format and auditable structured diagnostics.
        """
        return asyncio.run_coroutine_threadsafe(
            self.request(request), self.loop
        ).result()

    def close(self) -> None:
        """Close HTTP resources and stop the transport thread after verification."""
        other = getattr(self.model, "client", self.client)
        if other is not self.client:
            asyncio.run_coroutine_threadsafe(other.close(), self.loop).result()
        asyncio.run_coroutine_threadsafe(self.client.close(), self.loop).result()
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join()
        self.loop.close()


def require_single_shot(messages: Sequence[ModelMessage]) -> None:
    """Require a judgment to come from one tool-free model request and reply.

    Called by ModelTransport.request after every successful agent run, before
    the output is used. Judges register no tools and the run takes no history,
    so anything else means the grading call was not a single shot.

    Args:
        messages: Complete message list of one agent run, from all_messages().

    Raises:
        EvaluationError: The run holds more than one request or response, or
            the reply contains anything besides text and reasoning, such as a
            function, native or tool-search call.
    """
    requests = [message for message in messages if isinstance(message, ModelRequest)]
    responses = [message for message in messages if isinstance(message, ModelResponse)]
    if len(requests) != 1 or len(responses) != 1 or len(messages) != 2:
        raise EvaluationError("Judge run was not a single request and reply")
    if any(
        not isinstance(part, (TextPart, ThinkingPart)) for part in responses[0].parts
    ):
        raise EvaluationError(
            "Judge reply contained a tool call or other non-text part"
        )


class QuestionTransport:
    """Track exhausted failures which upstream scoring otherwise turns into zeros."""

    def __init__(
        self, transport: ModelTransport, requests: dict[str, JudgeRequest]
    ) -> None:
        """Create isolated failure and response state for one question.

        Args:
            transport: Shared model connection with a global request limit.
            requests: This question's upstream-prompt to contextual-request map.
        """
        self.transport = transport
        self.requests = requests
        self.failures: dict[tuple[int, str], str] = {}
        self.provider_failures: dict[tuple[int, str], str] = {}
        self.calls: list[dict[str, Any]] = []
        self.lock = threading.Lock()

    def factory(self, *, tools: None = None, quiet: bool = True) -> QuestionTransport:
        """Adapt the upstream get_llm signature without creating a harness.

        Args:
            tools: Upstream evaluator passes no tools.
            quiet: Upstream evaluator suppresses streaming console output.

        Returns:
            This question's isolated transport facade.
        """
        return self

    def generate(self, messages: list[Message]) -> Iterator[str]:
        """Return model text while distinguishing retried failures from valid grades.

        Args:
            messages: The upstream evaluator's single user prompt.

        Yields:
            A complete response in the exact format expected upstream.
        """
        prompt = messages[0].content
        request_key = (threading.get_ident(), prompt)
        try:
            request = self.requests[prompt]
            response, diagnostic = self.transport.complete(request)
        except Exception as exc:
            with self.lock:
                self.failures[request_key] = type(exc).__name__
                if isinstance(exc, ProviderFailure):
                    self.provider_failures[request_key] = type(exc).__name__
            raise
        with self.lock:
            self.failures.pop(request_key, None)
            self.provider_failures.pop(request_key, None)
            self.calls.append(
                {"prompt": request.prompt, "upstream_prompt": prompt, **diagnostic}
            )
        yield response
