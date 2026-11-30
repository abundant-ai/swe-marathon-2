"""The closed maker's ranges.

Seven families, each with hidden categorical rules and shared numeric constants.
`build(family, params)` returns (parts, joints) as JSON-ready lists in the
family-local frame:

    origin at the bottom-back-centre of the unit, +Y out of the front,
    +Z up, +X towards the unit's own right (right-handed, so +X is on the
    left of a person standing in front of the unit and facing it).

Every part is {"name", "type", "material", "boxes": [{"min", "max"}]} with
axis-aligned boxes at joint value 0. Every joint is {"name", "type",
"child", "children", "axis", "origin", "lower", "upper"} in radians or
metres. Standard library only.
"""

from __future__ import annotations

import math

FAMILIES = {
    "base_cabinet": ("width", "height", "depth"),
    "wall_cabinet": ("width", "height", "depth"),
    "tall_cabinet": ("width", "height", "depth"),
    "worktop": ("length", "depth", "thickness"),
    "table": ("length", "width", "height"),
    "chair": ("seat_width", "seat_height", "back_height"),
    "shelf_bookcase": ("width", "height", "depth"),
}

DEFAULT_MATERIALS = {
    "base_cabinet": {
        "front": "white_lacquer",
        "carcass": "white_lacquer",
        "handle": "brushed_steel",
        "plinth": "charcoal_laminate",
        "box": "white_lacquer",
    },
    "wall_cabinet": {
        "front": "white_lacquer",
        "carcass": "white_lacquer",
        "handle": "brushed_steel",
    },
    "tall_cabinet": {
        "front": "white_lacquer",
        "carcass": "white_lacquer",
        "handle": "brushed_steel",
        "plinth": "charcoal_laminate",
    },
    "worktop": {"top": "oak_veneer", "upstand": "oak_veneer"},
    "table": {"top": "oak_veneer", "frame": "oak_veneer"},
    "chair": {"seat": "oak_veneer", "frame": "oak_veneer"},
    "shelf_bookcase": {"carcass": "oak_veneer", "plinth": "oak_veneer"},
    "bedside_table": {
        "front": "oak_veneer",
        "carcass": "white_lacquer",
        "handle": "brushed_steel",
        "box": "white_lacquer",
    },
}


def _r(v: float) -> float:
    return round(float(v), 5)


class _Out:
    def __init__(self, materials: dict):
        self.m = materials
        self.parts: list[dict] = []
        self.joints: list[dict] = []

    def part(self, name: str, type_: str, mat_key: str, *boxes) -> None:
        out = []
        for x0, x1, y0, y1, z0, z1 in boxes:
            out.append(
                {
                    "min": [_r(min(x0, x1)), _r(min(y0, y1)), _r(min(z0, z1))],
                    "max": [_r(max(x0, x1)), _r(max(y0, y1)), _r(max(z0, z1))],
                }
            )
        mat = self.m.get(mat_key, mat_key)
        self.parts.append({"name": name, "type": type_, "material": mat, "boxes": out})

    def joint(self, name, type_, children, axis, origin, upper) -> None:
        self.joints.append(
            {
                "name": name,
                "type": type_,
                "child": children[0],
                "children": list(children),
                "axis": [_r(a) for a in axis],
                "origin": [_r(o) for o in origin],
                "lower": 0.0,
                "upper": _r(upper),
            }
        )


