"""Check that no release instance repeats its playtest's parameters (author tool; never packaged).

A release instance is drawn from a template that has a playtest of the same name: the
instance's name without its last "/<tag>" (make_instances.py names instances that way). The
playtest is a shipped one, or one QA keeps to itself (a fixed instance in the private plays
folder): --playtests takes every folder to look in. An instance REPEATS its playtest when any
of these holds:

1. variation: a variation the instance uses is one the playtest uses. A play uses the
   variation of its --variation=N argument (1 when it has none, GDD chapter 17) and the
   "variation" of each of its world.reset commands; values that are not whole numbers
   (malformed on purpose) are ignored.
2. place: a point where the instance puts something lies within 1.0 m, measured
   horizontally, of a point where the playtest puts something. Those points are the "at"
   of player.spawn, npc.spawn, vehicle.spawn and prop.spawn commands: a point [x, y, z] as
   it is, an anchor resolved against the plan the play runs on (the plan folder named by the
   instance's manifest entry, else the shipped plans; the map of --map=, else downtown).
   Values that are not places ("player", malformed or unresolvable anchors) are ignored.
3. leads: the playtest's player.spawn commands name leads ("lead") and the instance's
   player.spawn commands name exactly the same leads in the same order.
4. size: a prop.spawn of the instance has the kind of a prop.spawn of the playtest and a
   height (size[1]) within 0.01 m of that one's; a prop without a size has its kind's
   default, so two such props of one kind count as the same height.
5. watch: an expectation of the instance whose args name a reset_step (the signal checks)
   starts its watch, its "from" mark, as many ticks after the start of that reset step
   (within one tick) as an expectation of the playtest with the same check does. Ticks
   count 1 per dev or query step and N per run step; with a wait_for between the reset and
   the mark the count is unknown and matches nothing.
6. steps: the instance's steps are exactly the playtest's.
7. models: the playtest spawns vehicles and the instance's vehicle.spawn commands name the
   same models in the same order (the whole list of "model" values, one per command).
   (A vehicle placed within 1.0 m of one of the playtest's is rule 2.)
8. speeds: a speed the instance drives at lies within 0.5 km/h of one the playtest drives
   at. The speeds a play drives at are the "kmh" of its cruise steps and the "min_kmh" of
   its wait_for entity steps, except 60, 40 and 8 km/h: the design document fixes those for
   its checks (VH-1's 0-60 km/h and braking from 60, IN-2's handbrake from 40, VH-1's
   turning circle at 8), so every instance of a handling playtest uses them.
9. stand-offs: the playtest stands the player beside a parked vehicle and the instance does
   so on the same sides and at the same ends, in the same order. A player.spawn stands
   beside a parked vehicle when its point lies within 4.0 m (horizontally) of the most
   recent vehicle.spawn whose driver is "none" (or not given); its side is left or right of
   that vehicle's centre line and its end ahead of or behind its centre, along the
   vehicle's heading (the command's "heading", else its anchor's, else 0).
10. damage: a vehicle.spawn of the instance has a "damage" within 0.005 of the "damage" of
    a vehicle.spawn of the playtest (damages above 0 only).
11. junction: an expectation of the instance and one of the playtest with the same check
    watch the same junction: both list stop lines ("approaches", objects that name their
    "intersection") with a junction in common, or both give a street map ("area", in the
    args or through the play's "shared") whose "centre" lies within 1.0 m (horizontally)
    of the other's. (The signal checks' lists of every approach, [junction, approach]
    pairs, are not stop lines and count for nothing here.)
12. clock: both plays have a density expectation (TR-1's table depends on the hour) and the
    clock at the "from" mark of one of the instance's lies within 30 game minutes (either
    way, round the clock) of the clock at the "from" mark of one of the playtest's. A
    play's clock at a mark is the "hhmm" ("hh:mm") of the last time.set before the mark,
    else 08:00 from the last world.reset before it (chapter 17's table), advanced one game
    minute per 60 ticks from that command's step to the mark (ticks as in rule 5). With
    neither command before the mark, a malformed hhmm, or a wait_for in between, the clock
    is unknown and matches nothing.
13. lanes: both plays have an expectation of a check that watches things in lanes or on
    sidewalks (stop_short, lane_speeds, sidewalk_dodge, horn_clear), and the instance puts
    a person, a vehicle or a prop (npc.spawn, vehicle.spawn, prop.spawn; the player is not
    counted) on a lane or a sidewalk on which the playtest puts one. A command's "at" is
    on a lane when it is a lane anchor ({"lane": id}), an intersection anchor (the lane it
    names on its approach), or a point (or an anchor resolved against the plan) within
    half the lane's width of the lane's centre line, between its start and its stop line
    (chapter 7's introduction); on a sidewalk when it is a sidewalk anchor ({"sidewalk":
    id}) or a point within half the sidewalk's width of its ring (plan/FORMAT.md).

Rules 14-19 compare fights (chapter 8). In them a mark is the last step that sets it (as in
rule 5), "before a mark" means in an earlier step, a place is an "at" read as in rule 2
(a place that cannot be read counts for nothing), distances are horizontal, and a person
named {"step": i, "index": k} (k 0 when left out) is the k-th command of step i when that
command is an npc.spawn.

14. spot: both plays have an expectation of a fight check (COMBAT_CHECKS: the weapon, aim,
    lock-on, cover, armour and crew checks) and a player.spawn of the instance stands within
    3.0 m of a player.spawn of the playtest.
15. weapon and distance: an expectation of the instance and one of the playtest with the
    same target check (hits, untouched, lock_on) are made with the same weapon at a target
    the same distance away (within 0.5 m, or 5% of the playtest's distance when that is
    less: a blow's 1.2 m within 0.06 m). The weapon is the one in hand at the
    expectation's "from" mark: the "weapon" of the last player.give before the mark that
    names one (fists when none does). The distance runs from the last player.spawn before
    the mark to a target named by the args' "targets" or "target". (hit_rate is left out:
    CB-4 fixes its 15 m.)
16. attackers: an npc.spawn of the instance with behaviour "hostile" has the archetype of
    one of the playtest's and stands as far (within 0.5 m) from the last player.spawn
    before it as that one does from the last player.spawn before it.
17. armour: both plays have an armour_split expectation and the player starts it with the
    playtest's health and armour: at its "from" mark, the "health" and the "armour" of the
    last player.give before the mark that sets each (100 and 0 when none does) are both
    the playtest's.
18. obstacle: an expectation of the instance and one of the playtest with the same cover
    check (cover_enter, cover_hold, cover_leave, reach_cover) name an obstacle ("box", or
    any of "boxes") of the same size (each of its three dimensions within 0.05 m) at the
    same heading (within 5 degrees, a half turn counting as the same).
19. crew: an expectation of the instance and one of the playtest with check turn_hostile
    and the same "trigger" name members of the same crew (an archetype's crew is the text
    before its last "_", crew_a for crew_a_lookout) and the instance's player, at the
    "from" mark (its last player.spawn before it), stands within 5.0 m of the playtest's.

Rules 20 and 21 compare a play's weather and its rays.

20. weathers: the playtest checks the state report's weather (a state_value expectation of
    path "weather") and sets weathers after its last world.reset (weather.set "kind"s, in
    order), and the instance sets the same weathers in the same order after its last
    world.reset (a play with no world.reset: all its weather.set commands).
21. samples: both plays query rays straight down (queries of type "down") and a down query of
    the instance has the very points of the playtest's down query of the same id (a sampling
    of the same surfaces at the same places).

Instances whose name has no shipped playtest (release-only templates, such as the plan
swap) are listed as such and not compared.

Usage:
  python scripts/check_disjoint.py --manifest FILE [--playtests DIR ...] [--plans DIR] [--json FILE]

It prints one line per instance. Exit code 0 when no instance repeats its playtest, 1 when
one does, 2 when an input cannot be read.
"""

