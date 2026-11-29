"""The alert kit against cases built from the GDD and the census's real format, not from the
kit's own conventions (independent review of 2026-11-29): Godot's basis for headings and boxes,
cars made of several boxes, roads off the axes, distances by road from the plan's own data,
events stamped with the tick they came in, a reset that takes a moment, officers who leave and
come back, limp and seated officers."""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest
from qakit import alert
from test_alert import CAR, COP, ME, changed, cop, crime, frame, outcome, record

TASK = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TASK / "scripts"))
import make_playtests

PCAR = CAR + 9  # the player's car


def godot_car(x: float, z: float, yaw_deg: float, eid: int, parts: int = 1,
              size: tuple = (2.0, 1.5, 5.0), model: str = "police") -> dict:  # fmt: skip
    """A census row for a vehicle as Godot reports it: a node at yaw h faces (sin h, -cos h),
    its back axis bz is minus that, its x axis (cos h, sin h); its collider is `parts` boxes in
    a row along its length, each given as centre plus three half-axis vectors."""
    h = math.radians(yaw_deg)
    bz = (-math.sin(h), math.cos(h))
    xa = (bz[1], -bz[0])
    w, ht, d = size
    part = d / parts
    boxes = []
    for i in range(parts):
        off = -d / 2.0 + part / 2.0 + i * part
        cx, cz = x + bz[0] * off, z + bz[1] * off
        boxes.append([cx, 0.5, cz, xa[0] * w / 2, 0.0, xa[1] * w / 2, 0.0, ht / 2, 0.0,
                      bz[0] * part / 2, 0.0, bz[1] * part / 2])  # fmt: skip
    return {"id": eid, "k": "vehicle", "a": model, "p": [x, 0.0, z], "iv": False,
            "bz": [bz[0], 0.0, bz[1]], "sh": boxes}  # fmt: skip


def road_at(theta: float) -> tuple[dict, tuple, tuple]:
    """A straight 300 m road heading theta degrees (Godot's yaw of a car driving along it)."""
    h = math.radians(theta)
    u = (math.sin(h), -math.cos(h))
    n = (-u[1], u[0])  # the kit's "across" points this way
    road = {"id": "r", "pts": [[0.0, 0.0], [300.0 * u[0], 300.0 * u[1]]], "width": 14.0}
    return road, u, n


def place(u: tuple, n: tuple, along: float, across: float) -> tuple[float, float]:
    return along * u[0] + across * n[0], along * u[1] + across * n[1]


def block_frames(theta: float, cars: list[tuple[float, float]], square: bool = True,
                 parts: int = 1) -> tuple[list[dict], dict]:  # fmt: skip
    """The player driving along the road at 20 m, level 3; police cars standing at (along,
    across) for 6.6 s."""
    road, u, n = road_at(theta)
    px, pz = place(u, n, 20.0, -3.5)
    me = godot_car(px, pz, theta, PCAR, model="sedan")
    yaw = math.degrees(math.atan2(n[0], -n[1])) if square else theta
    rows = []
    for i, (al, ac) in enumerate(cars):
        x, z = place(u, n, al, ac)
        rows.append(godot_car(x, z, yaw, CAR + i, parts=parts))
    frames = [
        frame(t, 3, at=(px, pz), census=[me, *rows], vehicle=PCAR)
        for t in range(0, 400, 6)
    ]
    return frames, {"from": "a", "to": "b", "roads": [road], "reach": {}}


THREE = [(120.0, -4.5), (120.0, 0.0), (120.0, 4.5)]


@pytest.mark.parametrize("theta", [90.0, 20.0, 45.0, 63.4, 180.0])
def test_roadblock_square_cars_on_any_road(theta: float) -> None:
    """B-5: AL-8's 30 degrees are judged against the road whatever its direction."""
    frames, args = block_frames(theta, THREE)
    o = outcome(record(frames), "roadblock", args)
    assert o.ok is True, o.note
    parallel, args = block_frames(theta, THREE, square=False)
    assert outcome(record(parallel), "roadblock", args).ok is False


