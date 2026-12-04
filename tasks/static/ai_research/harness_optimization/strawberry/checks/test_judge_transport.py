"""Exercise native structured decisions and repairs with the real client and no network."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import logfire
import pytest
from openai import AsyncOpenAI
from verifier import judging


@pytest.mark.parametrize("kind", ["recall", "precision", "tool", "artifact"])
def test_structured_judgment_repairs_unknown_id(
    kind: judging.Kind, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Return an unknown item first, then a valid decision using the native schema.

    Args:
        kind: A deployed semantic judgment role.
        tmp_path: Receives the raw decisions and usage, as in a real visit.
        monkeypatch: Redirect only the HTTP transport to an in-process responder.
    """
    requests: list[dict[str, Any]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        """Simulate the provider's two responses to an item-level schema repair."""
        requests.append(json.loads(request.read()))
        item = {
            "id": "wrong" if len(requests) == 1 else "handoff",
            "score": 2,
            "reason": "The owner matches.",
        }
        if kind == "precision":
            item["target"] = True
        text = json.dumps({"items": [item]})
        return httpx.Response(
            200,
            json={
                "id": f"resp_test_{len(requests)}",
                "object": "response",
                "created_at": 1,
                "model": "gpt-6.1-sol-2026-10-14",
                "status": "completed",
                "parallel_tool_calls": False,
                "tool_choice": "auto",
                "tools": [],
                "output": [
                    {
                        "type": "message",
                        "id": "msg_test",
                        "role": "assistant",
                        "status": "completed",
                        "content": [
                            {"type": "output_text", "text": text, "annotations": []}
                        ],
                    }
                ],
                "usage": {
                    "input_tokens": 10,
                    "output_tokens": 5,
                    "total_tokens": 15,
                    "input_tokens_details": {"cached_tokens": 0},
                    "output_tokens_details": {"reasoning_tokens": 0},
                },
            },
        )

    def client(**kwargs: Any) -> AsyncOpenAI:
        """Use the same SDK client with a transport that cannot send network requests."""
        return AsyncOpenAI(
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond)),
            **kwargs,
        )

    monkeypatch.setenv("STRAWBERRY_SOL_KEY", "offline-test")
    monkeypatch.setattr(
        judging,
        "logfire",
        logfire.configure(local=True, send_to_logfire=False, console=False),
    )
    monkeypatch.setattr(judging, "AsyncOpenAI", client)
    path = tmp_path / "judgments.jsonl"
    result = judging.assess(kind, {"handoff": "A confirmed owner"}, {}, path)
    assert len(requests) == 2 and result[0]["id"] == "handoff"
    assert all(
        r["model"] == "gpt-6.1-sol" and r["reasoning"]["effort"] == "high"
        for r in requests
    )
    assert all(r["text"]["format"]["strict"] for r in requests)
    record = json.loads(path.read_text())
    assert record["items"] == result and record["usage"]["output_tokens"] == 10
    # Enough to audit the call later: what was asked, what came back, and from
    # which model revision and responses.
    assert record["model"] == "gpt-6.1-sol"
    assert record["model_resolved"] == "gpt-6.1-sol-2026-10-14"
    assert record["response_ids"] == ["resp_test_1", "resp_test_2"]
    assert record["requests"] == 2 and record["kind"] == kind
    assert record["input"] == {"items": {"handoff": "A confirmed owner"}, "context": {}}
    exchange = json.dumps(record["exchange"])
    assert "A confirmed owner" in exchange and "The owner matches." in exchange
    assert record["settings"]["request_retries"] == 3
    assert len(record["prompt_sha256"]) == 64 and record["seconds"] >= 0


def test_judge_requests_share_one_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Hold simultaneous Sol requests to the configured limit and keep whole trace lines.

    Args:
        tmp_path: Receives one shared trace written by every caller.
        monkeypatch: Replace the agent with a slow in-process double; no network.
    """
    import asyncio
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from types import SimpleNamespace

    active = 0
    peak = 0
    guard = threading.Lock()

    class SlowAgent:
        """Stand in for the judge and record how many requests overlap."""

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            """Accept the production constructor arguments."""

        def output_validator(self, function: Any) -> Any:
            """Accept the production validator registration."""
            return function

        async def run(self, prompt: str, deps: tuple[str, ...]) -> Any:
            """Hold the request open briefly, then return one decision per ID."""
            nonlocal active, peak
            with guard:
                active += 1
                peak = max(peak, active)
            await asyncio.sleep(0.05)
            with guard:
                active -= 1
            items = [
                judging.Decision(id=key, score=2, reason="x" * 20000) for key in deps
            ]
            return SimpleNamespace(
                output=SimpleNamespace(items=items),
                usage=SimpleNamespace(input_tokens=1, output_tokens=1),
                all_messages=list,
                all_messages_json=lambda: b"[]",
            )

    monkeypatch.setenv("STRAWBERRY_SOL_KEY", "test-key")
    monkeypatch.setattr(judging, "Agent", SlowAgent)
    monkeypatch.setattr(judging, "_requests", threading.BoundedSemaphore(2))
    trace = tmp_path / "judgments.jsonl"
    with ThreadPoolExecutor(max_workers=8) as pool:
        jobs = [
            pool.submit(judging.assess, "recall", {f"p{i}": "fact"}, {}, trace)
            for i in range(8)
        ]
        rows = [job.result() for job in jobs]
    assert peak == 2
    assert [r[0]["id"] for r in rows] == [f"p{i}" for i in range(8)]
    lines = trace.read_text().splitlines()
    assert len(lines) == 8 and all(json.loads(line)["items"] for line in lines)


def test_judge_concurrency_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    """Default to 16 simultaneous requests and never fall below one."""
    monkeypatch.delenv("STRAWBERRY_JUDGE_CONCURRENCY", raising=False)
    assert judging.judge_concurrency() == 16
    monkeypatch.setenv("STRAWBERRY_JUDGE_CONCURRENCY", "0")
    assert judging.judge_concurrency() == 1
    monkeypatch.setenv("STRAWBERRY_JUDGE_CONCURRENCY", "40")
    assert judging.judge_concurrency() == 40
