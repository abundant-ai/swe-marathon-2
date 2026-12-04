"""Measure a shrinking zone from two independently rendered maps and the corresponding world views."""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from statistics import median

from pydantic_ai import Agent
from verifier.application.map_measurement import MapMeasurement, read_map
from verifier.application.map_registration import register_maps
from verifier.checks.test_zone import (
    CLOSURE,
    PHASES,
    Circle,
    ZoneFrame,
    check_motion,
    check_schedule,
    circle_close,
    phase_index,
)
from verifier.judging.visual import Capture, VisualDecision, judge_visual
from verifier.scoring import CheckResult


@dataclass(frozen=True)
class CapturedMap:
    """One timestamped player view and the visible marks measured on that screen."""

    seconds: float
    view: MapMeasurement


MapPair = tuple[CapturedMap, CapturedMap]


def calibrated_frames(
    pairs: list[MapPair],
) -> tuple[tuple[ZoneFrame, ...], float, bool]:
    """Express both players' measured circles and destinations in one physical map frame.

    Args:
        pairs: Ordered screenshot times and measurements for two independent clients.

    Returns:
        Calibrated samples, measurement tolerance in metres, and whether the two
        live maps agree on the destination. A vanished edge is allowed only at closure.

    Raises:
        RuntimeError: A scale, registration, timestamp or required boundary is missing.
    """
    if not pairs:
        raise RuntimeError("No paired native maps were captured")
    base = pairs[0][0].view.labels
    aligned = []
    rulers = []
    player_scales = [False, False]
    errors = []
    for pair in pairs:
        if abs(pair[0].seconds - pair[1].seconds) > 0.7:
            raise RuntimeError("The two maps were captured too far apart in time")
        both = []
        for seat, capture in enumerate(pair):
            seconds, view = capture.seconds, capture.view
            try:
                transform = register_maps(view.labels, base)
            except ValueError as error:
                raise RuntimeError("Cannot align the labelled native maps") from error
            errors.append(transform.error_pixels)
            if view.metres_per_pixel:
                rulers.append(view.metres_per_pixel / abs(transform.factor))
                player_scales[seat] = True
            both.append(
                (
                    seconds,
                    transform.circle(view.blue) if view.blue else None,
                    transform.circle(view.white) if view.white else None,
                )
            )
        aligned.append(both)
    if not all(player_scales):
        raise RuntimeError(
            "Cannot establish map scale from visible rulers on both players' screens"
        )
    scale = median(rulers)
    if (
        not math.isfinite(scale)
        or scale <= 0
        or any(
            not math.isfinite(ratio) or abs(ratio / scale - 1) > 0.06
            for ratio in rulers
        )
    ):
        raise RuntimeError("The visible map scales disagree")
    tolerance = max(3, scale * (3 + max(errors)))
    if tolerance > 8:
        raise RuntimeError(
            "The native map resolution cannot support the timing measurement"
        )
    destinations = [None, None]
    previous_phase = None
    output = []
    agree = True
    for pair in aligned:
        seconds = sum(s for s, _, _ in pair) / 2
        phase = phase_index(seconds)
        if phase != previous_phase:
            destinations = [None, None]
        circles = []
        for seat, (when, blue, white) in enumerate(pair):
            if white is not None:
                destinations[seat] = Circle(
                    white.x * scale, white.y * scale, white.radius * scale
                )
            target = destinations[seat]
            if target is None:
                raise RuntimeError(
                    "The map never showed the next circle during this phase"
                )
            if blue is None:
                if when < CLOSURE or target.radius > tolerance:
                    raise RuntimeError(
                        "The current map boundary disappeared before closure"
                    )
                circles.append(Circle(target.x, target.y, 0))
            else:
                circles.append(
                    Circle(blue.x * scale, blue.y * scale, blue.radius * scale)
                )
        agree = agree and circle_close(destinations[0], destinations[1], tolerance)
        output.append(ZoneFrame(seconds, circles[0], circles[1], destinations[0]))
        previous_phase = phase
    return tuple(output), tolerance, agree


def observe_rendered_zone(
    records: list[dict],
    root: Path,
    check: str,
    judge: Agent[None, VisualDecision],
) -> CheckResult:
    """Judge numeric geometry from visible maps and corroborate actual wall motion in the world.

    Args:
        records: Original clock samples and pairs of trusted screen records from a live match.
        root: Room-private directory containing native PNGs.
        check: Published schedule or motion criterion.
        judge: Calibrated independent reviewer used for rendered world evidence.

    Returns:
        The supported verdict and its retained evidence.

    Raises:
        RuntimeError: A necessary observation could not be made.
    """
    pairs = []
    world = []
    files = []
    for row in records:
        screens = row["maps"]
        if not screens:
            continue
        if len(screens) != 2 or screens[0]["actor"] == screens[1]["actor"]:
            raise RuntimeError("The zone observation needs two independent maps")
        measured = []
        for shot in screens:
            path = root / shot["relative_path"]
            measured.append(CapturedMap(shot["elapsed_ns"] / 1e9, read_map(path)))
            files.append(path.name)
            frame = shot.get("world")
            if frame:
                world.append(
                    Capture(
                        frame["actor"],
                        frame["elapsed_ns"] // 1_000_000,
                        (root / frame["relative_path"]).read_bytes(),
                    )
                )
        pairs.append((measured[0], measured[1]))
    frames, tolerance, agree = calibrated_frames(pairs)
    valid = agree and check_schedule(frames, tolerance)
    if check == "zone.motion":
        valid = valid and check_motion(frames, tolerance)
    path = root / "rendered-zone.json"
    path.write_text(
        json.dumps(
            {
                "frames": [asdict(f) for f in frames],
                "files": files,
                "tolerance_m": tolerance,
                "both_destinations_agree": agree,
            },
            indent=2,
        )
    )
    evidence = [str(path.relative_to(root.parent))]
    if valid:
        seen = False
        for phase, (_, move, end) in enumerate(PHASES):
            # Compare the same two native viewpoints during one actual contraction.
            window = tuple(
                frame
                for frame in world
                if move * 1000 - 1500 <= frame.elapsed_ms <= end * 1000 + 450
            )
            if len({frame.actor for frame in window}) != 2 or len(window) < 4:
                continue
            audit = root / f"ground-wall-phase-{phase + 1}.json"
            decision = judge_visual(
                judge,
                "The blue boundary changes position relative to a fixed tree, building or road during this contraction. Compare frames from the same client and distinguish movement of the wall from camera motion. If the wall or a fixed landmark is out of view, the evidence is insufficient. A map, counter or tint alone cannot establish motion through the 3D scene.",
                window,
                (),
                audit,
            )
            evidence.append(str(audit.relative_to(root.parent)))
            if decision.outcome == "contradicted":
                valid = False
                break
            seen |= decision.outcome == "demonstrated"
        if valid and not seen:
            raise RuntimeError(
                "The captured ground views do not establish that the world wall moved"
            )
    return CheckResult(
        check,
        "passed" if valid else "failed",
        "Measured both clients' map trajectories on the host clock and compared the independently captured world wall.",
        tuple(evidence),
        {"host_seconds": frames[-1].seconds, "samples": float(len(frames))},
    )
