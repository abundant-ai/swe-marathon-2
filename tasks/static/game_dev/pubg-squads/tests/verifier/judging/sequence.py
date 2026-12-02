"""Review long sessions in chronological groups while retaining their original frames and indices."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Literal

from pydantic_ai import Agent
from verifier.judging.visual import Capture, VisualDecision, judge_visual


def review_sequence(
    judge: Agent[None, VisualDecision],
    requirement: str,
    captures: tuple[Capture, ...],
    actions: tuple[str, ...],
    audit: Path,
    *,
    evidence_type: Literal["state", "sequence"] = "sequence",
    paired_tracks: bool = False,
    seating_reference: bool = False,
) -> VisualDecision:
    """Review all short sequences directly and index every frame of longer recordings.

    Args:
        judge: The calibrated visual reviewer used for both discovery and final assessment.
        requirement: Full behavior assessed across the independent player views.
        captures: Original frames, labeled by client and host or playback time.
        actions: Ordered operator actions for use alongside the frame evidence.
        audit: File for the final model observation. Page reviews are retained beside it.
        evidence_type: Whether the final decision needs temporal change or a static state.
        paired_tracks: Preserve the other track from the same recording at each selected moment.
        seating_reference: Include a contact example in the final assessment of a dining scene.

    Returns:
        A final decision grounded in original frames. The model also receives the sampling index.
    """
    indices = sorted(
        range(len(captures)), key=lambda i: (captures[i].elapsed_ms, captures[i].actor)
    )
    catalog = [
        {
            "index": i,
            "actor": captures[i].actor,
            "ms": captures[i].elapsed_ms,
            "sha256": hashlib.sha256(captures[i].image).hexdigest(),
        }
        for i in indices
    ]
    history = []
    level = 0
    while (
        len(indices) > 60 or sum(len(captures[i].image) for i in indices) > 18_000_000
    ):
        if len(indices) <= 6:
            break
        retained = set()
        # Overlap the edges so a transition crossing a page is visible on both sides.
        for page, start in enumerate(range(0, len(indices), 18)):
            members = indices[max(0, start - 2) : start + 18]
            page_path = audit.with_name(f"{audit.stem}-index-{level}-{page}.json")
            prompt = (
                "This is one time window from a longer recording. Identify up to six frame numbers showing "
                "events relevant to the following requirement, including wrong behavior. Prefer paired views "
                "and the moments immediately before and after a brief change. If none apply, return insufficient. "
                "Your selection indexes original frames for a separate complete review. Requirement: "
                + requirement
            )
            selection = judge_visual(
                judge,
                prompt,
                tuple(captures[i] for i in members),
                (),
                page_path,
                evidence_type="state",
            )
            if len(selection.frames) > 6:
                raise RuntimeError(
                    f"Visual indexing returned more than six requested frames. See {page_path.name}"
                )
            chosen = [members[i] for i in selection.frames]
            retained.update(chosen)
            if paired_tracks:
                # Separate tracks can begin late or skip frames. Never pair an unrelated time.
                for index in chosen:
                    for actor in {captures[i].actor for i in members} - {
                        captures[index].actor
                    }:
                        partner = min(
                            (i for i in members if captures[i].actor == actor),
                            key=lambda i: abs(
                                captures[i].elapsed_ms - captures[index].elapsed_ms
                            ),
                        )
                        if (
                            abs(
                                captures[partner].elapsed_ms
                                - captures[index].elapsed_ms
                            )
                            <= 250
                        ):
                            retained.add(partner)
            history.append(
                {
                    "level": level,
                    "page": page_path.name,
                    "original_indices": members,
                    "selected": chosen,
                }
            )
        for actor in {captures[i].actor for i in indices}:
            group = [i for i in indices if captures[i].actor == actor]
            retained.update((group[0], group[-1]))
            if paired_tracks:
                # Keep a common time history of each camera even when an indexer
                # selects only the first or last event from a multi-part route.
                for sample in range(12):
                    retained.add(group[round(sample * (len(group) - 1) / 11)])
        next_indices = [i for i in indices if i in retained]
        if len(next_indices) >= len(indices):
            # Every remaining view can matter (e.g. many different native clients).
            break
        indices = next_indices
        level += 1
    index_file = audit.with_name(audit.stem + "-frames.json")
    index_file.write_text(
        json.dumps(
            {"all_frames": catalog, "pages": history, "final_indices": indices},
            indent=2,
        )
    )
    note = (
        f"You see {len(indices)} original frames from {len(captures)} recorded samples. "
        "Times and client labels are authoritative. An operator input with no corresponding visible result "
        "does not establish its effect. If a required moment is missing, report insufficient."
    )
    return judge_visual(
        judge,
        requirement + " " + note,
        tuple(captures[i] for i in indices),
        actions,
        audit,
        evidence_type=evidence_type,
        seating_reference=seating_reference,
    )
