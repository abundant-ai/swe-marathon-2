"""Score event-aware replay frames and a live JEV-controlled player journey."""

import base64
import io
import json
import os
import subprocess
from collections import defaultdict
from pathlib import Path
from typing import Any, BinaryIO

import jax
import numpy as np
from expedition.api import pixels
from expedition.constants import Action as A
from expedition.constants import BlockType as B
from expedition.state import EnvState
from PIL import Image

from .contracts import CheckResult, VerificationContext
from .scenarios import Case, cases
from .session import CandidateError, Session
from .test_accuracy import Shot, equal, field_equal, reference, save_shot, valid_view


class VisionService:
    """Private local GPU process that never imports the submission."""

    def __init__(self, context: VerificationContext) -> None:
        """Start pinned model inference with offline files and private logs.

        Args:
            context: Private log path for model output and traces.
        """
        with (context.output / "vision.log").open("wb") as log:
            self.process = subprocess.Popen(
                ["/opt/vision/bin/python", "-IB", "/tests/verifier/vision.py"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=log,
                env={**os.environ, "TRACE_DIR": str(context.output)},
                cwd="/tests",
            )
        self.input: BinaryIO = self.process.stdin
        self.output: BinaryIO = self.process.stdout

    def ask(self, request: dict[str, Any]) -> dict[str, Any]:
        """Send one frame request and require a structured model response.

        Args:
            request: Policy, checklist or independent comparison with its frame.

        Returns:
            Decoded model output from the trusted subprocess.
        """
        self.input.write((json.dumps(request) + "\n").encode())
        self.input.flush()
        response = self.output.readline(16384)
        if not response:
            raise RuntimeError(
                f"offline vision inference failed, see vision.log (exit {self.process.poll()})"
            )
        return json.loads(response)

    def close(self) -> None:
        """Finish model inference, including its private trace export."""
        self.input.close()
        self.output.close()
        code = self.process.wait(timeout=90)
        if code:
            raise RuntimeError(f"offline judge exited with status {code}")


def png64(image: Image.Image) -> str:
    """Serialize a trusted player view into a PNG for the actual decision head.

    Args:
        image: The trusted frame shown to the gameplay policy.

    Returns:
        An RGB PNG encoded for the local inference subprocess.
    """
    out = io.BytesIO()
    image.save(out, format="PNG")
    return base64.b64encode(out.getvalue()).decode()


def available(state: EnvState) -> list[tuple[str, list[int]]]:
    """Construct legal workshop tactics from the player's visible cardinal neighbors.

    Args:
        state: Current observed game state.

    Returns:
        Descriptions and ordinary inputs for tactics, in deterministic fallback order.
    """
    r, c = map(int, state.player_position)
    level = int(state.player_level)
    local = np.asarray(state.map[level])
    wood = int(state.inventory.wood)
    options = []
    directions = [(A.RIGHT, 0, 1), (A.UP, -1, 0), (A.LEFT, 0, -1), (A.DOWN, 1, 0)]
    near = local[max(r - 1, 0) : r + 2, max(c - 1, 0) : c + 2]
    if wood and B.CRAFTING_TABLE.value in near and int(state.inventory.pickaxe) < 1:
        options.append(
            (
                "Craft the wooden pickaxe at the neighboring workbench",
                [A.MAKE_WOOD_PICKAXE.value],
            )
        )
    if wood >= 2 and B.CRAFTING_TABLE.value not in near:
        dr, dc = {1: (0, -1), 2: (0, 1), 3: (-1, 0), 4: (1, 0)}[
            int(state.player_direction)
        ]
        if (
            0 <= r + dr < 48
            and 0 <= c + dc < 48
            and local[r + dr, c + dc] == B.GRASS.value
            and not state.item_map[level, r + dr, c + dc]
        ):
            options.append(
                (
                    "Put down a workbench on the cleared tile ahead",
                    [A.PLACE_TABLE.value],
                )
            )
    for direction, dr, dc in directions:
        if (
            0 <= r + dr < 48
            and 0 <= c + dc < 48
            and local[r + dr, c + dc] == B.TREE.value
        ):
            options.append(
                (
                    f"Harvest the tree on the {direction.name.lower()} for wood",
                    [direction.value, A.DO.value],
                )
            )
    options.append(("Wait for one turn", [A.NOOP.value]))
    return options


def adaptive(
    context: VerificationContext, player: Session, judge: VisionService, case: Case
) -> tuple[list[Shot], float]:
    """Play the workshop objective using the JEV policy and actual game inputs.

    Args:
        context: Private recording configuration.
        player: Isolated compiled game.
        judge: Live System 1 decision model.
        case: Starting forest with three trees and an empty inventory.

    Returns:
        Sampled frames and the product of transition parity and achieved workshop milestones.
    """
    actual = expected = case.initial
    scene = "jev-workshop"
    shots = [
        save_shot(
            context.output, scene, 0, -1, actual, expected, ("avatar", "light"), False
        )
    ]
    history = []
    ticks = 0
    good = 0
    events = set()
    milestones = set()
    waited = False
    for turn in range(12):
        menu = available(actual)
        labels = [name for name, _ in menu]
        context_text = (
            f"Obtain a wooden pickaxe. Collect three wood, place a bench for two, and use the last wood "
            f"to craft the pickaxe. You have {int(actual.inventory.wood)} wood and a tier "
            f"{int(actual.inventory.pickaxe)} pickaxe. Legal tactics are listed below."
        )
        if len(menu) > 1:
            probabilities = judge.ask(
                {
                    "kind": "policy",
                    "context": context_text,
                    "image": png64(Image.fromarray(np.asarray(pixels(actual)))),
                    "options": labels,
                }
            )["action"]
            if len(probabilities) != len(menu) or not np.isclose(
                sum(probabilities), 1, atol=0.001
            ):
                raise RuntimeError("invalid policy probabilities")
            chosen = int(np.argmax(probabilities))
            fallback = probabilities[chosen] < (
                1 / len(menu) + 0.3 * (1 - 1 / len(menu))
            )
            fallback = fallback or (waited and menu[chosen][1] == [A.NOOP.value])
            chosen = 0 if fallback else chosen
        else:
            chosen, probabilities, fallback = 0, [1.0], False
        waited = menu[chosen][1] == [A.NOOP.value]
        history.append(
            {
                "turn": turn,
                "objective": context_text,
                "options": labels,
                "probabilities": probabilities,
                "chosen": chosen,
                "fallback": fallback,
            }
        )
        for action in menu[chosen][1]:
            ticks += 1
            key = jax.random.PRNGKey(context.seed + 78231 + ticks)
            before = actual
            actual, r, d = player.step(key, actual, action)
            expected, rr, dd = reference(key, expected, np.int32(action))
            if not valid_view(actual):
                (context.output / "decisions.json").write_text(json.dumps(history))
                return shots, 0.0
            if int(actual.inventory.wood) > 0:
                milestones.add("wood")
            if np.any(
                np.asarray(actual.map)[int(actual.player_level), 22:27, 22:27]
                == B.CRAFTING_TABLE.value
            ):
                milestones.add("bench")
            if int(actual.inventory.pickaxe) > 0:
                milestones.add("pickaxe")
            good += int(
                all(
                    field_equal(actual, expected, k)
                    for k in (
                        "player_position",
                        "player_direction",
                        "inventory",
                        "map",
                        "timestep",
                    )
                )
                and equal(r, rr)
                and d == bool(dd)
            )
            event = (
                bool(d)
                or d != bool(dd)
                or (
                    action != 0
                    and np.array_equal(before.player_position, actual.player_position)
                    and not all(
                        field_equal(actual, expected, k)
                        for k in ("map", "inventory", "player_position")
                    )
                )
            )
            if event:
                events.add(ticks)
            shots.append(
                save_shot(
                    context.output,
                    scene,
                    ticks,
                    action,
                    actual,
                    expected,
                    ("harvest", "bench", "equipment"),
                    event,
                )
            )
            if d or dd:
                break
        if int(actual.inventory.pickaxe) > 0 or d or dd:
            break
    (context.output / "decisions.json").write_text(json.dumps(history, indent=2))
    return [
        s
        for s in shots
        if s.tick % 4 == 0
        or any(abs(s.tick - e) <= 12 for e in events)
        or s.tick in (0, ticks)
    ], good / max(ticks, 1) * len(milestones) / 3


def score_recordings(
    samples: list[Shot], progress: dict[str, float], bad_pairs: set[tuple[str, int]]
) -> tuple[dict[str, float], float]:
    """Combine demonstrated progress and sampled visual evidence for each scene.

    Args:
        samples: Captured frames with their scene and turn.
        progress: All registered scenes, including missing or incomplete journeys.
        bad_pairs: Distinct frames with at least one calibrated and confirmed defect.

    Returns:
        Per-scene scores and the arithmetic mean over the whole registry.
    """
    per_scene = defaultdict(list)
    for shot in samples:
        per_scene[shot.scene].append(float((shot.scene, shot.tick) not in bad_pairs))
    scene_scores = {
        scene: float(progress[scene] * np.mean(scores)) if len(scores) > 1 else 0.0
        for scene, scores in per_scene.items()
    }
    value = float(
        sum(scene_scores.get(scene, 0.0) for scene in progress) / len(progress)
    )
    return scene_scores, value


def test_gameplay(context: VerificationContext) -> CheckResult:
    """Compare observable progress and independently confirmed visible deviations.

    Args:
        context: Named frame samples, per-journey progress and private output directory.

    Returns:
        The average gameplay score across every registered scene.
    """
    progress = dict(context.scenes)
    samples = list(context.samples)
    if context.unavailable:
        return CheckResult("gameplay", "skipped", context.unavailable, 0.0)
    forest = next(c for c in cases(context.seed) if c.name == "three-trees-to-pick")
    calibration = json.loads(Path(__file__).with_name("calibration.json").read_text())[
        "checks"
    ]
    service = VisionService(context)
    findings = []
    try:
        try:
            with Session(context.output) as player:
                extra, progress["jev-workshop"] = adaptive(
                    context, player, service, forest
                )
        except CandidateError as exc:
            extra, progress["jev-workshop"] = [], 0.0
            (context.output / "policy-error.txt").write_text(str(exc))
        samples = samples + extra
        seen = {}
        flags = []
        audit = []
        for shot in samples:
            path = context.output / shot.image
            image64 = base64.b64encode(path.read_bytes()).decode()
            checks = list(dict.fromkeys((*shot.checks, "blank", "hud")))
            cache_key = (image64, tuple(checks))
            if cache_key not in seen:
                seen[cache_key] = service.ask(
                    {"kind": "questions", "image": image64, "checks": checks}
                )
            scores = seen[cache_key]
            if set(scores) != set(checks):
                raise RuntimeError("incomplete JEV checklist response")
            for check in checks:
                p = float(scores[check][1])
                if not 0 <= p <= 1:
                    raise RuntimeError("invalid JEV probability")
                audit.append(
                    {
                        "scene": shot.scene,
                        "tick": shot.tick,
                        "frame": shot.image,
                        "check": check,
                        "p": p,
                    }
                )
                if p >= calibration[check]["threshold"] and not shot.identical:
                    flags.append((shot, check, image64, p))
        (context.output / "jev-scores.json").write_text(json.dumps(audit))
        second_opinions = {}
        for shot, check, image64, p in flags:
            pair = (image64, check)
            if pair not in second_opinions:
                second_opinions[pair] = service.ask(
                    {"kind": "confirm", "check": check, "image": image64}
                )
            review = second_opinions[pair]
            findings.append(
                {
                    "scene": shot.scene,
                    "tick": shot.tick,
                    "frame": shot.image,
                    "action": shot.action,
                    "seconds": shot.tick / 4,
                    "check": check,
                    "probability": p,
                    "second": review,
                    "severity": "major"
                    if review["verdict"] == "different" and calibration[check]["scored"]
                    else "diagnostic"
                    if review["verdict"] == "different"
                    else "unconfirmed",
                }
            )
    finally:
        service.close()
    bad_pairs = {(f["scene"], f["tick"]) for f in findings if f["severity"] == "major"}
    scene_scores, value = score_recordings(samples, progress, bad_pairs)
    (context.output / "findings.json").write_text(
        json.dumps(
            {"findings": findings, "scores": scene_scores, "telemetry": progress},
            indent=2,
        )
    )
    return CheckResult(
        "gameplay",
        "passed" if value == 1.0 else "failed",
        f"{len(samples)} named frame pairs, {len(bad_pairs)} confirmed frames",
        value,
    )
