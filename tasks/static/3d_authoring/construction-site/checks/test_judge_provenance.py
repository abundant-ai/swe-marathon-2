"""Exercise judgment provenance through the same SDK and trace exporter as grading."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import sys
from pathlib import Path
from unittest.mock import patch

try:
    import httpx2 as httpx
except ImportError:  # The previous OpenAI SDK used the original HTTPX package.
    import httpx
import pytest
from openai import AsyncOpenAI
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from crossing_judge import bridge_request
from pydantic import ValidationError
from visual_judge import HERE, CrewGrade, JudgeRequest, judge, stage_requests


def test_worker_sightings_are_distinct() -> None:
    """Reject a copied description of the same worker in two overlapping views."""
    with pytest.raises(ValidationError, match="Identify each worker once"):
        CrewGrade.model_validate(
            {
                "view": "front",
                "quarters": 4,
                "reason": "Includes a signaler.",
                "people": [
                    {
                        "view": "front",
                        "landmark_and_pose": "By the road lifting a hand.",
                    },
                    {
                        "view": "rear",
                        "landmark_and_pose": " by the ROAD lifting a hand ",
                    },
                ],
            }
        )


def simulated_provider(request: httpx.Request) -> httpx.Response:
    """Respond to a real typed API request with distinctive, per-stage server identities.

    Args:
        request: Serialized Chat Completions request emitted by Pydantic AI.
    Returns:
        A valid strict result containing a model revision and backend fingerprint
        that differ from the requested model alias.
    """
    wire = json.loads(request.content)
    assert wire["reasoning_effort"] == "low" and "temperature" not in wire
    schema = wire["response_format"]["json_schema"]
    name = schema["name"]
    value: str | dict[str, str | int | bool] = "Fixture observation."
    if name != "BlindDescription":
        value = {"reason": "Fixture observation.", "view": "front"}
        value["present" if name == "VisibleDefects" else "quarters"] = (
            False if name == "VisibleDefects" else 4
        )
    choices = {key: value for key in schema["schema"]["properties"]}
    if name == "Fabrication":
        choices = {
            key: {
                "reason": "Fixture bridge observation.",
                "view": "side",
                "quarters": 4,
            }
            for key in choices
        }
    if name == "VisualChecklist":
        choices["workers"] = dict(
            value, people=[{"view": "front", "landmark_and_pose": "At the sign."}]
        )
    return httpx.Response(
        200,
        json={
            "id": f"response-{name}",
            "model": f"revision-{name}",
            "system_fingerprint": f"server-{name}",
            "created": 1,
            "object": "chat.completion",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": json.dumps(choices)},
                }
            ],
        },
    )


def test_provenance(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Require all five SDK stage calls to archive settings, identity and input hashes.

    Args:
        tmp_path: Isolated destination for grade and telemetry artifacts.
        monkeypatch: Replaces credentials with a dummy and disables external telemetry.
    """
    monkeypatch.setenv("OPENAI_API_KEY", "local-fixture")
    monkeypatch.delenv("LOGFIRE_TOKEN", raising=False)
    client = AsyncOpenAI(
        api_key="local-fixture",
        base_url="https://fixture.invalid/v1",
        http_client=httpx.AsyncClient(
            transport=httpx.MockTransport(simulated_provider)
        ),
    )
    refs = HERE / "references"
    with patch("visual_judge.AsyncOpenAI", return_value=client):
        result = asyncio.run(judge(refs, refs, tmp_path))
    requests = [
        *stage_requests(refs, refs),
        *stage_requests(refs, refs, result["blind"]),
        bridge_request(refs, refs),
    ]
    for stage in requests:
        row = result["stages"][stage.stage]
        assert row == json.loads(
            (tmp_path / f"{stage.stage}-provenance.json").read_bytes()
        )
        assert row["provider_model"] == f"revision-{stage.schema.__name__}"
        assert row["system_fingerprint"] == f"server-{stage.schema.__name__}"
        assert row["provider_response_id"] == f"response-{stage.schema.__name__}"
        assert row["model_settings"]["openai_reasoning_effort"] == "low"
        assert (
            row["rubric_sha256"]
            == hashlib.sha256((HERE / "rubric.json").read_bytes()).hexdigest()
        )
        assert (
            row["views_sha256"]
            == hashlib.sha256((HERE / "views.json").read_bytes()).hexdigest()
        )
        assert all(row[k] == v for k, v in stage.fingerprints().items())
        changed = JudgeRequest(
            stage.stage, stage.schema, [*stage.parts, "different instruction"]
        )
        assert (
            changed.fingerprints()["stage_prompt_sha256"] != row["stage_prompt_sha256"]
        )

    spans = []
    for line in (tmp_path / "judge-spans.jsonl").read_text().splitlines():
        export = ExportTraceServiceRequest.FromString(
            base64.b64decode(json.loads(line)["otlp_base64"])
        )
        for resource in export.resource_spans:
            for scope in resource.scope_spans:
                spans.extend(scope.spans)
    stage_count = 0
    for span in spans:
        attrs = {item.key: item.value.string_value for item in span.attributes}
        if "phase" in attrs:
            row = result["stages"][attrs["phase"]]
            assert attrs["provider_model"] == row["provider_model"]
            assert attrs["stage_prompt_sha256"] == row["stage_prompt_sha256"]
            stage_count += 1
    assert stage_count == 5
