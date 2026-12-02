"""Score measured construction handoffs and fabrication evidence using a fixed denominator."""

from __future__ import annotations

import math
from itertools import pairwise
from typing import Any

SITE_SHARE = 0.30
NATIVE = {
    "pickup_support": 0.040,
    "carry": 0.060,
    "continuous": 0.065,
    "four_picks": 0.060,
    "seating": 0.075,
    "release": 0.040,
    "width_deck": 0.055,
    "width_fit": 0.055,
}
VISUAL = {
    "trusses": 0.060,
    "light_grate": 0.055,
    "connections": 0.045,
    "load_path": 0.055,
    "overview": 0.0175,
    "seat_shot": 0.0175,
}
BEATS = (101, 125, 149, 173, 197, 221, 241)


def near(
    point: list[float], target: tuple[float, float], tolerance: float = 1.0
) -> bool:
    """Test plan distances in metres, allowing the approximate set-out in the brief.

    Args:
        point: Measured span centre with X, Y and underside Z.
        target: Requested plan station.
        tolerance: Horizontal radius accepted around that station.
    Returns:
        Whether the measured XY position is within the permitted radius.
    """
    return math.dist(point[:2], target) <= tolerance


def attached(row: dict[str, Any]) -> float:
    """Return the fraction of inboard bridle terminals that reach span material.

    Args:
        row: Physical observations from one frame of the lifted assembly.
    Returns:
        Fraction of four quadrants with actual terminal material within 12 cm.
    """
    if row.get("tackle_gap") is None or row["tackle_gap"] > 0.16:
        return 0.0
    return sum(gap is not None and gap <= 0.12 for gap in row.get("gaps", [])) / 4


def inside_width(row: dict[str, Any], width: float) -> bool:
    """Check both inside faces separately so a one-sided edit cannot pass.

    Args:
        row: Native fabrication section from a single width and pose.
        width: Requested clear width in metres.
    Returns:
        Whether the two sides lie within seven centimetres of their target offsets.
    """
    faces = row.get("inside", [])
    return len(faces) == 2 and all(
        v is not None and abs(v - width / 2) <= 0.07 for v in faces
    )


