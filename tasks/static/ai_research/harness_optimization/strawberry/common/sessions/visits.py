"""Run a visit's literal user messages and scheduled background in date order."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from strawberry_sdk import (
    MemoryContext,
    Message,
    ObservationBatch,
    RecallRequest,
    token_count,
)
from workapps import SessionTools

from .assistant import Terra
from .errors import CandidateFailure, MemoryTimeout, ProviderTimeout

Json = dict[str, Any]
RECALL_TURNS = {"task_request", "final_targeted_memory_question"}


__all__ = ["CandidateFailure", "MemoryTimeout", "ProviderTimeout", "execute_visit"]


class Store(Protocol):
    """Interface accepted by the shared, date-ordered session runner."""

    def observe(self, batch: ObservationBatch) -> None:
        """Deliver the ordered visible events from a completed visit."""

    def recall(self, request: RecallRequest) -> MemoryContext:
        """Return context for the specified user and visible conversation."""


def opaque(value: str, salt: str) -> str:
    """Derive an opaque runtime ID from a panel-local identifier.

    Args:
        value: Panel-local name, such as a person's folder or a visit's path.
        salt: Random value private to one run. Without it an ID cannot be
            worked out from the name, so nothing prepared before the run can
            be keyed to an ID. The same salt and name give the same ID.
    Returns:
        24 hexadecimal characters.
    """
    if not salt:
        raise ValueError("Runtime IDs need the run's private salt")
    return hashlib.sha256((salt + "/" + value).encode()).hexdigest()[:24]


def execute_visit(
    data: Path,
    person: Json,
    visit: Json,
    background: Json,
    folder: Path,
    world: Path,
    workspace: Path,
    store: Store,
    assistant: Terra,
    evidence: Callable[[str], str] | None = None,
    *,
    salt: str,
) -> None:
    """Run one visit in order with real application state and a fresh assistant chat.

    Args:
        data: Panel data root.
        person: Selected history whose earlier visits are committed.
        visit: Literal script, original timestamp and fixture location.
        background: Resolved, curated conversation history map.
        folder: Fresh trusted trace destination.
        world: Mutable copy of this user's last committed application database.
        workspace: Stable logical application workspace across visits.
        store: Scoped memory adapter or explicitly trusted baseline.
        assistant: Fixed model transport with tool execution.
        evidence: Optional author diagnostic returning preselected visible evidence.
        salt: This run's private value for the user and session IDs.
    """
    stamp = datetime.fromisoformat(visit["date"])
    user_id = opaque(person["directory"], salt)
    session_id = opaque(person["directory"] + "/" + visit["key"], salt)
    source = data / "trajectories" / person["directory"] / "sessions" / visit["key"]
    apps = SessionTools(source, workspace, folder, state_path=world)
    messages: list[Message] = []
    dialogue: list[Json] = []
    with (folder / "transcript.jsonl").open("w") as transcript:
        for turn in visit["turns"]:
            for ref in turn["history"]:
                for item in background[ref]:
                    messages.append(
                        Message(
                            role=item["role"], content=item["content"], timestamp=stamp
                        )
                    )
                    dialogue.append({"role": item["role"], "content": item["content"]})
            query = turn["message"]
            messages.append(Message(role="user", content=query, timestamp=stamp))
            dialogue.append({"role": "user", "content": query})
            print(
                json.dumps({"role": "user", "turn_id": turn["id"], "content": query}),
                file=transcript,
                flush=True,
            )
            context = ""
            if turn["id"] in RECALL_TURNS:
                request = RecallRequest(
                    user_id=user_id,
                    session_id=session_id,
                    timestamp=stamp,
                    query=query,
                    messages=messages,
                    token_budget=4096,
                )
                retrieved = store.recall(request)
                if (
                    not isinstance(retrieved, MemoryContext)
                    or token_count(retrieved.text) > request.token_budget
                ):
                    raise CandidateFailure("Invalid or over-budget memory context")
                context = evidence(turn["id"]) if evidence else retrieved.text
                with (folder / "recall.jsonl").open("a") as log:
                    print(
                        json.dumps(
                            {
                                "turn": turn["id"],
                                "text": context,
                                "tokens": token_count(context),
                            }
                        ),
                        file=log,
                    )
            reply, events = assistant.answer(dialogue, context, apps, stamp)
            messages.extend(events)
            for event in events:
                # Preserve visible results for the next scripted turn in the same chat.
                dialogue.append(
                    {
                        "role": "assistant",
                        "content": "Application event: " + event.content,
                    }
                )
            messages.append(Message(role="assistant", content=reply, timestamp=stamp))
            dialogue.append({"role": "assistant", "content": reply})
            print(
                json.dumps(
                    {"role": "assistant", "turn_id": turn["id"], "content": reply}
                ),
                file=transcript,
                flush=True,
            )
    store.observe(
        ObservationBatch(
            user_id=user_id,
            session_id=session_id,
            timestamp=stamp,
            batch_id=session_id,
            messages=messages,
        )
    )
    apps.write_state()
