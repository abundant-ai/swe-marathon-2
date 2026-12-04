"""Check the outgoing model and frame settings through both production entry points."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx2
import pytest
from openai import AsyncOpenAI
from pydantic_ai.exceptions import ModelHTTPError
from verifier.application.media import Capture
from verifier.judging import readers, visual


@pytest.mark.parametrize("path, effort", [("frames", "high"), ("reader", "medium")])
def test_astra_request(
    path: str, effort: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Inspect the request without awarding a score or contacting a model service.

    Args:
        path: Production frame judge or auxiliary structured reader.
        effort: Reasoning effort expected on that entry point.
        monkeypatch: Replace only the OpenAI HTTP transport.
        tmp_path: Private temporary destination for any attempted judgment.
    """
    requests: list[dict[str, Any]] = []

    def capture(request: httpx2.Request) -> httpx2.Response:
        """Record the serialized SDK request and return a deliberate HTTP error."""
        requests.append(json.loads(request.content))
        return httpx2.Response(
            400, json={"error": {"message": "End of transport check"}}
        )

    def client(max_retries: int) -> AsyncOpenAI:
        """Create an SDK client bound to the in-process test transport."""
        return AsyncOpenAI(
            api_key="local-test",
            max_retries=max_retries,
            http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(capture)),
        )

    with pytest.raises(ModelHTTPError):
        if path == "frames":
            monkeypatch.setattr(visual, "AsyncOpenAI", client)
            image = (
                Path(__file__).resolve().parents[1]
                / "environment/inputs/assets/brief/reference/keyframes/zone.jpg"
            )
            visual.judge_visual(
                visual.visual_agent(),
                "A map is visible.",
                (Capture("player", 0, image.read_bytes()),),
                (),
                tmp_path / "decision.json",
                evidence_type="state",
            )
        else:
            monkeypatch.setattr(readers, "AsyncOpenAI", client)
            readers.reader(
                visual.VisualDecision, "Inspect the supplied observation."
            ).run_sync("Read the label.")
    assert len(requests) == 1
    sent = requests[0]
    assert sent["model"] == "gpt-6-astra"
    assert sent["reasoning"]["effort"] == effort
    assert sent["text"]["format"]["type"] == "json_schema"
    assert sent["max_output_tokens"] == 8192
    assert "temperature" not in sent and "top_p" not in sent
    if path == "frames":
        images = [
            part
            for turn in sent["input"]
            for part in turn.get("content", [])
            if isinstance(part, dict) and part.get("type") == "input_image"
        ]
        assert [part["detail"] for part in images] == ["high"]
