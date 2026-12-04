"""Pin the auxiliary game readers and retain provenance for each model response."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from urllib.parse import urlsplit

import logfire
from openai import AsyncOpenAI
from pydantic import BaseModel
from pydantic_ai import Agent, NativeOutput
from pydantic_ai.messages import UserContent
from pydantic_ai.models.openai import OpenAIResponsesModel, OpenAIResponsesModelSettings
from pydantic_ai.providers.openai import OpenAIProvider
from verifier.judging.visual import HTTP_RETRIES, MODEL, OUTPUT_RETRIES

SETTINGS = OpenAIResponsesModelSettings(
    openai_reasoning_effort="medium", max_tokens=8192
)


def reader[T: BaseModel](schema: type[T], prompt: str) -> Agent[None, T]:
    """Configure a structured reader on the authorized model endpoint.

    Args:
        schema: Concrete type expected by the consumer of this observation.
        prompt: Complete fixed instructions for the observation.

    Returns:
        A reader with explicit transport, sampling, and structured output settings.
    """
    provider = OpenAIProvider(openai_client=AsyncOpenAI(max_retries=HTTP_RETRIES))
    return Agent(
        OpenAIResponsesModel(MODEL, provider=provider),
        output_type=NativeOutput(schema),
        instructions=prompt,
        model_settings=SETTINGS,
        retries=OUTPUT_RETRIES,
    )


def observe[T: BaseModel](
    agent: Agent[None, T],
    name: str,
    prompt: str,
    schema: type[T],
    content: str | Sequence[UserContent],
) -> T:
    """Run a reader and attach its configuration and actual response identity to its original trace.

    Args:
        agent: Reader constructed with the fixed instructions, schema, and settings.
        name: Reader's public method name in the private Logfire project.
        prompt: Exact instructions bound to this reader.
        schema: Concrete output schema requested from the model.
        content: Numbered source text or host-captured native media.

    Returns:
        The schema-validated observation returned by this exact model call.
    """
    digest = hashlib.sha256
    with logfire.span("swem2.pubg-squads.test_accuracy.jugde." + name) as trace:
        result = agent.run_sync(content)
        response = result.response
        for key, value in {
            "configured_model": MODEL,
            "model_settings": dict(SETTINGS),
            "retry_limits": {
                "transport": HTTP_RETRIES,
                "structured_output": OUTPUT_RETRIES,
            },
            "provider_host": urlsplit(str(agent.model.base_url)).hostname,
            "resolved_model": response.model_name,
            "response_id": response.provider_response_id,
            "response_time": response.timestamp.isoformat(),
            "finish_reason": response.finish_reason,
            "prompt_sha256": digest(prompt.encode()).hexdigest(),
            "schema_sha256": digest(
                json.dumps(schema.model_json_schema(), sort_keys=True).encode()
            ).hexdigest(),
            "structured_output": result.output.model_dump(mode="json"),
        }.items():
            if value is not None:
                trace.set_attribute(key, value)
        return result.output