from __future__ import annotations

import argparse
import itertools
import json
import math
import re
import sys
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TASK / "common" / "kit"))

from qakit.plan import AnchorError, Plan

PLACING = ("player.spawn", "npc.spawn", "vehicle.spawn", "prop.spawn")
NEAR_M = 1.0
SAME_HEIGHT_M = 0.01
SAME_TICKS = 1
DEFAULT_VARIATION = 1  # GDD chapter 17: --variation defaults to 1
SAME_KMH = 0.5
# VH-1's 0-60 km/h and braking from 60, IN-2's handbrake from 40, VH-1's circle at 8
FIXED_KMH = (60.0, 40.0, 8.0)
BESIDE_M = 4.0
SAME_DAMAGE = 0.005
CLOCKED_CHECKS = ("density",)  # TR-1's table depends on the hour
SAME_CLOCK_MIN = 30.0
RESET_CLOCK_MIN = 8 * 60  # chapter 17: world.reset sets the clock to 08:00
DAY_MIN = 24 * 60
HHMM = re.compile(r"^(\d{1,2}):(\d{2})$")
LANE_CHECKS = ("stop_short", "lane_speeds", "sidewalk_dodge", "horn_clear")
LANE_PLACING = ("npc.spawn", "vehicle.spawn", "prop.spawn")
# rules 14-19: fights (chapter 8)
COMBAT_CHECKS = (
    "hits", "fire_rate", "reload", "ammo_flow", "dry_fire", "aim_pose", "lock_on", "hit_rate",
    "untouched", "cover_enter", "cover_hold", "cover_leave", "lean_out", "cover_cuts",
    "armour_split", "turn_hostile", "flee_away", "reach_cover", "retreat", "fires_at",
)  # fmt: skip
SPOT_M = 3.0
TARGET_CHECKS = ("hits", "untouched", "lock_on")
SAME_DIST_M = 0.5
SAME_DIST_SHARE = 0.05
COVER_CHECKS = ("cover_enter", "cover_hold", "cover_leave", "reach_cover")
SAME_SIZE_M = 0.05
SAME_HEADING_DEG = 5.0
CREW_SPOT_M = 5.0
# chapter 8: everyone has 100 health; armour goes from 0 to 100
NEW_GAME = {"health": 100, "armour": 0}


def commands(play: dict) -> list[tuple[int, str, dict]]:
    """(step index, command, args) of every DevConsole command of a play, in order."""
    out = []
    for i, step in enumerate(play.get("steps", [])):
        for cmd in step.get("dev", []) if isinstance(step, dict) else []:
            if (
                isinstance(cmd, list)
                and len(cmd) == 2
                and isinstance(cmd[0], str)
                and isinstance(cmd[1], dict)
            ):
                out.append((i, cmd[0], cmd[1]))
    return out