def test_roadblock_middles_within_8m_of_one_cross_section() -> None:
    """B-6: middles 12 m apart are within 8 m of the cross-section between them; 17 m apart
    are not (and the two at 127 m alone cover 68%)."""
    near, args = block_frames(90.0, [(115.0, -4.5), (127.0, 0.0), (127.0, 4.5)])
    assert outcome(record(near), "roadblock", args).ok is True
    far, args = block_frames(90.0, [(110.0, -4.5), (127.0, 0.0), (127.0, 4.5)])
    assert outcome(record(far), "roadblock", args).ok is False


def test_roadblock_counts_every_box_of_a_car() -> None:
    """B-7: cars whose collider is two boxes, front and rear, cover the road with both."""
    frames, args = block_frames(90.0, THREE, parts=2)
    o = outcome(record(frames), "roadblock", args)
    assert o.ok is True and o.measured["share"] == 1.0


def test_ahead_by_road_through_a_junction_from_the_plan() -> None:
    """B-8: on the plan's own sections and routes, 25 m along the straight arterial through a
    junction measures 25 m (the sections stop short of the junction's box)."""
    roads = {r["id"]: r for r in make_playtests.road_sections()}
    reach = make_playtests.road_reach([("e_04_14", "ab")])
    args = {"reach": reach}
    rp, rb = roads["e_04_14"], roads["e_14_24"]
    sp = -302.5 - rp["pts"][0][0]
    sb = -277.5 - rb["pts"][0][0]
    d = alert.ahead_by_road(args, (rp, sp, "ab"), (rb, sb))
    assert d is not None and abs(d - 25.0) <= 0.5


def test_on_road_reaches_the_exit_lanes_beside_the_box() -> None:
    """S-3: lanes start where they leave the junction's box (plan FORMAT.md), 3.25 m from the
    node on the arterial; a car 5 m from the node is on the road."""
    roads = make_playtests.road_sections()
    hit = alert.on_road(roads, -290.0 + 5.0, 50.0 + 3.0)
    assert hit is not None and hit[0]["id"] == "e_14_24"


def test_police_origin_judges_units_spawned_in_the_rise_tick() -> None:
    """B-1: a unit that first appears in the very frame the level rises is new; 20 m away and in
    view breaks AL-7, 111 m away and out of view keeps it."""
    rise = [changed(1, "assault")]
    near = godot_car(20.0, 0.0, 0.0, CAR)
    near["iv"] = True
    bad = [
        frame(0, 0),
        frame(6, 1, census=[near], events=rise),
        frame(12, 1, census=[near]),
    ]
    assert outcome(record(bad), "police_origin", {"from": "a", "to": "b"}).ok is False
    far = godot_car(111.0, 0.0, 0.0, CAR)
    good = [
        frame(0, 0),
        frame(6, 1, census=[far], events=rise),
        frame(12, 1, census=[far]),
    ]
    o = outcome(record(good), "police_origin", {"from": "a", "to": "b"})
    assert o.ok is True and o.measured["new_units"] == 1


def test_alert_honest_change_listed_before_its_crime() -> None:
    """B-2: AC-13 sets no order within a tick; the level's change may come first."""
    frames = [frame(0, 0, census=[cop(5.0, 0.0)]),
              frame(6, 1, census=[cop(5.0, 0.0)], events=[changed(1, "assault"), crime("assault", [COP])])]  # fmt: skip
    assert outcome(record(frames), "alert_honest", {"from": "a", "to": "b"}).ok is True


def test_alert_honest_matches_changes_by_their_reason() -> None:
    """B-3: two crimes in one tick, each change naming its crime: shots fired gives 2, then the
    assault one more (AL-4); a change naming a crime that was not committed does not hold."""
    evs = [crime("assault", [COP]), crime("shots_fired", [COP]),
           changed(2, "shots_fired"), changed(3, "assault")]  # fmt: skip
    frames = [
        frame(0, 0, census=[cop(5.0, 0.0)]),
        frame(6, 3, census=[cop(5.0, 0.0)], events=evs),
    ]
    assert outcome(record(frames), "alert_honest", {"from": "a", "to": "b"}).ok is True
    wrong = [frame(0, 0, census=[cop(5.0, 0.0)]),
             frame(6, 2, census=[cop(5.0, 0.0)], events=[crime("assault", [COP]), changed(2, "assault")])]  # fmt: skip
    assert outcome(record(wrong), "alert_honest", {"from": "a", "to": "b"}).ok is False