class Maker:
    """The closed maker. Every hidden value lives in a class attribute."""

    name = "maker"

    # shared carcass and front constants
    T = 0.029  # carcass panel thickness
    DOOR_T = 0.028  # front thickness
    BACK_T = 0.008  # back panel
    REV = 0.002  # reveal between fronts
    PLINTH = 0.068  # plinth height
    PLINTH_SET = 0.123  # plinth face set back from the carcass front
    SHELF_SET = 0.012  # open shelves stop this far behind the carcass front
    CAB_SHELF_SET = 0.03  # interior shelves stop this far behind the door

    # handles
    BAR_LEN = 0.252  # bar handle length
    BAR_TOP_OFFSET = 0.088  # bar top below door top: base doors, tall low doors
    WALL_BAR_BOTTOM = 0.082  # bar bottom above door bottom: wall doors, tall upper
    BAR_FIXED_Z = 0.935  # bar centre height on full-height tall doors
    FLAP_BAR_OFFSET = 0.079  # flap bar centre below the flap top
    BAR_EDGE = 0.074  # bar centre from the opening edge
    BAR_STANDOFF = 0.035  # bar front face proud of the front face
    BAR_SECTION = 0.012

    # drawers and joints
    DRAWER_FRONT = 0.172
    RUNNER_EXT = 0.86  # drawer travel = RUNNER_EXT * depth
    BASE_DOOR_DEG = 121.0  # opening angle, base doors
    WALL_DOOR_DEG = 148.0  # opening angle, wall doors
    TALL_DOOR_DEG = 86.0  # opening angle, tall doors
    FLAP_DEG = 99.0  # bottom-hinged flap
    SINGLE_HINGE = "right"  # single doors hinge on the viewer's right (-X edge)
    TALL_UPPER = 0.785  # stacked tall units split at height - TALL_UPPER

    # rule switches
    BASE_TWO_DOORS = 0.685  # width >= -> 2 doors
    BASE_DRAWER = 0.812  # height >= -> top drawer
    WALL_FLAP_BELOW = 0.435  # height < -> flap
    WALL_TWO_DOORS = 0.548  # width >= -> 2 doors (doors only)
    TALL_STACK_ABOVE = 2.262  # height > -> stacked doors
    TALL_TWO_ACROSS = 0.712  # width >= -> 2 across
    UPSTAND_FROM = 0.672  # depth >= -> upstand
    SEAM_FROM = 2.818  # length >= -> two pieces
    TABLE_LEGS_FROM = 0.978  # length >= -> 4 legs, else pedestal
    TABLE_STRETCHERS_FROM = 1.455  # length >= -> stretchers (legs only)
    CHAIR_FOUR_SLATS_FROM = 0.538  # seat_width >= -> 4 slats, else 3
    CHAIR_STRETCHER_FROM = 0.443  # seat_height >= -> H-stretcher
    BOOKCASE_DIVIDER_FROM = 1.072  # width >= -> centre divider
    SHELF_PITCH = 0.293  # bookcase shelf pitch

    # worktop
    UPSTAND_H = 0.118
    UPSTAND_T = 0.013
    SEAM_FRAC = 0.635  # seam position as a fraction of the length from the -X end

    # table
    TOP_T = 0.058
    LEG = 0.079
    LEG_INSET = 0.096  # leg outer faces inset from the top edges
    PEDESTAL_COL = 0.146
    PEDESTAL_FOOT = 0.462
    FOOT_T = 0.027
    STRETCHER_Z = 0.212
    STRETCHER_H = 0.044
    STRETCHER_T = 0.022

    # chair
    SEAT_D = 0.478
    SEAT_T = 0.026
    CHAIR_LEG = 0.033
    SLAT_W = 0.066
    SLAT_T = 0.012
    BACK_RAIL_H = 0.064
    BACK_RAIL_T = 0.02
    LOW_RAIL_Z = 0.112  # lower back rail bottom above the seat top
    LOW_RAIL_H = 0.03
    CH_STR_Z = 0.148
    CH_STR_H = 0.022
    CH_STR_T = 0.018

    # ------------------------------------------------------------ rules

    def base_rules(self, w, h):
        return (2 if w >= self.BASE_TWO_DOORS else 1), h >= self.BASE_DRAWER

    def wall_rules(self, w, h):
        if h < self.WALL_FLAP_BELOW:
            return "flap", 0
        return "doors", (2 if w >= self.WALL_TWO_DOORS else 1)

    def tall_rules(self, w, h):
        return (2 if w >= self.TALL_TWO_ACROSS else 1), h > self.TALL_STACK_ABOVE

    def worktop_rules(self, length, depth):
        return depth >= self.UPSTAND_FROM, length >= self.SEAM_FROM

    def table_rules(self, length):
        legs = length >= self.TABLE_LEGS_FROM
        return legs, legs and length >= self.TABLE_STRETCHERS_FROM

    def chair_rules(self, sw, sh):
        n = 4 if sw >= self.CHAIR_FOUR_SLATS_FROM else 3
        return n, sh >= self.CHAIR_STRETCHER_FROM

    def bookcase_rules(self, w, h):
        n = math.floor((h - 2 * self.T - self.PLINTH) / self.SHELF_PITCH) - 1
        return max(1, n), w >= self.BOOKCASE_DIVIDER_FROM

    # ------------------------------------------------------------ pieces

    def _bar(self, cx, cz, y_face, vertical):
        """Bar handle on a front whose face is at y_face: bar plus two posts."""
        s = self.BAR_SECTION / 2
        y1 = y_face + self.BAR_STANDOFF
        y0 = y1 - self.BAR_SECTION
        L = self.BAR_LEN
        p = 0.004
        if vertical:
            out = [(cx - s, cx + s, y0, y1, cz - L / 2, cz + L / 2)]
            for zz in (cz - L / 2 + 0.014, cz + L / 2 - 0.014):
                out.append((cx - p, cx + p, y_face, y0, zz - p, zz + p))
        else:
            out = [(cx - L / 2, cx + L / 2, y0, y1, cz - s, cz + s)]
            for xx in (cx - L / 2 + 0.014, cx + L / 2 - 0.014):
                out.append((xx - p, xx + p, y_face, y0, cz - p, cz + p))
        return out

    def _door_cols(self, w, n):
        """(x0, x1, s) per door column; s = -1 hinges on the -X edge, +1 on +X."""
        r = self.REV / 2
        if n == 1:
            s = -1 if self.SINGLE_HINGE == "right" else 1
            return [(-w / 2 + r, w / 2 - r, s)]
        return [(-w / 2 + r, -r, -1), (r, w / 2 - r, 1)]

    def _door(self, o, name, x0, x1, z0, z1, s, cd, d, bar, deg):
        o.part(name, "door", "front", (x0, x1, cd, d, z0, z1))
        opening = x1 if s < 0 else x0
        cx = opening + s * self.BAR_EDGE
        mode, v = bar
        L = self.BAR_LEN
        cz = {"top": z1 - v - L / 2, "bottom": z0 + v + L / 2, "fixed": v}[mode]
        o.part(name + "_handle", "handle", "handle", *self._bar(cx, cz, d, True))
        hx = x0 if s < 0 else x1
        o.joint(
            name + "_hinge",
            "revolute",
            [name, name + "_handle"],
            (0.0, 0.0, -float(s)),
            (hx, cd, z0),
            math.radians(deg),
        )

    def _drawer(self, o, name, w, z0, z1, cd, d):
        r = self.REV / 2
        t = self.T
        o.part(
            name + "_front",
            "drawer_front",
            "front",
            (-w / 2 + r, w / 2 - r, cd, d, z0, z1),
        )
        o.part(
            name + "_handle",
            "handle",
            "handle",
            *self._bar(0.0, (z0 + z1) / 2, d, False),
        )
        bz0, bz1 = z0 + 0.015, z0 + 0.105
        ix0, ix1 = -w / 2 + t + 0.013, w / 2 - t - 0.013
        y0 = 0.06
        o.part(
            name + "_box",
            "drawer_box",
            "box",
            (ix0, ix0 + 0.012, y0, cd, bz0, bz1),
            (ix1 - 0.012, ix1, y0, cd, bz0, bz1),
            (ix0 + 0.012, ix1 - 0.012, y0, y0 + 0.012, bz0, bz1),
            (ix0 + 0.012, ix1 - 0.012, y0 + 0.012, cd, bz0, bz0 + 0.008),
        )
        o.joint(
            name + "_slide",
            "prismatic",
            [name + "_front", name + "_handle", name + "_box"],
            (0.0, 1.0, 0.0),
            (0.0, cd, z0),
            self.RUNNER_EXT * d,
        )

    def _carcass(self, o, w, h, cd, z0, shelves, shelf_y1):
        t = self.T
        x0, x1 = -w / 2, w / 2
        o.part("side_neg_x", "carcass_panel", "carcass", (x0, x0 + t, 0, cd, z0, h))
        o.part("side_pos_x", "carcass_panel", "carcass", (x1 - t, x1, 0, cd, z0, h))
        o.part(
            "bottom_panel",
            "carcass_panel",
            "carcass",
            (x0 + t, x1 - t, 0, cd, z0, z0 + t),
        )
        o.part(
            "top_panel", "carcass_panel", "carcass", (x0 + t, x1 - t, 0, cd, h - t, h)
        )
        o.part(
            "back",
            "back_panel",
            "carcass",
            (x0 + t, x1 - t, 0, self.BACK_T, z0 + t, h - t),
        )
        for i, zs in enumerate(shelves):
            o.part(
                f"shelf{i}",
                "shelf",
                "carcass",
                (x0 + t, x1 - t, self.BACK_T, shelf_y1, zs, zs + t),
            )

    def _plinth(self, o, w, cd):
        t, p = self.T, self.PLINTH
        f = cd - self.PLINTH_SET
        o.part(
            "plinth",
            "plinth",
            "plinth",
            (-w / 2, w / 2, f - t, f, 0, p),
            (-w / 2, -w / 2 + t, 0, f - t, 0, p),
            (w / 2 - t, w / 2, 0, f - t, 0, p),
        )

    # ------------------------------------------------------------ families

    def base_cabinet(self, o, p):
        w, h, d = p["width"], p["height"], p["depth"]
        n, drawer = self.base_rules(w, h)
        cd = d - self.DOOR_T
        P, r = self.PLINTH, self.REV / 2
        door_top = h - (self.DRAWER_FRONT if drawer else 0.0) - r
        self._plinth(o, w, cd)
        mid = (P + door_top) / 2 - self.T / 2
        self._carcass(o, w, h, cd, P, [mid], cd - self.CAB_SHELF_SET)
        for i, (x0, x1, s) in enumerate(self._door_cols(w, n)):
            self._door(
                o,
                f"door{i}",
                x0,
                x1,
                P + r,
                door_top,
                s,
                cd,
                d,
                ("top", self.BAR_TOP_OFFSET),
                self.BASE_DOOR_DEG,
            )
        if drawer:
            self._drawer(o, "drawer0", w, h - self.DRAWER_FRONT + r, h - r, cd, d)

    def wall_cabinet(self, o, p):
        w, h, d = p["width"], p["height"], p["depth"]
        kind, n = self.wall_rules(w, h)
        cd = d - self.DOOR_T
        r = self.REV / 2
        self._carcass(o, w, h, cd, 0.0, [h / 2 - self.T / 2], cd - self.CAB_SHELF_SET)
        if kind == "flap":
            o.part("flap0", "flap", "front", (-w / 2 + r, w / 2 - r, cd, d, r, h - r))
            o.part(
                "flap0_handle",
                "handle",
                "handle",
                *self._bar(0.0, h - r - self.FLAP_BAR_OFFSET, d, False),
            )
            o.joint(
                "flap0_hinge",
                "revolute",
                ["flap0", "flap0_handle"],
                (-1.0, 0.0, 0.0),
                (0.0, cd, r),
                math.radians(self.FLAP_DEG),
            )
            return
        for i, (x0, x1, s) in enumerate(self._door_cols(w, n)):
            self._door(
                o,
                f"door{i}",
                x0,
                x1,
                r,
                h - r,
                s,
                cd,
                d,
                ("bottom", self.WALL_BAR_BOTTOM),
                self.WALL_DOOR_DEG,
            )

    def tall_cabinet(self, o, p):
        w, h, d = p["width"], p["height"], p["depth"]
        across, stacked = self.tall_rules(w, h)
        cd = d - self.DOOR_T
        P, r, t = self.PLINTH, self.REV / 2, self.T
        self._plinth(o, w, cd)
        shelves = [P + (h - P) * k / 4 - t / 2 for k in (1, 2, 3)]
        split = h - self.TALL_UPPER
        if stacked:
            shelves[2] = split - t / 2
        self._carcass(o, w, h, cd, P, shelves, cd - self.CAB_SHELF_SET)
        if stacked:
            rows = [
                (P + r, split - r, ("top", self.BAR_TOP_OFFSET)),
                (split + r, h - r, ("bottom", self.WALL_BAR_BOTTOM)),
            ]
        else:
            rows = [(P + r, h - r, ("fixed", self.BAR_FIXED_Z))]
        k = 0
        for z0, z1, bar in rows:
            for x0, x1, s in self._door_cols(w, across):
                self._door(
                    o,
                    f"door{k}",
                    x0,
                    x1,
                    z0,
                    z1,
                    s,
                    cd,
                    d,
                    bar,
                    self.TALL_DOOR_DEG,
                )
                k += 1

    def worktop(self, o, p):
        L, d, th = p["length"], p["depth"], p["thickness"]
        upstand, seam = self.worktop_rules(L, d)
        if seam:
            xs = -L / 2 + self.SEAM_FRAC * L
            o.part("worktop_a", "worktop", "top", (-L / 2, xs, 0, d, 0, th))
            o.part("worktop_b", "worktop", "top", (xs, L / 2, 0, d, 0, th))
        else:
            o.part("worktop", "worktop", "top", (-L / 2, L / 2, 0, d, 0, th))
        if upstand:
            o.part(
                "upstand",
                "upstand",
                "upstand",
                (-L / 2, L / 2, 0, self.UPSTAND_T, th, th + self.UPSTAND_H),
            )

    def table(self, o, p):
        L, wd, h = p["length"], p["width"], p["height"]
        legs, stretchers = self.table_rules(L)
        zt = h - self.TOP_T
        o.part("top", "top", "top", (-L / 2, L / 2, 0, wd, zt, h))
        if legs:
            a, s = self.LEG_INSET, self.LEG
            xs = [(-L / 2 + a, -L / 2 + a + s), (L / 2 - a - s, L / 2 - a)]
            ys = [(a, a + s), (wd - a - s, wd - a)]
            o.part(
                "legs",
                "leg",
                "frame",
                *[(x0, x1, y0, y1, 0.0, zt) for x0, x1 in xs for y0, y1 in ys],
            )
            if stretchers:
                bx = []
                for y0, y1 in ys:
                    yc = (y0 + y1) / 2
                    bx.append(
                        (
                            xs[0][1],
                            xs[1][0],
                            yc - self.STRETCHER_T / 2,
                            yc + self.STRETCHER_T / 2,
                            self.STRETCHER_Z,
                            self.STRETCHER_Z + self.STRETCHER_H,
                        )
                    )
                o.part("stretchers", "stretcher", "frame", *bx)
        else:
            c, f = self.PEDESTAL_COL / 2, self.PEDESTAL_FOOT / 2
            yc = wd / 2
            o.part(
                "pedestal",
                "pedestal",
                "frame",
                (-c, c, yc - c, yc + c, self.FOOT_T, zt),
                (-f, f, yc - f, yc + f, 0.0, self.FOOT_T),
            )

    def chair(self, o, p):
        sw, sh, bh = p["seat_width"], p["seat_height"], p["back_height"]
        n, stretcher = self.chair_rules(sw, sh)
        S, sd = self.CHAIR_LEG, self.SEAT_D
        zs = sh - self.SEAT_T
        o.part("seat", "seat", "seat", (-sw / 2, sw / 2, 0, sd, zs, sh))
        xs = [(-sw / 2, -sw / 2 + S), (sw / 2 - S, sw / 2)]
        ys = [(0.0, S), (sd - S, sd)]
        o.part(
            "legs",
            "leg",
            "frame",
            *[(x0, x1, y0, y1, 0.0, zs) for x0, x1 in xs for y0, y1 in ys],
        )
        top = sh + bh
        o.part(
            "back_posts",
            "back_post",
            "frame",
            *[(x0, x1, 0.0, S, sh, top) for x0, x1 in xs],
        )
        yc = S / 2
        rt = self.BACK_RAIL_T / 2
        lo0 = sh + self.LOW_RAIL_Z
        lo1 = lo0 + self.LOW_RAIL_H
        hi0 = top - self.BACK_RAIL_H
        o.part(
            "back_rails",
            "back_rail",
            "frame",
            (-sw / 2 + S, sw / 2 - S, yc - rt, yc + rt, hi0, top),
            (-sw / 2 + S, sw / 2 - S, yc - rt, yc + rt, lo0, lo1),
        )
        inner = sw - 2 * S
        g = (inner - n * self.SLAT_W) / (n + 1)
        st = self.SLAT_T / 2
        slats = []
        for i in range(n):
            x0 = -sw / 2 + S + g + i * (self.SLAT_W + g)
            slats.append((x0, x0 + self.SLAT_W, yc - st, yc + st, lo1, hi0))
        o.part("back_slats", "back_slat", "frame", *slats)
        if stretcher:
            z0, z1 = self.CH_STR_Z, self.CH_STR_Z + self.CH_STR_H
            ht = self.CH_STR_T / 2
            bx = []
            for x0, x1 in xs:
                xc = (x0 + x1) / 2
                bx.append((xc - ht, xc + ht, S, sd - S, z0, z1))
            ym = sd / 2
            xa = (xs[0][0] + xs[0][1]) / 2 + ht
            xb = (xs[1][0] + xs[1][1]) / 2 - ht
            bx.append((xa, xb, ym - ht, ym + ht, z0, z1))
            o.part("stretcher", "stretcher", "frame", *bx)

    def shelf_bookcase(self, o, p):
        w, h, d = p["width"], p["height"], p["depth"]
        n, divider = self.bookcase_rules(w, h)
        t, P = self.T, self.PLINTH
        self._plinth(o, w, d)
        self._carcass(o, w, h, d, P, [], d)
        y0, y1 = self.BACK_T, d - self.SHELF_SET
        x0, x1 = -w / 2 + t, w / 2 - t
        for k in range(1, n + 1):
            ztop = P + t + k * self.SHELF_PITCH
            if divider:
                bx = [
                    (x0, -t / 2, y0, y1, ztop - t, ztop),
                    (t / 2, x1, y0, y1, ztop - t, ztop),
                ]
            else:
                bx = [(x0, x1, y0, y1, ztop - t, ztop)]
            o.part(f"shelf{k - 1}", "shelf", "carcass", *bx)
        if divider:
            o.part(
                "divider", "divider", "carcass", (-t / 2, t / 2, y0, y1, P + t, h - t)
            )

    # ------------------------------------------------------------ entry

    def build(self, family: str, params: dict, materials: dict | None = None):
        if family not in FAMILIES:
            raise KeyError(f"unknown family {family!r}")
        m = dict(DEFAULT_MATERIALS[family])
        m.update(materials or {})
        o = _Out(m)
        getattr(self, family)(o, {k: float(params[k]) for k in FAMILIES[family]})
        return o.parts, o.joints


