"""Structural signatures of a family build, as the verifier reads them.

`signature(family, parts)` reduces a parts list (family-local frame, joint
value 0) to the fields the verifier scores. `compare(family, truth, got)`
turns two signatures into facts. `joint_truth` and `compare_joints` do the
same for the joints of every unit with moving fronts, and `handles_own`
checks that each joint moves its own front's handle and drawer box.

Every fact carries a `tag`: the ledger entry (a maker constant or rule switch)
whose value decides it, or None for facts that only the all-or-nothing unit
test reads (bounding box, front rectangles, absolute shelf heights, hinge
origins, and the structure checks: chair leg count, section and footprint,
back post count, top and seating, back rails, chair stretcher height and
span, table leg count, stretcher span and pedestal foot, bookcase divider,
worktop upstand thickness and place, joined worktop slabs, back panels,
carcass panel boxes, cabinet shelf levels and one drawer box per drawer
front). Each structure check reads only what the survey shows of that part.
Where the survey never shows a value, the truth holds None and no fact is
made: the shelf levels of a stacked tall unit (UNSEEN_OK) and the hinge limit
of its upper doors. `LEDGER` lists the 41 ledger facts. Standard library
only, so the verifier can run it without anything else.

Front facts pair candidate and true fronts of the same type only (doors with
doors, drawers with drawers), so a misread layout fails the front facts it
leaves unpaired rather than borrowing another type's values.
"""

from __future__ import annotations

import itertools
import math

TOL = {
    "panel_thickness": 0.002,
    "front_thickness": 0.003,
    "plinth_height": 0.004,
    "plinth_setback": 0.006,
    "bar_length": 0.006,
    "bar_offset": 0.008,
    "bar_edge": 0.006,
    "drawer_front_h": 0.005,
    "tall_split": 0.005,
    "bbox": 0.006,
    "fronts": 0.005,
    "upstand_height": 0.004,
    "seam_position": 0.010,
    "top_thickness": 0.003,
    "support_section": 0.004,
    "leg_inset": 0.006,
    "stretcher_z": 0.006,
    "seat_depth": 0.006,
    "slat_width": 0.004,
    "shelf_pitch": 0.005,
    "shelf_heights": 0.005,
    # structure checks of the unit test only (no ledger tag)
    "leg_section": 0.004,
    "leg_footprint": 0.006,
    "back_post_top": 0.006,
    "back_rail_span": 0.006,
    "chair_stretcher_z": 0.006,
    "divider_place": 0.006,
    "upstand_t": 0.004,
    "upstand_place": 0.006,
    "joint_axis_cos": 0.99,
    "joint_origin": 0.006,
    "joint_upper_rad": math.radians(2.5),
    "joint_upper_frac_depth": 0.02,
}

RULES = (
    "BASE_TWO_DOORS",
    "BASE_DRAWER",
    "WALL_FLAP_BELOW",
    "WALL_TWO_DOORS",
    "TALL_STACK_ABOVE",
    "TALL_TWO_ACROSS",
    "UPSTAND_FROM",
    "SEAM_FROM",
    "TABLE_LEGS_FROM",
    "TABLE_STRETCHERS_FROM",
    "CHAIR_FOUR_SLATS_FROM",
    "CHAIR_STRETCHER_FROM",
    "BOOKCASE_DIVIDER_FROM",
    "SINGLE_HINGE",
)
CONSTANTS = (
    "T",
    "DOOR_T",
    "PLINTH",
    "PLINTH_SET",
    "BAR_LEN",
    "BAR_TOP_OFFSET",
    "WALL_BAR_BOTTOM",
    "BAR_FIXED_Z",
    "FLAP_BAR_OFFSET",
    "BAR_EDGE",
    "DRAWER_FRONT",
    "TALL_UPPER",
    "BASE_DOOR_DEG",
    "WALL_DOOR_DEG",
    "TALL_DOOR_DEG",
    "FLAP_DEG",
    "RUNNER_EXT",
    "UPSTAND_H",
    "SEAM_FRAC",
    "TOP_T",
    "LEG",
    "LEG_INSET",
    "PEDESTAL_COL",
    "STRETCHER_Z",
    "SEAT_D",
    "SLAT_W",
    "SHELF_PITCH",
)
LEDGER = CONSTANTS + RULES

