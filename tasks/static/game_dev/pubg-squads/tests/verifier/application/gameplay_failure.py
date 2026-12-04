"""Resolve observed game defects without misattributing a recorder or infrastructure failure."""

from __future__ import annotations

import json
from pathlib import Path

from pydantic_ai import Agent
from verifier.application.controller import Room
from verifier.application.review import Evidence, review_evidence
from verifier.judging.visual import VisualDecision
from verifier.scoring import CheckResult


class IncompleteInteraction(RuntimeError):
    """An attempted player operation whose outcome needs a review of the captured gameplay."""


def review_interaction(
    room: Room,
    judge: Agent[None, VisualDecision],
    check: str,
    requirement: str,
    error: IncompleteInteraction,
    output: Path,
) -> CheckResult:
    """Attribute a failed interaction only when independent captured evidence shows a defect.

    Args:
        room: Room whose supervisor retained actual input and screen events.
        judge: Calibrated visual reviewer, independent of the input planner.
        check: Public criterion affected by the failed operation.
        requirement: Exact gameplay behavior being exercised.
        error: Observation that stopped the normal numeric or gameplay check.
        output: Directory for this attempt's evidence and judge response.

    Returns:
        A zero-credit result for this criterion when the evidence contradicts its requirement.

    Raises:
        RuntimeError: The evidence cannot distinguish a game defect from an acquisition failure.
    """
    frames, inputs = [], []
    journal = room.root / "events.jsonl"
    if not journal.is_file():
        raise RuntimeError(
            f"{check}: no native event history for the interrupted route"
        )
    with journal.open() as stream:
        for line in stream:
            event = json.loads(line)
            if event["op"] == "frame":
                frames.append(event)
            frames.extend(event.get("frames", []))
            if (
                event.get("delivered")
                or event.get("paired_inputs")
                or event["op"] in {"launch", "close"}
            ):
                inputs.append(
                    {
                        key: event[key]
                        for key in (
                            "slot",
                            "op",
                            "sequence",
                            "ms",
                            "input",
                            "paired_inputs",
                            "delivered",
                        )
                        if key in event
                    }
                )
    if not frames or not inputs:
        raise RuntimeError(
            f"{check}: no native captures and controls for the interrupted route"
        )
    evidence = Evidence(tuple(frames), tuple(inputs), "interrupted", "")
    result = review_evidence(
        judge,
        room,
        check,
        requirement
        + " Only mark this contradicted if the captured player actions reached the relevant situation and show a specific wrong outcome. An unattempted interaction or an unreadable screen is insufficient.",
        evidence,
        output,
    )
    if result.status != "failed":
        raise RuntimeError(f"{check}: required measurement unavailable. {error}")
    return result
