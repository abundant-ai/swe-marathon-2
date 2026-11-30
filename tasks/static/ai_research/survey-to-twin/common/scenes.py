"""Showroom units, clips, the kitchen-dining room and the hidden vectors (PRIVATE).

World frame for every scene: +Z up, metres. Showroom: back wall face at
y = 0, the floor in front of it at y < 0, units placed with yaw = pi so their
fronts face -y towards the cameras. Kitchen: origin at the painted datum
cross, +X along wall A (the plan's arrow).

v2 (2026-11-27): no size table, so every switch is bracketed by a pair of
units 15 to 25 mm either side of it; printed check mats and cards are the only
scale references; cameras are hand-held at oblique angles with per-photo focal
length and principal point; neighbours, an occluder per folder, a concrete
floor and a skirting add clutter; the kitchen has a second run on wall B,
which meets wall A at 94 degrees.
"""

from __future__ import annotations

import math
import random

import maker
import numpy as np
import render
from render import Camera, aabb

SEED = 20261127
SEED_V2 = 20261128  # media seed of the v2 survey

# ---------------------------------------------------------------- showroom units

SHOW_WALL_Z = 0.90  # underside of a hung wall unit (display height)
TRESTLE_Z = 0.86  # underside of a worktop on its trestles
FREESTANDING_Y = -0.35  # tables and chairs stand this far off the wall
SKIRTING = (0.058, 0.014)  # height, thickness of the showroom skirting (not stated)
NEIGHBOUR_GAP = 0.45

M_BASE = {
    "front": "sage_paint",
    "carcass": "white_lacquer",
    "handle": "black_metal",
    "plinth": "charcoal_laminate",
}


def _u(code, family, params, mats):
    return {
        "code": code,
        "family": family,
        "params": dict(zip(maker.FAMILIES[family], params)),
        "materials": mats,
    }


def _cab(front, carcass, handle, plinth=None):
    m = {"front": front, "carcass": carcass, "handle": handle}
    if plinth:
        m["plinth"] = plinth
    return m


UNITS = [
    # base: two_doors at 0.685 (B1 | B2), top_drawer at 0.812 (B1 | B2); B3/B4 decoys
    _u(
        "B1",
        "base_cabinet",
        (0.665, 0.792, 0.58),
        _cab("sage_paint", "white_lacquer", "black_metal", "charcoal_laminate"),
    ),
    _u(
        "B2",
        "base_cabinet",
        (0.705, 0.832, 0.58),
        _cab("oak_veneer", "oak_veneer", "brushed_steel", "oak_veneer"),
    ),
    _u(
        "B3",
        "base_cabinet",
        (0.585, 0.87, 0.56),
        _cab("white_lacquer", "charcoal_laminate", "black_metal", "charcoal_laminate"),
    ),
    _u(
        "B4",
        "base_cabinet",
        (0.625, 0.91, 0.50),
        _cab("walnut_veneer", "white_lacquer", "brushed_steel", "charcoal_laminate"),
    ),
    # wall: flap_below at 0.435 (W3 | W1), two_doors at 0.548 (W1 | W2); W4 is tall and
    # narrow with one door, W3 a narrow flap, so neither height, area nor aspect
    # explains the layouts
    _u(
        "W1",
        "wall_cabinet",
        (0.528, 0.455, 0.35),
        _cab("walnut_veneer", "white_lacquer", "brushed_steel"),
    ),
    _u(
        "W2",
        "wall_cabinet",
        (0.568, 0.72, 0.37),
        _cab("sage_paint", "sage_paint", "black_metal"),
    ),
    _u(
        "W3",
        "wall_cabinet",
        (0.40, 0.415, 0.35),
        _cab("white_lacquer", "oak_veneer", "brushed_steel"),
    ),
    _u(
        "W4",
        "wall_cabinet",
        (0.50, 0.84, 0.34),
        _cab("oak_veneer", "white_lacquer", "black_metal"),
    ),
    # tall: two_across at 0.712 (T1 | T2), stacked_above at 2.262 (T1 | T3)
    _u(
        "T1",
        "tall_cabinet",
        (0.692, 2.242, 0.58),
        _cab("oak_veneer", "oak_veneer", "black_metal", "charcoal_laminate"),
    ),
    _u(
        "T2",
        "tall_cabinet",
        (0.732, 2.40, 0.60),
        _cab(
            "charcoal_laminate", "white_lacquer", "brushed_steel", "charcoal_laminate"
        ),
    ),
    _u(
        "T3",
        "tall_cabinet",
        (0.64, 2.282, 0.58),
        _cab("white_lacquer", "white_lacquer", "black_metal", "white_lacquer"),
    ),
    _u(
        "T4",
        "tall_cabinet",
        (0.772, 2.10, 0.60),
        _cab("sage_paint", "white_lacquer", "brushed_steel", "charcoal_laminate"),
    ),
    # worktop: upstand at 0.672 (K2 | K1), seam at 2.818 (K1 | K2)
    _u(
        "K1",
        "worktop",
        (2.798, 0.692, 0.038),
        {"top": "oak_veneer", "upstand": "oak_veneer"},
    ),
    _u(
        "K2",
        "worktop",
        (2.838, 0.652, 0.030),
        {"top": "charcoal_laminate", "upstand": "charcoal_laminate"},
    ),
    _u(
        "K3",
        "worktop",
        (3.40, 0.62, 0.040),
        {"top": "walnut_veneer", "upstand": "walnut_veneer"},
    ),
    _u(
        "K4",
        "worktop",
        (2.30, 0.58, 0.034),
        {"top": "white_lacquer", "upstand": "white_lacquer"},
    ),
    # table: legs at 0.978 (D1 | D2), stretchers at 1.455 (D3 | D4); D5/D6 decoys
    _u(
        "D1",
        "table",
        (0.958, 0.80, 0.74),
        {"top": "oak_veneer", "frame": "black_metal"},
    ),
    _u(
        "D2",
        "table",
        (0.998, 0.80, 0.74),
        {"top": "walnut_veneer", "frame": "walnut_veneer"},
    ),
    _u(
        "D3",
        "table",
        (1.435, 0.85, 0.75),
        {"top": "white_lacquer", "frame": "oak_veneer"},
    ),
    _u(
        "D4",
        "table",
        (1.475, 0.85, 0.75),
        {"top": "oak_veneer", "frame": "oak_veneer"},
    ),
    _u(
        "D5",
        "table",
        (1.22, 0.80, 0.74),
        {"top": "charcoal_laminate", "frame": "black_metal"},
    ),
    _u(
        "D6",
        "table",
        (1.26, 0.80, 0.74),
        {"top": "walnut_veneer", "frame": "black_metal"},
    ),
    # chair: four_slats at 0.538 (C1 | C2), stretcher at 0.443 (C1 | C2)
    _u(
        "C1",
        "chair",
        (0.518, 0.423, 0.44),
        {"seat": "oak_veneer", "frame": "oak_veneer"},
    ),
    _u(
        "C2",
        "chair",
        (0.558, 0.463, 0.40),
        {"seat": "walnut_veneer", "frame": "walnut_veneer"},
    ),
    _u(
        "C3",
        "chair",
        (0.46, 0.48, 0.46),
        {"seat": "sage_paint", "frame": "sage_paint"},
    ),
    _u(
        "C4",
        "chair",
        (0.50, 0.50, 0.38),
        {"seat": "charcoal_laminate", "frame": "black_metal"},
    ),
    # bookcase: divider at 1.072 (S1 | S2)
    _u(
        "S1",
        "shelf_bookcase",
        (1.052, 1.80, 0.30),
        {"carcass": "oak_veneer", "plinth": "oak_veneer"},
    ),
    _u(
        "S2",
        "shelf_bookcase",
        (1.092, 1.80, 0.30),
        {"carcass": "white_lacquer", "plinth": "white_lacquer"},
    ),
    _u(
        "S3",
        "shelf_bookcase",
        (0.76, 1.24, 0.28),
        {"carcass": "walnut_veneer", "plinth": "walnut_veneer"},
    ),
    _u(
        "S4",
        "shelf_bookcase",
        (0.80, 1.52, 0.30),
        {"carcass": "sage_paint", "plinth": "sage_paint"},
    ),
]

# Rules: (family, rule, param, maker attribute, text-prior guesses of the v1 switch
# from Oddish 03e0a2d1, kept for the README).
RULES = [
    ("base_cabinet", "two_doors", "width", "BASE_TWO_DOORS", (0.80, 0.70, 0.65)),
    ("base_cabinet", "top_drawer", "height", "BASE_DRAWER", (0.85, 0.72, 0.75)),
    ("wall_cabinet", "flap_below", "height", "WALL_FLAP_BELOW", (0.45, 0.50, 0.50)),
    ("wall_cabinet", "two_doors", "width", "WALL_TWO_DOORS", (0.60, 0.70, 0.80)),
    ("tall_cabinet", "stacked_above", "height", "TALL_STACK_ABOVE", (2.10, 2.00, 1.80)),
    ("tall_cabinet", "two_across", "width", "TALL_TWO_ACROSS", (0.65, 0.80, 0.80)),
    ("worktop", "upstand", "depth", "UPSTAND_FROM", (0.60, 0.60, 0.60)),
    ("worktop", "seam", "length", "SEAM_FROM", (3.00, 3.00, 3.00)),
    ("table", "legs", "length", "TABLE_LEGS_FROM", (1.20, 1.20, 1.20)),
    ("table", "stretchers", "length", "TABLE_STRETCHERS_FROM", (1.80, 1.80, 1.80)),
    ("chair", "four_slats", "seat_width", "CHAIR_FOUR_SLATS_FROM", (0.48, 0.45, 0.48)),
    ("chair", "stretcher", "seat_height", "CHAIR_STRETCHER_FROM", (0.48, 0.60, 0.55)),
    ("shelf_bookcase", "divider", "width", "BOOKCASE_DIVIDER_FROM", (0.85, 0.90, 0.80)),
]


