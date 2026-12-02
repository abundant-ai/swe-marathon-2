"""Measure a native player's actual foot-to-source distance during ordinary loot inputs."""

from __future__ import annotations

import json
import math
import re
import secrets
import time
from pathlib import Path

from pydantic_ai import Agent
from verifier.application.controller import Room
from verifier.application.desktop import visible_text
from verifier.application.gameplay_failure import IncompleteInteraction
from verifier.application.review import Evidence, exercise, review_evidence
from verifier.judging.pilot import Plan, plan_moves
from verifier.judging.readouts import read_loadout
from verifier.judging.source_location import locate_source
from verifier.judging.visual import VisualDecision
from verifier.scoring import CheckResult


def nearby_anchors(state: dict, distance: float) -> dict[str, dict]:
    """Collect distinct ground positions without treating a co-located corpse and bag as competitors.

    Args:
        state: A native scene sample for the searching seat.
        distance: Upper limit in centimetres for the candidate set at this step.

    Returns:
        Unobstructed anchors keyed by a stable representative at each distinct location.
    """
    rows = sorted(
        (
            r
            for r in state.get("nearby", ())
            if isinstance(r, dict)
            and isinstance(r.get("object"), str)
            and r["object"]
            and isinstance(r.get("ground"), list)
            and len(r["ground"]) == 3
            and all(
                isinstance(v, (int, float)) and math.isfinite(v) for v in r["ground"]
            )
            and isinstance(r.get("foot_cm"), (float, int))
            and 0 <= r["foot_cm"] <= distance
            and not r.get("obstructed", True)
        ),
        key=lambda r: r["object"],
    )
    by_ground = {}
    for row in rows:
        by_ground.setdefault(tuple(row["ground"]), row)
    return {row["object"]: row for row in by_ground.values()}


def projected_points(
    candidates: dict[str, dict], size: tuple[int, int]
) -> dict[str, tuple[float, float]]:
    """Convert visible native projection coordinates to the captured screen's pixels.

    Args:
        candidates: Distinct ground locations still present in the scene.
        size: Actual desktop width and height.

    Returns:
        Names and image positions of the visible ground contacts.
    """
    points = {}
    for name, row in candidates.items():
        u, v = row.get("screen_u"), row.get("screen_v")
        if all(isinstance(n, (int, float)) and 0 <= n <= 1 for n in (u, v)):
            points[name] = (u * size[0], v * size[1])
    return points


def identify_anchor(
    room: Room, pilot: Agent[None, Plan], kind: str, opened: dict, facts: list[dict]
) -> str:
    """Identify the physical source before looking at any scored boundary interaction.

    Args:
        room: Dedicated native room running the scene observer.
        pilot: Visual player used to point at the source in ordinary game views.
        kind: Whether the open inventory belonged to loose loot or a body.
        opened: Frame collected while the correct source's possessions were visible.
        facts: Private journal retaining the actual views and pointing observations.

    Returns:
        A single witnessed ground anchor. Ambiguous geometry remains unresolved.
    """
    initial = nearby_anchors(opened.get("engine") or {}, 200)
    room.send(0, "key", key="Escape")
    if len(initial) == 1:
        return next(iter(initial))
    if not initial:
        raise IncompleteInteraction(
            "The open source had no observable nearby ground anchor"
        )
    first = None
    subject = (
        "The dropped body or its loot bag, where it meets the ground."
        if kind == "body"
        else "The loose pickup containing the spare rocket that the searching player just inspected."
    )
    for attempt in range(8):
        shot = room.send(0, "frame")
        frame = room.root / shot["relative_path"]
        anchors = nearby_anchors(shot.get("engine") or {}, 600)
        seen = {name: row for name, row in anchors.items() if name in initial}
        points = projected_points(seen, (shot["width"], shot["height"]))
        sheet = room.root / f"source-{kind}-{attempt}.png"
        observed = locate_source(frame, tuple(points.values()), subject, sheet)
        match = None
        if observed.number is not None:
            name = tuple(points)[observed.number - 1]
            if all(
                math.dist(points[name], other) >= shot["height"] * 0.015
                for key, other in points.items()
                if key != name
            ):
                match = (name, points[name])
        observation = {
            "kind": kind,
            "source_frame": shot["relative_path"],
            "labelled_scene": sheet.name if sheet.is_file() else None,
            "independent_cell": sheet.with_suffix(".grid.json").name
            if points
            else None,
            "locations": points,
            "observed": observed.model_dump(),
            "witness": match,
        }
        sheet.with_suffix(".json").write_text(json.dumps(observation, indent=2))
        facts.append(observation)
        if (
            match
            and first
            and first[0] == match[0]
            and math.dist(first[1], match[1]) >= 8
        ):
            return match[0]
        first = match or first
        if match:
            room.send(0, "hold", key="d" if attempt % 2 == 0 else "a", ms=165)
            continue
        plan = plan_moves(
            pilot,
            "Use one short look or sidestep so the ground beside the loot source becomes visible.",
            {0: frame},
            [],
            room.names,
        )
        move = next(
            (
                m
                for m in plan.actions
                if m.slot == 0
                and (m.op == "look" or m.op == "hold" and m.key in ("a", "s", "d"))
            ),
            None,
        )
        if move is None:
            break
        if move.op == "look":
            room.send(0, "look", x=move.x, y=move.y)
        else:
            room.send(0, "hold", key=move.key, ms=min(move.ms, 300))
    raise IncompleteInteraction(
        "Two viewpoints could not distinguish the loot source from neighboring actors"
    )


