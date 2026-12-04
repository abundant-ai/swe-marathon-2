"""Judge the chronological images saved by a prescribed multiplayer trace."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from pydantic_ai import Agent
from verifier.judging.sequence import review_sequence
from verifier.judging.visual import Capture, VisualDecision


def judge_script(
    judge: Agent[None, VisualDecision],
    directory: Path,
    objective: str,
    checkpoints: tuple[str, ...],
    observers: tuple[int, ...],
    *,
    seating_reference: bool = False,
) -> VisualDecision:
    """Review the original photos from each named seat, with the actual input receipts.

    Args:
        judge: Independent multimodal reviewer.
        directory: Verifier-owned capture directory containing the index and named PNGs.
        objective: Behavior this route is intended to show.
        checkpoints: Required names in the order specified by the trusted trace.
        observers: The independent seats whose views the route requires at every checkpoint.
        seating_reference: Show the reviewer a separate illustration of supported and hovering poses.

    Returns:
        A decision citing actual frame indices. An unclear view can be insufficient.

    Raises:
        ValueError: The capture index is incomplete or names a changed or misplaced file.
    """
    index = json.loads((directory / "summary.json").read_text())
    required = {(point, seat) for point in checkpoints for seat in observers}
    rows = index["shots"]
    if (
        tuple(dict.fromkeys(row["checkpoint"] for row in rows)) != checkpoints
        or {(row["checkpoint"], row["slot"]) for row in rows} != required
        or len({row["name"] for row in rows}) != len(rows)
    ):
        raise ValueError(
            "The scripted capture is missing an ordered checkpoint or player view"
        )
    captures = []
    for row in rows:
        name = row["name"]
        if Path(name).name != name or not name.endswith(".png"):
            raise ValueError("Invalid named frame")
        image = (directory / "shots" / name).read_bytes()
        if hashlib.sha256(image).hexdigest() != row["sha256"]:
            raise ValueError(f"Frame digest mismatch for {name}")
        captures.append(Capture(str(row["slot"]), row["elapsed_ms"], image))
    return review_sequence(
        judge,
        objective
        + " A checkpoint names the action the operator attempted. Base the finding on "
        "what the pictures show. If the starting condition or the relevant view is missing, "
        "mark the evidence insufficient.",
        tuple(captures),
        tuple(json.dumps(event) for event in index["inputs"]),
        directory / "frame-judgment.json",
        paired_tracks=True,
        seating_reference=seating_reference,
    )