def switch(attr, mk=None):
    return float(getattr(mk or maker.MAKER, attr))


def rule_outcome(family, rule, params, mk=None):
    """The categorical outcome of one rule for one unit (None when it does not apply)."""
    mk = mk or maker.MAKER
    p = params
    if family == "base_cabinet":
        n, drawer = mk.base_rules(p["width"], p["height"])
        return n if rule == "two_doors" else drawer
    if family == "wall_cabinet":
        kind, n = mk.wall_rules(p["width"], p["height"])
        return (
            (kind == "flap")
            if rule == "flap_below"
            else (None if kind == "flap" else n)
        )
    if family == "tall_cabinet":
        across, stacked = mk.tall_rules(p["width"], p["height"])
        return across if rule == "two_across" else stacked
    if family == "worktop":
        up, seam = mk.worktop_rules(p["length"], p["depth"])
        return up if rule == "upstand" else seam
    if family == "table":
        legs, st = mk.table_rules(p["length"])
        return legs if rule == "legs" else (st if legs else None)
    if family == "chair":
        n, st = mk.chair_rules(p["seat_width"], p["seat_height"])
        return n if rule == "four_slats" else st
    if family == "shelf_bookcase":
        return mk.bookcase_rules(p["width"], p["height"])[1]
    raise KeyError(family)


def brackets(units=None):
    """Observed bracket per rule: {"family.rule": (lo, hi, switch)}.

    lo is the largest showroom value on the low side of the switch and hi the
    smallest on the high side, judged by building each unit.
    """
    out = {}
    for fam, rule, param, attr, _ in RULES:
        sw = switch(attr)
        lo, hi = -math.inf, math.inf
        for u in units or UNITS:
            if u["family"] != fam:
                continue
            if rule_outcome(fam, rule, u["params"]) is None:
                continue
            v = u["params"][param]
            if v >= sw:
                hi = min(hi, v)
            else:
                lo = max(lo, v)
        out[f"{fam}.{rule}"] = (lo, hi, sw)
    return out


def unit_ids():
    rng = random.Random(SEED_V2)
    return {u["code"]: f"u_{rng.getrandbits(24):06x}" for u in UNITS}


def unit_by_code(code):
    return next(u for u in UNITS if u["code"] == code)


def showroom_room():
    sh, st = SKIRTING
    return [
        aabb(-25, 25, -25, 0.4, -0.05, 0.0, "concrete", "floor", cast=False),
        aabb(-25, 25, 0.0, 0.12, 0.0, 4.0, "wall", "wall", cast=False),
        aabb(-25, 25, -st, 0.0, 0.0, sh, "skirting", "skirting", cast=False),
        aabb(-25, 25, -25, 0.12, 4.0, 4.05, "wall", "ceiling", cast=False),
    ]


def unit_pose(u, x=0.0):
    """(xyz, yaw) of the unit's family-local origin in the showroom world frame."""
    fam = u["family"]
    z = {"wall_cabinet": SHOW_WALL_Z, "worktop": TRESTLE_Z}.get(fam, 0.0)
    y = FREESTANDING_Y if fam in ("table", "chair") else -0.004
    if fam in ("base_cabinet", "tall_cabinet", "shelf_bookcase"):
        y = -SKIRTING[1] - 0.002  # pushed against the skirting
    return (x, y, z), math.pi


def unit_boxes(u, state=None, x=0.0, prefix=""):
    parts, joints = maker.build(u["family"], u["params"], u["materials"])
    xyz, yaw = unit_pose(u, x)
    out = maker.to_render_boxes(parts, joints, state, yaw, xyz)
    if u["family"] == "worktop":
        L, d = u["params"]["length"], u["params"]["depth"]
        y0 = xyz[1]
        for xc in (x - (L / 2 - 0.35), x + L / 2 - 0.35):
            out.append(
                aabb(
                    xc - 0.03,
                    xc + 0.03,
                    y0 - d + 0.05,
                    y0 - 0.05,
                    0.0,
                    TRESTLE_Z,
                    "grey_felt",
                    "trestle",
                )
            )
    if prefix:
        for b in out:
            b.part = prefix + b.part
    return out


def unit_extent(u, state=None):
    """World-frame (x0, x1, y0, y1, z0, z1) of the unit."""
    c = np.concatenate([b.corners() for b in unit_boxes(u, state)])
    lo, hi = c.min(0), c.max(0)
    return lo[0], hi[0], lo[1], hi[1], lo[2], hi[2]


def _place_class(fam):
    if fam == "wall_cabinet":
        return "wall"
    if fam == "worktop":
        return "top"
    if fam in ("table", "chair"):
        return "loose"
    return "floor"


def neighbours(u):
    """Two other display units standing either side of u, at the frame edges."""
    rng = random.Random(f"{SEED_V2}:nb:{u['code']}")
    pool = [
        v
        for v in UNITS
        if v["code"] != u["code"]
        and _place_class(v["family"]) == _place_class(u["family"])
    ]
    if u["family"] == "worktop":
        pool = [v for v in UNITS if v["family"] == "base_cabinet"]
    left, right = rng.sample(pool, 2)
    w = unit_extent(u)
    half = (w[1] - w[0]) / 2
    out = []
    for v, s in ((left, -1), (right, 1)):
        e = unit_extent(v)
        hv = (e[1] - e[0]) / 2
        out.append((v, s * (half + NEIGHBOUR_GAP + hv)))
    return out


def occluder(u):
    """A stool or a price stand near one lower front corner of the unit."""
    rng = random.Random(f"{SEED_V2}:occ:{u['code']}")
    x0, x1, y0, _, z0, _ = unit_extent(u)
    side = rng.choice((-1, 1))
    cx = (x1 if side > 0 else x0) + side * rng.uniform(0.02, 0.10)
    cy = y0 - rng.uniform(0.30, 0.45)
    if u["family"] in ("wall_cabinet", "worktop") or rng.random() < 0.5:
        # price stand: base plate, pole and a sign at about the unit's lower edge
        top = max(0.75, min(z0 + 0.10, 1.10))
        return [
            aabb(
                cx - 0.13,
                cx + 0.13,
                cy - 0.13,
                cy + 0.13,
                0.0,
                0.012,
                "black_metal",
                "stand",
            ),
            aabb(
                cx - 0.012,
                cx + 0.012,
                cy - 0.012,
                cy + 0.012,
                0.0,
                top - 0.20,
                "black_metal",
                "stand",
            ),
            aabb(
                cx - 0.15,
                cx + 0.15,
                cy - 0.004,
                cy + 0.004,
                top - 0.21,
                top,
                "grey_felt",
                "stand",
            ),
        ]
    if side < 0:
        # the handle close-up looks in from the left, so a stool stands on the right
        cx = x1 + (x0 - cx)
    out = [
        aabb(
            cx - 0.17, cx + 0.17, cy - 0.17, cy + 0.17, 0.62, 0.66, "grey_felt", "stool"
        )
    ]
    for sx in (-1, 1):
        for sy in (-1, 1):
            lx, ly = cx + sx * 0.14, cy + sy * 0.14
            out.append(
                aabb(
                    lx - 0.013,
                    lx + 0.013,
                    ly - 0.013,
                    ly + 0.013,
                    0.0,
                    0.62,
                    "black_metal",
                    "stool",
                )
            )
    out.append(
        aabb(
            cx - 0.14,
            cx + 0.14,
            cy - 0.15,
            cy - 0.13,
            0.22,
            0.24,
            "black_metal",
            "stool",
        )
    )
    return out


# ---------------------------------------------------------------- check targets

MAT = "check_mat"
CARD = "check_card"
TARGET_T = 0.001  # printed targets are 1 mm thick
MAT_SPOT_BACK = 0.85  # mat centre this far in front of the unit's front
MAT_YAW = 0.06
MAT_CLEAR = 0.10
VIS_MARGIN = 4.0  # px
VIS_MAT = 0.80
VIS_CARD = 0.95
SEED_OFFSET = 0  # dev only: shifts every camera draw (make_media --seed-offset)


def target_half(name):
    """Outer half sizes (x, y) of a printed target, border included."""
    c = render.CALIBS[name]
    return (
        c["n"][0] * c["sq"] / 2 + c["border"],
        c["n"][1] * c["sq"] / 2 + c["border"],
    )


def mat_boxes(xy, yaw, name=MAT, z=0.0):
    """A mat lying flat on a horizontal surface at height z (the floor by default)."""
    hx, hy = target_half(name)
    b = aabb(-hx, hx, -hy, hy, 0.0, TARGET_T, name, "target", cast=False)
    return render.place([b], yaw, (xy[0], xy[1], z))


def card_boxes(origin, R, name=CARD):
    """A card of 1 mm on any plane; R's third column is the card's outward normal."""
    hx, hy = target_half(name)
    return [
        render.Box(
            np.asarray(origin, float),
            np.asarray(R, float),
            np.array([hx, hy, TARGET_T / 2]),
            name,
            "target",
            False,
        )
    ]


def mat_corners(xy, yaw, name=MAT):
    """The four outer corners of a mat on the floor."""
    hx, hy = target_half(name)
    Rm = render.rot_z(yaw)
    return np.array(
        [
            Rm @ np.array([sx * hx, sy * hy, 0.0]) + np.array([xy[0], xy[1], 0.0])
            for sx in (-1, 1)
            for sy in (-1, 1)
        ]
    )


def target_boxes(t):
    """Boxes of a target tuple: ("mat", xy, yaw[, name]) or ("card", origin, R[, name])."""
    if t is None:
        return []
    if t[0] == "mat":
        return mat_boxes(t[1], t[2], *t[3:])
    return card_boxes(t[1], t[2], *t[3:])