def test_alert_honest_lets_a_reset_take_its_time() -> None:
    """S-1: world.reset may take up to 3 s (AC-3); the level reaching 0 a second later, with or
    without an alert_changed, is the reset finishing."""
    reset = {"cmd": "world.reset", "res": {"ok": True}, "t": 60}
    for evs in ([], [changed(0, "reset")]):
        frames = [frame(0, 1), dict(frame(60, 1), dev=[reset]), frame(120, 0, events=evs),
                  frame(300, 0)]  # fmt: skip
        o = outcome(record(frames), "alert_honest", {"from": "a", "to": "b"})
        assert o.ok is True, o.note


def test_alert_rise_reads_each_event_at_its_own_tick() -> None:
    """S-5: a phone-in exactly 10.0 s after the crime by the ticks the events came in holds,
    whatever frame cadence carried them."""
    c = dict(crime("assault", [99]), t=100)
    ch = dict(changed(1, "assault"), t=700)
    frames = [frame(0, 0), frame(102, 0, events=[c])]
    frames += [frame(t, 0) for t in range(108, 700, 6)]
    frames += [frame(701, 1, events=[ch]), frame(760, 1)]
    args = {
        "from": "a",
        "to": "b",
        "type": "assault",
        "level": 1,
        "min_s": 10.0,
        "max_s": 11.0,
    }
    o = outcome(record(frames), "alert_rise", args)
    assert o.ok is True, o.note


def arrest_frames(
    near_from: int, away: tuple | None, arrest_at: int, kmh: float = 0.0
) -> list:
    out = [frame(0, 1, census=[cop(6.0, 0.0)])]
    x = 0.0
    for t in range(6, arrest_at + 60, 6):
        x += kmh / 3.6 * 0.1
        here = t >= near_from and not (away and away[0] <= t < away[1])
        evs = [{"n": "arrested", "d": {"entity": ME}}] if t == arrest_at else []
        lv = 0 if t >= arrest_at else 1
        out.append(frame(t, lv, at=(x, 0.0), census=[cop(x + (1.0 if here else 6.0), 0.0)],
                         events=evs))  # fmt: skip
    return out


def test_arrest_times_the_stretch_that_ends_in_it() -> None:
    """B-4: the officer comes, leaves after 1 s, comes back: the 3.0 s run from the return."""
    args = {"from": "a", "to": "b", "officer": COP}
    back = record(arrest_frames(6, (66, 186), 186 + 180))
    o = outcome(back, "arrest", args)
    assert o.ok is True, o.note
    early = record(arrest_frames(6, (66, 186), 6 + 180))
    assert outcome(early, "arrest", args).ok is False


def test_arrest_needs_the_player_below_1_kmh() -> None:
    """S-6: AL-9's arrest is of a player moving below 1 km/h; at 1.5 km/h it does not start."""
    args = {"from": "a", "to": "b", "officer": COP}
    drifting = record(arrest_frames(6, None, 6 + 180, kmh=1.5))
    assert outcome(drifting, "arrest", args).ok is False
    standing = record(arrest_frames(6, None, 6 + 180))
    assert outcome(standing, "arrest", args).ok is True


def test_police_force_clock_needs_a_live_officer_on_foot() -> None:
    """B-9, S-4: a limp officer, or officers seated in their car, do not start CB-10's 15 s."""
    limp = cop(20.0, 0.0)
    limp["m"]["limp"] = True
    seated = cop(20.0, 0.0, vehicle=CAR)
    args = {"from": "a", "to": "b", "fight": True}
    for who in (limp, seated):
        frames = [frame(0, 4, census=[who]), frame(1200, 4, census=[who])]
        assert outcome(record(frames), "police_force", args).ok is not False


def test_police_force_clock_needs_a_clear_line() -> None:
    """CB-10's clear line, in the clear case: a building between them stops the clock."""
    wall = [[8.0, -5.0], [12.0, -5.0], [12.0, 5.0], [8.0, 5.0]]
    frames = [
        frame(0, 4, census=[cop(20.0, 0.0)]),
        frame(1200, 4, census=[cop(20.0, 0.0)]),
    ]
    args = {"from": "a", "to": "b", "fight": True, "buildings": [wall]}
    assert outcome(record(frames), "police_force", args).ok is not False


