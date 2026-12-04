"""Grade the Blender artifact via native observations and independent image judgments."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from crossing_score import combined
from PIL import Image, ImageChops
from visual_judge import RUBRIC, VIEW_SIZES, VIEWS, judge

CHECKLIST_SHARE = 0.8
DIMENSIONS_SHARE = 0.2
MAX_DEDUCTION = 0.30
MACHINES = ("digger", "tipper", "crane", "mixer")

NativeObservations = dict[str, bool | float | dict[str, bool]]


def native_checks(scene: dict[str, Any]) -> NativeObservations:
    """Score the reported metre-scale site geometry and embedded dependencies.

    Footprint limits allow 15% variation from the specified 48 by 36 metres.
    Central row/column medians exclude isolated props. Grade is approximate to allow
    irregular gravel and equipment. Blender generates these measurements itself.
    """
    ground = scene["ground"]
    center = ground.get("center") or [float("inf"), float("inf")]
    width, depth, grade = (ground.get(k) for k in ("width", "depth", "grade"))
    changes = scene["pose_geometry"]
    if set(changes) != {"digger", "tipper", "mobile_crane", "mixer"} or any(
        type(value.get("motion_supported")) is not bool for value in changes.values()
    ):
        raise ValueError("incomplete machine pose evidence")
    editable = scene["editable_machines"]
    if set(editable) != {"digger", "tipper", "crane", "mixer"} or any(
        type(value) is not bool for value in editable.values()
    ):
        raise ValueError("incomplete machine editability evidence")
    return {
        "width": width is not None and 40.8 <= width <= 55.2,
        "depth": depth is not None and 30.6 <= depth <= 41.4,
        "centering": abs(center[0]) <= 3 and abs(center[1]) <= 3,
        "opening_frame": scene["saved_frame"] == 1,
        "grade": grade is not None and abs(grade) <= 0.7,
        "packed": scene["external_files"] == 0,
        "editable": editable,
        "pose_geometry": {
            ("crane" if key == "mobile_crane" else key): value["motion_supported"]
            for key, value in changes.items()
        },
    }


def score(
    native: NativeObservations,
    verdicts: dict[str, Any],
    identical_poses: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Combine complete, normalized native and visual scores with fixed denominators.

    Args:
        native: Physical, packing and per-machine editability observations from Blender.
        verdicts: The model's validated checklist, dimension and defect objects.
        identical_poses: Criteria with pixel-identical before/after close-ups; no observed movement.
    Returns:
        Final reward, subscores, deductions, and a reason when the visual gate fires.
    """
    weights, visual = RUBRIC["native_weights"], RUBRIC["checklist"]
    if set(native) != set(weights):
        raise ValueError("native evidence is incomplete")
    q = {k: verdicts["checklist"][k]["quarters"] / 4 for k in visual}
    people = verdicts["checklist"]["workers"]["people"]
    q["workers"] = min(q["workers"], len(people) / 6)
    for key in identical_poses:
        q[key] = 0.0
    # A ray in the machine's bay can hit an adjacent structure or worker.
    # Award editability only where the pictures also show the requested machine.
    editable = native["editable"]
    motion = native["pose_geometry"]
    if not isinstance(editable, dict) or not isinstance(motion, dict):
        raise TypeError("missing per-machine native observations")
    effective_native = {k: v for k, v in native.items() if not isinstance(v, dict)}
    for machine in MACHINES:
        pose = machine + "_pose"
        # Keep partial visual credit when a small working part falls between
        # rays. Full credit requires the visible motion and parked-base evidence.
        q[pose] = min(q[pose], q[machine], 1.0 if motion[machine] else 0.5)
    effective_native["editable"] = sum(
        observed and q[k] >= 0.5 for k, observed in editable.items()
    ) / len(editable)
    effective_native["pose_geometry"] = sum(
        motion[k] and q[k + "_pose"] >= 0.5 for k in MACHINES
    ) / len(MACHINES)
    total = sum(weights.values()) + sum(spec[0] for spec in visual.values())
    checklist = (
        sum(float(effective_native[k]) * w for k, w in weights.items())
        + sum(visual[k][0] * v for k, v in q.items())
    ) / total
    overall = sum(
        verdicts["dimensions"][k]["quarters"] / 4 for k in RUBRIC["dimensions"]
    ) / len(RUBRIC["dimensions"])
    # The seven deliverables are four working machines, the crew, the building
    # and the terrain. Presentation credit applies to the share actually built.
    coverage = {k: min(q[k], q[k + "_pose"]) for k in MACHINES}
    coverage.update({k: q[k] for k in ("workers", "structure", "terrain")})
    completion = sum(coverage.values()) / len(coverage)
    deduction = min(
        MAX_DEDUCTION,
        sum(
            spec[0]
            for k, spec in RUBRIC["deductions"].items()
            if verdicts["deductions"][k]["present"]
        ),
    )
    gates = []
    if verdicts["deductions"]["flat_scene"]["present"]:
        gates.append("whole site represented by flat imagery")
    if max(q.values()) < 0.50:
        gates.append("no visual requirement reaches recognizable partial credit")
    reward = (
        0.0
        if gates
        else max(
            0.0,
            CHECKLIST_SHARE * checklist
            + DIMENSIONS_SHARE * completion * overall
            - deduction,
        )
    )
    return {
        "reward": reward,
        "checklist": checklist,
        "dimensions": overall,
        "completion": completion,
        "deliverable_levels": coverage,
        "distinct_workers_seen": len(people),
        "deduction": deduction,
        "gates": gates,
        "identical_pose_overrides": list(identical_poses),
        "effective_native_levels": effective_native,
        "effective_visual_levels": q,
    }


def identical_pose_criteria(renders: Path) -> tuple[str, ...]:
    """Identify movements whose two trusted fixed-camera RGB images are identical."""
    unchanged = []
    for name in ("digger", "tipper", "mobile_crane", "mixer"):
        with (
            Image.open(renders / (name + ".jpg")) as first,
            Image.open(renders / (name + "_81.jpg")) as second,
        ):
            if not ImageChops.difference(first, second).getbbox():
                unchanged.append(
                    ("crane" if name == "mobile_crane" else name) + "_pose"
                )
    return tuple(unchanged)


def assess_scene(
    scene: dict[str, Any], renders: Path, references: Path, out: Path
) -> dict[str, Any]:
    """Grade a readable scene after checking every required camera observation.

    Args:
        scene: Native scene measurements staged by the isolated Blender runner.
        renders: Directory containing its candidate views.
        references: Directory containing fixed trusted reference views.
        out: Private directory where the model stages archive their decisions.
    Returns:
        Unrounded scores, the raw measurements and all model decisions.
    Raises:
        Exception: Incomplete images or failed judge requests cannot produce a reward.
    """
    for directory in (renders, references):
        for name in VIEWS:
            with Image.open(directory / f"{name}.jpg") as image:
                if image.size != VIEW_SIZES[name] or image.format != "JPEG":
                    raise ValueError(f"unusable grader image: {name}")
                image.verify()
    native = native_checks(scene)
    crossing = json.loads((renders / "crossing.json").read_text())
    unchanged = identical_pose_criteria(renders)
    verdicts = asyncio.run(judge(renders, references, out))
    site = score(native, verdicts, unchanged)
    return dict(
        {**site, **combined(site, crossing, verdicts["bridge"])},
        crossing=crossing,
        status="ok",
        scene=scene,
        native=native,
        judge=verdicts,
    )