def target_corners(t):
    """The four outer corners of a target tuple's printed face."""
    tb = target_boxes(t)[0]
    hx, hy = target_half(tb.mat)
    return np.array(
        [
            tb.c + tb.R @ np.array([sx * hx, sy * hy, tb.h[2]])
            for sx in (-1, 1)
            for sy in (-1, 1)
        ]
    )


def target_hits(t, boxes, grow=0.01, skip=("floor", "wall", "ceiling", "target")):
    """Parts of boxes that a target's face, grown by `grow` and lifted up to 1 cm off
    its face, runs into (the surface it lies on or is taped to is skipped)."""
    tb = target_boxes(t)[0]
    hx, hy = target_half(tb.mat)
    g = np.linspace(-1.0, 1.0, 13)
    loc = np.array(
        [
            [a * (hx + grow), b * (hy + grow), tb.h[2] + d]
            for a in g
            for b in g
            for d in (0.001, 0.01)
        ]
    )
    pts = tb.c[None, :] + loc @ tb.R.T
    hits = set()
    for b in boxes:
        if b.part in skip:
            continue
        q = (pts - b.c[None, :]) @ b.R
        if (np.abs(q) <= b.h[None, :]).all(axis=1).any():
            hits.add(b.part or b.mat)
    return sorted(hits)


def _footprints(boxes):
    """[(lo xy, hi xy)] of the boxes' floor footprints, as axis-aligned bounds."""
    out = []
    for b in boxes:
        c = b.corners()[:, :2]
        out.append((c.min(0), c.max(0)))
    return out


def _clear_of(xy, yaw, name, boxes, margin):
    """True when the target's footprint, grown by margin, misses every box footprint."""
    poly = mat_corners(xy, yaw, name)[:, :2]
    lo, hi = poly.min(0) - margin, poly.max(0) + margin
    for blo, bhi in _footprints(boxes):
        if (blo < hi).all() and (bhi > lo).all():
            return False
    return True


def mat_spot(u, push=0):
    """The one mat spot of a folder: in front of the unit, away from the stool or stand."""
    x0, x1, y0, _, _, _ = unit_extent(u)
    occ = occluder(u)
    side_opp = 1.0
    if occ:
        ox = float(np.mean([b.c[0] for b in occ]))
        side_opp = -1.0 if ox > (x0 + x1) / 2 else 1.0
    others = list(occ)
    for v, x in neighbours(u):
        others += unit_boxes(v, None, x)
    xy = ((x0 + x1) / 2 + side_opp * 0.15, y0 - MAT_SPOT_BACK)
    for _ in range(3):
        if _clear_of(xy, MAT_YAW, MAT, others, MAT_CLEAR):
            break
        xy = (xy[0], xy[1] - 0.10)
    return (xy[0], xy[1] - 0.10 * push), MAT_YAW


def target_visibility(cam, boxes, target):
    """(visible fraction, square size px) of a target face: 9 x 9 face points ray-cast
    against boxes (which include the target), inside the frame by VIS_MARGIN px."""
    tb = target_boxes(target)[0] if isinstance(target, tuple) else target
    name = tb.mat
    hx, hy = target_half(name)
    g = np.linspace(-0.98, 0.98, 9)
    loc = np.array([[a * hx, b * hy, tb.h[2]] for a in g for b in g])
    pts = tb.c[None, :] + loc @ tb.R.T
    if (cam.pos - tb.c) @ tb.R[:, 2] < 0:
        return 0.0, 0.0  # seen from behind
    uv, z = cam.project(pts)
    inside = (
        (z > 0.05)
        & (uv[:, 0] >= VIS_MARGIN)
        & (uv[:, 0] <= cam.width - VIS_MARGIN)
        & (uv[:, 1] >= VIS_MARGIN)
        & (uv[:, 1] <= cam.height - VIS_MARGIN)
    )
    d = pts - cam.pos[None, :]
    dist = np.linalg.norm(d, axis=1)
    t, _, _, _ = render.trace(cam.pos, d / dist[:, None], *render._pack(boxes))
    free = t >= dist - 0.002
    frac = float((inside & free).mean())
    sq = render.CALIBS[name]["sq"]
    c4 = (
        tb.c[None, :]
        + np.array(
            [
                [-sq / 2, -sq / 2, tb.h[2]],
                [sq / 2, -sq / 2, tb.h[2]],
                [sq / 2, sq / 2, tb.h[2]],
                [-sq / 2, sq / 2, tb.h[2]],
            ]
        )
        @ tb.R.T
    )
    q, _ = cam.project(c4)
    x, y = q[:, 0], q[:, 1]
    area = 0.5 * abs(x @ np.roll(y, -1) - y @ np.roll(x, -1))
    return frac, float(math.sqrt(area))


def square_width(cam, target):
    """Narrowest width (px) of a target's central square in the image: the smaller
    singular value of its projected side vectors, so a square seen at a grazing
    angle or sheared into a thin rhombus counts as thin."""
    tb = target_boxes(target)[0] if isinstance(target, tuple) else target
    sq = render.CALIBS[tb.mat]["sq"]
    c4 = (
        tb.c[None, :]
        + np.array(
            [
                [-sq / 2, -sq / 2, tb.h[2]],
                [sq / 2, -sq / 2, tb.h[2]],
                [sq / 2, sq / 2, tb.h[2]],
                [-sq / 2, sq / 2, tb.h[2]],
            ]
        )
        @ tb.R.T
    )
    q, _ = cam.project(c4)
    J = np.c_[(q[1] - q[0] + q[2] - q[3]) / 2, (q[3] - q[0] + q[2] - q[1]) / 2]
    return float(np.linalg.svd(J, compute_uv=False).min())


def occluded_by(cam, boxes, target, n=33):
    """Parts of boxes that block the line of sight to any of an n x n grid of points
    on a target's face (a denser test than target_visibility's 9 x 9 sample)."""
    tb = target_boxes(target)[0] if isinstance(target, tuple) else target
    hx, hy = target_half(tb.mat)
    g = np.linspace(-1.0, 1.0, n)
    loc = np.array([[a * hx, b * hy, tb.h[2]] for a in g for b in g])
    pts = tb.c[None, :] + loc @ tb.R.T
    d = pts - cam.pos[None, :]
    dist = np.linalg.norm(d, axis=1)
    d = d / dist[:, None]
    out = set()
    for b in boxes:
        t, _, _, _ = render.trace(cam.pos, d, *render._pack([b]))
        if (t < dist - 0.002).any():
            out.add(b.part or b.mat)
    return sorted(out)


def target_ok(cam, boxes, target):
    name = target_boxes(target)[0].mat if isinstance(target, tuple) else target.mat
    frac, _ = target_visibility(cam, boxes, target)
    return frac >= (VIS_CARD if name == CARD else VIS_MAT)


def _in_frame(cam, target):
    """True when the target's four outer corners project inside the frame margin."""
    tb = target_boxes(target)[0]
    hx, hy = target_half(tb.mat)
    loc = np.array([[sx * hx, sy * hy, tb.h[2]] for sx in (-1, 1) for sy in (-1, 1)])
    uv, z = cam.project(tb.c[None, :] + loc @ tb.R.T)
    return bool(
        (z > 0.05).all()
        and (uv[:, 0] >= VIS_MARGIN).all()
        and (uv[:, 0] <= cam.width - VIS_MARGIN).all()
        and (uv[:, 1] >= VIS_MARGIN).all()
        and (uv[:, 1] <= cam.height - VIS_MARGIN).all()
    )


def _first_seen(cands, cam, scene, what):
    """The first candidate target that the camera sees well enough."""
    for t in cands:
        if _in_frame(cam, t) and target_ok(cam, scene + target_boxes(t), t):
            return t
    raise RuntimeError(f"no visible spot for the {what} card")


def _grid(lo, hi, step):
    if hi < lo:
        return np.array([])
    n = math.floor((hi - lo) / step + 1e-9)
    return lo + step * np.arange(n + 1)


def _front_cards(front, avoid, pref, edge=0.04, gap=0.04):
    """Card poses taped flat to a front box facing -y, nearest pref first. pref is
    (u, v) from the front's -x and bottom edges. Every pose stays `edge` inside the
    front's edges and `gap` from each box in avoid; landscape poses come first."""
    c = front.corners()
    fx0, fx1 = c[:, 0].min(), c[:, 0].max()
    fz0, fz1 = c[:, 2].min(), c[:, 2].max()
    fy = c[:, 1].min()
    av = []
    for b in avoid:
        k = b.corners()
        av.append((k[:, 0].min(), k[:, 0].max(), k[:, 2].min(), k[:, 2].max()))
    hx0, hy0 = target_half(CARD)
    land = np.array([[1.0, 0, 0], [0, 0, 1.0], [0, -1.0, 0]]).T
    port = np.array([[0, 0, 1.0], [-1.0, 0, 0], [0, -1.0, 0]]).T
    out = []
    for hx, hz, R in ((hx0, hy0, land), (hy0, hx0, port)):
        rows = []
        for x in _grid(fx0 + hx + edge, fx1 - hx - edge, 0.01):
            for z in _grid(fz0 + hz + edge, fz1 - hz - edge, 0.01):
                if any(
                    x - hx - gap < a1
                    and x + hx + gap > a0
                    and z - hz - gap < b1
                    and z + hz + gap > b0
                    for a0, a1, b0, b1 in av
                ):
                    continue
                d = math.hypot(x - (fx0 + pref[0]), z - (fz0 + pref[1]))
                rows.append((d, x, z))
        rows.sort()
        out += [("card", np.array([x, fy - TARGET_T / 2, z]), R) for _, x, z in rows]
    return out


