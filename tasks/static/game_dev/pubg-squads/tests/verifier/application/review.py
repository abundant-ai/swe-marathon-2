"""Collect bounded evidence by playing a scenario, then request an independent review."""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from pydantic_ai import Agent
from verifier.application.controller import Room
from verifier.judging.pilot import Plan, plan_moves
from verifier.judging.readouts import read_loadout
from verifier.judging.sequence import review_sequence
from verifier.judging.visual import Capture, VisualDecision
from verifier.scoring import CheckResult


@dataclass(frozen=True)
class Evidence:
    """Only private captures, verifier requests and their times can support a decision."""

    views: tuple[dict, ...]
    inputs: tuple[dict, ...]
    status: str
    reason: str
    sounds: tuple[dict, ...] = ()


def exercise(
    room: Room,
    pilot: Agent[None, Plan],
    objective: str,
    observers: tuple[int, ...],
    *,
    turns: int = 16,
    burst: bool = False,
    audio: bool = False,
    player_guide: str = "",
    input_slots: tuple[int, ...] | None = None,
    contested_claim: bool = False,
) -> Evidence:
    """Give the game ordinary inputs while keeping before and after views of relevant clients.

    Args:
        room: Trusted control plane for one isolated LAN and its native displays.
        pilot: Visual input planner; its assessment never awards credit.
        objective: Single short objective derived from the declared game brief.
        observers: Relevant initial player views for this scenario.
        turns: Interaction budget before an unresolved case returns for review.
        burst: Record short native sequences while inputs take effect.
        audio: Capture the same actions from private sound monitors.
        player_guide: Game directions available to the operator, kept separate from the objective.
        input_slots: Players allowed to act when the other participants are observers.
        contested_claim: Wait for a visibly shared final rocket before delivering the paired clicks.

    Returns:
        Trusted observations and inputs, plus a non-scoring planner stop reason.
    """
    frames: list[dict] = []
    sounds: list[dict] = []
    actions: list[dict] = []
    status = "budget"
    reason = ""
    slots = observers
    notes: list[str] = []
    for _ in range(turns):
        batch = {n: room.send(n, "frame") for n in slots}
        frames.extend(batch.values())
        plan = plan_moves(
            pilot,
            objective,
            {n: room.root / row["relative_path"] for n, row in batch.items()},
            actions,
            room.names,
            player_guide=player_guide,
            notes=tuple(notes[-3:]),
        )
        status, reason = plan.status, plan.reason
        notes.append(reason)
        if input_slots is not None and any(
            move.slot not in input_slots for move in plan.actions
        ):
            notes.append(
                f"Those inputs were not sent. Only clients {input_slots} may act in this step."
            )
            status = "observe"
            continue
        if (
            contested_claim
            and status == "finished"
            and not plan.simultaneous
            and not any("paired_inputs" in event for event in actions)
        ):
            notes.append(
                "No shared claim has occurred. Find the world pickup, approach on both "
                "clients and open its item list on both screens before selecting the final item."
            )
            status = "observe"
            if not plan.actions:
                slots = observers[:2]
                continue
        if plan.simultaneous:
            chosen = [move.model_dump() for move in plan.actions]
            if (
                len(chosen) != 2
                or chosen[0]["slot"] == chosen[1]["slot"]
                or any(m["op"] not in ("click", "key") for m in chosen)
            ):
                raise RuntimeError(
                    "Input planner could not form a valid two-player action"
                )
            if contested_claim:
                pair_slots = tuple(move["slot"] for move in chosen)
                shared = [room.send(slot, "frame") for slot in pair_slots]
                frames.extend(shared)
                sources = [
                    read_loadout(room.root / row["relative_path"]) for row in shared
                ]
                if any(
                    item.source not in {"loose", "body", "open"}
                    or item.source_rockets != 1
                    for item in sources
                ):
                    notes.append(
                        "The two current screens do not both show a source containing one "
                        "spare rocket. Those clicks were not sent. A backpack alone is "
                        "insufficient. Bring both players to the same world item and open it."
                    )
                    slots = pair_slots
                    status = "observe"
                    continue
            event = room.send(chosen[0]["slot"], "paired", inputs=chosen)
            actions.append(
                {k: event[k] for k in ("sequence", "ms", "paired_inputs", "delivered")}
            )
        else:
            for move in plan.actions:
                args = move.model_dump(exclude={"slot", "op"})
                if burst and move.op in {"key", "click", "hold", "look"}:
                    watching = list(dict.fromkeys([move.slot, *slots]))[:2]
                    event = room.send(
                        move.slot,
                        "burst",
                        action=move.model_dump(),
                        watching=watching,
                        audio=audio,
                    )
                    frames.extend(event["frames"])
                    sounds.extend(
                        {**clip, "sequence": event["sequence"]}
                        for clip in event["audio"]
                    )
                else:
                    event = room.send(move.slot, move.op, **args)
                actions.append(
                    {
                        k: event[k]
                        for k in (
                            "slot",
                            "sequence",
                            "ms",
                            "input",
                            "waited_ms",
                            "input_ns",
                            "delivered",
                        )
                        if k in event
                    }
                )
        slots = tuple(dict.fromkeys(plan.observe))
        if plan.actions:
            time.sleep(0.15)
            if status == "finished":
                slots = tuple(dict.fromkeys((*observers, *slots)))[:3]
                notes.append(
                    "Check the new screens. Confirm that the requested change took effect before finishing."
                )
                status = "observe"
                continue
        if status != "observe":
            if plan.actions:
                frames.extend(room.send(n, "frame") for n in slots)
            break
    return Evidence(tuple(frames), tuple(actions), status, reason, tuple(sounds))


def review_evidence(
    judge: Agent[None, VisualDecision],
    room: Room,
    check: str,
    requirement: str,
    evidence: Evidence,
    output: Path,
) -> CheckResult:
    """Review the actual recorded effect, omitting the pilot's proposed verdict from the judge.

    Args:
        judge: Separately prompted, calibrated visual decision maker.
        room: Room whose private directory contains the recorded frames.
        check: Fixed rubric identifier.
        requirement: Full visible behavior to demonstrate.
        evidence: Supervisor-owned frames and requests, including input delivery.
        output: Private run directory for the complete sampling index and judgment.

    Returns:
        A supported positive or contradicted finding. Unresolved acquisition raises.
    """
    archive = output / (check + "-route.json")
    archive.write_text(json.dumps(asdict(evidence), indent=2))
    captures = []
    for row in evidence.views:
        data = (room.root / row["relative_path"]).read_bytes()
        if hashlib.sha256(data).hexdigest() != row["sha256"]:
            raise RuntimeError("A private frame changed after capture")
        captures.append(Capture(str(row["slot"]), row["elapsed_ns"] // 1_000_000, data))
    path = output / (check + "-judgment.json")
    verdict = review_sequence(
        judge,
        requirement,
        tuple(captures),
        tuple(json.dumps(a) for a in evidence.inputs),
        path,
        evidence_type="state" if check == "presentation.maphud" else "sequence",
        seating_reference=check == "result.dinner",
    )
    if verdict.outcome == "insufficient":
        raise RuntimeError(
            f"{check}: incomplete playtest; inspect {archive.name} and {path.name}"
        )
    return CheckResult(
        check,
        "passed" if verdict.outcome == "demonstrated" else "failed",
        verdict.explanation,
        (archive.name, path.name),
    )