def native_levels(record: dict[str, Any]) -> dict[str, float]:
    """Grade the lift, handoff and width change using the native timestamped observations.

    Args:
        record: Isolated Blender measurements for the saved, wide and restored states.
    Returns:
        Independent grades on [0,1] for the eight physical requirements. Absent
        geometry is a valid zero. Incomplete trusted frame records abort grading.
    """
    levels = dict.fromkeys(NATIVE, 0.0)
    timeline = record["timeline"]
    if not timeline:
        return levels
    # Existing release records cover 23 poses. A new capture must include every
    # frame from touchdown through the end of the closing shot.
    version = record.get("measurement_version", 1)
    if version not in (1, 2):
        raise ValueError("unknown installation measurement version")
    expected = (
        (*range(101, 197, 6), *range(197, 242))
        if version == 2
        else (*range(101, 222, 6), 231, 241)
    )
    if set(timeline) != {str(f) for f in expected}:
        raise ValueError("incomplete trusted installation timeline")
    rows = [timeline[str(f)] for f in expected]
    beats = [timeline[str(f)] for f in BEATS]
    take, clear, carry, hover, land, free, end = beats
    start, target = (3.5, 3.3), (7.3, -1.3)
    if take:
        levels["pickup_support"] = (
            sum(
                (
                    near(take["center"], start),
                    5.65 <= take["extent"][0] <= 6.35,
                    min(take["extent"][1:]) >= 0.45,
                    sum(take["contacts"]) / 4,
                )
            )
            / 4
        )
    if all((take, clear, carry, hover, land)):
        p, c, m, h, l = (r["center"] for r in (take, clear, carry, hover, land))
        delta = [target[i] - start[i] for i in range(2)]
        progress = sum((m[i] - p[i]) * delta[i] for i in range(2)) / sum(
            v * v for v in delta
        )
        high = c[2] >= p[2] + 1.10 and m[2] >= l[2] + 0.65 and h[2] >= l[2] + 0.65
        stages = (
            near(p, start) and near(c, start) and c[2] >= p[2] + 1.10,
            0.20 <= progress <= 0.8 and m[2] >= l[2] + 0.65,
            near(h, target) and h[2] >= l[2] + 0.65,
            near(l, target) and abs(l[2] - 0.60) <= 0.22,
        )
        levels["carry"] = sum(stages) / 4
        if high and near(p, start) and near(l, target) and all(rows):
            # Compare the accumulated displacement to each leg's real endpoint
            # displacement. A teleport between two correct keyframes has one jump
            # equal to the whole leg, even if its direction is correct.
            continuity = []
            for f0, f1 in ((101, 125), (125, 149), (149, 173), (173, 197)):
                pts = [timeline[str(f)]["center"] for f in range(f0, f1 + 1, 6)]
                dist = math.dist(pts[0], pts[-1])
                steps = [math.dist(a, b) for a, b in pairwise(pts)]
                continuity.append(
                    dist > 0.4
                    and max(steps) < 0.60 * dist
                    and sum(steps) <= 1.55 * dist
                )
            continuity.append(
                all(
                    abs(r["extent"][0] - take["extent"][0]) <= 0.35
                    and abs(r["extent"][2] - take["extent"][2]) <= 0.25
                    for r in rows
                )
            )
            levels["continuous"] = sum(continuity[:4]) / 4 * float(continuity[-1])
    flight = [timeline[str(f)] for f in range(101, 198, 6)]
    levels["four_picks"] = (
        sum(attached(r) for r in flight) / len(flight) * levels["carry"]
    )
    if land and free and end and near(land["center"], target):
        grounded = [timeline[str(f)] for f in expected if f >= 197]
        released = [timeline[str(f)] for f in expected if f >= 221]
        contact = min(sum(r.get("contacts", [])) / 4 for r in grounded)
        depth = land.get("open_depth")
        levels["seating"] = contact * (
            0.75 + 0.25 * float(depth is not None and depth >= 0.95)
        )
        low = land["tackle_low"]
        release_ok = low is not None and all(
            r
            and r["tackle_low"] is not None
            and r["tackle_low"] >= low + 0.55
            and r["tackle_low"] >= r["center"][2] + r["extent"][2] + 0.05
            and math.dist(r["center"], land["center"]) <= 0.12
            for r in released
        )
        levels["release"] = min(attached(land), contact, float(release_ok))
    if record["saved_width"] is None or abs(record["saved_width"] - 1.6) > 0.03:
        return levels
    if not all((record["wide"], record["restored"])):
        return levels
    deck, fit = [], []
    for f in ("149", "221"):
        nominal, wide, restored = timeline[f], record["wide"][f], record["restored"][f]
        if not all((nominal, wide, restored)):
            continue
        narrow = inside_width(nominal, 1.6)
        broader = inside_width(wide, 2.0)
        returns = inside_width(restored, 1.6) and all(
            math.dist(restored[k], nominal[k]) <= 0.035 for k in ("center", "extent")
        )
        t0, t1, tr = (r.get("tread", {}) for r in (nominal, wide, restored))
        if not all((t0, t1, tr)):
            continue
        walkway = min(*t0["0.72"], *t1["0.89"], *t1["0.94"], *tr["0.72"])
        expands = all(a - b >= 0.4 for a, b in zip(t1["0.94"], t0["0.94"]))
        restores_surface = (
            max(abs(a - b) for a, b in zip(t0["0.94"], tr["0.94"])) <= 0.20
        )
        deck.append(
            min(
                float(
                    narrow
                    and broader
                    and returns
                    and expands
                    and restores_surface
                    and walkway >= 0.8
                ),
                walkway,
            )
        )
        same = (
            math.dist(nominal["center"], wide["center"]) <= 0.11
            and abs(nominal["extent"][0] - wide["extent"][0]) <= 0.12
        )
        if f == "149":
            pins0, pins1 = nominal["pins"], wide["pins"]
            support = min(
                attached(nominal),
                attached(wide),
                float(
                    len(pins0) == len(pins1) == 4
                    and all(math.dist(a, b) <= 0.10 for a, b in zip(pins0, pins1))
                ),
            )
        else:
            support = min(sum(r["contacts"]) / 4 for r in (nominal, wide, restored))
        silhouettes = zip(nominal["bay_section"], wide["bay_section"])
        bays = all(
            len(a) == len(b) and sum(x != y for x, y in zip(a, b)) <= 0.06 * len(a)
            for a, b in silhouettes
        )
        eyepairs = list(zip(nominal["eye_sections"], wide["eye_sections"]))
        eyes = len(eyepairs) == 4 and all(
            sum(
                (a is None) != (b is None)
                or (a is not None and b is not None and abs(a - b) > 0.055)
                for a, b in zip(before, after)
            )
            <= 3
            for before, after in eyepairs
        )
        fit.append(
            float(narrow and broader and returns and same and bays and eyes) * support
        )
    levels["width_deck"] = sum(deck) / 2
    levels["width_fit"] = sum(fit) / 2
    return levels


def combined(
    site: dict[str, Any], record: dict[str, Any], decisions: dict[str, Any]
) -> dict[str, Any]:
    """Combine the site spread, native installation geometry and illustrated fabrication.

    Args:
        site: Unmodified scoring result for the original two site stills.
        record: New native timeline, camera availability and reversible width assay.
        decisions: Strict, validated per-item bridge image decisions.
    Returns:
        Final unrounded reward, each effective level and all three weighted terms.
    """
    if set(decisions) != set(VISUAL):
        raise ValueError("incomplete fabrication decision")
    physical = native_levels(record)
    art = {k: decisions[k]["quarters"] / 4 for k in VISUAL}
    for key, name in (("overview", "Lift overview"), ("seat_shot", "Seat detail")):
        if not record["cameras"][name]:
            art[key] = 0.0
    # Four shackles near the deck cannot establish a load path across an empty
    # gap in the bridle. Conversely the camera can miss a physically thin cable.
    physical["four_picks"] = min(physical["four_picks"], art["load_path"])
    terms = {
        "site": SITE_SHARE * site["reward"],
        "installation": sum(physical[k] * v for k, v in NATIVE.items()),
        "fabrication": sum(art[k] * v for k, v in VISUAL.items()),
    }
    return {
        "reward": sum(terms.values()),
        "site_reward": site["reward"],
        "bridge_native": physical,
        "bridge_visual": art,
        "reward_terms": terms,
    }