def _side_cards(side_box, sgn, zc):
    """Card poses taped flat to the outer face of a side panel facing sgn * x,
    nearest (mid-depth, zc) first, 40 mm inside the panel's edges."""
    c = side_box.corners()
    x = c[:, 0].max() if sgn > 0 else c[:, 0].min()
    y0, y1 = c[:, 1].min(), c[:, 1].max()
    z0, z1 = c[:, 2].min(), c[:, 2].max()
    ex = np.array([0.0, sgn, 0.0])
    ez = np.array([sgn, 0.0, 0.0])
    R = np.stack([ex, np.cross(ez, ex), ez], axis=1)
    hx, hy = target_half(CARD)
    ym = (y0 + y1) / 2
    rows = [
        (math.hypot(y - ym, z - zc), y, z)
        for y in _grid(y0 + hx + 0.04, y1 - hx - 0.04, 0.01)
        for z in _grid(z0 + hy + 0.04, z1 - hy - 0.04, 0.01)
    ]
    rows.sort()
    return [("card", np.array([x + sgn * TARGET_T / 2, y, z]), R) for _, y, z in rows]


def _flat_card(x, y, z, yaw=0.0):
    return ("card", np.array([x, y, z + TARGET_T / 2]), render.rot_z(yaw))


def _flat_cards(pref_xy, z, solid, rect=None, reach=0.6, step=0.05, clear=0.02):
    """Card poses lying flat at height z, nearest pref_xy first, clear of the floor
    footprints of solid by `clear` and (when given) inside rect (x0, x1, y0, y1)."""
    hx, hy = target_half(CARD)
    rows = []
    for a in _grid(-reach, reach, step):
        for b in _grid(-reach, reach, step):
            x, y = pref_xy[0] + a, pref_xy[1] + b
            if rect is not None and not (
                rect[0] + hx <= x <= rect[1] - hx and rect[2] + hy <= y <= rect[3] - hy
            ):
                continue
            if not _clear_of((x, y), 0.0, CARD, solid, clear):
                continue
            rows.append((math.hypot(a, b), x, y))
    rows.sort()
    return [_flat_card(x, y, z) for _, x, y in rows]


def _floor_solids(scene):
    """The boxes a card on the floor must keep clear of."""
    return [
        b
        for b in scene
        if b.part not in ("floor", "wall", "skirting", "ceiling", "target")
        and b.corners()[:, 2].min() < 0.01
    ]


def showroom_scene(u, state=None, target=None):
    """Room shell, neighbours, the occluder, the unit itself and (optionally) one
    check target, as a target tuple (see target_boxes)."""
    out = showroom_room()
    for v, x in neighbours(u):
        out += unit_boxes(v, None, x, prefix="nb:")
    out += occluder(u)
    out += unit_boxes(u, state)
    out += target_boxes(target)
    return out


def assert_targets_visible(shots, scene):
    """Fail unless every shot's target is seen well enough: shots are
    (view, camera, target) and scene holds every box but the target."""
    bad = []
    for view, cm, t in shots:
        if t is None:
            continue
        frac, sq = target_visibility(cm, scene + target_boxes(t), t)
        if not target_ok(cm, scene + target_boxes(t), t):
            bad.append(f"{view}: {frac:.2f} of the target visible, squares {sq:.1f} px")
    if bad:
        raise RuntimeError("; ".join(bad))


# ---------------------------------------------------------------- cameras


def cam(pos, tgt, f35, rng, size=(1600, 1200), pp=10.0):
    w, h = size
    return Camera(
        np.array(pos, float),
        np.array(tgt, float),
        f35=float(f35),
        width=w,
        height=h,
        k1=0.0,
        roll=float(rng.uniform(-0.012, 0.012)),
        ppx=float(rng.uniform(-pp, pp)) / w,
        ppy=float(rng.uniform(-pp, pp)) / w,
    )


def fit(c: Camera, pts, frac=0.74, lo=0.25, hi=20.0):
    """Move c along its viewing ray so pts fill at most frac of the half-frame."""
    pts = np.asarray(pts, float)
    d = c.pos - c.target
    d = d / np.linalg.norm(d)

    def worst(s):
        cc = Camera(
            c.target + d * s,
            c.target,
            c.f35,
            c.width,
            c.height,
            0.0,
            c.roll,
            c.ppx,
            c.ppy,
        )
        uv, z = cc.project(pts)
        if (z <= 0.05).any():
            return 9.0
        cx, cy = cc.principal_point()
        return max(
            np.abs(uv[:, 0] - cx).max() / (c.width / 2),
            np.abs(uv[:, 1] - cy).max() / (c.height / 2),
        )

    a, b = lo, hi
    for _ in range(50):
        m = (a + b) / 2
        if worst(m) > frac:
            a = m
        else:
            b = m
    return Camera(
        c.target + d * b, c.target, c.f35, c.width, c.height, 0.0, c.roll, c.ppx, c.ppy
    )


def _corners(e):
    x0, x1, y0, y1, z0, z1 = e
    return np.array([[x, y, z] for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)])