class PracticeMaker:
    """A different maker's bedside table: the worked example shipped to candidates."""

    T = 0.015
    FRONT_T = 0.020
    REV = 0.004
    LEG_H = 0.12
    LEG = 0.03
    LEG_INSET = 0.02
    KNOB = 0.028
    KNOB_PROUD = 0.026
    TRAVEL = 0.70  # drawer travel as a fraction of the depth

    def build(self, params: dict, materials: dict | None = None):
        m = dict(DEFAULT_MATERIALS["bedside_table"])
        m.update(materials or {})
        o = _Out(m)
        w, h, d = (float(params[k]) for k in ("width", "height", "depth"))
        t, r = self.T, self.REV / 2
        cd = d - self.FRONT_T
        a, s, lh = self.LEG_INSET, self.LEG, self.LEG_H
        xs = [(-w / 2 + a, -w / 2 + a + s), (w / 2 - a - s, w / 2 - a)]
        ys = [(a, a + s), (cd - a - s, cd - a)]
        o.part(
            "legs",
            "leg",
            "carcass",
            *[(x0, x1, y0, y1, 0, lh) for x0, x1 in xs for y0, y1 in ys],
        )
        o.part(
            "side_neg_x", "carcass_panel", "carcass", (-w / 2, -w / 2 + t, 0, cd, lh, h)
        )
        o.part(
            "side_pos_x", "carcass_panel", "carcass", (w / 2 - t, w / 2, 0, cd, lh, h)
        )
        o.part(
            "bottom_panel",
            "carcass_panel",
            "carcass",
            (-w / 2 + t, w / 2 - t, 0, cd, lh, lh + t),
        )
        o.part(
            "top_panel",
            "carcass_panel",
            "carcass",
            (-w / 2 + t, w / 2 - t, 0, cd, h - t, h),
        )
        o.part(
            "back",
            "back_panel",
            "carcass",
            (-w / 2 + t, w / 2 - t, 0, 0.006, lh + t, h - t),
        )
        zmid = (lh + h) / 2
        k = self.KNOB / 2
        for i, (z0, z1) in enumerate([(lh + r, zmid - r), (zmid + r, h - r)]):
            nm = f"drawer{i}"
            o.part(
                nm + "_front",
                "drawer_front",
                "front",
                (-w / 2 + r, w / 2 - r, cd, d, z0, z1),
            )
            zc = (z0 + z1) / 2
            o.part(
                nm + "_knob",
                "handle",
                "handle",
                (
                    -k,
                    k,
                    d + self.KNOB_PROUD - 0.014,
                    d + self.KNOB_PROUD,
                    zc - k,
                    zc + k,
                ),
                (-0.005, 0.005, d, d + self.KNOB_PROUD - 0.014, zc - 0.005, zc + 0.005),
            )
            bz0, bz1 = z0 + 0.012, z1 - 0.03
            ix0, ix1 = -w / 2 + t + 0.012, w / 2 - t - 0.012
            o.part(
                nm + "_box",
                "drawer_box",
                "box",
                (ix0, ix0 + 0.012, 0.04, cd, bz0, bz1),
                (ix1 - 0.012, ix1, 0.04, cd, bz0, bz1),
                (ix0 + 0.012, ix1 - 0.012, 0.04, 0.052, bz0, bz1),
                (ix0 + 0.012, ix1 - 0.012, 0.052, cd, bz0, bz0 + 0.008),
            )
            o.joint(
                nm + "_slide",
                "prismatic",
                [nm + "_front", nm + "_knob", nm + "_box"],
                (0.0, 1.0, 0.0),
                (0.0, cd, z0),
                self.TRAVEL * d,
            )
        return o.parts, o.joints