_CAB = [
    "carcass_boxes",
    "shelf_levels",
    "panel_thickness",
    "front_thickness",
    "bar_length",
    "bar_position",
    "bar_edge",
    "handle_side",
    "bbox",
    "fronts",
    "back_panel",
]
FIELDS = {
    "base_cabinet": [
        "door_count",
        "drawer_front_count",
        "plinth_height",
        "plinth_setback",
        "drawer_front_h",
        *_CAB,
        "drawer_boxes",
    ],
    "wall_cabinet": ["door_count", "flap", *_CAB],
    "tall_cabinet": [
        "door_count",
        "doors_across",
        "stacked_rows",
        "plinth_height",
        "plinth_setback",
        "tall_split",
        *_CAB,
    ],
    "worktop": [
        "upstand",
        "seam",
        "upstand_height",
        "seam_position",
        "upstand_t",
        "upstand_place",
        "slabs_joined",
        "bbox",
    ],
    "table": [
        "base",
        "stretchers",
        "top_thickness",
        "support_section",
        "leg_inset",
        "stretcher_z",
        "stretcher_span",
        "leg_count",
        "pedestal_foot",
        "bbox",
    ],
    "chair": [
        "slat_count",
        "stretchers",
        "slat_width",
        "seat_depth",
        "leg_count",
        "leg_section",
        "leg_footprint",
        "back_post_count",
        "back_post_top",
        "back_post_base",
        "back_rail_span",
        "chair_stretcher_z",
        "chair_stretcher_span",
        "bbox",
    ],
    "shelf_bookcase": [
        "carcass_boxes",
        "shelf_count",
        "divider",
        "plinth_height",
        "plinth_setback",
        "panel_thickness",
        "shelf_pitch",
        "shelf_heights",
        "divider_place",
        "back_panel",
        "bbox",
    ],
}
EXACT = {
    "door_count",
    "doors_across",
    "drawer_front_count",
    "flap",
    "stacked_rows",
    "upstand",
    "seam",
    "base",
    "stretchers",
    "slat_count",
    "shelf_count",
    "divider",
    "handle_side",
    "leg_count",
    "back_post_count",
    "pedestal_foot",
    "back_panel",
    "drawer_boxes",
    "back_post_base",
    "stretcher_span",
    "chair_stretcher_span",
    "carcass_boxes",
    "shelf_levels",
    "slabs_joined",
}
# tolerance fields that hold a list of coordinates, compared entry by entry
SPANS = {
    "leg_footprint",
    "back_rail_span",
    "divider_place",
    "upstand_place",
}
FRONT_TYPES = ("door", "drawer_front", "flap")
# exact fields that a vector's truth leaves as None where the survey does not
# show them (the shelves inside a stacked tall unit); compare() skips them there
UNSEEN_OK = {"shelf_levels"}

# (family or "*", fact name) -> ledger entry. Bar positions are split by the
# true front's role, support_section by the true base type.
_TAGS = {
    ("base_cabinet", "door_count"): "BASE_TWO_DOORS",
    ("base_cabinet", "drawer_front_count"): "BASE_DRAWER",
    ("wall_cabinet", "flap"): "WALL_FLAP_BELOW",
    ("wall_cabinet", "door_count"): "WALL_TWO_DOORS",
    ("tall_cabinet", "stacked_rows"): "TALL_STACK_ABOVE",
    ("tall_cabinet", "doors_across"): "TALL_TWO_ACROSS",
    ("worktop", "upstand"): "UPSTAND_FROM",
    ("worktop", "seam"): "SEAM_FROM",
    ("table", "base"): "TABLE_LEGS_FROM",
    ("table", "stretchers"): "TABLE_STRETCHERS_FROM",
    ("chair", "slat_count"): "CHAIR_FOUR_SLATS_FROM",
    ("chair", "stretchers"): "CHAIR_STRETCHER_FROM",
    ("shelf_bookcase", "divider"): "BOOKCASE_DIVIDER_FROM",
    ("*", "handle_side"): "SINGLE_HINGE",
    ("*", "panel_thickness"): "T",
    ("*", "front_thickness"): "DOOR_T",
    ("*", "plinth_height"): "PLINTH",
    ("*", "plinth_setback"): "PLINTH_SET",
    ("*", "bar_length"): "BAR_LEN",
    ("*", "bar_position.top"): "BAR_TOP_OFFSET",
    ("*", "bar_position.bottom"): "WALL_BAR_BOTTOM",
    ("*", "bar_position.middle"): "BAR_FIXED_Z",
    ("*", "bar_position.flap"): "FLAP_BAR_OFFSET",
    ("*", "bar_position.drawer"): "DRAWER_FRONT",
    ("*", "bar_edge"): "BAR_EDGE",
    ("*", "drawer_front_h"): "DRAWER_FRONT",
    ("*", "tall_split"): "TALL_UPPER",
    ("*", "upstand_height"): "UPSTAND_H",
    ("*", "seam_position"): "SEAM_FRAC",
    ("*", "top_thickness"): "TOP_T",
    ("*", "support_section.legs"): "LEG",
    ("*", "support_section.pedestal"): "PEDESTAL_COL",
    ("*", "leg_inset"): "LEG_INSET",
    ("*", "stretcher_z"): "STRETCHER_Z",
    ("*", "seat_depth"): "SEAT_D",
    ("*", "slat_width"): "SLAT_W",
    ("*", "shelf_pitch"): "SHELF_PITCH",
    ("shelf_bookcase", "shelf_count"): "SHELF_PITCH",
}
# Rule switches that divide one kind of unit only: tag -> (family, fact,
# upstream fact, upstream value). The rule applies on the vectors whose true
# upstream fact has that value (wall units with doors, tables with legs). A
# build there whose own upstream fact differs lacks the part the rule
# divides, so the rule fails on that vector.
RULE_REQUIRES = {
    "WALL_TWO_DOORS": ("wall_cabinet", "door_count", "flap", False),
    "TABLE_STRETCHERS_FROM": ("table", "stretchers", "base", "legs"),
}
JOINT_UPPER_TAG = {
    "base_cabinet": "BASE_DOOR_DEG",
    "wall_cabinet": "WALL_DOOR_DEG",
    "tall_cabinet": "TALL_DOOR_DEG",
}


def tag_of(family: str, fact: str) -> str | None:
    return _TAGS.get((family, fact)) or _TAGS.get(("*", fact))


# ---------------------------------------------------------------- helpers


def _boxes(parts, types=None):
    out = []
    for p in parts:
        if types is not None and p.get("type") not in types:
            continue
        for b in p.get("boxes", []):
            out.append(([float(v) for v in b["min"]], [float(v) for v in b["max"]]))
    return out