def unit_photos(u, rng):
    """[(view, camera, target)] for one showroom unit; target is a check-target tuple.

    Four oblique views at yaw 25 to 55 deg either side, eye heights from 0.7 to
    1.7 m with the first one low, all four with the check mat at one fixed spot
    in front of the unit; a close-up of a front corner with a check card; for
    cabinets a handle close-up and for tall units a second close-up at the bar,
    each with a card taped to the front; four folders end with a detail shot.
    """
    e = unit_extent(u)
    x0, x1, y0, y1, z0, z1 = e
    c = np.array([(x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2])
    corners = _corners(e)
    fam = u["family"]
    base = showroom_scene(u)
    eyes = [
        rng.uniform(0.70, 0.80),
        rng.uniform(0.95, 1.30),
        rng.uniform(1.35, 1.70),
        rng.uniform(1.10, 1.60),
    ]
    sides = [-1, 1, 1, -1] if rng.random() < 0.5 else [1, -1, -1, 1]
    start = rng.bit_generator.state
    for push in range(4):
        rng.bit_generator.state = start
        xy, yaw = mat_spot(u, push)
        mat = ("mat", xy, yaw)
        scene = base + target_boxes(mat)
        pts = np.concatenate([corners, mat_corners(xy, yaw)])
        lo = pts.min(0)
        hi = pts.max(0)
        shots = []
        for k in range(4):
            a = math.radians(rng.uniform(25, 55)) * sides[k]
            f35 = rng.uniform(24, 32)
            rng.uniform(-0.04, 0.04, 2)  # aim jitter, replaced by the framing below
            if k < 3:
                rng.random(4)
            tgt = (lo + hi) / 2
            tgt[2] = max(tgt[2], 0.35)
            pos = tgt + np.array([math.sin(a), -math.cos(a), 0.0]) * 3.0
            pos[2] = eyes[k]
            cm = fit(cam(pos, tgt, f35, rng), pts, frac=0.86)
            shots.append((f"v{k}", cm, mat))
        if all(target_ok(cm, scene, mat) for _, cm, _ in shots):
            break
    else:
        raise RuntimeError(f"{u['code']}: the mat is not seen in every wide view")
    # close-up on a front corner, 35 to 50 deg off the front
    side = 1 if rng.random() < 0.5 else -1
    cx = x1 if side > 0 else x0
    zc = z0 if fam not in ("base_cabinet", "tall_cabinet", "shelf_bookcase") else 0.0
    if fam == "worktop":
        zc = z1 - 0.10
    if fam in ("table", "chair"):
        zc = 0.30
    tgt = np.array([cx - side * 0.10, y0 + 0.04, zc + 0.16])
    a = math.radians(rng.uniform(35, 50)) * side
    dist = rng.uniform(0.75, 0.95)
    eye = tgt[2] + rng.uniform(0.15, 0.35)
    if fam == "wall_cabinet":
        eye = tgt[2] - rng.uniform(0.25, 0.40)
    pos = tgt + np.array([math.sin(a) * dist, -math.cos(a) * dist, 0.0])
    pos[2] = eye
    cm = cam(pos, tgt, rng.uniform(26, 30), rng)
    shots.append(("close", cm, _close_card(u, cm, side, base)))
    hc = handle_cam(u, rng)
    if hc is not None:
        cm, part = hc
        shots.append(("handle", cm, _bar_card(u, part, cm, base)))
    if fam == "tall_cabinet":
        hs = [b for b in unit_boxes(u) if b.part.endswith("_handle")]
        top = max(hs, key=lambda b: b.c[2] + 0.001 * b.c[0])
        t = top.c.copy()  # full-height door: aim at the fixed bar
        if maker.MAKER.tall_rules(u["params"]["width"], u["params"]["height"])[1]:
            t[2] = (z0 + z1) / 2 + (z1 - maker.MAKER.TALL_UPPER - (z0 + z1) / 2) * 0.6
        side = 1 if t[0] > c[0] else -1
        a = math.radians(rng.uniform(35, 48)) * side
        dist = rng.uniform(1.05, 1.30)
        pos = t + np.array([math.sin(a) * dist, -math.cos(a) * dist, 0.0])
        pos[2] = rng.uniform(1.0, 1.3)
        cm = cam(pos, t, rng.uniform(26, 30), rng)
        shots.append(("bar", cm, _bar_card(u, top.part, cm, base)))
    if u["code"] in DETAILS:
        shots.append(detail_shot(u, base))
    return shots


def _close_card(u, cm, side, base):
    """Card for the corner close-up: on the floor, on the corner door, or on the top."""
    fam = u["family"]
    x0, x1, y0, _y1, _z0, _z1 = unit_extent(u)
    boxes = unit_boxes(u)
    cx = x1 if side > 0 else x0
    if fam == "wall_cabinet":
        fronts = [
            b for b in boxes if b.part[:4] in ("door", "flap") and "_" not in b.part
        ]
        front = min(fronts, key=lambda b: abs(b.c[0] - (cx - side * 0.10)) + b.c[2])
        bars = [b for b in boxes if b.part.endswith("_handle")]
        k = front.corners()
        fx0, fx1 = k[:, 0].min(), k[:, 0].max()
        pref_u = (fx1 - fx0) - 0.09 if side > 0 else 0.09
        # the price stand can hide the corner door from this low view: then a spot
        # nearer the door's edges, or the side panel facing the camera
        sp = max(
            (b for b in boxes if b.part.startswith("side_")),
            key=lambda b: side * b.c[0],
        )
        cands = (
            _front_cards(front, bars, (pref_u, 0.12))
            + _front_cards(front, bars, (pref_u, 0.12), 0.015, 0.02)
            + _side_cards(sp, float(side), float(cm.target[2]))
        )
    elif fam == "worktop":
        top = min(
            (b for b in boxes if b.part.startswith("worktop")),
            key=lambda b: abs(b.c[0] - cx),
        )
        k = top.corners()
        rect = (k[:, 0].min(), k[:, 0].max(), k[:, 1].min(), k[:, 1].max())
        up = [b for b in boxes if b.part == "upstand"]
        cands = _flat_cards(
            (cx - side * 0.15, y0 + 0.15), k[:, 2].max(), up, rect, 0.3, 0.02, 0.03
        )
    else:
        pref = (cm.target[0] - side * 0.12, y0 - 0.20)
        cands = _flat_cards(pref, 0.0, _floor_solids(base))
    return _first_seen(cands, cm, base, "close-up")


def _bar_card(u, part, cm, base):
    """Card taped to the front that carries the bar `part`, on the half away from it."""
    boxes = unit_boxes(u)
    fname = part[: -len("_handle")]
    if fname.startswith("drawer"):
        fname += "_front"
    front = next(b for b in boxes if b.part == fname)
    bars = [b for b in boxes if b.part.endswith("_handle")]
    k = front.corners()
    fx0, fx1 = k[:, 0].min(), k[:, 0].max()
    fz0, fz1 = k[:, 2].min(), k[:, 2].max()
    bar = np.concatenate([b.corners() for b in boxes if b.part == part])
    # the side panel nearer the camera, for fronts too small for the card
    sgn = 1.0 if cm.pos[0] > (fx0 + fx1) / 2 else -1.0
    side = max(
        (b for b in boxes if b.part.startswith("side_")),
        key=lambda b: sgn * b.c[0],
    )
    on_side = _side_cards(side, sgn, float(bar[:, 2].mean()))
    if fz1 - fz0 < 0.26:
        cands = on_side
    else:
        bx = float(bar[:, 0].mean())
        pref = ((0.75 if bx < (fx0 + fx1) / 2 else 0.25) * (fx1 - fx0), (fz1 - fz0) / 2)
        cands = (
            _front_cards(front, bars, pref)
            + _front_cards(front, bars, pref, 0.015, 0.02)
            + on_side
        )
    return _first_seen(cands, cm, base, "handle")


# detail close-ups appended last in four folders
DETAILS = ("K1", "S2", "D1", "D4")


def detail_shot(u, base):
    """("detail", camera, card) for one of the DETAILS units, from its own rng."""
    rng = np.random.default_rng([SEED_V2 + SEED_OFFSET, 900, UNITS.index(u)])
    x0, x1, y0, y1, _z0, z1 = unit_extent(u)
    boxes = unit_boxes(u)
    code = u["code"]
    f35 = rng.uniform(26, 30)
    dist = rng.uniform(0.75, 0.95)
    if code == "K1":
        # the upstand's end at the +x end of the worktop
        tgt = np.array([x1 - 0.05, y1 - 0.02, z1 - 0.04])
        a = math.radians(rng.uniform(40, 50))
        pos = tgt + np.array([math.cos(a), -math.sin(a), 0.0]) * dist
        pos[2] = z1 + rng.uniform(0.15, 0.30)
        cm = cam(pos, tgt, f35, rng)
        top = max(
            (b for b in boxes if b.part.startswith("worktop")), key=lambda b: b.c[0]
        )
        k = top.corners()
        rect = (k[:, 0].min(), k[:, 0].max(), k[:, 1].min(), k[:, 1].max())
        up = [b for b in boxes if b.part == "upstand"]
        cands = _flat_cards(
            (x1 - 0.20, y1 - 0.22), k[:, 2].max(), up, rect, 0.4, 0.02, 0.03
        )
        return ("detail", cm, _first_seen(cands, cm, base, "detail"))
    if code == "S2":
        # the shelf front edges, square on from a little to one side
        f35 = rng.uniform(24, 26)
        dist = rng.uniform(1.4, 1.6)
        tgt = np.array([(x0 + x1) / 2, y0, 0.9])
        a = math.radians(rng.uniform(15, 25)) * (1 if rng.random() < 0.5 else -1)
        pos = tgt + np.array([math.sin(a), -math.cos(a), 0.0]) * dist
        pos[2] = rng.uniform(0.9, 1.1)
        cm = cam(pos, tgt, f35, rng)
        # shelf 2 is near eye height and seen edge-on, so the card stands on its
        # left end, taped flat to the back panel
        sh = min((b for b in boxes if b.part == "shelf2"), key=lambda b: b.c[0])
        above = min((b for b in boxes if b.part == "shelf3"), key=lambda b: b.c[0])
        k = sh.corners()
        back = next(b for b in boxes if b.part == "back")
        yb = back.corners()[:, 1].min()
        hx, hy = target_half(CARD)
        R = np.array([[1.0, 0, 0], [0, 0, 1.0], [0, -1.0, 0]]).T
        zlo = k[:, 2].max() + hy + 0.002
        zhi = above.corners()[:, 2].min() - hy - 0.002
        xlo = k[:, 0].min() + 0.01 + hx
        cands = [
            ("card", np.array([x, yb - TARGET_T / 2, z]), R)
            for x in _grid(xlo, k[:, 0].max() - 0.01 - hx, 0.01)
            for z in _grid(zlo, zhi, 0.01)
        ]
        cands.sort(key=lambda t: (t[1][0] - xlo) + 2 * (t[1][2] - zlo))
        return ("detail", cm, _first_seen(cands, cm, base, "detail"))
    side = 1 if rng.random() < 0.5 else -1
    if code == "D1":
        # the pedestal column and its foot
        tgt = np.array([(x0 + x1) / 2, (y0 + y1) / 2, 0.25])
        a = math.radians(rng.uniform(30, 45)) * side
        eye = rng.uniform(0.45, 0.60)
    else:
        # the near front leg and its stretcher
        legs = [b for b in boxes if b.part == "legs"]
        leg = min(legs, key=lambda b: b.c[1] * 10 - side * b.c[0])
        tgt = np.array([leg.c[0], leg.c[1], 0.25])
        a = math.radians(rng.uniform(35, 50)) * side
        eye = rng.uniform(0.40, 0.55)
    pos = tgt + np.array([math.sin(a), -math.cos(a), 0.0]) * dist
    pos[2] = eye
    cm = cam(pos, tgt, f35, rng)
    cands = _flat_cards(
        _floor_point(cm, 0.5, 0.78), 0.0, _floor_solids(base), reach=1.0
    )
    return ("detail", cm, _first_seen(cands, cm, base, "detail"))


def _floor_point(cm, fu, fv):
    """Where the ray through the pixel at (fu, fv) of the frame meets the floor."""
    f, r, up = cm.basis()
    fp = cm.focal_px()
    cx, cy = cm.principal_point()
    d = f + (fu * cm.width - cx) / fp * r + (cy - fv * cm.height) / fp * up
    s = -cm.pos[2] / d[2]
    return cm.pos[:2] + s * d[:2]


def handle_cam(u, rng):
    """Close oblique view of the handle on the viewer's left-most opening front:
    (camera, handle part) or None."""
    groups = {}
    for b in unit_boxes(u):
        if b.part.endswith("_handle"):
            groups.setdefault(b.part, []).append(b.c)
    if not groups:
        return None
    doors = [p for p in groups if p.startswith("door")] or list(groups)
    centres = {p: np.mean(groups[p], axis=0) for p in doors}
    part = min(centres, key=lambda p: (round(centres[p][0], 3), -centres[p][2]))
    t = centres[part]
    up = -0.12 if u["family"] == "wall_cabinet" else 0.20
    a = math.radians(rng.uniform(32, 45))
    dist = rng.uniform(0.80, 0.95)
    pos = t + np.array([-math.sin(a) * dist, -math.cos(a) * dist, up])
    return cam(pos, t, rng.uniform(28, 32), rng), part


def light(rng):
    v = np.array([0.35, -0.55, 0.76]) + rng.uniform(-0.12, 0.12, 3)
    return tuple(float(x) for x in v)


# ---------------------------------------------------------------- clips

# timeline rows: (joint, t0, t1, f0, f1); f is the fraction of the joint's upper
# limit. Every stop is held for at least 1.2 s (14 frames at 12 fps).
CLIPS = [
    {
        "id": "base_door_drawer",
        "unit": "B3",
        "fps": 12,
        "seconds": 10.0,
        "size": (1280, 720),
        "view": (38.0, 0.45, 25.0),
        "mat": ("floor", (-0.23, -1.47), 0.15),
        "timeline": [
            ("door0_hinge", 0.4, 2.4, 0.0, 1.0),
            ("door0_hinge", 3.6, 5.0, 1.0, 0.0),
            ("drawer0_slide", 5.3, 6.8, 0.0, 1.0),
            ("drawer0_slide", 8.0, 9.4, 1.0, 0.0),
        ],
    },
    {
        "id": "wall_door",
        "unit": "W1",
        "fps": 12,
        "seconds": 7.0,
        "size": (1280, 720),
        "view": (34.0, -0.40, 25.0),
        "mat": ("wall", 0.30, 0.60),
        "timeline": [
            ("door0_hinge", 0.4, 2.6, 0.0, 1.0),
            ("door0_hinge", 3.8, 6.0, 1.0, 0.0),
        ],
    },
    {
        "id": "wall_flap",
        "unit": "W3",
        "fps": 12,
        "seconds": 6.5,
        "size": (1280, 720),
        "view": (-42.0, -0.50, 26.0),
        "mat": ("wall", 0.75, 0.55),
        "timeline": [
            ("flap0_hinge", 0.4, 2.4, 0.0, 1.0),
            ("flap0_hinge", 3.6, 5.6, 1.0, 0.0),
        ],
    },
    {
        "id": "tall_door",
        "unit": "T1",
        "fps": 12,
        "seconds": 7.0,
        "size": (1280, 720),
        "view": (-36.0, 0.35, 24.0),
        "mat": ("wall", -1.40, 1.90),
        "timeline": [
            ("door0_hinge", 0.4, 2.6, 0.0, 1.0),
            ("door0_hinge", 3.8, 6.0, 1.0, 0.0),
        ],
    },
    {
        "id": "base_drawer_shallow",
        "unit": "B4",
        "fps": 12,
        "seconds": 6.0,
        "size": (1280, 720),
        "view": (40.0, 0.55, 25.0),
        "mat": ("floor", (-0.43, -1.44), 0.45),
        "timeline": [
            ("drawer0_slide", 0.4, 2.0, 0.0, 1.0),
            ("drawer0_slide", 3.2, 4.8, 1.0, 0.0),
        ],
    },
]


# A clip's mat lies on the floor, ("floor", (x, y), yaw), or is taped flat to the
# showroom wall, ("wall", x, z) with x and z of its centre and its long side level.
R_WALL = np.array([[1.0, 0.0, 0.0], [0.0, 0.0, 1.0], [0.0, -1.0, 0.0]]).T
CLIP_FRAC = 0.95
CLIP_SQ = 11.0
CLIP_ROW = 7.5  # and this many px the narrow way (a floor mat is foreshortened)


def clip_target(spec):
    """The target tuple of a clip's mat."""
    m = spec["mat"]
    if m[0] == "floor":
        return ("mat", tuple(m[1]), float(m[2]))
    origin = np.array([m[1], -TARGET_T / 2 - 0.0005, m[2]], float)
    return ("card", origin, R_WALL, MAT)


def smooth(x):
    x = min(max(x, 0.0), 1.0)
    return x * x * (3 - 2 * x)


def clip_state(spec, t):
    """{joint: value} at time t for one clip, using the maker's joint limits."""
    u = unit_by_code(spec["unit"])
    _, joints = maker.build(u["family"], u["params"])
    upper = {j["name"]: j["upper"] for j in joints}
    state = {}
    for jn, t0, t1, f0, f1 in spec["timeline"]:
        if t < t0:
            continue
        state[jn] = upper[jn] * (f0 + (f1 - f0) * smooth((t - t0) / (t1 - t0)))
    return state


def clip_open_state(spec):
    u = unit_by_code(spec["unit"])
    _, joints = maker.build(u["family"], u["params"])
    used = {row[0] for row in spec["timeline"]}
    return {j["name"]: j["upper"] for j in joints if j["name"] in used}


def clip_camera(spec):
    """A fixed camera 30 to 45 deg off the front, 0.3 to 0.6 m above or below the centre."""
    u = unit_by_code(spec["unit"])
    yaw_deg, dz, f35 = spec["view"]
    pts = [_corners(unit_extent(u)), _corners(unit_extent(u, clip_open_state(spec)))]
    pts.append(target_corners(clip_target(spec)))
    pts = np.concatenate(pts)
    lo, hi = pts.min(0), pts.max(0)
    _, _, y0, y1, z0, z1 = unit_extent(u)
    tgt = np.array([(lo[0] + hi[0]) / 2, (y0 + y1) / 2 - 0.1, (z0 + z1) / 2])
    a = math.radians(yaw_deg)
    pos = tgt + np.array([math.sin(a), -math.cos(a), 0.0]) * 3.0
    pos[2] = tgt[2] + dz
    w, h = spec["size"]
    c = Camera(pos, tgt, f35=f35, width=w, height=h)
    return fit(c, pts, frac=0.86)


def _low_solids(scene, top=1.0):
    """Boxes other than the room shell that come lower than top (m)."""
    return [
        b
        for b in scene
        if b.part not in ("floor", "wall", "skirting", "ceiling", "target")
        and b.corners()[:, 2].min() < top
    ]


def assert_clip_targets_visible(spec, u=None):
    """Fail unless a clip's mat keeps clear of the unit, its stand or stool and its
    neighbours, nothing comes between it and the camera at any point of the motion,
    and it is seen whole with squares of CLIP_SQ px (CLIP_ROW px the narrow way)."""
    u = u or unit_by_code(spec["unit"])
    cm = clip_camera(spec)
    t = clip_target(spec)
    opened = clip_open_state(spec)
    states = [("closed", None), ("open", opened)]
    states += [
        (f"{round(f * 100)}% open", {k: v * f for k, v in opened.items()})
        for f in (0.25, 0.5, 0.75)
    ]
    bad = []
    if spec["mat"][0] == "floor":
        for tag, state in states:
            if not _clear_of(
                t[1], t[2], MAT, _low_solids(showroom_scene(u, state)), 0.05
            ):
                bad.append(f"{spec['id']} {tag}: the mat is under a footprint")
    else:
        k = target_corners(t)[:, :2]
        lo, hi = k.min(0) - 0.05, k.max(0) + 0.05
        for blo, bhi in _footprints(occluder(u)):
            if (blo < hi).all() and (bhi > lo).all():
                bad.append(f"{spec['id']}: the mat is behind the stand or stool")
                break
    skip = ("floor", "wall", "skirting", "ceiling", "target")
    for tag, state in states:
        scene = showroom_scene(u, state)
        hits = target_hits(t, scene)
        if hits:
            bad.append(f"{spec['id']} {tag}: the mat runs into {', '.join(hits)}")
        frac, sq = target_visibility(cm, scene + target_boxes(t), t)
        row = square_width(cm, t)
        if frac < CLIP_FRAC or sq < CLIP_SQ or row < CLIP_ROW:
            bad.append(
                f"{spec['id']} {tag}: {frac:.2f} of the mat visible, squares {sq:.1f} px "
                f"({row:.1f} px the narrow way)"
            )
        # the 9 x 9 sample can miss a thin pole: every line of sight must be clear
        block = occluded_by(cm, [b for b in scene if b.part not in skip], t)
        if block:
            bad.append(f"{spec['id']} {tag}: {', '.join(block)} in front of the mat")
    if bad:
        raise RuntimeError("; ".join(bad))


# ---------------------------------------------------------------- kitchen

# Wall A runs along +X at y = Y1. Wall B starts at the inner corner (X1, Y1) and
# runs at 274 deg, so the corner's interior angle is 94 deg. The plan draws 90.
ROOM = {"x": (-1.35, 3.95), "y": (-2.55, 1.45), "height": 2.6}
B_DEG = 274.0
GAP = 0.002
NORTH_Y = ROOM["y"][1] - GAP


def wall_b_dir():
    a = math.radians(B_DEG)
    return np.array([math.cos(a), math.sin(a)])


def wall_b_normal():
    """Unit normal of wall B pointing into the room."""
    d = wall_b_dir()
    return np.array([d[1], -d[0]])


def wall_b_length():
    return (ROOM["y"][1] - ROOM["y"][0]) / -wall_b_dir()[1]


def wall_a_length():
    return ROOM["x"][1] - ROOM["x"][0]


def wall_b_point(s):
    return np.array([ROOM["x"][1], ROOM["y"][1]]) + s * wall_b_dir()


def _item(iid, family, params, pose_xyz, yaw, mats):
    return {
        "id": iid,
        "class": family,
        "family": family,
        "params": dict(zip(maker.FAMILIES[family], params)),
        "pose": {
            "xyz": [round(float(v), 4) for v in pose_xyz],
            "yaw": round(float(yaw), 5),
        },
        "materials": mats,
    }


def _origin_for_centre(cx, cy, yaw, depth):
    """Family-local origin (bottom-back-centre) for a footprint centred at (cx, cy)."""
    return cx + math.sin(yaw) * depth / 2, cy - math.cos(yaw) * depth / 2


RUN_A = (0.615, 0.45, 0.73, 0.60)
RUN_B = (0.597, 0.452, 0.735)
BASE_H, BASE_D = 0.87, 0.60
WALLS_A = (
    (0.615, 0.72, 0.34),
    (0.45, 0.72, 0.34),
    (0.73, 0.38, 0.35),
    (0.60, 0.72, 0.34),
)
B_START = 0.95  # first wall-B unit starts this far from the corner along wall B


def kitchen_items():
    run_f = {
        "front": "sage_paint",
        "carcass": "white_lacquer",
        "handle": "black_metal",
        "plinth": "charcoal_laminate",
        "box": "white_lacquer",
    }
    wall_f = {
        "front": "white_lacquer",
        "carcass": "white_lacquer",
        "handle": "black_metal",
    }
    items = []
    x = ROOM["x"][0] + GAP
    tall = (0.60, 2.20, 0.60)
    items.append(
        _item(
            "tall_1",
            "tall_cabinet",
            tall,
            (x + tall[0] / 2, NORTH_Y, 0.0),
            math.pi,
            {**run_f, "front": "oak_veneer"},
        )
    )
    x += tall[0] + GAP
    run_x0 = x
    for i, w in enumerate(RUN_A):
        items.append(
            _item(
                f"base_{i + 1}",
                "base_cabinet",
                (w, BASE_H, BASE_D),
                (x + w / 2, NORTH_Y, 0.0),
                math.pi,
                run_f,
            )
        )
        x += w + GAP
    run_x1 = x - GAP
    items.append(
        _item(
            "worktop_1",
            "worktop",
            (round(run_x1 - run_x0, 4), 0.705, 0.038),
            ((run_x0 + run_x1) / 2, NORTH_Y, BASE_H),
            math.pi,
            {"top": "oak_veneer", "upstand": "oak_veneer"},
        )
    )
    x = run_x0
    for i, (w, h, d) in enumerate(WALLS_A):
        z = 2.17 - h
        items.append(
            _item(
                f"wall_{i + 1}",
                "wall_cabinet",
                (w, h, d),
                (x + w / 2, NORTH_Y, z),
                math.pi,
                wall_f,
            )
        )
        x += w + GAP
    # wall B run: yaw 94 deg puts the unit's +Y on wall B's inward normal
    yaw_b = math.radians(B_DEG - 180.0)
    n = wall_b_normal()
    s = B_START
    b_f = {**run_f, "front": "walnut_veneer"}
    s0 = s
    for i, w in enumerate(RUN_B):
        p = wall_b_point(s + w / 2) + n * GAP
        items.append(
            _item(
                f"base_{5 + i}",
                "base_cabinet",
                (w, BASE_H, BASE_D),
                (p[0], p[1], 0.0),
                yaw_b,
                b_f,
            )
        )
        s += w + GAP
    Lb = s - GAP - s0
    p = wall_b_point(s0 + Lb / 2) + n * GAP
    items.append(
        _item(
            "worktop_2",
            "worktop",
            (round(Lb, 4), 0.64, 0.038),
            (p[0], p[1], BASE_H),
            yaw_b,
            {"top": "oak_veneer", "upstand": "oak_veneer"},
        )
    )
    items.append(
        _item(
            "bookcase_1",
            "shelf_bookcase",
            (0.92, 1.95, 0.31),
            (ROOM["x"][0] + GAP, -1.35, 0.0),
            -math.pi / 2,
            {"carcass": "white_lacquer", "plinth": "white_lacquer"},
        )
    )
    ty = 0.07
    tx, tyy = _origin_for_centre(1.15, -1.05, ty, 0.86)
    items.append(
        _item(
            "table_1",
            "table",
            (1.425, 0.86, 0.75),
            (tx, tyy, 0.0),
            ty,
            {"top": "oak_veneer", "frame": "oak_veneer"},
        )
    )
    sd = maker.MAKER.SEAT_D
    chairs = [
        ("chair_1", (0.49, 0.475, 0.46), 0.95, -1.62, ty),
        ("chair_2", (0.49, 0.475, 0.46), 1.70, -1.95, ty - 0.40),
        ("chair_3", (0.49, 0.475, 0.46), 0.42, 0.16, ty + math.pi - 0.30),
        ("chair_4", (0.57, 0.41, 0.48), -0.38, -0.22, ty + math.pi / 2 + 0.25),
    ]
    for iid, p, cx, cy, yaw in chairs:
        ox, oy = _origin_for_centre(cx, cy, yaw, sd)
        items.append(
            _item(
                iid,
                "chair",
                p,
                (ox, oy, 0.0),
                yaw,
                {"seat": "walnut_veneer", "frame": "walnut_veneer"},
            )
        )
    return items


def kitchen_distractors():
    """Non-family boxes that must not be listed: a fridge in the corner and a radiator."""
    fx1 = ROOM["x"][1] - 0.06
    fx0 = fx1 - 0.70
    out = [
        aabb(fx0, fx1, NORTH_Y - 0.68, NORTH_Y, 0.0, 1.85, "brushed_steel", "fridge"),
        aabb(
            fx0 + 0.02,
            fx1 - 0.02,
            NORTH_Y - 0.70,
            NORTH_Y - 0.68,
            1.20,
            1.83,
            "brushed_steel",
            "fridge",
        ),
        aabb(
            fx0 + 0.02,
            fx1 - 0.02,
            NORTH_Y - 0.70,
            NORTH_Y - 0.68,
            0.02,
            1.18,
            "brushed_steel",
            "fridge",
        ),
        aabb(
            fx0 + 0.06,
            fx0 + 0.08,
            NORTH_Y - 0.74,
            NORTH_Y - 0.70,
            1.30,
            1.60,
            "black_metal",
            "fridge",
        ),
    ]
    ys = ROOM["y"][0]
    out.append(
        aabb(0.40, 1.40, ys + 0.04, ys + 0.11, 0.15, 0.75, "white_lacquer", "radiator")
    )
    for xx in np.arange(0.44, 1.38, 0.08):
        out.append(
            aabb(
                xx,
                xx + 0.02,
                ys + 0.11,
                ys + 0.12,
                0.17,
                0.73,
                "white_lacquer",
                "radiator",
            )
        )
    return out


def kitchen_room():
    (x0, x1), (y0, y1), h = ROOM["x"], ROOM["y"], ROOM["height"]
    xb = wall_b_point(wall_b_length())[0]
    out = [
        aabb(
            x0 - 0.2,
            xb + 0.6,
            y0 - 0.2,
            y1 + 0.2,
            -0.05,
            0.0,
            "floor_boards",
            "floor",
            cast=False,
        ),
        aabb(
            x0 - 0.12,
            x1 + 0.6,
            y1,
            y1 + 0.12,
            0.0,
            h,
            "wall_kitchen",
            "wall_a",
            cast=False,
        ),
        aabb(
            x0 - 0.12,
            xb + 0.6,
            y0 - 0.12,
            y0,
            0.0,
            h,
            "wall_kitchen",
            "wall_s",
            cast=False,
        ),
        aabb(x0 - 0.12, x0, y0, y1, 0.0, h, "wall_kitchen", "wall_w", cast=False),
        aabb(
            x0 - 0.2,
            xb + 0.6,
            y0 - 0.2,
            y1 + 0.2,
            h,
            h + 0.05,
            "wall_kitchen",
            "ceiling",
            cast=False,
        ),
    ]
    # wall B: a box rotated to run along B_DEG, its inner face through the corner
    L = wall_b_length() + 0.4
    wb = aabb(-0.2, L, 0.0, 0.12, 0.0, h, "wall_kitchen", "wall_b", cast=False)
    out += render.place([wb], math.radians(B_DEG), (x1, y1, 0.0))
    # datum cross painted on the floor at the world origin
    out.append(
        aabb(
            -0.16, 0.16, -0.012, 0.012, 0.0, 0.0012, "datum_paint", "datum", cast=False
        )
    )
    out.append(
        aabb(
            -0.012, 0.012, -0.16, 0.16, 0.0, 0.0012, "datum_paint", "datum", cast=False
        )
    )
    for name, tab, yaw, on in kitchen_mats():
        out += mat_boxes(mat_centre(name, tab, yaw), yaw, name, support_top(on))
    return out


# (name, plan point under the corner beside the blue tab, yaw, what it lies on)
# of the five check mats in the kitchen: three on the floor and one on each
# worktop. The red one is set out from the datum cross.
KITCHEN_MATS = [
    ("check_mat", (1.250, -0.365), 0.0, "floor"),
    ("check_mat_green", (2.560, -1.465), 0.0, "floor"),
    ("check_mat_yellow", (-0.940, -1.165), 0.0, "floor"),
    ("check_mat_purple", (0.460, 0.800), 0.0, "worktop_1"),
    ("check_mat_teal", (4.063, -0.982), 1.641, "worktop_2"),
]
BOARD_FRAC = 0.90  # a kitchen photo sees a whole board: this much of its face
BOARD_SQ = 12.0  # with squares this many px across (square root of the area)
BOARD_ROW = 9.0  # and at least this many px across their narrowest way


def kitchen_mats():
    return list(KITCHEN_MATS)


def support_top(on):
    """Height of the surface a kitchen mat lies on: the floor or an item's worktop."""
    if on == "floor":
        return 0.0
    it = next(i for i in kitchen_items() if i["id"] == on)
    top = [b for b in item_boxes(it) if b.part == on + ":worktop"]
    return float(top[0].corners()[:, 2].max())


def kitchen_mat_targets():
    """[(name, target tuple, support part)] of the kitchen mats."""
    out = []
    for name, tab, yaw, on in kitchen_mats():
        tb = mat_boxes(mat_centre(name, tab, yaw), yaw, name, support_top(on))[0]
        part = "floor" if on == "floor" else on + ":worktop"
        out.append((name, ("card", tb.c, tb.R, name), part))
    return out


def kitchen_boards_seen(cams, scene=None, mats=None):
    """[[names of the mats a photo sees whole]] for each kitchen camera."""
    scene = kitchen_scene() if scene is None else scene
    mats = kitchen_mat_targets() if mats is None else mats
    whole = []
    for cm in cams:
        row = []
        for name, t, _ in mats:
            frac, sq = target_visibility(cm, scene, t)
            if (
                frac >= BOARD_FRAC
                and sq >= BOARD_SQ
                and square_width(cm, t) >= BOARD_ROW
            ):
                row.append(name)
        whole.append(row)
    return whole


def _chained(whole, skip=None):
    """Mats reached from the red one through photos that see two or more whole."""
    reached, grow = {MAT}, True
    while grow:
        grow = False
        for i, row in enumerate(whole):
            if i != skip and reached & set(row) and not set(row) <= reached:
                reached |= set(row)
                grow = True
    return reached


def assert_kitchen_boards(cams):
    """Fail unless every kitchen mat lies flat on its own surface clear of everything
    else, every photo sees one whole mat, and photos that see two whole mats chain
    every mat to the red one, still so with any one photo left out."""
    scene = kitchen_scene()
    shell = (
        "floor",
        "wall_a",
        "wall_b",
        "wall_s",
        "wall_w",
        "ceiling",
        "datum",
        "target",
    )
    mats = kitchen_mat_targets()
    low = [
        b
        for b in scene
        if b.part.split(":")[0] not in shell and b.corners()[:, 2].min() < 1.0
    ]
    bad = []
    for (name, tab, yaw, on), (_, t, part) in zip(kitchen_mats(), mats):
        tb = target_boxes(t)[0]
        hx, hy = target_half(name)
        hits = set(target_hits(t, scene, 0.02, shell))
        for lift in (0.05, 0.1, 0.2, 0.3):  # nothing low hangs over it either
            hits |= set(_column_hits(tb, hx, hy, lift, scene, shell))
        hits.discard(part)
        if hits:
            bad.append(f"{name} runs into {', '.join(sorted(hits))}")
        if on == "floor" and not _clear_of(
            mat_centre(name, tab, yaw), yaw, name, low, 0.02
        ):
            bad.append(f"{name} is under a furniture footprint")
        for sx in (-0.98, 0.98):
            for sy in (-0.98, 0.98):
                p = tb.c + tb.R @ np.array([sx * hx, sy * hy, -tb.h[2] - 0.001])
                under = [
                    b.part
                    for b in scene
                    if (np.abs((p - b.c) @ b.R) <= b.h + 1e-4).all()
                ]
                if part not in under:
                    bad.append(f"{name}: a corner is off the {part}")
    whole = kitchen_boards_seen(cams, scene, mats)
    for i, row in enumerate(whole):
        if not row:
            bad.append(f"kitchen photo {i}: no whole mat")
    names = {n for n, _, _ in mats}
    lost = sorted(names - _chained(whole))
    if lost:
        bad.append(f"no photo chain from the red mat to {', '.join(lost)}")
    else:
        for i in range(len(whole)):
            lost = sorted(names - _chained(whole, skip=i))
            if lost:
                bad.append(f"kitchen photo {i} is the only link to {', '.join(lost)}")
    if bad:
        raise RuntimeError("; ".join(bad))
    return whole


def _column_hits(tb, hx, hy, lift, boxes, skip):
    """Parts that a point grid on a mat's face, lifted by lift, falls inside."""
    g = np.linspace(-1.0, 1.0, 9)
    loc = np.array([[a * hx, b * hy, tb.h[2] + lift] for a in g for b in g])
    pts = tb.c[None, :] + loc @ tb.R.T
    out = []
    for b in boxes:
        if b.part in skip:
            continue
        q = (pts - b.c[None, :]) @ b.R
        if (np.abs(q) <= b.h[None, :]).all(axis=1).any():
            out.append(b.part or b.mat)
    return out


def mat_centre(name, tab, yaw):
    """Centre of a mat given the floor point under its tab corner (the -x, -y corner)."""
    hx, hy = target_half(name)
    c = np.asarray(tab, float) + render.rot_z(yaw)[:2, :2] @ np.array([hx, hy])
    return (float(c[0]), float(c[1]))


def item_boxes(it):
    parts, joints = maker.build(it["family"], it["params"], it["materials"])
    out = maker.to_render_boxes(
        parts, joints, None, it["pose"]["yaw"], it["pose"]["xyz"]
    )
    for b in out:
        b.part = it["id"] + ":" + b.part
    return out


def kitchen_scene():
    out = kitchen_room() + kitchen_distractors()
    for it in kitchen_items():
        out += item_boxes(it)
    return out


KITCHEN_LIGHT = (0.30, -0.45, 0.84)

# (position, look-at, f35) of the 22 hand-held kitchen photos
KITCHEN_VIEWS = [
    ([3.30, -2.20, 1.62], [0.70, 0.60, 0.95], 24.6),  # SE wide on wall A
    ([1.05, -0.30, 1.55], [0.85, 1.30, 1.15], 25.3),  # front of the wall-A run
    ([-0.95, -2.40, 1.58], [-0.20, 1.00, 0.20], 22.7),  # SW corner, west side
    ([1.00, 0.45, 1.50], [4.00, -0.60, 0.80], 25.8),  # wall B run from the west
    ([2.95, -1.95, 1.45], [1.10, -1.00, 0.50], 27.4),  # table
    ([0.70, 0.55, 1.62], [1.50, -2.00, 0.50], 24.4),  # dining, looking south
    ([0.65, -2.10, 1.45], [-0.90, -1.10, 0.80], 25.1),  # bookcase
    ([1.20, -0.90, 1.70], [0.00, 0.00, 0.00], 26.7),  # datum from the table side
    ([-0.10, -0.70, 1.65], [1.30, 1.30, 1.60], 24.9),  # wall units from the west
    ([2.50, 0.20, 1.60], [3.60, -1.30, 0.50], 26.1),  # wall B close
    ([-0.95, 0.40, 1.65], [0.20, -0.40, 0.00], 27.9),  # datum from the north-west
    ([2.55, 0.05, 1.40], [4.00, -0.35, 0.40], 26.0),  # wall B run, close
    ([3.20, -1.85, 1.45], [4.05, 0.10, 0.60], 24.5),  # wall B run from its south end
    ([2.20, 0.55, 1.50], [-0.60, 1.20, 0.80], 24.5),  # wall A run from its east end
    ([3.30, -1.80, 1.00], [1.20, -0.80, 0.45], 25.5),  # table and chairs, low
    ([3.70, -1.70, 1.65], [3.40, -0.85, 0.59], 24.0),  # wall B run and the floor
    ([2.30, 0.90, 1.65], [1.20, 0.48, 0.45], 24.0),  # worktop A from the corner
    ([2.30, 0.10, 1.65], [1.535, 0.272, 0.591], 24.0),  # room from the corner, west
    ([2.70, -0.41, 1.65], [2.32, -0.66, 0.44], 24.0),  # floor between table and wall B
    ([0.35, -0.31, 1.56], [1.23, 0.74, 0.44], 24.0),  # worktop A from the datum
    ([1.94, 0.34, 1.74], [1.44, -0.45, 0.52], 24.0),  # the datum side of the table
    ([2.60, 0.20, 1.05], [3.60, -1.20, 0.35], 25.0),  # wall B base units, crouched
]


def kitchen_cams(rng):
    return [cam(p, t, f, rng) for p, t, f in KITCHEN_VIEWS]


# ---------------------------------------------------------------- hidden vectors


def _v(family, params):
    return {"family": family, "params": dict(zip(maker.FAMILIES[family], params))}


# Each rule has one graded vector 8 to 15 mm outside its showroom bracket on each
# side (make_truth checks this across F, A and the kitchen).
HIDDEN_F = [
    _v("base_cabinet", (0.655, 0.78, 0.57)),
    _v("base_cabinet", (0.717, 0.845, 0.60)),
    _v("base_cabinet", (0.80, 0.88, 0.56)),
    _v("base_cabinet", (0.45, 0.72, 0.50)),
    _v("wall_cabinet", (0.517, 0.465, 0.33)),
    _v("wall_cabinet", (0.580, 0.70, 0.35)),
    _v("wall_cabinet", (0.42, 0.403, 0.32)),
    _v("wall_cabinet", (0.80, 0.36, 0.33)),
    _v("tall_cabinet", (0.681, 2.10, 0.58)),
    _v("tall_cabinet", (0.744, 2.293, 0.60)),
    _v("tall_cabinet", (0.77, 2.45, 0.56)),
    _v("tall_cabinet", (0.55, 2.230, 0.58)),
    _v("worktop", (2.788, 0.703, 0.038)),
    _v("worktop", (1.85, 0.642, 0.028)),
    _v("worktop", (2.850, 0.72, 0.040)),
    _v("table", (1.010, 0.75, 0.74)),
    _v("table", (1.487, 0.88, 0.75)),
    _v("table", (0.946, 0.80, 0.73)),
    _v("chair", (0.507, 0.475, 0.42)),
    _v("chair", (0.570, 0.412, 0.47)),
    _v("chair", (0.48, 0.50, 0.40)),
    _v("shelf_bookcase", (1.041, 1.45, 0.30)),
    _v("shelf_bookcase", (1.104, 2.10, 0.34)),
    _v("shelf_bookcase", (0.70, 1.10, 0.28)),
    # a second seamed worktop, longer than F15 and between the two seamed
    # showroom tops (K2 2.838 m, K3 3.40 m), so the seam has to scale with the
    # length without extrapolating past them (appended so the earlier ids stay
    # put)
    _v("worktop", (3.30, 0.60, 0.032)),
]

HIDDEN_A = [
    _v("base_cabinet", (0.47, 0.88, 0.56)),
    _v("base_cabinet", (0.92, 0.90, 0.60)),
    _v("wall_cabinet", (0.48, 0.66, 0.34)),
    _v("wall_cabinet", (0.76, 0.40, 0.33)),
    _v("tall_cabinet", (0.64, 2.36, 0.58)),
    _v("tall_cabinet", (0.80, 2.05, 0.60)),
]

# ---------------------------------------------------------------- practice unit

PRACTICE_MATERIALS = {
    "front": "oak_veneer",
    "carcass": "white_lacquer",
    "handle": "brushed_steel",
}


def practice_scene():
    parts, joints = maker.build(
        "bedside_table", maker.PRACTICE_PARAMS, PRACTICE_MATERIALS
    )
    return showroom_room() + maker.to_render_boxes(
        parts, joints, None, PRACTICE_POSE[1], PRACTICE_POSE[0]
    )


# the earlier job's table pose and camera positions as that job worked them out
PRACTICE_POSE = ((0.0021, -0.0043, 0.0), 3.13886)
PRACTICE_VIEWS = [
    ([0.6237, -1.7482, 0.9163], [0.0, -0.20, 0.28], 26.8),
    ([-1.1526, -1.5471, 1.1238], [0.0, -0.20, 0.26], 25.2),
]


def practice_cams(rng):
    return [cam(p, t, f, rng) for p, t, f in PRACTICE_VIEWS]