MAKER = Maker()
PRACTICE = PracticeMaker()
PRACTICE_PARAMS = {"width": 0.45, "height": 0.56, "depth": 0.40}


def build(family: str, params: dict, materials: dict | None = None, maker=None):
    """(parts, joints) for one unit of the maker (or of `maker`, e.g. the textbook)."""
    if family == "bedside_table":
        return PRACTICE.build(params, materials)
    return (maker or MAKER).build(family, params, materials)


# ---------------------------------------------------------------- adapter
# PRIVATE, author-only; never copied into environment/. Everything below turns
# the same parts into render.Box lists for the ray caster, so photos and the
# oracle twin share one geometry source. render and numpy are imported lazily,
# so the builders above need only the standard library. scripts/sync_common.py
# ships the builders above this marker and drops the rest.


def _rotation(axis, angle):
    import numpy as np

    a = np.asarray(axis, float)
    a = a / np.linalg.norm(a)
    K = np.array([[0, -a[2], a[1]], [a[2], 0, -a[0]], [-a[1], a[0], 0]])
    return np.eye(3) + math.sin(angle) * K + (1 - math.cos(angle)) * (K @ K)


def to_render_boxes(
    parts, joints=None, state=None, yaw=0.0, xyz=(0.0, 0.0, 0.0), cast=True
):
    """render.Box list for parts posed at `state` ({joint name: value}), placed by yaw/xyz."""
    import numpy as np
    import render

    boxes: dict[str, list] = {}
    for p in parts:
        boxes[p["name"]] = [
            render.aabb(
                b["min"][0],
                b["max"][0],
                b["min"][1],
                b["max"][1],
                b["min"][2],
                b["max"][2],
                p["material"],
                p["name"],
                cast,
            )
            for b in p["boxes"]
        ]
        if p["name"] == "worktop_b" and p["boxes"]:
            # a jointing strip over the seam: light on a dark top, dark on a light one
            b = p["boxes"][0]
            lum = sum(render.BASE.get(p["material"], (0.5, 0.5, 0.5))) / 3
            xs = b["min"][0]
            boxes[p["name"]].append(
                render.aabb(
                    xs - 0.002,
                    xs + 0.002,
                    b["min"][1] - 0.0008,
                    b["max"][1] + 0.0008,
                    b["min"][2],
                    b["max"][2] + 0.0008,
                    "brushed_steel" if lum < 0.45 else "black_metal",
                    p["name"],
                    cast,
                )
            )
    for j in joints or []:
        v = float((state or {}).get(j["name"], 0.0))
        if not v:
            continue
        kids = j.get("children") or [j["child"]]
        if j["type"] == "revolute":
            Rm = _rotation(j["axis"], v)
            piv = np.asarray(j["origin"], float)
            for k in kids:
                boxes[k] = [b.moved(Rm, piv) for b in boxes.get(k, [])]
        else:
            t = np.asarray(j["axis"], float)
            t = t / np.linalg.norm(t) * v
            for k in kids:
                boxes[k] = [b.shifted(t) for b in boxes.get(k, [])]
    flat = [b for bs in boxes.values() for b in bs]
    return render.place(flat, yaw, xyz)