def place(room: Room, target: str, distance: int) -> dict:
    """Walk the ordinary player into a measured band around the identified source.

    Args:
        room: Private session with a read-only observer on the searching client.
        target: Object previously identified from an ordinary loot interaction.
        distance: Centre of a test band in centimetres, clear of the two-metre boundary.

    Returns:
        Source record for a stationary player whose real 3D separation is in the band.
        The exact inclusive comparison is checked in the editable implementation.
    """
    tolerance = 3.5
    if not 0 < distance < 600 or abs(distance - 200) <= tolerance:
        raise ValueError(
            "The physical range band needs clearance from the exact boundary"
        )
    speed = 240.0
    previous = None
    minimum_tap = 0.018
    for _ in range(55):
        state = room.send(0, "sample").get("engine") or {}
        own = next((p for p in state.get("pawns", ()) if p.get("own")), {})
        source = next(
            (s for s in state.get("nearby", ()) if s.get("object") == target), {}
        )
        foot, ground = own.get("foot"), source.get("ground")
        if not foot or not ground or "camera_yaw" not in state:
            time.sleep(0.12)
            continue
        separation = math.dist(foot, ground)
        if not math.isfinite(separation):
            raise IncompleteInteraction("The player or loot position was unreadable")
        if math.dist(own.get("velocity", (0, 0, 0)), (0, 0, 0)) > 3:
            time.sleep(0.12)
            continue
        error = distance - separation
        if abs(error) <= tolerance and not source.get("obstructed", True):
            return {**source, "foot_cm": separation}
        yaw = math.radians(state["camera_yaw"])
        east, north = foot[0] - ground[0], foot[1] - ground[1]
        if abs(east) + abs(north) < 0.01:
            east, north = math.cos(yaw), math.sin(yaw)
        forward = east * math.cos(yaw) + north * math.sin(yaw)
        right = north * math.cos(yaw) - east * math.sin(yaw)
        if previous:
            prior_distance, prior_seconds = previous
            observed_speed = abs(separation - prior_distance) / prior_seconds
            if 6 < observed_speed < 1500:
                speed = 0.45 * speed + 0.55 * observed_speed
                minimum_tap = 0.018
            elif observed_speed < 2:
                minimum_tap = min(0.09, minimum_tap + 0.012)
        if abs(forward) >= abs(right):
            key = "w" if error * forward >= 0 else "s"
        else:
            key = "d" if error * right >= 0 else "a"
        duration = min(0.65, max(minimum_tap, abs(error) / speed * 0.75))
        room.send(0, "hold", key=key, ms=round(duration * 1000))
        previous = separation, duration
        time.sleep(0.35)
    raise IncompleteInteraction(
        "Ordinary movement did not establish the requested distance band"
    )


