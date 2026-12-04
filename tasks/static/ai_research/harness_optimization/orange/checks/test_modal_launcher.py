"""Exercise inference preflight without allocating a cloud environment."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest
from openai import AsyncOpenAI, RateLimitError
from run_modal_oracle import preflight_inference


@pytest.fixture
def preflight_task(tmp_path: Path) -> Path:
    """Create distinct configured models to detect accidental policy defaults.

    Args:
        tmp_path: Isolated test workspace, containing no credentials.

    Returns:
        Minimal packaged-task inputs used by the launcher preflight.
    """
    resources = tmp_path / "environment/resources"
    resources.mkdir(parents=True)
    (resources / "resources.json").write_text(
        json.dumps({"generation": {"model": "assistant-canary"}})
    )
    solution = tmp_path / "solution/app"
    solution.mkdir(parents=True)
    (solution / "oracle-config.json").write_text(
        json.dumps({"reasoning_effort": "medium", "request_timeout_seconds": 3})
    )
    (tmp_path / "task.toml").write_text(
        '[verifier.env]\nORANGE_JUDGE_MODEL="judge-canary"\n'
        'ORANGE_JUDGE_REASONING="high"\nORANGE_JUDGE_REQUEST_TIMEOUT_SEC="7"\n'
    )
    return tmp_path


def test_preflight_exercises_both_configured_models(preflight_task: Path) -> None:
    """Require real Responses requests rather than a model-list health check.

    Args:
        preflight_task: Configuration with distinct assistant and judge models.
    """
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        """Record the request and return a valid, token-limited API response.

        Args:
            request: Synthetic request made by the real OpenAI client.

        Returns:
            Successful response with no generated text, as an exhausted token
            budget must not be confused with exhausted account credits.
        """
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "id": f"response-{len(requests)}",
                "object": "response",
                "created_at": 0,
                "status": "incomplete",
                "model": json.loads(request.content)["model"],
                "output": [],
            },
        )

    async def exercise() -> dict[str, str]:
        """Run the probe with an isolated mocked client and return response IDs."""
        async with AsyncOpenAI(
            api_key="test-only",
            max_retries=0,
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond)),
        ) as client:
            return await preflight_inference(preflight_task, client)

    results = asyncio.run(exercise())
    assert results == {"assistant-canary": "response-1", "judge-canary": "response-2"}
    assert all(
        request.method == "POST" and request.url.path == "/v1/responses"
        for request in requests
    )
    assert [
        json.loads(request.content)["reasoning"]["effort"] for request in requests
    ] == ["medium", "high"]
    assert [request.extensions["timeout"]["read"] for request in requests] == [3.0, 7.0]


def test_preflight_stops_on_exhausted_credits(preflight_task: Path) -> None:
    """Propagate billing failure without retrying or probing another model.

    Args:
        preflight_task: Minimal inputs whose assistant is checked first.
    """
    calls: list[httpx.Request] = []

    def reject(request: httpx.Request) -> httpx.Response:
        """Return the observed billing failure without contacting a provider.

        Args:
            request: Synthetic inference request retained to count attempts.

        Returns:
            The credit-exhaustion error that must prevent GPU startup.
        """
        calls.append(request)
        return httpx.Response(
            429,
            json={
                "error": {"code": "credit_balance_exhausted", "message": "No credits"}
            },
        )

    async def exercise() -> None:
        """Close the mocked client even when the probe propagates a billing error."""
        async with AsyncOpenAI(
            api_key="test-only",
            max_retries=0,
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(reject)),
        ) as client:
            await preflight_inference(preflight_task, client)

    with pytest.raises(RateLimitError) as failure:
        asyncio.run(exercise())
    assert failure.value.code == "credit_balance_exhausted"
    assert len(calls) == 1
