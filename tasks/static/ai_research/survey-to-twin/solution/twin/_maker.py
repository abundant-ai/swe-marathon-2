"""Family construction template: structure here, every number in _params.json.

Seven families from INTERFACE.md. `build(family, params)` returns (parts,
joints) as JSON-ready lists in the family-local frame:

    origin at the bottom-back-centre of the unit, +Y out of the front,
    +Z up, +X towards the unit's own right (right-handed, so +X is on the
    left of a person standing in front of the unit and facing it).

Every part is {"name", "type", "material", "boxes": [{"min", "max"}]} with
axis-aligned boxes at joint value 0. Every joint is {"name", "type",
"child", "children", "axis", "origin", "lower", "upper"} in radians or
metres.

This file holds only the grammar: which parts a family has, how they are
named and framed, which joints move them and which layout switch picks
between which outcomes. Sizes, opening limits, switch drivers and thresholds,
the single-door hinge side and the bookcase shelf rule are read from
_params.json next to this file, which infer.install writes from the survey
measurements. Standard library only.
"""

from __future__ import annotations

import json
import math
import os

FAMILIES = {
    "base_cabinet": ("width", "height", "depth"),
    "wall_cabinet": ("width", "height", "depth"),
    "tall_cabinet": ("width", "height", "depth"),
    "worktop": ("length", "depth", "thickness"),
    "table": ("length", "width", "height"),
    "chair": ("seat_width", "seat_height", "back_height"),
    "shelf_bookcase": ("width", "height", "depth"),
}

# material slots per family; the names are the finishes listed in INTERFACE.md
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
}

_PARAMS_FILE = os.path.join(os.path.dirname(__file__), "_params.json")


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


class Template:
    """The family grammar; constants are attributes loaded from _params.json."""

    def __init__(self, params: dict):
        self.rules = params["rules"]
        self.hinge_sign = int(params["hinge"]["sign"])
        self.shelf_k = int(params["bookcase"]["k"])
        for name, value in params["constants"].items():
            setattr(self, name, float(value))

    # ------------------------------------------------------------ rules

    def switch(self, family: str, key: str, p: dict):
        """The outcome of one layout switch for the parameters p."""
        r = self.rules[f"{family}.{key}"]
        keys = FAMILIES[family]
        drv = r["driver"]
        if drv == "area":
            x = p[keys[0]] * p[keys[1]]
        elif drv == "aspect":
            x = p[keys[1]] / p[keys[0]]
        else:
            x = p[drv]
        if r["threshold"] is None:
            return r["below"]
        return r["above"] if x >= r["threshold"] else r["below"]

    def bookcase_shelves(self, h):
        n = math.floor((h - 2 * self.T - self.PLINTH) / self.SHELF_PITCH) - self.shelf_k
        return max(1, n)

    # ------------------------------------------------------------ pieces

    def _bar(self, cx, cz, y_face, vertical):
        """Bar handle on a front whose face is at y_face: bar plus two posts."""
        b = self.BAR_SECTION
        s = b / 2
        y1 = y_face + self.BAR_STANDOFF
        y0 = y1 - b
        L = self.BAR_LEN
        p = s / 2  # posts: half the bar section, one and a half sections in
        if vertical:
            out = [(cx - s, cx + s, y0, y1, cz - L / 2, cz + L / 2)]
            for zz in (cz - L / 2 + 1.5 * b, cz + L / 2 - 1.5 * b):
                out.append((cx - p, cx + p, y_face, y0, zz - p, zz + p))
        else:
            out = [(cx - L / 2, cx + L / 2, y0, y1, cz - s, cz + s)]
            for xx in (cx - L / 2 + 1.5 * b, cx + L / 2 - 1.5 * b):
                out.append((xx - p, xx + p, y_face, y0, cz - p, cz + p))
        return out

    def _door_cols(self, w, n):
        """(x0, x1, s) per door column; s = -1 hinges on the -X edge, +1 on +X."""
        r = self.REV / 2
        if n == 1:
            return [(-w / 2 + r, w / 2 - r, self.hinge_sign)]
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
        # box: sides, back and bottom of back-panel stock, one panel clear of
        # the carcass sides, the front's height less a panel top and bottom
        k = 2 * self.BACK_T
        bz0, bz1 = z0 + t, z1 - t
        ix0, ix1 = -w / 2 + t + r + k, w / 2 - t - r - k
        y0 = self.BACK_T + t
        o.part(
            name + "_box",
            "drawer_box",
            "box",
            (ix0, ix0 + k, y0, cd, bz0, bz1),
            (ix1 - k, ix1, y0, cd, bz0, bz1),
            (ix0 + k, ix1 - k, y0, y0 + k, bz0, bz1),
            (ix0 + k, ix1 - k, y0 + k, cd, bz0, bz0 + self.BACK_T),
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
        n = int(self.switch("base_cabinet", "doors_across", p))
        drawer = bool(self.switch("base_cabinet", "drawer", p))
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
        flap = bool(self.switch("wall_cabinet", "flap", p))
        cd = d - self.DOOR_T
        r = self.REV / 2
        self._carcass(o, w, h, cd, 0.0, [h / 2 - self.T / 2], cd - self.CAB_SHELF_SET)
        if flap:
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
        n = int(self.switch("wall_cabinet", "doors_across", p))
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
        across = int(self.switch("tall_cabinet", "doors_across", p))
        stacked = bool(self.switch("tall_cabinet", "stacked", p))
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
        upstand = bool(self.switch("worktop", "upstand", p))
        seam = bool(self.switch("worktop", "seam", p))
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
        legs = self.switch("table", "base", p) == "legs"
        stretchers = legs and bool(self.switch("table", "stretchers", p))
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
        n = int(self.switch("chair", "slat_count", p))
        stretcher = bool(self.switch("chair", "stretcher", p))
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
        n = self.bookcase_shelves(h)
        divider = bool(self.switch("shelf_bookcase", "divider", p))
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


_TEMPLATE: Template | None = None


def template() -> Template:
    global _TEMPLATE
    if _TEMPLATE is None:
        with open(_PARAMS_FILE) as fh:
            _TEMPLATE = Template(json.load(fh))
    return _TEMPLATE


def build(family: str, params: dict, materials: dict | None = None):
    """(parts, joints) for one unit of `family`."""
    return template().build(family, params, materials)
