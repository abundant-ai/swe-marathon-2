"""Public interface observations, executed only as the unprivileged candidate."""

from __future__ import annotations

import asyncio
import importlib
import inspect
import json
import sys
import threading
from contextvars import ContextVar
from functools import wraps
from pathlib import Path
from types import FrameType
from typing import Any


def main() -> None:
    """Perform one observation and append a JSON result after application output.

    A profile hook observes calls to the exported functions, including references
    imported under aliases. It is behavioral evidence, not a security sandbox.
    """
    request = json.loads(sys.stdin.read())
    sys.path.insert(0, str(Path.cwd()))
    module = importlib.import_module("main")
    operation = request["operation"]
    calls: set[str] = set()
    events: list[dict[str, object]] = []
    frames: dict[int, int] = {}
    retained_frames: list[FrameType] = []
    trace_lock = threading.RLock()
    codes = {
        inspect.unwrap(getattr(module, name)).__code__: name
        for name in ("ingest", "retrieve", "generate")
    }

    def record_call(frame: FrameType, event: str, arg: object) -> None:
        """Record entry into exported application functions.

        Args:
            frame: Executing Python frame.
            event: Profiler event name.
            arg: Profiler payload; unused for call events.
        """
        if event != "call" or frame.f_code not in codes:
            return
        with trace_lock:
            if id(frame) not in frames:
                retained_frames.append(frame)
            name = codes[frame.f_code]
            calls.add(name)
            identity = frames.setdefault(id(frame), len(frames))
            ancestors = []
            parent = frame.f_back
            while parent is not None:
                if parent.f_code in codes:
                    ancestors.append(
                        {
                            "name": codes[parent.f_code],
                            "id": frames.setdefault(id(parent), len(frames)),
                        }
                    )
                parent = parent.f_back
            active_generation = generation_context.get()
            if name == "generate" and active_generation is not None:
                identity = active_generation
            if name == "retrieve" and active_generation is not None:
                ancestors.append({"name": "generate", "id": active_generation})
            event_row = {
                "name": name,
                "id": identity,
                "query": frame.f_locals.get("query"),
                "method": frame.f_locals.get("retrieval_method"),
                "ancestors": ancestors,
            }
            if name == "ingest" and "event" in frame.f_locals:
                event_row["ingest_event"] = frame.f_locals["event"].model_dump(
                    mode="json"
                )
            if event_row not in events:
                events.append(event_row)

    generation_context: ContextVar[str | None] = ContextVar(
        "generation_context", default=None
    )
    generation_count = 0
    original_generate = module.generate

    @wraps(original_generate)
    async def tracked_generate(query: str) -> Any:
        """Propagate invocation ancestry across asyncio child tasks.

        Args:
            query: Question passed through unchanged to the candidate function.

        Returns:
            The candidate's original generated result.
        """
        nonlocal generation_count
        with trace_lock:
            generation_count += 1
            generation_id = f"generation-{generation_count}"
        token = generation_context.set(generation_id)
        try:
            return await original_generate(query)
        finally:
            generation_context.reset(token)

    module.generate = tracked_generate

    value: object = None
    exit_code = 0
    threading.setprofile(record_call)
    sys.setprofile(record_call)
    try:
        payload = request["payload"]
        if operation == "ingest":
            payload = module.IngestEvent.model_validate(payload)
        if operation == "retrieve":
            payload = (
                payload
                if isinstance(payload, dict)
                else {"query": payload, "retrieval_method": "hybrid"}
            )
            value = asyncio.run(module.retrieve(**payload))
        else:
            value = asyncio.run(getattr(module, operation)(payload))
        if operation == "ingest":
            assert value is None, "ingest must return None"
        else:
            expected = (
                module.RetrievedItem
                if operation == "retrieve"
                else module.GeneratedAnswer
            )
            assert isinstance(value, expected), (
                f"{operation} must return a {expected.__name__} instance"
            )
            value = value.model_dump(mode="json")
    finally:
        sys.setprofile(None)
        threading.setprofile(None)
    with trace_lock:
        observed_calls = sorted(calls)
        observed_events = list(events)
    print(
        "\nORANGE_PROBE="
        + json.dumps(
            {
                "value": value,
                "calls": observed_calls,
                "exit_code": exit_code,
                "events": observed_events,
            }
        )
    )


if __name__ == "__main__":
    main()
