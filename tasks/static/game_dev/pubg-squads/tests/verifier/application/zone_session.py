"""Keep opposing native players in the match and independently measure all five blue-wall phases."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

from pydantic_ai import Agent
from verifier.application.controller import Room
from verifier.application.gameplay_failure import IncompleteInteraction
from verifier.application.screen_zone import observe_rendered_zone
from verifier.checks.test_zone import PHASES
from verifier.judging.pilot import Plan, plan_moves
from verifier.judging.visual import Capture, VisualDecision, judge_visual
from verifier.scoring import CheckResult


def check_zone_hud(
    root: Path, judge: Agent[None, VisualDecision], result: CheckResult
) -> CheckResult:
    """Read both ground-level HUD clocks against each real hold and shrink interval.

    Args:
        root: Room containing the watcher journal and immutable original player screens.
        judge: Calibrated reviewer for alternatives to numeric text or a particular layout.
        result: Result of the independent boundary and map schedule measurements.

    Returns:
        The measured schedule result with its paired HUD evidence, or a demonstrated failure.
    """
    if result.status != "passed":
        return result
    records = [
        json.loads(line)
        for line in (root / "zone-samples.jsonl").read_text().splitlines()
    ]
    evidence = list(result.evidence)
    unresolved = []
    for phase, (_, move, end) in enumerate(PHASES):
        for offset, state in ((1, "holding"), (4, "shrinking")):
            views = records[phase * 6 + offset]["maps"]
            if len(views) != 2:
                raise RuntimeError("Missing one of the two native HUD captures")
            captures, observations = [], []
            for view in views:
                frame = view["world"]
                if not frame:
                    raise RuntimeError("Ground-level HUD capture was unavailable")
                raw = (root / frame["relative_path"]).read_bytes()
                if hashlib.sha256(raw).hexdigest() != frame["sha256"]:
                    raise RuntimeError("The HUD frame changed after its capture")
                seconds = frame["elapsed_ns"] / 1e9
                remaining = (move if state == "holding" else end) - seconds
                observations.append(
                    f"Client {frame['actor']} should show {state}, with {remaining:.1f} seconds remaining."
                )
                captures.append(Capture(frame["actor"], round(seconds * 1000), raw))
            audit = root / f"hud-zone-{phase + 1}-{state}.json"
            verdict = judge_visual(
                judge,
                "Read each client's ground-level HUD independently. State what each client shows "
                "for the circle's hold or shrink state and the time remaining. Compare the two "
                "readings with their respective host clocks. A readable countdown and state "
                "indicator suffice. Allow two seconds for rounding and network delay. A clearly "
                "different state or time on either client contradicts this checkpoint.",
                tuple(captures),
                tuple(observations),
                audit,
                evidence_type="state",
            )
            evidence.append(str(audit.relative_to(root.parent)))
            if verdict.outcome == "contradicted":
                return CheckResult(
                    result.check,
                    "failed",
                    verdict.explanation,
                    tuple(evidence),
                    result.measurements,
                )
            if verdict.outcome == "insufficient":
                unresolved.append(audit.name)
    if unresolved:
        raise IncompleteInteraction(
            "The HUD clocks were unreadable at " + ", ".join(unresolved)
        )
    return CheckResult(
        result.check,
        "passed",
        result.reason + " Both HUD clocks matched the host at all ten checkpoints.",
        tuple(evidence),
        result.measurements,
    )


def verify_round_opening(
    root: Path, judge: Agent[None, VisualDecision], opening: dict
) -> None:
    """Check the clock origin against the two players' retained transition into active play.

    Args:
        root: Private folder holding synchronized before and after views.
        judge: Independent reviewer of the original screenshots.
        opening: First captured map checkpoint and its preceding ground-level HUDs.

    Raises:
        RuntimeError: The selected origin cannot be corroborated as the actual start of play.
    """
    origin = json.loads((root / "zone-origin.json").read_text())["origin_ns"]
    history = [
        json.loads(line)["views"]
        for line in (root / "zone-opening.jsonl").read_text().splitlines()
    ]
    if not history or not opening["maps"]:
        raise RuntimeError("Missing native start-of-round views")
    captures = []
    # Include the last few frames at the transition and the first active world views.
    for views in history[-4:]:
        for index, (timestamp, _, name) in enumerate(views):
            captures.append(
                Capture(
                    opening["actors"][index],
                    round((timestamp - origin) / 1e6),
                    (root / name).read_bytes(),
                )
            )
    for entry in opening["maps"]:
        world = entry["world"]
        captures.append(
            Capture(
                world["actor"],
                round(world["elapsed_ns"] / 1e6),
                (root / world["relative_path"]).read_bytes(),
            )
        )
    captures.sort(key=lambda frame: frame.elapsed_ms)
    verdict = judge_visual(
        judge,
        "Check the start of this round on each player’s own desktop. The captures are timed "
        "relative to the proposed start. The two players should pass from waiting or the last moments "
        "of the ready countdown to the playable world, with their active squad HUD visible around "
        "zero (allow one second for rendering and network delay). A character already visible in a "
        "lobby does not by itself show that a round has begun. Return insufficient if the transition "
        "cannot be seen or timed.",
        tuple(captures),
        (),
        root / "zone-opening-review.json",
    )
    if verdict.outcome != "demonstrated":
        raise RuntimeError(
            "The native clients did not confirm the proposed zone clock origin: "
            + verdict.explanation
        )


def observe_zone(
    room: Room,
    root: Path,
    check: str,
    judge: Agent[None, VisualDecision],
    pilot: Agent[None, Plan],
) -> CheckResult:
    """Follow the room's real-time blue zone and compare physical and visible map changes.

    Args:
        room: Eight real clients with a watcher started before their countdown ended.
        root: Private evidence directory.
        check: Either the schedule or the continuous-motion criterion.
        judge: Calibrated reviewer for live world motion when the wall is shader-rendered.
        pilot: Operator of normal movement controls when no physical wall guides the players.

    Returns:
        A supported quantitative verdict, with uncertainty on missing evidence propagated.
    """
    clock = root / "zone-samples.jsonl"
    stop = time.monotonic() + 530
    last_guidance = -1
    directions = []
    while time.monotonic() < stop:
        status = room.send(0, "zone-status")
        if status["errors"]:
            raise RuntimeError(str(status["errors"]))
        records = (
            [json.loads(line) for line in clock.read_text().splitlines()]
            if clock.exists()
            else []
        )
        if status["done"]:
            break
        if not records:
            time.sleep(0.25)
            continue
        if len(records) != last_guidance and records[-1]["maps"]:
            maps = {
                slot: root / shot["relative_path"]
                for slot, shot in zip((0, 4), records[-1]["maps"], strict=True)
            }
            plan = plan_moves(
                pilot,
                "These are the two opposing players' latest maps. Keep both players inside the upcoming white circle using only walking or looking inputs. Their maps close after the screenshot. A player already inside can stay still. Travel toward the circle and keep the moving wall in view where possible. Use the map landmarks and the way each marker moves between captures.",
                maps,
                directions,
                room.names,
            )
            last_guidance = len(records)
            for action in plan.actions:
                if action.slot not in maps:
                    continue
                if action.op == "look" or (
                    action.op == "hold" and action.key in ("w", "a", "s", "d")
                ):
                    args = action.model_dump(exclude={"slot", "op"})
                    room.send(action.slot, action.op, **args)
                    directions.append(action.model_dump())
        time.sleep(0.6)
    else:
        raise RuntimeError("Zone session exceeded its true-time observation window")
    records = [json.loads(line) for line in clock.read_text().splitlines()]
    if not records:
        raise RuntimeError("No native zone checkpoints were captured")
    verify_round_opening(root, judge, records[0])
    return observe_rendered_zone(records, root, check, judge)