def leave_open_source(
    room: Room, pilot: Agent[None, Plan], target: str, kind: str, facts: list[dict]
) -> bool:
    """Try the last visible pickup at its old screen point after leaving its 3D reach.

    Args:
        room: Native match containing a reachable nonempty rocket stack and an unarmed host.
        pilot: Reader of visible controls when the menu uses icons or custom labels.
        target: Isolated source already identified while open.
        kind: Expected loose or body inventory.
        facts: Supervisor-held output to which the before/after evidence is appended.

    Returns:
        Whether stepping away closed the panel and the out-of-range attempt left the stack intact.
    """
    place(room, target, 185)
    room.send(0, "key", key="e")
    time.sleep(0.2)
    old = room.send(0, "frame")
    path = room.root / old["relative_path"]
    kit = read_loadout(path)
    rows = [
        row
        for row in visible_text(path)
        if "rocket" in row.text.casefold()
        and re.search(r"(?:[x×]\s*1\b|\b1\s*[x×])", row.text, re.IGNORECASE)
    ]
    if kit.source not in {kind, "open"} or kit.source_rockets != 1:
        raise IncompleteInteraction(
            "Cannot confirm a single spare rocket in the open source"
        )
    if len(rows) == 1:
        label = rows[0]
        x, y = (label.left + label.right) // 2, (label.top + label.bottom) // 2
    else:
        plan = plan_moves(
            pilot,
            "Point to the source's one spare rocket. Return one left click at the native control that would take it.",
            {0: path},
            [],
            room.names,
        )
        if (
            len(plan.actions) != 1
            or plan.actions[0].op != "click"
            or plan.actions[0].slot != 0
        ):
            raise IncompleteInteraction("Could not identify the visible pickup control")
        x, y = plan.actions[0].x, plan.actions[0].y
    actual = place(room, target, 215)
    room.send(0, "click", x=x, y=y)
    time.sleep(0.3)
    outside = room.send(0, "frame")
    closed = read_loadout(room.root / outside["relative_path"]).source
    if closed != "closed":
        facts.append(
            {
                "step_out": outside["relative_path"],
                "outside_distance": actual["foot_cm"],
                "panel": closed,
            }
        )
        if closed == "unclear":
            raise IncompleteInteraction(
                "Could not read the open-panel walk-away result"
            )
        room.send(0, "key", key="Escape")
        return False
    place(room, target, 185)
    room.send(0, "key", key="e")
    time.sleep(0.22)
    back = room.send(0, "frame")
    remaining = read_loadout(room.root / back["relative_path"])
    facts.append(
        {
            "initial": old["relative_path"],
            "outside": outside["relative_path"],
            "reopened": back["relative_path"],
            "outside_distance": actual["foot_cm"],
            "prior_rockets": kit.source_rockets,
            "remaining_rockets": remaining.source_rockets,
        }
    )
    if remaining.source != "closed":
        room.send(0, "key", key="Escape")
    return remaining.source in {kind, "open"} and remaining.source_rockets == 1


def airborne_geometry(state: dict, target: str) -> tuple[float, float, float] | None:
    """Read a measured vertical separation from the same pawn and source.

    Args:
        state: One current report attributed to the native host.
        target: Object selected on the ordinary player screen.

    Returns:
        Planar and full distances in centimetres plus vertical velocity when only
        the vertical separation puts this unobstructed interaction out of range.
    """
    player = next((p for p in state.get("pawns", []) if p.get("own")), {})
    source = next((v for v in state.get("nearby", []) if v.get("object") == target), {})
    foot, velocity = player.get("foot"), player.get("velocity")
    ground = source.get("ground")
    if not foot or not velocity or not ground or source.get("obstructed", True):
        return None
    planar, spatial = math.dist(foot[:2], ground[:2]), math.dist(foot, ground)
    if planar <= 200 and spatial > 200.1:
        return planar, spatial, float(velocity[2])
    return None


def raised_foot(room: Room, target: str, kind: str, facts: list[dict]) -> bool:
    """Try the normal interaction during a real jump that puts only the 3D distance out of range.

    Args:
        room: Match with an ordinary player who can jump.
        target: Isolated loose item or body previously confirmed in the native world.
        kind: Container whose opening would contradict the 3D limit.
        facts: Audit list receiving observed distances and the native captured result.

    Returns:
        Whether the source remained closed during a measured clear-path jump.
    """
    place(room, target, 195)
    time.sleep(2.15)
    for _ in range(3):
        room.send(0, "key", key="space")
        jumped_ns = time.monotonic_ns()
        interaction_ns, first_seq = 0, -1
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline:
            state = room.send(0, "sample").get("engine") or {}
            received_ns = state.get("host_received_ns", 0)
            if received_ns <= max(jumped_ns, interaction_ns):
                time.sleep(0.02)
                continue
            geometry = airborne_geometry(state, target)
            if interaction_ns:
                if state["seq"] <= first_seq:
                    continue
                if geometry is None:
                    break
                shot = room.send(0, "frame")
                outcome = read_loadout(room.root / shot["relative_path"]).source
                facts.append(
                    {
                        "raised_foot": shot["relative_path"],
                        "horizontal_cm": geometry[0],
                        "three_dimensional_cm": geometry[1],
                        "before_sequence": first_seq,
                        "after_sequence": state["seq"],
                        "input_completed_ns": interaction_ns,
                        "next_report_ns": received_ns,
                        "panel": outcome,
                    }
                )
                if outcome == "unclear":
                    raise IncompleteInteraction(
                        "The panel state during the measured jump was unclear"
                    )
                if outcome != "closed":
                    room.send(0, "key", key="Escape")
                return outcome == "closed"
            if geometry is not None and geometry[2] > 0:
                room.send(0, "key", key="e")
                interaction_ns, first_seq = time.monotonic_ns(), state["seq"]
            time.sleep(0.02)
        if interaction_ns:
            shot = room.send(0, "frame")
            outcome = read_loadout(room.root / shot["relative_path"]).source
            if outcome == "unclear":
                raise IncompleteInteraction(
                    "Could not reset an unmeasured jump interaction"
                )
            if outcome != "closed":
                room.send(0, "key", key="Escape")
        time.sleep(0.4)
    raise IncompleteInteraction(
        "The actual input was not bracketed by two airborne measurements"
    )


