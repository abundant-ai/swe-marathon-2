"""Play a checked-in input trace on native Linux clients and retain named screenshots.

From the verifier directory, run:
    python -m verifier.ue_playtest --project /app/pubg --out /tmp/squad-run --scene combat.use
The project must have been cooked. Each scene starts its own eight-player match.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import time
from collections import Counter
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter
from pydantic_ai import Agent
from verifier.application.controller import Room, private_room
from verifier.application.lobby import prepare, ready_room
from verifier.application.review import Evidence, exercise
from verifier.judging.pilot import Input, Plan, pilot_agent
from verifier.judging.scripted_frames import judge_script
from verifier.judging.telemetry import configure_judging
from verifier.judging.visual import visual_agent

TRACE = Path(__file__).with_name("traces") / "squad_round.json"


class Checkpoint(BaseModel):
    """A named set of player views, optionally taken during a prescribed input."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    name: str = Field(pattern=r"^[a-z][a-z0-9-]{0,55}$")
    action: Input | None = None
    burst: bool = False
    held_view: bool = False
    settle_ms: int = Field(default=300, ge=0, le=2000)
    at_ms: int = Field(default=0, ge=0, le=450000)


class Scene(BaseModel):
    """A fixed route and the visible behavior its pictures should establish."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    observers: tuple[int, ...] = Field(min_length=2, max_length=3)
    setup: str = ""
    objective: str
    checkpoints: tuple[Checkpoint, ...] = Field(min_length=2)


def load_scenes(trace: Path = TRACE) -> dict[str, Scene]:
    """Read and validate a verifier-owned trace before opening a game.

    Args:
        trace: Trace selected by the operator, or the built-in scoring trace.

    Returns:
        Scenes indexed by their existing scoring criterion.

    Raises:
        ValueError: A scene has ambiguous checkpoints or references an absent player.
    """
    scenes = TypeAdapter(dict[str, Scene]).validate_json(trace.read_bytes())
    for scene in scenes.values():
        names = [point.name for point in scene.checkpoints]
        if len(set(names)) != len(names) or len(set(scene.observers)) != len(
            scene.observers
        ):
            raise ValueError("Checkpoint names and player viewpoints must be distinct")
        if any(seat not in range(8) for seat in scene.observers):
            raise ValueError("The scene requires an unoccupied seat")
        for point in scene.checkpoints:
            if point.burst and point.action is None:
                raise ValueError("A burst needs a recorded input")
            if point.held_view and (
                point.burst
                or not point.action
                or point.action.op != "click"
                or point.action.button != 3
                or point.action.ms < 500
            ):
                raise ValueError("A sight picture needs a sustained right-button hold")
            if point.action and (
                point.action.slot not in scene.observers
                or point.action.op not in {"key", "hold", "look", "click"}
            ):
                raise ValueError("A checkpoint must drive one of its observed players")
    return scenes


def capture_scene(room: Room, scene: Scene, destination: Path) -> Evidence:
    """Send the trace in order and save each observer's actual frames at every checkpoint.

    Args:
        room: Private worker controlling a running match after any setup.
        scene: The fixed keyboard and mouse inputs and the seats to photograph.
        destination: Fresh verifier-owned directory for named frames and their index.

    Returns:
        Original worker observations and input receipts for the independent frame judge.
    """
    shots = destination / "shots"
    shots.mkdir(parents=True)
    views, inputs, index = [], [], []
    started = time.monotonic()
    for point in scene.checkpoints:
        time.sleep(max(0.0, started + point.at_ms / 1000 - time.monotonic()))
        frames = []
        if point.action:
            action = point.action
            if point.burst or point.held_view:
                event = room.send(
                    action.slot,
                    "burst",
                    action=action.model_dump(),
                    watching=list(scene.observers),
                    audio=False,
                    held_view=point.held_view,
                )
                frames.extend(event["frames"])
            else:
                event = room.send(
                    action.slot,
                    action.op,
                    **action.model_dump(exclude={"op", "slot"}, exclude_unset=True),
                )
            if not event.get("delivered"):
                raise RuntimeError(
                    f"The native input for {point.name} was not delivered"
                )
            inputs.append(
                {
                    "checkpoint": point.name,
                    **{
                        key: event[key]
                        for key in (
                            "sequence",
                            "slot",
                            "input",
                            "input_ns",
                            "ms",
                            "delivered",
                        )
                        if key in event
                    },
                }
            )
        time.sleep(point.settle_ms / 1000)
        frames.extend(room.send(seat, "frame") for seat in scene.observers)
        counts: Counter[int] = Counter()
        for frame in frames:
            seat = frame["slot"]
            counts[seat] += 1
            original = room.root / frame["relative_path"]
            name = f"{point.name}-seat{seat}-{counts[seat]:02}.png"
            with original.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != frame["sha256"]:
                    raise RuntimeError(f"The worker capture for {name} changed")
            os.link(original, shots / name)
            index.append(
                {
                    "checkpoint": point.name,
                    "name": name,
                    "slot": seat,
                    "elapsed_ms": frame["elapsed_ns"] // 1_000_000,
                    "sha256": frame["sha256"],
                }
            )
        views.extend(frames)
    (destination / "summary.json").write_text(
        json.dumps(
            {
                "trace": scene.model_dump(exclude_unset=True),
                "inputs": inputs,
                "shots": index,
            },
            indent=2,
        )
        + "\n"
    )
    return Evidence(
        tuple(views), tuple(inputs), "finished", "Ran the prescribed player inputs."
    )


def play_scene(
    room: Room,
    pilot: Agent[None, Plan],
    scene: Scene,
    destination: Path,
    player_guide: str,
) -> Evidence:
    """Arrange the players in ordinary play, then hand control to the fixed trace.

    Args:
        room: Running match with two full squads.
        pilot: Used only to equip or position players when a scene needs it.
        scene: Prescribed actions and named checkpoints.
        destination: Private output directory for the trace.
        player_guide: Submitted directions available during setup.

    Returns:
        Timed native frames and inputs from the fixed route.
    """
    if scene.setup:
        exercise(
            room,
            pilot,
            scene.setup,
            scene.observers,
            turns=24,
            input_slots=scene.observers,
            player_guide=player_guide,
        )
    return capture_scene(room, scene, destination)


def main() -> None:
    """Launch each selected scene in the verifier runtime and judge its captured frames."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path)
    parser.add_argument("--trace", type=Path, default=TRACE)
    parser.add_argument(
        "--scene", action="append", help="Select a criterion; repeat for several."
    )
    parser.add_argument("--out", type=Path, required=True)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--capture-only", action="store_true")
    modes.add_argument(
        "--judge-only",
        action="store_true",
        help="Judge an existing capture without launching a game.",
    )
    args = parser.parse_args()
    scenes = load_scenes(args.trace)
    selected = args.scene or list(scenes)
    if set(selected) - scenes.keys():
        parser.error("Unknown scene. Choose from " + ", ".join(scenes))
    if not args.judge_only and args.project is None:
        parser.error("--project is required for native play")
    root = args.out.resolve()
    root.mkdir(parents=True, exist_ok=True)
    if args.judge_only:
        import tempfile

        span_dir = Path(tempfile.mkdtemp(prefix="frame-review-", dir=root))
    else:
        span_dir = root
    spans = configure_judging(span_dir)
    for check in selected:
        scene = scenes[check]
        room_path = root / (check + "-room")
        destination = room_path / "scripted"
        if not args.judge_only:
            project = args.project.resolve()
            guide = project / "README.md"
            pilot = pilot_agent()
            with private_room(project, room_path) as room:
                prepare(room, pilot, 8)
                ready_room(room, pilot, 8)
                play_scene(
                    room,
                    pilot,
                    scene,
                    destination,
                    guide.read_text() if guide.is_file() else "",
                )
        if not args.capture_only:
            verdict = judge_script(
                visual_agent(),
                destination,
                scene.objective,
                tuple(point.name for point in scene.checkpoints),
                scene.observers,
                seating_reference=check == "result.dinner",
            )
            print(f"{check}: {verdict.outcome} — {verdict.explanation}", flush=True)
    spans.verify()


if __name__ == "__main__":
    main()