def whole(value: object) -> int | None:
    """An int for a whole number (12 or 12.0), else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not value.is_integer():
        return None
    return int(value)


def arg_value(play: dict, flag: str) -> str | None:
    """The value of --flag=VALUE in a play's args, or None."""
    for a in play.get("args", []):
        if isinstance(a, str) and a.startswith(f"--{flag}="):
            return a.split("=", 1)[1]
    return None


def variations(play: dict) -> set[int]:
    """Every variation a play uses (rule 1)."""
    out = set()
    flag = arg_value(play, "variation")
    if flag is None:
        out.add(DEFAULT_VARIATION)
    else:
        try:
            out.add(int(flag))
        except ValueError:
            pass
    for _, cmd, args in commands(play):
        if cmd == "world.reset" and whole(args.get("variation")) is not None:
            out.add(whole(args["variation"]))
    return out


def spot(at: object, plan: Plan | None) -> tuple[float, float, float | None] | None:
    """(x, z, the anchor's heading or None) of an "at" value: a point [x, y, z] as it is, an
    anchor resolved against the plan; None for anything else ("player", malformed or
    unresolvable anchors, or an anchor without a plan)."""
    if (
        isinstance(at, list)
        and len(at) == 3
        and all(isinstance(c, (int, float)) and not isinstance(c, bool) for c in at)
    ):
        return float(at[0]), float(at[2]), None
    if isinstance(at, dict) and plan is not None:
        try:
            pl = plan.resolve(at)
        except (AnchorError, KeyError, TypeError, ValueError, StopIteration):
            return None
        return pl.p[0], pl.p[2], pl.heading_deg
    return None


def places(play: dict, plan: Plan | None) -> list[tuple[float, float]]:
    """(x, z) of every point where a play puts something (rule 2)."""
    out = []
    for _, cmd, args in commands(play):
        if cmd not in PLACING or "at" not in args:
            continue
        s = spot(args["at"], plan)
        if s is not None:
            out.append((s[0], s[1]))
    return out


def models(play: dict) -> list[str]:
    """The model of every vehicle.spawn command, in order (rule 7)."""
    return [
        a["model"]
        for _, c, a in commands(play)
        if c == "vehicle.spawn" and isinstance(a.get("model"), str)
    ]


def speeds(play: dict) -> list[float]:
    """The speeds a play drives at (rule 8): the kmh of its cruise steps and the min_kmh of
    its wait_for entity steps, without FIXED_KMH."""
    out = []
    for step in play.get("steps", []):
        if not isinstance(step, dict) or len(step) != 1:
            continue
        ((kind, arg),) = step.items()
        v = None
        if kind == "cruise" and isinstance(arg, dict):
            v = arg.get("kmh")
        elif (
            kind == "wait_for"
            and isinstance(arg, dict)
            and isinstance(arg.get("entity"), dict)
        ):
            v = arg["entity"].get("min_kmh")
        if (
            isinstance(v, (int, float))
            and not isinstance(v, bool)
            and float(v) not in FIXED_KMH
        ):
            out.append(float(v))
    return out


def stand_offs(play: dict, plan: Plan | None) -> list[tuple[str, str]]:
    """(side, end) of every player.spawn standing beside a parked vehicle (rule 9)."""
    out = []
    parked = None  # (x, z, heading) of the most recent vehicle spawned without a driver
    for _, cmd, args in commands(play):
        if cmd not in ("vehicle.spawn", "player.spawn") or "at" not in args:
            continue
        s = spot(args["at"], plan)
        if s is None:
            continue
        if cmd == "vehicle.spawn":
            if args.get("driver", "none") == "none":
                h = args.get("heading", s[2] if s[2] is not None else 0.0)
                if isinstance(h, (int, float)) and not isinstance(h, bool):
                    parked = (s[0], s[1], float(h))
            continue
        if parked is None:
            continue
        dx, dz = s[0] - parked[0], s[1] - parked[1]
        if math.hypot(dx, dz) > BESIDE_M:
            continue
        h = math.radians(parked[2])
        ahead = dx * math.sin(h) - dz * math.cos(h)
        right = dx * math.cos(h) + dz * math.sin(h)
        out.append(
            ("right" if right > 0 else "left", "ahead" if ahead > 0 else "behind")
        )
    return out


def damages(play: dict) -> list[float]:
    """The damage of every vehicle.spawn that has one above 0 (rule 10)."""
    out = []
    for _, cmd, args in commands(play):
        d = args.get("damage")
        if (
            cmd == "vehicle.spawn"
            and isinstance(d, (int, float))
            and not isinstance(d, bool)
            and d > 0
        ):
            out.append(float(d))
    return out


def leads(play: dict) -> list[object]:
    """The leads a play's player.spawn commands name, in order (rule 3)."""
    return [
        a["lead"] for _, c, a in commands(play) if c == "player.spawn" and "lead" in a
    ]


def prop_heights(play: dict) -> list[tuple[str, float | None]]:
    """(kind, height or None for the kind's default size) of every prop.spawn (rule 4)."""
    out = []
    for _, cmd, args in commands(play):
        if cmd != "prop.spawn" or not isinstance(args.get("kind"), str):
            continue
        size = args.get("size")
        if size is None:
            out.append((args["kind"], None))
        elif (
            isinstance(size, list)
            and len(size) == 3
            and isinstance(size[1], (int, float))
            and not isinstance(size[1], bool)
        ):
            out.append((args["kind"], float(size[1])))
    return out