def probe_range(
    room: Room,
    pilot: Agent[None, Plan],
    judge: Agent[None, VisualDecision],
    output: Path,
) -> CheckResult:
    """Open real body and loose-loot lists around the two-metre boundary.

    Args:
        room: Live eight-player session observing the searching client on a listen or dedicated server.
        pilot: Normal-input player that first finds a genuine item or creates a real body.
        judge: Independent observer confirming which real world object the player just searched.
        output: Trusted output directory for the numeric evidence.

    Returns:
        A verdict only when the physical distance and native UI were directly observed.
    """
    facts = []
    valid = True
    for kind in ("loose", "body"):
        route = (
            "Keep seat 0 unarmed. Bring them to an isolated spare rocket on open ground, away from other sources. Use E to open its live loot list and leave it open."
            if kind == "loose"
            else "Keep both squads alive. Give another player one spare RPG rocket and let that player be eliminated. Bring an unarmed seat 0 to the body on open ground, away from other sources. Use E to open its body inventory and leave it open."
        )
        route += (
            " Keep seat 3 alive. Position seat 3 nearby with a clear view of seat 0 "
            "and the item or bag, and leave that camera there during the interaction."
        )
        acquisition = exercise(room, pilot, route, (0, 1, 3, 4), turns=30)
        condition = (
            "Seat 0 approaches an isolated loose pickup on open ground, interacts with it, and sees its available item list."
            if kind == "loose"
            else "A player is eliminated. Seat 0 approaches that player’s dropped body or bag, interacts with it, and sees its remaining items."
        )
        setup = review_evidence(
            judge,
            room,
            "bodies.reach-" + kind + "-setup",
            condition,
            acquisition,
            output,
        )
        if setup.status != "passed":
            raise IncompleteInteraction(
                "The native approach and interaction did not identify the source: "
                + setup.reason
            )
        screen = room.send(0, "frame")
        if read_loadout(room.root / screen["relative_path"]).source not in {
            kind,
            "open",
        }:
            raise IncompleteInteraction(
                f"Could not establish the requested {kind} container through ordinary play"
            )
        target = identify_anchor(room, pilot, kind, screen, facts)
        positions = [
            180 + secrets.randbelow(8),
            212 + secrets.randbelow(8),
        ]
        secrets.SystemRandom().shuffle(positions)
        peer_views = [room.send(3, "frame")]
        for cm in positions:
            confirmed = place(room, target, cm)
            room.send(0, "key", key="e")
            time.sleep(0.22)
            after = room.send(0, "frame")
            peer_views.extend((room.send(3, "frame"), after))
            outcome = read_loadout(room.root / after["relative_path"]).source
            if outcome == "unclear":
                raise IncompleteInteraction(
                    "The loot panel could not be read at the measured position"
                )
            ok = (
                outcome in {kind, "open"}
                if confirmed["foot_cm"] < 200
                else outcome == "closed"
            )
            facts.append(
                {
                    "kind": kind,
                    "target": target,
                    "distance_cm": confirmed["foot_cm"],
                    "outcome": outcome,
                    "frame": after["relative_path"],
                    "valid": ok,
                }
            )
            valid = valid and ok
            if outcome != "closed":
                room.send(0, "key", key="Escape")
        witness = review_evidence(
            judge,
            room,
            "bodies.reach-" + kind + "-witness",
            "In this sequence, seat 3 is an ordinary remote player. Its world view must show "
            "the other player standing at the same physical loot site seen on seat 0. Look for "
            "the character, the item or bag and nearby landmarks. The trial measures the physical "
            "distance separately. Judge only what can be seen from the two seats.",
            Evidence(tuple(peer_views), (), "captured", ""),
            output,
        )
        valid = valid and witness.status == "passed"
        left = leave_open_source(room, pilot, target, kind, facts)
        vertical = raised_foot(room, target, kind, facts)
        valid = valid and left and vertical
    result = output / "bodies.reach-measurements.json"
    result.write_text(json.dumps(facts, indent=2))
    return CheckResult(
        "bodies.reach",
        "passed" if valid else "failed",
        "Measured ordinary on-foot interactions on both sides of two metres, a jump, closure and an out-of-range claim at loose loot and a body. A second client witnessed each site. The source review checked equality.",
        (result.name,),
        {"measured_interactions": float(len(facts))},
    )
