"""Lightweight ATIF trajectory writer (file-path image references, no base64 bloat)."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic_ai.messages import (
    BinaryContent,
    BinaryImage,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    ThinkingPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)


def _strip_binary(value: Any) -> Any:
    if isinstance(value, (BinaryImage, BinaryContent)):
        return f"<image:{value.media_type} {len(value.data)} bytes>"
    if isinstance(value, list):
        return [_strip_binary(v) for v in value]
    if isinstance(value, dict):
        return {k: _strip_binary(v) for k, v in value.items()}
    return value


def write_atif_trajectory(
    messages: list[ModelMessage],
    out_path: Path,
    *,
    agent_name: str,
    model_name: str,
    agent_version: str = "0.1.0",
    early_termination_reason: str | None = None,
) -> Path:
    """Write an ATIF v1.2 trajectory.json from Pydantic AI messages."""
    steps: list[dict[str, Any]] = []
    total_input = 0
    total_output = 0
    total_cached = 0

    for msg in messages:
        ts = getattr(msg, "timestamp", None)
        ts_str = (
            ts.isoformat()
            if isinstance(ts, datetime)
            else datetime.now(UTC).isoformat()
        )

        if isinstance(msg, ModelRequest):
            user_texts: list[str] = []
            observations: list[dict[str, Any]] = []
            for part in msg.parts:
                if isinstance(part, UserPromptPart):
                    content = part.content
                    if isinstance(content, str):
                        user_texts.append(content)
                    else:
                        user_texts.append(
                            "\n".join(str(_strip_binary(item)) for item in content)
                        )
                elif isinstance(part, ToolReturnPart):
                    observations.append(
                        {
                            "source_call_id": part.tool_call_id,
                            "content": _strip_binary(part.content),
                        }
                    )
            if user_texts:
                steps.append(
                    {
                        "step_id": len(steps) + 1,
                        "timestamp": ts_str,
                        "source": "user",
                        "message": "\n".join(user_texts),
                    }
                )
            if observations and steps and steps[-1].get("source") == "agent":
                steps[-1]["observation"] = {"results": observations}

        elif isinstance(msg, ModelResponse):
            texts: list[str] = []
            thoughts: list[str] = []
            tool_calls: list[dict[str, Any]] = []
            for part in msg.parts:
                if isinstance(part, TextPart):
                    texts.append(part.content)
                elif isinstance(part, ThinkingPart):
                    thoughts.append(part.content)
                elif isinstance(part, ToolCallPart):
                    tool_calls.append(
                        {
                            "tool_call_id": part.tool_call_id,
                            "function_name": part.tool_name,
                            "arguments": part.args_as_dict(),
                        }
                    )

            usage = msg.usage
            metrics: dict[str, Any] = {}
            if usage:
                if usage.input_tokens:
                    total_input += usage.input_tokens
                    metrics["prompt_tokens"] = usage.input_tokens
                if usage.output_tokens:
                    total_output += usage.output_tokens
                    metrics["completion_tokens"] = usage.output_tokens
                cached = getattr(usage, "cache_read_tokens", 0) or 0
                if cached:
                    total_cached += cached
                    metrics["cached_tokens"] = cached

            step: dict[str, Any] = {
                "step_id": len(steps) + 1,
                "timestamp": ts_str,
                "source": "agent",
                "model_name": msg.model_name or model_name,
                "message": "\n".join(texts),
            }
            if thoughts:
                step["reasoning_content"] = "\n".join(thoughts)
            if tool_calls:
                step["tool_calls"] = tool_calls
            if metrics:
                step["metrics"] = metrics
            steps.append(step)

    payload: dict[str, Any] = {
        "schema_version": "ATIF-v1.2",
        "session_id": str(uuid.uuid4()),
        "agent": {
            "name": agent_name,
            "version": agent_version,
            "model_name": model_name,
        },
        "steps": steps,
        "final_metrics": {
            "total_prompt_tokens": total_input or None,
            "total_completion_tokens": total_output or None,
            "total_cached_tokens": total_cached or None,
        },
    }
    if early_termination_reason:
        payload["extra"] = {"early_termination_reason": early_termination_reason}

    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_suffix(out_path.suffix + ".tmp")
    tmp_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    tmp_path.replace(out_path)
    return out_path