def _union(boxes):
    if not boxes:
        return None
    lo = [min(b[0][i] for b in boxes) for i in range(3)]
    hi = [max(b[1][i] for b in boxes) for i in range(3)]
    return lo, hi


def _median(v):
    v = sorted(v)
    if not v:
        return None
    n = len(v)
    return v[n // 2] if n % 2 else 0.5 * (v[n // 2 - 1] + v[n // 2])


def _levels(values, eps):
    out: list[float] = []
    for v in sorted(values):
        if not out or v - out[-1] > eps:
            out.append(v)
    return out


def _r(v):
    return None if v is None else round(float(v), 5)


def _columns(boxes, eps=0.002):
    """Unions of the boxes grouped by overlapping plan (xy) footprints.

    A leg or post split into several boxes, stacked or nested in plan, is one
    column.
    """
    groups: list[list] = []
    for b in boxes:
        hit = [
            g
            for g in groups
            if any(
                b[0][0] <= o[1][0] + eps
                and o[0][0] <= b[1][0] + eps
                and b[0][1] <= o[1][1] + eps
                and o[0][1] <= b[1][1] + eps
                for o in g
            )
        ]
        merged = [b]
        for g in hit:
            merged += g
            groups.remove(g)
        groups.append(merged)
    return [_union(g) for g in groups]


def _inside(inner, outer, slack):
    return all(
        inner[0][i] >= outer[0][i] - slack and inner[1][i] <= outer[1][i] + slack
        for i in range(3)
    )


def _back_panel(parts) -> bool:
    """A back_panel part at the back of the unit, within the carcass's width
    and height and over most of them.

    Across y it only has to start at the unit's back face or near the back of
    the carcass, so a back set between the sides, in a groove or applied
    behind them all pass: the survey does not show which.
    """
    carc = _union(_boxes(parts, {"carcass_panel"}))
    back = _union(_boxes(parts, {"back_panel"}))
    if carc is None or back is None:
        return False
    (cl, ch), (bl, bh) = carc, back
    return (
        all(bl[i] >= cl[i] - 0.003 and bh[i] <= ch[i] + 0.003 for i in (0, 2))
        and -0.003 <= bl[1] <= cl[1] + 0.03
        and bh[1] <= ch[1] + 0.003
        and bh[0] - bl[0] >= 0.5 * (ch[0] - cl[0])
        and bh[2] - bl[2] >= 0.5 * (ch[2] - cl[2])
    )


def _drawer_boxes(parts):
    """None without drawer fronts; else whether each drawer front has one
    drawer_box part of its own behind it, inside the carcass.

    The box is seen only in the drawer clip, so its size is checked loosely:
    at least half the front's width, half the carcass depth and 0.3 of the
    front's height.
    """
    fronts = [_union(_boxes([p])) for p in parts if p.get("type") == "drawer_front"]
    fronts = [f for f in fronts if f is not None]
    if not fronts:
        return None
    carc = _union(_boxes(parts, {"carcass_panel"}))
    boxes = [_union(_boxes([p])) for p in parts if p.get("type") == "drawer_box"]
    if carc is None or None in boxes or len(boxes) != len(fronts):
        return False
    cdepth = carc[1][1] - carc[0][1]
    used: set[int] = set()
    for fl, fh in fronts:
        mine = [
            k
            for k, (bl, bh) in enumerate(boxes)
            if fl[0] <= (bl[0] + bh[0]) / 2 <= fh[0]
            and fl[2] <= (bl[2] + bh[2]) / 2 <= fh[2]
            and bh[1] <= fl[1] + 0.003
            and _inside((bl, bh), carc, 0.003)
            and bh[0] - bl[0] >= 0.5 * (fh[0] - fl[0])
            and bh[1] - bl[1] >= 0.5 * cdepth
            and bh[2] - bl[2] >= 0.3 * (fh[2] - fl[2])
        ]
        if len(mine) != 1 or mine[0] in used:
            return False
        used.add(mine[0])
    return True


def _ends_in_legs(span, legs, axis, slack=0.003):
    """Whether a rail union's two ends along `axis` each lie within the legs
    on that side: from the legs' outer face to their inner face."""
    lu = _union(legs)
    mid = 0.5 * (lu[0][axis] + lu[1][axis])
    lo_side = [c for c in legs if (c[0][axis] + c[1][axis]) / 2 < mid]
    hi_side = [c for c in legs if (c[0][axis] + c[1][axis]) / 2 >= mid]
    if not lo_side or not hi_side:
        return False
    a0 = min(c[0][axis] for c in lo_side)
    a1 = max(c[1][axis] for c in lo_side)
    b0 = min(c[0][axis] for c in hi_side)
    b1 = max(c[1][axis] for c in hi_side)
    return a0 - slack <= span[0] <= a1 + slack and b0 - slack <= span[1] <= b1 + slack


def _stretcher_span(stretchers, legs, axes):
    """None without stretchers; else whether the stretcher union runs from
    leg to leg along each of `axes` (0 = x, 1 = y)."""
    su = _union(stretchers)
    if su is None:
        return None
    cols = _columns(legs)
    if len(cols) < 2:
        return False
    return all(_ends_in_legs((su[0][a], su[1][a]), cols, a) for a in axes)


def _shelf_levels(parts) -> int:
    """Number of shelf levels inside the carcass: shelf boxes grouped by their
    top face, counting only boxes whose centre lies within the carcass."""
    carc = _union(_boxes(parts, {"carcass_panel"}))
    if carc is None:
        return 0
    tops = [
        h[2]
        for lo, h in _boxes(parts, {"shelf"})
        if all(carc[0][i] <= (lo[i] + h[i]) / 2 <= carc[1][i] for i in range(3))
    ]
    return len(_levels(tops, 0.005))


def _slabs_joined(slabs) -> bool:
    """Whether the worktop boxes, sorted along X, form one continuous top:
    each piece starts where the previous one ends (within 2 mm) and spans the
    same depth and thickness (within the bbox tolerance)."""
    if not slabs:
        return False
    tol = TOL["bbox"] + 1e-9
    for (pl, ph), (nl, nh) in itertools.pairwise(slabs):
        if abs(nl[0] - ph[0]) > 0.002 + 1e-9:
            return False
        if any(abs(nl[i] - pl[i]) > tol or abs(nh[i] - ph[i]) > tol for i in (1, 2)):
            return False
    return True


# ---------------------------------------------------------------- fronts


def _fronts(parts):
    fronts = []
    for p in parts:
        if p.get("type") not in FRONT_TYPES:
            continue
        u = _union(_boxes([p]))
        if u is None:
            continue
        lo, hi = u
        fronts.append(
            {
                "type": p["type"],
                "rect": [lo[0], hi[0], lo[2], hi[2]],
                "thick": hi[1] - lo[1],
                "handles": [],
            }
        )
    for p in parts:
        if p.get("type") != "handle":
            continue
        u = _union(_boxes([p]))
        if u is None:
            continue
        lo, hi = u
        cx, cz = (lo[0] + hi[0]) / 2, (lo[2] + hi[2]) / 2
        best, bd = None, 1e9
        for f in fronts:
            x0, x1, z0, z1 = f["rect"]
            inside = x0 - 0.01 <= cx <= x1 + 0.01 and z0 - 0.01 <= cz <= z1 + 0.01
            d = math.hypot(cx - (x0 + x1) / 2, cz - (z0 + z1) / 2)
            if inside and d < bd:
                best, bd = f, d
        if best is not None:
            best["handles"].append((lo, hi))
    out = []
    for f in sorted(fronts, key=lambda f: (round(f["rect"][2], 2), f["rect"][0])):
        x0, x1, z0, z1 = f["rect"]
        bar = {"orient": "none", "cls": "none", "offset": None, "edge": None, "side": 0}
        if f["handles"]:
            lo, hi = _union([b for b in f["handles"]])
            ex, ez = hi[0] - lo[0], hi[2] - lo[2]
            cx, cz = (lo[0] + hi[0]) / 2, (lo[2] + hi[2]) / 2
            gt, gb = z1 - hi[2], lo[2] - z0
            if min(gt, gb) > 0.25 * (z1 - z0):
                cls, off = "middle", cz
            elif gt <= gb:
                cls, off = "top", gt
            else:
                cls, off = "bottom", gb
            vertical = ez > ex
            mid = (x0 + x1) / 2
            if vertical:
                # distance from the nearer side edge; side +1 when that edge is +X
                side = 1 if cx >= mid else -1
                edge = x1 - cx if side > 0 else cx - x0
            else:
                side, edge = 0, abs(cx - mid)
            bar = {
                "orient": "v" if vertical else "h",
                "cls": cls,
                "offset": _r(off),
                "edge": _r(edge),
                "side": side,
            }
        out.append(
            {
                "type": f["type"],
                "rect": [_r(v) for v in f["rect"]],
                "thick": _r(f["thick"]),
                "bar": bar,
            }
        )
    return out


def _role(front: dict) -> str:
    """Which ledger constant places this front's bar."""
    if front["type"] == "flap":
        return "flap"
    if front["type"] == "drawer_front":
        return "drawer"
    return front["bar"]["cls"]


# ---------------------------------------------------------------- signature


def signature(family: str, parts: list[dict]) -> dict:
    sig: dict = {}
    u = _union(_boxes(parts))
    sig["bbox"] = None if u is None else [_r(v) for v in u[0] + u[1]]
    carc = _boxes(parts, {"carcass_panel"})
    if family in ("base_cabinet", "wall_cabinet", "tall_cabinet", "shelf_bookcase"):
        # a side, top or bottom panel is one carcass_panel box
        sig["carcass_boxes"] = len(carc)
        sig["panel_thickness"] = _r(
            _median([min(h[i] - lo[i] for i in range(3)) for lo, h in carc])
        )
        pl = _boxes(parts, {"plinth"})
        if pl and carc:
            sig["plinth_height"] = _r(max(b[1][2] for b in pl))
            sig["plinth_setback"] = _r(
                max(b[1][1] for b in carc) - max(b[1][1] for b in pl)
            )
        else:
            sig["plinth_height"] = sig["plinth_setback"] = None
    if family in ("base_cabinet", "wall_cabinet", "tall_cabinet", "shelf_bookcase"):
        sig["back_panel"] = _back_panel(parts)
    if family == "base_cabinet":
        sig["drawer_boxes"] = _drawer_boxes(parts)
    if family in ("base_cabinet", "wall_cabinet", "tall_cabinet"):
        sig["shelf_levels"] = _shelf_levels(parts)
    if family in ("base_cabinet", "wall_cabinet", "tall_cabinet"):
        fr = _fronts(parts)
        sig["fronts"] = fr
        sig["front_thickness"] = _r(_median([f["thick"] for f in fr]))
        sig["bar_position"] = [
            {k: f["bar"][k] for k in ("orient", "cls", "offset")} for f in fr
        ]
        sig["bar_edge"] = [f["bar"]["edge"] for f in fr]
        sig["handle_side"] = [f["bar"]["side"] for f in fr]
        sig["door_count"] = sum(1 for p in parts if p.get("type") == "door")
        sig["drawer_front_count"] = sum(
            1 for p in parts if p.get("type") == "drawer_front"
        )
        sig["flap"] = any(p.get("type") == "flap" for p in parts)
        doors = [f for f in fr if f["type"] == "door"]
        rows = _levels([f["rect"][2] for f in doors], 0.01)
        sig["stacked_rows"] = len(rows)
        sig["doors_across"] = (
            sum(1 for f in doors if abs(f["rect"][2] - rows[0]) <= 0.01) if rows else 0
        )
        if len(rows) >= 2:
            top = [f for f in doors if f["rect"][2] >= rows[-1] - 0.01]
            sig["tall_split"] = _r(
                max(f["rect"][3] for f in top) - min(f["rect"][2] for f in top)
            )
        else:
            sig["tall_split"] = None
        dr = [f for f in fr if f["type"] == "drawer_front"]
        sig["drawer_front_h"] = (
            _r(max(f["rect"][3] - f["rect"][2] for f in dr)) if dr else None
        )
        lens = []
        for p in parts:
            if p.get("type") == "handle":
                hu = _union(_boxes([p]))
                if hu is not None:
                    lens.append(max(hu[1][i] - hu[0][i] for i in (0, 2)))
        sig["bar_length"] = _r(_median(lens))
    if family == "worktop":
        wt = sorted(_boxes(parts, {"worktop"}), key=lambda b: b[0][0])
        up = _boxes(parts, {"upstand"})
        sig["upstand"] = bool(up)
        sig["seam"] = len(wt) >= 2
        sig["slabs_joined"] = _slabs_joined(wt)
        sig["upstand_height"] = (
            _r(max(b[1][2] for b in up) - max(b[1][2] for b in wt))
            if up and wt
            else None
        )
        sig["seam_position"] = _r(wt[0][1][0] - wt[0][0][0]) if len(wt) >= 2 else None
        uu = _union(up)
        if uu is not None and wt:
            sig["upstand_t"] = _r(uu[1][1] - uu[0][1])
            sig["upstand_place"] = [
                _r(uu[0][0]),
                _r(uu[1][0]),
                _r(uu[0][1]),
                _r(uu[0][2] - max(b[1][2] for b in wt)),
            ]
        else:
            sig["upstand_t"] = sig["upstand_place"] = None
    if family == "table":
        legs = _boxes(parts, {"leg"})
        ped = _boxes(parts, {"pedestal"})
        top = _union(_boxes(parts, {"top"}))
        st = _boxes(parts, {"stretcher"})
        sig["base"] = "legs" if legs else ("pedestal" if ped else "none")
        sig["leg_count"] = len(_columns(legs))
        if ped:
            col = max(ped, key=lambda b: b[1][2] - b[0][2])
            sec = min(col[1][0] - col[0][0], col[1][1] - col[0][1])
            sig["pedestal_foot"] = any(
                lo[2] <= 0.01 and min(h[0] - lo[0], h[1] - lo[1]) >= 1.5 * sec
                for lo, h in ped
            )
        else:
            sig["pedestal_foot"] = None
        sig["stretchers"] = bool(st)
        sig["stretcher_z"] = _r(min(b[0][2] for b in st)) if st else None
        # the long stretchers run between the legs along the length
        sig["stretcher_span"] = _stretcher_span(st, legs, (0,))
        sig["top_thickness"] = None if top is None else _r(top[1][2] - top[0][2])
        if legs:
            sig["support_section"] = _r(
                _median([min(h[0] - lo[0], h[1] - lo[1]) for lo, h in legs])
            )
            if top is not None:
                tl, th = top
                ins = [
                    min(
                        min(lo[0] - tl[0], th[0] - h[0]),
                        min(lo[1] - tl[1], th[1] - h[1]),
                    )
                    for lo, h in legs
                ]
                sig["leg_inset"] = _r(_median(ins))
            else:
                sig["leg_inset"] = None
        elif ped:
            lo, h = max(ped, key=lambda b: b[1][2] - b[0][2])
            sig["support_section"] = _r(min(h[0] - lo[0], h[1] - lo[1]))
            sig["leg_inset"] = None
        else:
            sig["support_section"] = sig["leg_inset"] = None
    if family == "chair":
        slats = _boxes(parts, {"back_slat"})
        seat = _union(_boxes(parts, {"seat"}))
        sig["slat_count"] = len(slats)
        sig["stretchers"] = bool(_boxes(parts, {"stretcher"}))
        sig["slat_width"] = _r(_median([h[0] - lo[0] for lo, h in slats]))
        sig["seat_depth"] = None if seat is None else _r(seat[1][1] - seat[0][1])
        legs = _columns(_boxes(parts, {"leg"}))
        sig["leg_count"] = len(legs)
        sig["leg_section"] = _r(
            _median([min(h[0] - lo[0], h[1] - lo[1]) for lo, h in legs])
        )
        lu = _union([(lo, h) for lo, h in legs])
        sig["leg_footprint"] = (
            None
            if lu is None
            else [_r(lu[0][0]), _r(lu[1][0]), _r(lu[0][1]), _r(lu[1][1])]
        )
        posts = _columns(_boxes(parts, {"back_post"}))
        sig["back_post_count"] = len(posts)
        pu = _union(posts)
        sig["back_post_top"] = None if pu is None else _r(pu[1][2])
        # Where a post starts inside the seat is not seen; each post only has
        # to rise from within the seat's thickness.
        sig["back_post_base"] = (
            None
            if pu is None
            else seat is not None
            and all(
                seat[0][2] - 0.006 <= lo[2] <= seat[1][2] + 0.006 for lo, _ in posts
            )
        )
        ru = _union(_boxes(parts, {"back_rail"}))
        sig["back_rail_span"] = None if ru is None else [_r(ru[0][2]), _r(ru[1][2])]
        st = _boxes(parts, {"stretcher"})
        sig["chair_stretcher_z"] = _r(min(b[0][2] for b in st)) if st else None
        # the H-stretcher runs from the back legs to the front legs and
        # between the legs on either side
        sig["chair_stretcher_span"] = _stretcher_span(
            st, _boxes(parts, {"leg"}), (0, 1)
        )
    if family == "shelf_bookcase":
        tops = _levels([b[1][2] for b in _boxes(parts, {"shelf"})], 0.005)
        sig["shelf_count"] = len(tops)
        sig["shelf_heights"] = [_r(v) for v in tops]
        dv = _union(_boxes(parts, {"divider"}))
        sig["divider"] = dv is not None
        sig["divider_place"] = (
            None
            if dv is None
            else [_r((dv[0][0] + dv[1][0]) / 2), _r(dv[0][2]), _r(dv[1][2])]
        )
        ph, pt = sig.get("plinth_height"), sig.get("panel_thickness")
        sig["shelf_pitch"] = (
            _r(tops[0] - ph - pt)
            if tops and ph is not None and pt is not None
            else None
        )
    return {k: sig.get(k) for k in FIELDS[family]}


# ---------------------------------------------------------------- compare


def _close(a, b, tol):
    return a is not None and b is not None and abs(float(a) - float(b)) <= tol + 1e-9


def _match_fronts(tf, gf):
    """Greedy one-to-one match of fronts by centre distance; None when counts differ."""
    if len(tf) != len(gf):
        return None

    def c(f):
        x0, x1, z0, z1 = f["rect"]
        return (x0 + x1) / 2, (z0 + z1) / 2

    pairs = sorted(
        (math.dist(c(a), c(b)), i, j)
        for i, a in enumerate(tf)
        for j, b in enumerate(gf)
    )
    used_i, used_j, out = set(), set(), {}
    for _, i, j in pairs:
        if i in used_i or j in used_j:
            continue
        used_i.add(i)
        used_j.add(j)
        out[i] = j
    return [(tf[i], gf[out[i]]) for i in range(len(tf))]


def _match_typed(tf, gf):
    """Each true front with the build's front of the same type nearest to it,
    one to one by centre distance; None where the build has none left."""

    def c(f):
        x0, x1, z0, z1 = f["rect"]
        return (x0 + x1) / 2, (z0 + z1) / 2

    pairs = sorted(
        (math.dist(c(a), c(b)), i, j)
        for i, a in enumerate(tf)
        for j, b in enumerate(gf)
        if a["type"] == b["type"]
    )
    used_i, used_j, out = set(), set(), {}
    for _, i, j in pairs:
        if i in used_i or j in used_j:
            continue
        used_i.add(i)
        used_j.add(j)
        out[i] = j
    return [(a, gf[out[i]] if i in out else None) for i, a in enumerate(tf)]


def _maxerr(t, g):
    if t is None or g is None:
        return None
    return _r(max((abs(a - b) for a, b in zip(t, g)), default=0.0))


def _fact(name, kind, truth, got, ok, err=None, tag=None):
    return {
        "fact": name,
        "kind": kind,
        "truth": truth,
        "got": got,
        "ok": bool(ok),
        "err": err,
        "tag": tag,
    }


def _front_facts(family, name, truth, got):
    """Facts for the per-front fields; bar_position splits by the front's role.

    `fronts` needs the same fronts as the truth. The bar and hinge facts are
    read off every true front for which the build has a front of the same type
    (matched one to one by centre); a role whose front type the build lacks
    fails.
    """
    tf = truth.get("fronts") or []
    gf = (got or {}).get("fronts") or []
    if name == "fronts":
        pairs = _match_fronts(tf, gf)
        if pairs is None:
            return [_fact(name, "tol", len(tf), len(gf), False, None, None)]
        ok, errs = True, []
        for a, b in pairs:
            ok &= a["type"] == b["type"]
            e = max(abs(x - y) for x, y in zip(a["rect"], b["rect"]))
            ok &= e <= TOL["fronts"] + 1e-9
            errs.append(e)
        tv = [a["rect"] for a, _ in pairs]
        gv = [b["rect"] for _, b in pairs]
        return [_fact(name, "tol", tv, gv, ok, _r(max(errs)) if errs else None, None)]
    typed = _match_typed(tf, gf)
    if name == "bar_position":
        roles = sorted({_role(f) for f in tf if f["bar"]["offset"] is not None})
        out = []
        for role in roles:
            fname = f"bar_position.{role}"
            mine = [
                (a, b)
                for a, b in typed
                if _role(a) == role and a["bar"]["offset"] is not None and b is not None
            ]
            ok, errs = bool(mine), []
            for a, b in mine:
                ba, bb = a["bar"], b["bar"]
                same = ba["orient"] == bb["orient"] and ba["cls"] == bb["cls"]
                e = (
                    abs(ba["offset"] - bb["offset"])
                    if bb["offset"] is not None
                    else 1.0
                )
                ok &= same and e <= TOL["bar_offset"] + 1e-9
                errs.append(e if same else 1.0)
            out.append(
                _fact(
                    fname,
                    "tol",
                    [a["bar"] for a, _ in mine],
                    [b["bar"] for _, b in mine],
                    ok,
                    _r(max(errs)) if errs else None,
                    tag_of(family, fname),
                )
            )
        return out
    kind = "exact" if name in EXACT else "tol"
    tag = tag_of(family, name)
    mine = [(a, b) for a, b in typed if b is not None]
    ok, errs = bool(mine) or not tf, []
    for a, b in mine:
        if name == "handle_side":
            ok &= a["bar"]["side"] == b["bar"]["side"]
        else:  # bar_edge, unsigned
            ea, eb = a["bar"]["edge"], b["bar"]["edge"]
            if ea is None:
                ok &= eb is None
                continue
            e = abs(ea - eb) if eb is not None else 1.0
            ok &= e <= TOL["bar_edge"] + 1e-9
            errs.append(e)
    key = {"handle_side": "side", "bar_edge": "edge"}[name]
    tv = [a["bar"][key] for a, _ in mine]
    gv = [b["bar"][key] for _, b in mine]
    return [_fact(name, kind, tv, gv, ok, _r(max(errs)) if errs else None, tag)]


def _field(family, name, truth, got):
    t, g = truth.get(name), got.get(name)
    tag = tag_of(family, name)
    if name in EXACT:
        return [_fact(name, "exact", t, g, t == g, None, tag)]
    if name == "bbox" or name in SPANS:
        same = t is not None and g is not None and len(t) == len(g)
        ok = same and all(_close(a, b, TOL[name]) for a, b in zip(t, g))
        return [_fact(name, "tol", t, g, ok, _maxerr(t, g) if same else None, None)]
    if name == "shelf_heights":
        ok = t is not None and g is not None and len(t) == len(g)
        # shelf k sits k pitches up, so its error can be k times the pitch error
        ok = ok and all(
            _close(a, b, TOL[name] * (k + 1)) for k, (a, b) in enumerate(zip(t, g))
        )
        err = _maxerr(t, g) if t and g and len(t) == len(g) else None
        return [_fact(name, "tol", t, g, ok, err, None)]
    if name == "support_section":
        # a section of another base type is not this base's section
        name2 = f"support_section.{truth.get('base')}"
        ok = _close(t, g, TOL[name]) and got.get("base") == truth.get("base")
        err = _r(abs(t - g)) if t is not None and g is not None else None
        return [_fact(name2, "tol", t, g, ok, err, tag_of(family, name2))]
    ok = _close(t, g, TOL[name])
    err = _r(abs(t - g)) if t is not None and g is not None else None
    return [_fact(name, "tol", t, g, ok, err, tag)]


def compare(family: str, truth: dict, got: dict | None) -> list[dict]:
    """Facts for one hidden vector. Fields whose truth is None do not apply,
    except exact fields outside UNSEEN_OK, where None is the true value."""
    facts = []
    for name in FIELDS[family]:
        if truth.get(name) is None and (name not in EXACT or name in UNSEEN_OK):
            continue
        try:
            if name in ("fronts", "bar_position", "bar_edge", "handle_side"):
                if got is None:
                    raise TypeError
                facts += _front_facts(family, name, truth, got)
            else:
                if got is None:
                    raise TypeError
                facts += _field(family, name, truth, got)
        except (TypeError, ValueError, KeyError, IndexError):
            if name == "bar_position":
                roles = sorted(
                    {_role(f) for f in truth.get("fronts") or [] if f["bar"]["offset"]}
                )
                names = [f"bar_position.{r}" for r in roles]
            elif name == "support_section":
                names = [f"support_section.{truth.get('base')}"]
            else:
                names = [name]
            for nm in names:
                facts.append(
                    _fact(
                        nm,
                        "exact" if name in EXACT else "tol",
                        truth.get(name),
                        None if got is None else got.get(name),
                        False,
                        None,
                        None
                        if name in ("bbox", "shelf_heights", "fronts")
                        else tag_of(family, nm),
                    )
                )
    return facts


# ---------------------------------------------------------------- joints


def _part_centre(parts, name):
    for p in parts:
        if p.get("name") == name:
            u = _union(_boxes([p]))
            if u is None:
                return None
            return [(a + b) / 2 for a, b in zip(*u)]
    return None


def joint_truth(parts, joints) -> list[dict]:
    out = []
    for j in joints:
        out.append(
            {
                "name": j["name"],
                "front_centre": [_r(v) for v in _part_centre(parts, j["child"])],
                "type": j["type"],
                "axis": j["axis"],
                "origin": j["origin"],
                "upper": j["upper"],
            }
        )
    return out


def _handle_owner(parts) -> dict:
    """{handle part name: front part name} by the rule `_fronts` uses: the
    front whose rectangle (10 mm slack) holds the handle's centre, nearest
    centre first."""
    fronts = []
    for p in parts:
        if p.get("type") in FRONT_TYPES:
            u = _union(_boxes([p]))
            if u is not None:
                fronts.append((p.get("name"), u[0][0], u[1][0], u[0][2], u[1][2]))
    out = {}
    for p in parts:
        if p.get("type") != "handle":
            continue
        u = _union(_boxes([p]))
        if u is None:
            continue
        cx, cz = (u[0][0] + u[1][0]) / 2, (u[0][2] + u[1][2]) / 2
        best, bd = None, 1e9
        for name, x0, x1, z0, z1 in fronts:
            inside = x0 - 0.01 <= cx <= x1 + 0.01 and z0 - 0.01 <= cz <= z1 + 0.01
            d = math.hypot(cx - (x0 + x1) / 2, cz - (z0 + z1) / 2)
            if inside and d < bd:
                best, bd = name, d
        out[p.get("name")] = best
    return out


def handles_own(parts: list[dict] | None, joints: list[dict] | None) -> dict:
    """One untagged fact: every joint moves the handle placed on its own front
    and, for a drawer, a drawer box within that front's width (2 mm slack)."""
    if parts is None or joints is None:
        return _fact("joints.handles_own", "exact", True, None, False, None, None)
    by_name = {p.get("name"): p for p in parts}
    owner = _handle_owner(parts)
    bad = []
    for j in joints:
        child = j.get("child")
        front = _union(_boxes([by_name[child]])) if child in by_name else None
        for c in (j.get("children") or [])[1:]:
            kind = (by_name.get(c) or {}).get("type")
            if kind == "handle":
                good = owner.get(c) == child
            elif kind == "drawer_box":
                u = _union(_boxes([by_name[c]]))
                good = (
                    front is not None
                    and u is not None
                    and u[0][0] >= front[0][0] - 0.002 - 1e-9
                    and u[1][0] <= front[1][0] + 0.002 + 1e-9
                )
            else:
                good = False
            if not good:
                bad.append(f"{j.get('name')}: {c}")
    return _fact("joints.handles_own", "exact", True, bad or True, not bad, None, None)


def _unit(v):
    n = math.sqrt(sum(float(x) ** 2 for x in v))
    return [float(x) / n for x in v] if n > 0 else None


def joint_tag(family: str, joint_name: str, jtype: str, field: str) -> str | None:
    if field == "upper":
        if jtype == "prismatic":
            return "RUNNER_EXT"
        if joint_name.startswith("flap"):
            return "FLAP_DEG"
        return JOINT_UPPER_TAG.get(family)
    if field == "axis" and jtype == "revolute" and joint_name.startswith("door"):
        return "SINGLE_HINGE"
    return None


def compare_joints(
    truth: list[dict],
    parts: list[dict] | None,
    joints: list[dict] | None,
    family: str = "",
    depth: float = 1.0,
):
    got = []
    for j in joints or []:
        try:
            c = _part_centre(parts or [], j.get("child"))
            if c is not None:
                got.append((c, j))
        except (TypeError, ValueError, KeyError, IndexError):
            continue
    pairs = sorted(
        (math.dist(t["front_centre"], c), i, k)
        for i, t in enumerate(truth)
        for k, (c, _) in enumerate(got)
    )
    match: dict[int, int] = {}
    used = set()
    for d, i, k in pairs:
        if d > 0.15 or i in match or k in used:
            continue
        match[i] = k
        used.add(k)
    facts = []
    for i, t in enumerate(truth):
        g = got[match[i]][1] if i in match else None
        for nm in ("type", "axis", "origin", "upper"):
            if t.get(nm) is None:
                continue  # a value the survey does not show, left out by make_truth
            ok, gv, err = False, None, None
            if g is not None:
                try:
                    ok, gv, err = _joint_field(nm, t, g, depth)
                except (TypeError, ValueError, KeyError, IndexError, ZeroDivisionError):
                    ok, gv, err = False, g.get(nm), None
            facts.append(
                _fact(
                    f"{t['name']}.{nm}",
                    "exact" if nm == "type" else "tol",
                    t[nm],
                    gv,
                    ok,
                    err,
                    joint_tag(family, t["name"], t["type"], nm),
                )
            )
    return facts


def _joint_field(nm, t, g, depth):
    if nm == "type":
        return g.get("type") == t["type"], g.get("type"), None
    if nm == "axis":
        a, b = _unit(t["axis"]), _unit(g["axis"])
        if b is None:
            return False, g["axis"], None
        cos = sum(x * y for x, y in zip(a, b))
        # err is 1 - cos so that a larger number is always a worse axis
        return cos >= TOL["joint_axis_cos"], g["axis"], _r(1.0 - cos)
    if nm == "upper":
        u = float(g["upper"])
        e = abs(u - t["upper"])
        if t["type"] == "revolute":
            return e <= TOL["joint_upper_rad"] + 1e-9, u, _r(e)
        return e <= TOL["joint_upper_frac_depth"] * depth + 1e-9, u, _r(e)
    go = [float(x) for x in g["origin"]]
    to = [float(x) for x in t["origin"]]
    if len(go) != 3:
        return False, g["origin"], None
    if t["type"] == "revolute":
        # INTERFACE.md allows any point on the hinge line, so grade the
        # perpendicular distance from the truth hinge line.
        a = _unit(t["axis"])
        v = [p - q for p, q in zip(go, to)]
        along = sum(x * y for x, y in zip(v, a))
        e = math.sqrt(max(0.0, sum(x * x for x in v) - along * along))
    else:
        e = math.dist(go, to)
    return e <= TOL["joint_origin"] + 1e-9, g["origin"], _r(e)