def tick_cost(step: object) -> int | None:
    """Ticks a step advances: 1 for dev and query, N for run, 0 for the rest, None for
    wait_for (unknown)."""
    if not isinstance(step, dict) or len(step) != 1:
        return 0
    ((kind, arg),) = step.items()
    if kind in ("dev", "query"):
        return 1
    if kind == "run":
        return int(arg) if whole(arg) is not None else None
    if kind == "wait_for":
        return None
    return 0


def watches(play: dict) -> list[tuple[str, int | None]]:
    """(check, ticks from the start of its reset step to its "from" mark) of every
    expectation that names a reset_step (rule 5)."""
    steps = play.get("steps", [])
    mark_at = {}  # a mark set twice names its later frame, as in a run's record
    for i, step in enumerate(steps):
        if isinstance(step, dict) and isinstance(step.get("mark"), str):
            mark_at[step["mark"]] = i
    out = []
    for e in play.get("expect", []):
        args = e.get("args") or {}
        reset, mark = whole(args.get("reset_step")), args.get("from")
        if reset is None or mark not in mark_at:
            continue
        ticks: int | None = 0
        for step in steps[reset : mark_at[mark]]:
            cost = tick_cost(step)
            ticks = None if cost is None or ticks is None else ticks + cost
        out.append((str(e.get("check")), ticks))
    return out