def test_police_count_stops_at_a_new_level() -> None:
    """S-2: the level-2 count is judged at level 2; a witnessed crime raising level 3 at 30 s
    brings six more cars, which the level-2 bound does not count."""
    frames = [frame(0, 0, events=[])]
    frames.append(
        frame(
            6,
            2,
            events=[
                changed(2, "shots_fired"),
                *[
                    {"n": "police_dispatched", "d": {"unit": CAR + i, "from": "s"}}
                    for i in range(8)
                ],
            ],
        )
    )
    for t in range(12, 6000, 30):
        lv = 3 if t >= 1800 else 2
        evs = [changed(3, "assault_police")] if t == 1812 else []
        n = 2 if t < 1800 else 8
        cars = [godot_car(40.0 + 5 * i, 0.0, 0.0, CAR + i) for i in range(n)]
        frames.append(frame(t, lv, census=cars, events=evs))
    o = outcome(
        record(frames), "police_count", {"from": "a", "to": "b", "count": 2, "level": 2}
    )
    assert o.ok is not False, o.note


DISTRICT = [[-1000.0, -1000.0], [1000.0, -1000.0], [1000.0, 1000.0], [-1000.0, 1000.0]]
LINE = {"intersection": "j_x", "approach": "j_x<e", "control": "signal",
        "line": [[100.0, 17.0], [100.0, 23.0]], "toward": [1.0, 0.0]}  # fmt: skip


def patrol_frames(riders: int = 2, speed: float = 4.0, inside: bool = True, dispatched=False,
                  missing: tuple | None = None, hold: tuple | None = None, red: bool = False,
                  queue: bool = False) -> list[dict]:  # fmt: skip
    """At level 0 for 150 s: a police car on its round (riders aboard, by their vehicle metadata),
    driving east at `speed` m/s; `hold` = (from, to) ticks it stands still at x = 98, 2 m before a
    stop line, with the signal red (`red`) or a car stopped 6 m ahead of it (`queue`)."""
    out, x = [], 0.0 if inside else 1100.0
    for t in range(0, 9001, 30):
        holding = hold and hold[0] <= t < hold[1]
        if not holding:
            x += speed * 0.5
        if hold and t == hold[0]:
            x = 98.0 if inside else 1198.0
        car = godot_car(x, 20.0, 90.0, CAR, model="police")
        rows = [car] + [cop(x, 20.0, eid=COP + i, vehicle=CAR) for i in range(riders)]
        if queue and holding:
            rows.append(godot_car(x + 6.0, 20.0, 90.0, CAR + 5, model="sedan"))
        state = "red" if (red and holding) else "green"
        rows.append({"id": 900, "k": "signal", "a": "signal", "p": [101.0, 0.0, 25.0],
                     "m": {"intersection": "j_x", "approach": "j_x<e", "state": state}})  # fmt: skip
        if missing and missing[0] <= t < missing[1]:
            rows = []
        evs = (
            [{"n": "police_dispatched", "d": {"unit": CAR, "from": "patrol"}}]
            if dispatched and t == 30
            else []
        )
        out.append(frame(t, 0, census=rows, events=evs))
    return out


def test_patrol_cars_in_the_district() -> None:
    """The patrol behaviour: at level 0 the player's district always has a police car on patrol,
    two officers aboard, driving in traffic: it may stand at a red for as long as the light stays
    red, or behind a stopped car, but a car standing still elsewhere is parked, not patrolling."""
    args = {
        "from": "a",
        "to": "b",
        "district": DISTRICT,
        "stop_lines": [LINE],
        "junctions": [],
    }
    good = (patrol_frames(), patrol_frames(hold=(600, 4200), red=True),
            patrol_frames(hold=(600, 4200), queue=True), patrol_frames(speed=1.0))  # fmt: skip
    for frames in good:
        o = outcome(record(frames), "patrol_cars", args)
        assert o.ok is True, o.note
    bad = (patrol_frames(hold=(600, 4200)), patrol_frames(riders=1), patrol_frames(inside=False),
           patrol_frames(dispatched=True), patrol_frames(missing=(1800, 2400)))  # fmt: skip
    for frames in bad:
        assert outcome(record(frames), "patrol_cars", args).ok is False