def number(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def watched(play: dict) -> list[tuple[str, str, object]]:
    """(check, "junction" or "centre", the junction id or the map's (x, z) centre) of every
    junction an expectation watches (rule 11)."""
    shared = play.get("shared") if isinstance(play.get("shared"), dict) else {}
    out: list[tuple[str, str, object]] = []
    for e in play.get("expect", []):
        if not isinstance(e, dict) or not isinstance(e.get("args"), dict):
            continue
        check, args = str(e.get("check")), e["args"]
        aps = args.get("approaches")
        for ap in aps if isinstance(aps, list) else []:
            if isinstance(ap, dict) and isinstance(ap.get("intersection"), str):
                out.append((check, "junction", ap["intersection"]))
        area = args.get("area")
        if isinstance(area, dict) and list(area) == ["$shared"]:
            area = shared.get(area["$shared"])
        c = area.get("centre") if isinstance(area, dict) else None
        if isinstance(c, list) and len(c) == 2 and all(number(v) for v in c):
            out.append((check, "centre", (float(c[0]), float(c[1]))))
    return out


def same_junction(inst: dict, test: dict) -> str | None:
    """Rule 11: what the instance watches as the playtest does, or None."""
    theirs = watched(test)
    for check, what, v in watched(inst):
        for c2, w2, v2 in theirs:
            if c2 != check or w2 != what:
                continue
            if what == "junction" and v == v2:
                return f"{check} watches {v}, as the playtest does"
            if what == "centre" and math.dist(v, v2) < NEAR_M:
                return f"{check} watches a street map centred {math.dist(v, v2):.2f} m from the playtest's"
    return None


def hhmm_minutes(value: object) -> float | None:
    """Minutes after midnight of an "hh:mm" text, or None when it is not one."""
    m = HHMM.match(value) if isinstance(value, str) else None
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        return None
    return float(int(m.group(1)) * 60 + int(m.group(2)))


def clock_at(play: dict, mark: str) -> float | None:
    """The game clock (minutes after midnight) at a mark, as rule 12 defines it; None when
    it is unknown."""
    steps = play.get("steps", [])
    at = None  # a mark set twice names its later frame, as in rule 5
    for i, step in enumerate(steps):
        if isinstance(step, dict) and step.get("mark") == mark:
            at = i
    if at is None:
        return None
    base, since = None, None
    for i, cmd, args in commands(play):
        if i >= at:
            break
        if cmd == "world.reset":
            base, since = float(RESET_CLOCK_MIN), i
        elif cmd == "time.set":
            base, since = hhmm_minutes(args.get("hhmm")), i
    if base is None:
        return None
    ticks = 0
    for step in steps[since:at]:
        cost = tick_cost(step)
        if cost is None:
            return None
        ticks += cost
    return (base + ticks / 60.0) % DAY_MIN


def density_clocks(play: dict) -> list[float]:
    """The known clocks at the "from" marks of a play's density expectations (rule 12)."""
    out = []
    for e in play.get("expect", []):
        if not isinstance(e, dict) or e.get("check") not in CLOCKED_CHECKS:
            continue
        args = e.get("args") if isinstance(e.get("args"), dict) else {}
        c = clock_at(play, args["from"]) if isinstance(args.get("from"), str) else None
        if c is not None:
            out.append(c)
    return out


def same_clock(inst: dict, test: dict) -> str | None:
    """Rule 12: the instance's density watch starting at the playtest's hour, or None."""
    theirs = density_clocks(test)
    for c in density_clocks(inst):
        for c2 in theirs:
            gap = abs(c - c2) % DAY_MIN
            if min(gap, DAY_MIN - gap) <= SAME_CLOCK_MIN:
                return (
                    f"a density watch starts at {int(c // 60):02d}:{int(c % 60):02d}, within "
                    f"{SAME_CLOCK_MIN:g} game minutes of the playtest's"
                )
    return None


_GROUND: dict = {}  # id(plan) -> (plan, lanes, sidewalks), worked out once per plan


def ground_lines(plan: Plan) -> tuple[list, list]:
    """([(lane id, half width, [(x, z), ...] from its start to its stop line)], [(sidewalk
    id, half width, closed ring [(x, z), ...])]) of a plan; lanes sampled every 10 m."""
    key = id(plan)
    if key not in _GROUND or _GROUND[key][0] is not plan:
        lanes = []
        for lane_id, (edge, _ln) in sorted(plan.lanes.items()):
            length = plan.lane_length(lane_id)
            n = max(1, math.ceil(length / 10.0))
            pts = [plan.lane_point(lane_id, length * k / n).p for k in range(n + 1)]
            half = float(edge["lane_width_m"]) / 2.0
            lanes.append((lane_id, half, [(p[0], p[2]) for p in pts]))
        walks = []
        for sw in plan.data.get("sidewalks", []):
            ring = [(float(x), float(z)) for x, z in sw["ring"]]
            walks.append((sw["id"], float(sw["width_m"]) / 2.0, ring + ring[:1]))
        _GROUND[key] = (plan, lanes, walks)
    return _GROUND[key][1], _GROUND[key][2]


def near_line(pts: list, x: float, z: float, half: float) -> bool:
    """Whether (x, z) lies within `half` of a polyline, measured square to one of its
    segments (its foot on the segment)."""
    for (ax, az), (bx, bz) in itertools.pairwise(pts):
        dx, dz = bx - ax, bz - az
        n2 = dx * dx + dz * dz
        if n2 <= 0:
            continue
        t = ((x - ax) * dx + (z - az) * dz) / n2
        off = abs((x - ax) * dz - (z - az) * dx) / math.sqrt(n2)
        if -1e-9 <= t <= 1 + 1e-9 and off <= half + 1e-9:
            return True
    return False


def ground_of(at: object, plan: Plan | None) -> set[str]:
    """The lanes and sidewalks an "at" value stands on (rule 13)."""
    if isinstance(at, dict):
        if isinstance(at.get("lane"), str):
            return {at["lane"]}
        if isinstance(at.get("sidewalk"), str):
            return {at["sidewalk"]}
        if isinstance(at.get("intersection"), str) and plan is not None:
            inter = plan.intersections.get(at["intersection"])
            legs = [lg for lg in (inter or {}).get("legs", []) if lg.get("approach")]
            k, idx = at.get("approach", 0), at.get("lane_index", 0)
            leg = None
            if whole(k) is not None and 0 <= whole(k) < len(legs):
                leg = legs[whole(k)]
            elif isinstance(k, str):
                leg = next((lg for lg in legs if lg["approach"]["id"] == k), None)
            edge = plan.edges.get(leg["edge"]) if leg else None
            return {
                ln["id"]
                for ln in (edge or {}).get("lanes", [])
                if ln["dir"] == leg["approach"]["dir"] and ln["index"] == whole(idx)
            }
    s = spot(at, plan)
    if s is None or plan is None:
        return set()
    lanes, walks = ground_lines(plan)
    return {lid for lid, half, pts in lanes + walks if near_line(pts, s[0], s[1], half)}


def ground(play: dict, plan: Plan | None) -> set[str]:
    """The lanes and sidewalks a play puts people, vehicles and props on (rule 13)."""
    out: set[str] = set()
    for _, cmd, args in commands(play):
        if cmd in LANE_PLACING and "at" in args:
            out |= ground_of(args["at"], plan)
    return out


def checks_of(play: dict) -> set[str]:
    return {str(e.get("check")) for e in play.get("expect", []) if isinstance(e, dict)}


def same_lanes(
    inst: dict, test: dict, inst_plan: Plan | None, test_plan: Plan | None
) -> str | None:
    """Rule 13: a lane or sidewalk the instance puts something on as the playtest does."""
    if not (checks_of(inst) & set(LANE_CHECKS) and checks_of(test) & set(LANE_CHECKS)):
        return None
    common = sorted(ground(inst, inst_plan) & ground(test, test_plan))
    if common:
        return f"something is put on {common[0]}, as in the playtest"
    return None


# ---------------------------------------------------------------- rules 14-19: fights
def mark_step(play: dict, mark: object) -> int | None:
    """The index of the last step that sets a mark (rules 14-19), or None."""
    at = None
    for i, step in enumerate(play.get("steps", [])):
        if isinstance(step, dict) and step.get("mark") == mark:
            at = i
    return at


def last_args(play: dict, before: int, cmd: str, key: str | None = None) -> dict | None:
    """The args of the last `cmd` command in a step before `before` (one that has `key`,
    when given), or None."""
    found = None
    for i, c, args in commands(play):
        if i >= before:
            break
        if c == cmd and (key is None or key in args):
            found = args
    return found


def person_at(play: dict, ref: object, plan: Plan | None) -> tuple[str, tuple] | None:
    """(archetype, (x, z)) of the npc.spawn a {"step": i, "index": k} reference names, or
    None."""
    if not isinstance(ref, dict) or whole(ref.get("step")) is None:
        return None
    steps = play.get("steps", [])
    i, k = whole(ref["step"]), whole(ref.get("index", 0))
    if not (0 <= i < len(steps)) or k is None or not isinstance(steps[i], dict):
        return None
    cmds = steps[i].get("dev")
    if not isinstance(cmds, list) or not 0 <= k < len(cmds):
        return None
    cmd = cmds[k]
    if not (
        isinstance(cmd, list)
        and len(cmd) == 2
        and cmd[0] == "npc.spawn"
        and isinstance(cmd[1], dict)
    ):
        return None
    s = spot(cmd[1].get("at"), plan)
    return (str(cmd[1].get("archetype")), (s[0], s[1])) if s else None


def player_spots(play: dict, plan: Plan | None) -> list[tuple[float, float]]:
    """(x, z) of every player.spawn (rule 14)."""
    out = []
    for _, cmd, args in commands(play):
        s = spot(args.get("at"), plan) if cmd == "player.spawn" else None
        if s is not None:
            out.append((s[0], s[1]))
    return out


def player_at(play: dict, before: int, plan: Plan | None) -> tuple[float, float] | None:
    """(x, z) of the last player.spawn before a step, or None."""
    args = last_args(play, before, "player.spawn", "at")
    s = spot(args["at"], plan) if args else None
    return (s[0], s[1]) if s else None


def same_spot(
    inst: dict, test: dict, inst_plan: Plan | None, test_plan: Plan | None
) -> str | None:
    """Rule 14: the instance's player standing where the playtest's stands, in a fight."""
    if not (
        checks_of(inst) & set(COMBAT_CHECKS) and checks_of(test) & set(COMBAT_CHECKS)
    ):
        return None
    theirs = player_spots(test, test_plan)
    for p in player_spots(inst, inst_plan):
        near = [math.dist(p, q) for q in theirs]
        if near and min(near) < SPOT_M:
            return f"the player stands {min(near):.2f} m from where the playtest's does, in a fight"
    return None


def aimed(play: dict, plan: Plan | None) -> list[tuple[str, str, float]]:
    """(check, weapon, distance) of every target of the target checks (rule 15)."""
    out = []
    for e in play.get("expect", []):
        if (
            not isinstance(e, dict)
            or e.get("check") not in TARGET_CHECKS
            or not isinstance(e.get("args"), dict)
        ):
            continue
        args = e["args"]
        at = mark_step(play, args.get("from"))
        if at is None:
            continue
        give = last_args(play, at, "player.give", "weapon")
        weapon = str(give["weapon"]) if give else "fists"
        me = player_at(play, at, plan)
        refs = (
            args.get("targets")
            if isinstance(args.get("targets"), list)
            else [args.get("target")]
        )
        for ref in refs:
            who = person_at(play, ref, plan)
            if me is not None and who is not None:
                out.append((str(e["check"]), weapon, math.dist(me, who[1])))
    return out


def same_aim(
    inst: dict, test: dict, inst_plan: Plan | None, test_plan: Plan | None
) -> str | None:
    """Rule 15: the same weapon at a target as far away as one of the playtest's."""
    theirs = aimed(test, test_plan)
    for check, weapon, d in aimed(inst, inst_plan):
        for c2, w2, d2 in theirs:
            if (
                check == c2
                and weapon == w2
                and abs(d - d2) <= min(SAME_DIST_M, SAME_DIST_SHARE * d2) + 1e-9
            ):
                return f"{check} with the {weapon} at a target {d:.2f} m away, as in the playtest ({d2:.2f} m)"
    return None


def attackers(play: dict, plan: Plan | None) -> list[tuple[str, float]]:
    """(archetype, distance from the player) of every npc.spawn with behaviour hostile (rule 16)."""
    out, me = [], None
    for _i, cmd, args in commands(play):
        s = spot(args.get("at"), plan) if cmd in ("player.spawn", "npc.spawn") else None
        if cmd == "player.spawn" and s is not None:
            me = (s[0], s[1])
        elif (
            cmd == "npc.spawn"
            and args.get("behaviour") == "hostile"
            and s is not None
            and me is not None
        ):
            out.append((str(args.get("archetype")), math.dist(me, (s[0], s[1]))))
    return out


def same_attackers(
    inst: dict, test: dict, inst_plan: Plan | None, test_plan: Plan | None
) -> str | None:
    """Rule 16: a hostile person of the playtest's archetype as far from the player."""
    theirs = attackers(test, test_plan)
    for arch, d in attackers(inst, inst_plan):
        for a2, d2 in theirs:
            if arch == a2 and abs(d - d2) <= SAME_DIST_M + 1e-9:
                return f"a hostile {arch} {d:.2f} m from the player, as in the playtest ({d2:.2f} m)"
    return None


def armour_starts(play: dict) -> list[tuple[object, object]]:
    """(health, armour) at the "from" mark of every armour_split expectation (rule 17)."""
    out = []
    for e in play.get("expect", []):
        if (
            not isinstance(e, dict)
            or e.get("check") != "armour_split"
            or not isinstance(e.get("args"), dict)
        ):
            continue
        at = mark_step(play, e["args"].get("from"))
        if at is None:
            continue
        vals = []
        for key in ("health", "armour"):
            give = last_args(play, at, "player.give", key)
            vals.append(give[key] if give else NEW_GAME[key])
        out.append(tuple(vals))
    return out


def same_armour(inst: dict, test: dict) -> str | None:
    """Rule 17: an armour watch starting from the playtest's health and armour."""
    theirs = armour_starts(test)
    for start in armour_starts(inst):
        if start in theirs:
            return f"armour_split starts from health {start[0]} and armour {start[1]}, as in the playtest"
    return None


def obstacles(play: dict) -> list[tuple[str, list, float]]:
    """(check, size, heading) of every box a cover check names (rule 18)."""
    out = []
    for e in play.get("expect", []):
        if (
            not isinstance(e, dict)
            or e.get("check") not in COVER_CHECKS
            or not isinstance(e.get("args"), dict)
        ):
            continue
        boxes = [e["args"].get("box")] + list(e["args"].get("boxes") or [])
        for b in boxes:
            size = b.get("size") if isinstance(b, dict) else None
            if (
                isinstance(size, list)
                and len(size) == 3
                and all(number(v) for v in size)
            ):
                h = b.get("heading", 0.0)
                out.append(
                    (
                        str(e["check"]),
                        [float(v) for v in size],
                        float(h) if number(h) else 0.0,
                    )
                )
    return out


def same_obstacle(inst: dict, test: dict) -> str | None:
    """Rule 18: a cover check's obstacle of the playtest's size at its heading."""
    theirs = obstacles(test)
    for check, size, h in obstacles(inst):
        for c2, s2, h2 in theirs:
            turn = abs(h - h2) % 180.0
            if (
                check == c2
                and all(
                    abs(a - b) <= SAME_SIZE_M + 1e-9
                    for a, b in zip(size, s2, strict=True)
                )
                and min(turn, 180.0 - turn) <= SAME_HEADING_DEG
            ):
                return f"{check} names an obstacle {size} at {h:g} degrees, as in the playtest"
    return None


def crew_watches(play: dict, plan: Plan | None) -> list[tuple[str, set, tuple]]:
    """(trigger, crews, the player's (x, z)) of every turn_hostile expectation (rule 19)."""
    out = []
    for e in play.get("expect", []):
        if (
            not isinstance(e, dict)
            or e.get("check") != "turn_hostile"
            or not isinstance(e.get("args"), dict)
        ):
            continue
        args = e["args"]
        at = mark_step(play, args.get("from"))
        me = player_at(play, at, plan) if at is not None else None
        crews = set()
        for ref in args.get("members") or []:
            who = person_at(play, ref, plan)
            if who is not None and "_" in who[0]:
                crews.add(who[0].rsplit("_", 1)[0])
        if me is not None and crews:
            out.append((str(args.get("trigger")), crews, me))
    return out


def same_crew(
    inst: dict, test: dict, inst_plan: Plan | None, test_plan: Plan | None
) -> str | None:
    """Rule 19: the same crew turned on the player from the playtest's spot."""
    theirs = crew_watches(test, test_plan)
    for trigger, crews, me in crew_watches(inst, inst_plan):
        for t2, c2, me2 in theirs:
            if trigger == t2 and crews & c2 and math.dist(me, me2) < CREW_SPOT_M:
                return (f"{min(crews & c2)} turns hostile ({trigger}) with the player "
                        f"{math.dist(me, me2):.2f} m from the playtest's spot")  # fmt: skip
    return None


def weathers_set(play: dict) -> list[object]:
    """The weathers a play sets after its last world.reset, in order (rule 20)."""
    cmds = commands(play)
    last = max(
        (i for i, (_s, c, _a) in enumerate(cmds) if c == "world.reset"), default=-1
    )
    return [a.get("kind") for _s, c, a in cmds[last + 1 :] if c == "weather.set"]


def checks_weather(play: dict) -> bool:
    """Whether a play checks the state report's weather (rule 20)."""
    return any(
        isinstance(e, dict)
        and e.get("check") == "state_value"
        and isinstance(e.get("args"), dict)
        and e["args"].get("path") == "weather"
        for e in play.get("expect", [])
    )


def same_weathers(inst: dict, test: dict) -> str | None:
    """Rule 20: the playtest's weathers set again in its order."""
    theirs = weathers_set(test)
    if checks_weather(test) and theirs and weathers_set(inst) == theirs:
        return f"the weathers {', '.join(map(str, theirs))} set in the playtest's order"
    return None


def down_points(play: dict) -> dict[str, list]:
    """id -> points of every query of type "down" in a play's query steps (rule 21)."""
    out = {}
    for step in play.get("steps", []):
        for q in step.get("query", []) if isinstance(step, dict) else []:
            if (
                isinstance(q, dict)
                and q.get("type") == "down"
                and isinstance(q.get("points"), list)
            ):
                out.setdefault(str(q.get("id")), q["points"])
    return out


def same_samples(inst: dict, test: dict) -> str | None:
    """Rule 21: a down query at the playtest's very points."""
    theirs = down_points(test)
    for qid, pts in down_points(inst).items():
        if pts and theirs.get(qid) == pts:
            return f"the rays of {qid} go down at the playtest's {len(pts)} points"
    return None


def repeats(
    inst: dict, test: dict, inst_plan: Plan | None, test_plan: Plan | None
) -> list[str]:
    """Why an instance repeats its playtest (rules 1-21); empty when it does not.

    Args:
        inst: The instance (a qa-play/1 object).
        test: The shipped playtest of the same name.
        inst_plan: The plan the instance runs on (for anchors), or None.
        test_plan: The plan the playtest runs on, or None.
    """
    why = []
    same = sorted(variations(inst) & variations(test))
    if same:
        why.append(f"variation {same[0]} as in the playtest")
    theirs = places(test, test_plan)
    for x, z in places(inst, inst_plan):
        near = [math.dist((x, z), q) for q in theirs]
        if near and min(near) < NEAR_M:
            why.append(
                f"a place at ({x:.2f}, {z:.2f}) is {min(near):.2f} m from one of the playtest's"
            )
            break
    if leads(test) and leads(inst) == leads(test):
        why.append("the same leads in the same order")
    props = prop_heights(test)
    for kind, h in prop_heights(inst):
        for k2, h2 in props:
            if kind == k2 and (
                (h is None and h2 is None)
                or (h is not None and h2 is not None and abs(h - h2) < SAME_HEIGHT_M)
            ):
                why.append(f"a {kind} as high as one of the playtest's ({h} m)")
                break
        else:
            continue
        break
    for check, ticks in watches(inst):
        for c2, t2 in watches(test):
            if (
                check == c2
                and ticks is not None
                and t2 is not None
                and abs(ticks - t2) <= SAME_TICKS
            ):
                why.append(
                    f"{check} starts watching {ticks} ticks after its reset, as the playtest does"
                )
                break
        else:
            continue
        break
    if inst.get("steps") == test.get("steps"):
        why.append("the same steps as the playtest")
    if models(test) and models(inst) == models(test):
        why.append("the same models in the same order")
    theirs_kmh = speeds(test)
    for v in speeds(inst):
        near_kmh = [abs(v - w) for w in theirs_kmh]
        if near_kmh and min(near_kmh) <= SAME_KMH:
            why.append(f"a speed of {v:g} km/h, as the playtest drives")
            break
    sides = stand_offs(test, test_plan)
    if sides and stand_offs(inst, inst_plan) == sides:
        why.append("the player stands on the same sides and ends of the parked vehicle")
    theirs_dmg = damages(test)
    for d in damages(inst):
        if any(abs(d - e) <= SAME_DAMAGE + 1e-9 for e in theirs_dmg):
            why.append(f"a vehicle at damage {d:g}, as in the playtest")
            break
    for found in (
        same_junction(inst, test),
        same_clock(inst, test),
        same_lanes(inst, test, inst_plan, test_plan),
        same_spot(inst, test, inst_plan, test_plan),
        same_aim(inst, test, inst_plan, test_plan),
        same_attackers(inst, test, inst_plan, test_plan),
        same_armour(inst, test),
        same_obstacle(inst, test),
        same_crew(inst, test, inst_plan, test_plan),
        same_weathers(inst, test),
        same_samples(inst, test),
    ):
        if found:
            why.append(found)
    return why


def playtest_name(inst: dict) -> str:
    """The shipped playtest an instance comes from: its name less the last "/<tag>"."""
    return str(inst.get("name", "")).rsplit("/", 1)[0]


def plan_of(play: dict, folder: Path, cache: dict) -> Plan | None:
    """The plan a play runs on, from a plan folder: <map>.json, the map of --map=."""
    path = folder / f"{arg_value(play, 'map') or 'downtown'}.json"
    if path not in cache:
        cache[path] = Plan.load(path) if path.is_file() else None
    return cache[path]


def check_manifest(
    manifest: Path, playtests: Path | list[Path], plans: Path
) -> list[dict]:
    """Compare every instance of a manifest with its playtest.

    Args:
        manifest: The qa-instances/1 manifest.
        playtests: The folder, or folders, holding the playtests (every play there is taken
            by its name; a drawn instance's own name, with its tag, names no instance's
            playtest).
        plans: The shipped plan folder.

    Returns:
        One {"file", "name", "playtest", "repeats": [reasons]} per instance, in manifest
        order; "playtest" is None when no playtest has the name.

    Raises:
        OSError, ValueError: An unreadable manifest, playtest or instance.
    """
    tests = {}
    folders = [playtests] if isinstance(playtests, Path) else list(playtests)
    for folder in folders:
        for path in sorted(folder.glob("*.json")):
            play = json.loads(path.read_text())
            tests.setdefault(play["name"], play)
    data = json.loads(manifest.read_text())
    cache: dict = {}
    out = []
    for entry in data["instances"]:
        inst = json.loads((manifest.parent / entry["file"]).read_text())
        name = playtest_name(inst)
        test = tests.get(name)
        row = {
            "file": entry["file"],
            "name": inst.get("name"),
            "playtest": None,
            "repeats": [],
        }
        if test is not None:
            folder = manifest.parent / entry["plans"] if entry.get("plans") else plans
            row["playtest"] = name
            row["repeats"] = repeats(
                inst, test, plan_of(inst, folder, cache), plan_of(test, plans, cache)
            )
        out.append(row)
    return out


def main() -> int:
    """Check a manifest; print one line per instance."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--manifest", type=Path, required=True)
    ap.add_argument(
        "--playtests", type=Path, nargs="+", default=[TASK / "common/kit/playtests"]
    )
    ap.add_argument("--plans", type=Path, default=TASK / "common/design/plan")
    ap.add_argument("--json", type=Path, default=None)
    a = ap.parse_args()
    try:
        rows = check_manifest(a.manifest, a.playtests, a.plans)
    except (OSError, ValueError, KeyError) as exc:
        print(f"cannot check: {exc}", file=sys.stderr)
        return 2
    bad = 0
    for r in rows:
        if r["playtest"] is None:
            print(f"no playtest  {r['name']}")
        elif r["repeats"]:
            bad += 1
            print(f"REPEATS      {r['name']}: {'; '.join(r['repeats'])}")
        else:
            print(f"disjoint     {r['name']}")
    compared = sum(r["playtest"] is not None for r in rows)
    print(f"{compared} instances compared with their playtests, {bad} repeat one")
    if a.json:
        a.json.write_text(json.dumps(rows, indent=1) + "\n")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
