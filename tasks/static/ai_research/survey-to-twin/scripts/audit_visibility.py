"""Determinability audit of the survey media (author-only).

Usage: python scripts/audit_visibility.py

For every ledger fact the audit takes the parts that carry it on the showroom
units (or clips) that show it, samples points just inside each part box, and
casts rays from the true private cameras with render.trace. A point is seen
when the first surface on its ray belongs to its own part within 15 mm of it
and it lies 40 px inside the frame; a view sees a fact when two points are seen. A fact passes when two such views meet at 15 deg or more (one
view for a clip stop) and, in the best of them, the fact's tolerance spans at
least 2.5 px. Rule switches are audited on their two bracket units: both ends
of the switching dimension must be seen in two views, with 8 mm spanning
2.5 px. Every photo's check mat or card must be at least 80% (mat) or 95%
(card) visible, 4 px inside the frame, and so must each clip's mat on its
first frame and fully open; the table lists the visible fraction, the square
size and the inner corners seen. Two wide views must show two bounding-box
edges of 60 px or more along each of the three axes.

kitchen_tol_p() gives the scene parameter tolerances that make_truth.py
writes: max(8 mm, 3 x the mm per pixel of the closest kitchen photo that sees
both ends of that dimension), capped at 15 mm. When no one photo sees both
ends, the worse end's best photo counts with a 1.5x penalty (the dimension is
then chained through the room). An end is seen when a ray aimed
at its plane, inside the item's outline, first lands within 6 mm of that plane
on any surface (a worktop resting on a base shows the base's top). The back of
an item standing against a wall is the wall, which every photo shows.

The kitchen acceptance asks, for every item parameter, for one photo seeing
both ends with at least 3 px per tolerance; for every item, two photos that
each see half of its outer boxes (the boxes some photo sees at all); and one
photo that sees both ends of base_6's height. The kitchen mats are listed per
photo for information.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "common"))

import render
import scenes

MARGIN = 40.0
MIN_ANGLE = 15.0
MIN_SPAN = 2.5
RULE_TOL = 0.008
EDGE_PX = 60.0
SURFACE = 0.015
PLANE = 0.006
WALL_BACKED = (
    "base_cabinet",
    "wall_cabinet",
    "tall_cabinet",
    "worktop",
    "shelf_bookcase",
)
TOL_P = (0.008, 0.015)

CAB = ("base_cabinet", "wall_cabinet", "tall_cabinet")
FLOOR = ("base_cabinet", "tall_cabinet", "shelf_bookcase")

# ledger fact -> (tolerance in metres or radians-as-metres, families, part test)
FACTS = {
    "T": (0.002, CAB + ("shelf_bookcase",), lambda n: n.startswith("side_")),
    "DOOR_T": (0.003, CAB, lambda n: n[:4] in ("door", "flap") and "_" not in n),
    "PLINTH": (0.004, FLOOR, lambda n: n == "plinth"),
    "PLINTH_SET": (0.006, FLOOR, lambda n: n == "plinth"),
    "BAR_LEN": (0.006, CAB, lambda n: n.endswith("_handle")),
    "BAR_TOP_OFFSET": (0.008, ("base_cabinet",), lambda n: n == "door0_handle"),
    "WALL_BAR_BOTTOM": (0.008, ("wall_cabinet",), lambda n: n == "door0_handle"),
    "BAR_FIXED_Z": (0.008, ("tall_cabinet",), lambda n: n == "door0_handle"),
    "FLAP_BAR_OFFSET": (0.008, ("wall_cabinet",), lambda n: n == "flap0_handle"),
    "BAR_EDGE": (0.006, CAB, lambda n: n.endswith("_handle")),
    "DRAWER_FRONT": (0.005, ("base_cabinet",), lambda n: n == "drawer0_front"),
    "TALL_UPPER": (
        0.005,
        ("tall_cabinet",),
        lambda n: n.startswith("door") and "_" not in n,
    ),
    "UPSTAND_H": (0.004, ("worktop",), lambda n: n == "upstand"),
    "SEAM_FRAC": (0.010, ("worktop",), lambda n: n.startswith("worktop")),
    "TOP_T": (0.003, ("table",), lambda n: n == "top"),
    "LEG": (0.004, ("table",), lambda n: n == "legs"),
    "LEG_INSET": (0.006, ("table",), lambda n: n == "legs"),
    "PEDESTAL_COL": (0.004, ("table",), lambda n: n == "pedestal"),
    "STRETCHER_Z": (0.006, ("table",), lambda n: n == "stretchers"),
    "SEAT_D": (0.006, ("chair",), lambda n: n == "seat"),
    "SLAT_W": (0.004, ("chair",), lambda n: n == "back_slats"),
    "SHELF_PITCH": (0.005, ("shelf_bookcase",), lambda n: n.startswith("shelf")),
}
# units whose layout carries the fact (default: every unit of the families)
FACT_UNITS = {
    "BAR_FIXED_Z": ("T1", "T4"),
    "FLAP_BAR_OFFSET": ("W3",),
    "TALL_UPPER": ("T2", "T3"),
    "SEAM_FRAC": ("K2", "K3"),
    "STRETCHER_Z": ("D4",),
}
# clip stops: ledger fact -> (clip id, part) ; tolerance as the run-out of the front edge
# an angle tolerance is read as the run-out of the front's free edge (2.5 deg
# times its lever, the front's middle dimension); RUNNER_EXT as 10 mm of travel
CLIP_FACTS = {
    "BASE_DOOR_DEG": ("base_door_drawer", "door0", None),
    "RUNNER_EXT": ("base_drawer_shallow", "drawer0_front", 0.010),
    "WALL_DOOR_DEG": ("wall_door", "door0", None),
    "FLAP_DEG": ("wall_flap", "flap0", None),
    "TALL_DOOR_DEG": ("tall_door", "door0", None),
}
DEG_TOL = math.radians(2.5)
AXIS = {
    "width": 0,
    "length": 0,
    "seat_width": 0,
    "depth": 1,
    "height": 2,
    "thickness": 2,
    "seat_height": 2,
    "back_height": 2,
}


def inner_points(b: render.Box, inset=0.003) -> np.ndarray:
    """The 8 corners of a box pulled a few mm inside it."""
    m = np.minimum(inset, 0.3 * b.h)
    s = np.array([[x, y, z] for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)], float)
    return b.c[None, :] + (s * (b.h - m)[None, :]) @ b.R.T


def seen(cam, boxes, packed, pts, want) -> tuple[np.ndarray, np.ndarray]:
    """Mask of points seen first on a box accepted by `want`, and their depths."""
    pts = np.asarray(pts, float)
    uv, z = cam.project(pts)
    inside = (
        (z > 0.05)
        & (uv[:, 0] >= MARGIN)
        & (uv[:, 0] <= cam.width - MARGIN)
        & (uv[:, 1] >= MARGIN)
        & (uv[:, 1] <= cam.height - MARGIN)
    )
    d = pts - cam.pos[None, :]
    dist = np.linalg.norm(d, axis=1)
    t, ids, _, _ = render.trace(cam.pos, d / dist[:, None], *packed)
    # the first surface hit must belong to the part and lie just in front of the point
    hit = np.array([i >= 0 and want(boxes[i]) for i in ids], bool) & (
        t >= dist - SURFACE
    )
    return inside & hit, z


def _angle(c1, p1, c2, p2) -> float:
    a = p1 - c1.pos
    b = p2 - c2.pos
    cos = float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b)))
    return math.degrees(math.acos(max(-1.0, min(1.0, cos))))


def _best(views, tol, need):
    """(passes, n views, angle, span px) from [(cam, centre, depth)] views."""
    if not views:
        return False, 0, 0.0, 0.0
    span = max(tol * c.focal_px() / z for c, _, z in views)
    ang = 0.0
    for i in range(len(views)):
        for j in range(i + 1, len(views)):
            ang = max(ang, _angle(views[i][0], views[i][1], views[j][0], views[j][1]))
    ok = span >= MIN_SPAN and (need == 1 or ang >= MIN_ANGLE)
    return ok and len(views) >= need, len(views), ang, span


# ---------------------------------------------------------------- showroom


def unit_views():
    """{code: [(view, cam, scene boxes, packed)]} with the camera rng of make_media."""
    out = {}
    for k, u in enumerate(scenes.UNITS):
        rng = np.random.default_rng([scenes.SEED_V2, 100 + k])
        rows = []
        for view, cam, target in scenes.unit_photos(u, rng):
            boxes = scenes.showroom_scene(u, None, target)
            rows.append((view, cam, boxes, render._pack(boxes), target))
        out[u["code"]] = rows
    return out


def _ends(boxes, own, pose, axis, lo_hi=None):
    """Inner points of the item's boxes at the two ends of one local axis."""
    xyz, yaw = pose
    Rinv = render.rot_z(-yaw)
    pts, loc = [], []
    for b in boxes:
        if not own(b):
            continue
        p = inner_points(b)
        pts.append(p)
        loc.append((p - np.asarray(xyz, float)[None, :]) @ Rinv.T)
    P = np.concatenate(pts)
    L = np.concatenate(loc)
    a = L[:, axis]
    lo, hi = (a.min(), a.max()) if lo_hi is None else lo_hi
    return P[np.abs(a - lo) < 0.006], P[np.abs(a - hi) < 0.006]


def dim_views(rows, own, pose, axis, lo_hi=None):
    """[(cam, centre, depth)] for views seeing both ends of a dimension."""
    out = []
    for _, cam, boxes, packed, *_ in rows:
        e0, e1 = _ends(boxes, own, pose, axis, lo_hi)
        m0, z0 = seen(cam, boxes, packed, e0, own)
        m1, z1 = seen(cam, boxes, packed, e1, own)
        if m0.any() and m1.any():
            pts = np.concatenate([e0[m0], e1[m1]])
            out.append(
                (cam, pts.mean(0), float(np.concatenate([z0[m0], z1[m1]]).mean()))
            )
    return out


def audit_facts(views):
    rows = []
    for fact, (tol, fams, test) in FACTS.items():
        best = (False, 0, 0.0, 0.0)
        where = ""
        for u in scenes.UNITS:
            if u["family"] not in fams:
                continue
            if fact in FACT_UNITS and u["code"] not in FACT_UNITS[fact]:
                continue
            names = {b.part for b in scenes.unit_boxes(u) if test(b.part)}
            if not names:
                continue
            got = []
            for _, cam, boxes, packed, _ in views[u["code"]]:
                pts = np.concatenate(
                    [inner_points(b) for b in boxes if b.part in names]
                )
                m, z = seen(
                    cam, boxes, packed, pts, lambda b, names=names: b.part in names
                )
                if m.sum() >= 2:
                    got.append((cam, pts[m].mean(0), float(z[m].mean())))
            r = _best(got, tol, 2)
            if (r[0], r[3]) > (best[0], best[3]):
                best, where = r, u["code"]
        rows.append((fact, where, *best))
    return rows


def audit_clips():
    rows = []
    for fact, (cid, part, tol) in CLIP_FACTS.items():
        spec = next(c for c in scenes.CLIPS if c["id"] == cid)
        u = scenes.unit_by_code(spec["unit"])
        boxes = scenes.showroom_scene(
            u, scenes.clip_open_state(spec), scenes.clip_target(spec)
        )
        cam = scenes.clip_camera(spec)
        own = [b for b in boxes if b.part == part]
        if tol is None:
            tol = DEG_TOL * float(sorted(2 * own[0].h)[1])
        pts = np.concatenate([inner_points(b) for b in own])
        m, z = seen(
            cam, boxes, render._pack(boxes), pts, lambda b, part=part: b.part == part
        )
        got = [(cam, pts[m].mean(0), float(z[m].mean()))] if m.sum() >= 2 else []
        rows.append((fact, cid, *_best(got, tol, 1)))
    return rows


def audit_rules(views):
    rows = []
    br = scenes.brackets()
    for fam, rule, param, _, _ in scenes.RULES:
        lo, hi, _ = br[f"{fam}.{rule}"]
        for val in (lo, hi):
            u = next(
                v
                for v in scenes.UNITS
                if v["family"] == fam and v["params"][param] == val
            )
            names = {b.part for b in scenes.unit_boxes(u)}
            own = lambda b, names=names: b.part in names
            lo_hi = None
            if fam == "chair" and param == "seat_height":
                lo_hi = (0.0, val)
            got = dim_views(
                views[u["code"]], own, scenes.unit_pose(u), AXIS[param], lo_hi
            )
            rows.append((f"{fam}.{rule}", u["code"], *_best(got, RULE_TOL, 2)))
    return rows


def inner_corners(cam, packed, tb) -> int:
    """Inner corners of a printed target's squares seen from cam."""
    c = render.CALIBS[tb.mat]
    nx, ny, sq = c["n"][0], c["n"][1], c["sq"]
    gx = (np.arange(1, nx) - nx / 2) * sq
    gy = (np.arange(1, ny) - ny / 2) * sq
    loc = np.array([[a, b, tb.h[2]] for a in gx for b in gy])
    pts = tb.c[None, :] + loc @ tb.R.T
    if (cam.pos - tb.c) @ tb.R[:, 2] < 0:
        return 0
    uv, z = cam.project(pts)
    m = scenes.VIS_MARGIN
    inside = (
        (z > 0.05)
        & (uv[:, 0] >= m)
        & (uv[:, 0] <= cam.width - m)
        & (uv[:, 1] >= m)
        & (uv[:, 1] <= cam.height - m)
    )
    d = pts - cam.pos[None, :]
    dist = np.linalg.norm(d, axis=1)
    t, _, _, _ = render.trace(cam.pos, d / dist[:, None], *packed)
    return int((inside & (t >= dist - 0.002)).sum())


def _target_row(cam, boxes, packed, tb):
    frac, sq = scenes.target_visibility(cam, boxes, tb)
    need = scenes.VIS_CARD if tb.mat == scenes.CARD else scenes.VIS_MAT
    return tb.mat, frac, sq, inner_corners(cam, packed, tb), frac >= need


def audit_targets(views):
    """(where, view, target, fraction, square px, inner corners, ok) per photo
    and per clip (first frame and fully open)."""
    rows = []
    for code, vs in views.items():
        for view, cam, boxes, packed, target in vs:
            if target is None:
                rows.append((code, view, "-", 0.0, 0.0, 0, False))
                continue
            tb = scenes.target_boxes(target)[0]
            rows.append((code, view, *_target_row(cam, boxes, packed, tb)))
    for spec in scenes.CLIPS:
        u = scenes.unit_by_code(spec["unit"])
        cam = scenes.clip_camera(spec)
        t = scenes.clip_target(spec)
        for tag, state in (("frame0", None), ("open", scenes.clip_open_state(spec))):
            boxes = scenes.showroom_scene(u, state, t)
            tb = scenes.target_boxes(t)[0]
            rows.append(
                (spec["id"], tag, *_target_row(cam, boxes, render._pack(boxes), tb))
            )
    return rows


def kitchen_targets():
    """(photo, mat, fraction, square px, inner corners, ok) for every kitchen mat."""
    boxes = scenes.kitchen_scene()
    packed = render._pack(boxes)
    cams = scenes.kitchen_cams(np.random.default_rng([scenes.SEED_V2, 7]))
    mats = [b for b in boxes if b.part == "target"]
    rows = []
    for i, cam in enumerate(cams):
        for tb in mats:
            name, frac, sq, n, ok = _target_row(cam, boxes, packed, tb)
            rows.append((f"IMG_{4410 + 3 * i:04d}", name, frac, sq, n, ok and sq >= 11))
    return rows


def audit_edges(views):
    """Wide views whose unit bbox shows two edges over EDGE_PX along each axis."""
    rows = []
    for code, vs in views.items():
        u = scenes.unit_by_code(code)
        x0, x1, y0, y1, z0, z1 = scenes.unit_extent(u)
        ok = 0
        for view, cam, *_ in vs:
            if not view.startswith("v"):
                continue
            good = 0
            for ax in range(3):
                lens = []
                for a in (0, 1):
                    for b in (0, 1):
                        p = [[x0, y0, z0], [x1, y1, z1]]
                        q0 = [0.0, 0.0, 0.0]
                        q1 = [0.0, 0.0, 0.0]
                        others = [i for i in range(3) if i != ax]
                        for q in (q0, q1):
                            q[others[0]] = p[a][others[0]]
                            q[others[1]] = p[b][others[1]]
                        q0[ax], q1[ax] = p[0][ax], p[1][ax]
                        uv, z = cam.project(np.array([q0, q1]))
                        if (z > 0).all():
                            lens.append(float(np.linalg.norm(uv[0] - uv[1])))
                good += sum(v >= EDGE_PX for v in lens) >= 2
            ok += good == 3
        rows.append((code, ok))
    return rows


# ---------------------------------------------------------------- kitchen


def _plane_hits(cam, packed, xyz, R, axis, end, lo, hi):
    """World points on one end plane (outline grown by 80 mm) whose ray lands on it."""
    o = [i for i in range(3) if i != axis]
    g = np.linspace(0.0, 1.0, 25)
    grid = np.array([[u, v] for u in g for v in g])
    L = np.zeros((len(grid), 3))
    L[:, axis] = end
    for c, i in enumerate(o):
        L[:, i] = lo[i] - 0.08 + grid[:, c] * (hi[i] - lo[i] + 0.16)
    W = xyz[None, :] + L @ R.T
    uv, z = cam.project(W)
    inside = (
        (z > 0.05)
        & (uv[:, 0] >= MARGIN)
        & (uv[:, 0] <= cam.width - MARGIN)
        & (uv[:, 1] >= MARGIN)
        & (uv[:, 1] <= cam.height - MARGIN)
    )
    d = W - cam.pos[None, :]
    dn = d / np.linalg.norm(d, axis=1)[:, None]
    t, ids, _, _ = render.trace(cam.pos, dn, *packed)
    t = np.where(np.isfinite(t), t, 0.0)
    hl = (cam.pos[None, :] + dn * t[:, None] - xyz[None, :]) @ R
    m = inside & (ids >= 0) & (np.abs(hl[:, axis] - end) <= PLANE)
    return W[m], z[m]


def plane_views(rows, own_boxes, pose, axis, lo_hi=None, wall_backed=False):
    """Views that see both end planes of a dimension, and each end's best view.

    Returns ([(cam, centre, depth)] for views seeing both ends, [m per px of
    the closest view seeing end 0, same for end 1]). An end counts as seen
    through the item's own corner points at that end, or through any surface
    lying in the end plane near the item's outline.
    """
    xyz = np.asarray(pose[0], float)
    R = render.rot_z(pose[1])
    loc = (np.concatenate([b.corners() for b in own_boxes]) - xyz[None, :]) @ R
    lo, hi = loc.min(0), loc.max(0)
    a0, a1 = (lo[axis], hi[axis]) if lo_hi is None else lo_hi
    names = {id(b) for b in own_boxes}
    own = lambda b: id(b) in names
    ends = _ends(own_boxes, lambda b: True, pose, axis, (a0, a1))
    out = []
    best = [0.0 if wall_backed and axis == 1 else math.inf, math.inf]
    for _, cam, boxes, packed in rows:
        cen, dep, ok = [], [], True
        for k, end in enumerate((a0, a1)):
            if wall_backed and axis == 1 and k == 0:
                continue
            P, Z = _plane_hits(cam, packed, xyz, R, axis, end, lo, hi)
            if len(ends[k]):
                m, z = seen(cam, boxes, packed, ends[k], own)
                P = np.concatenate([P, ends[k][m]])
                Z = np.concatenate([Z, z[m]])
            if not len(P):
                ok = False
                continue
            cen.append(P.mean(0))
            dep.append(float(Z.mean()))
            best[k] = min(best[k], dep[-1] / cam.focal_px())
        if ok and cen:
            out.append((cam, np.mean(cen, axis=0), float(np.mean(dep))))
    return out, best


def kitchen_tol_p() -> dict:
    """{item id: {param: tolerance}} from the kitchen photos."""
    boxes = scenes.kitchen_scene()
    packed = render._pack(boxes)
    rng = np.random.default_rng([scenes.SEED_V2, 7])
    cams = scenes.kitchen_cams(rng)
    rows = [(None, c, boxes, packed) for c in cams]
    out = {}
    for it in scenes.kitchen_items():
        pre = it["id"] + ":"
        mine = [b for b in boxes if b.part.startswith(pre)]
        pose = (it["pose"]["xyz"], it["pose"]["yaw"])
        tol = {}
        for k, v in it["params"].items():
            lo_hi = None
            if it["family"] == "chair" and k == "seat_height":
                lo_hi = (0.0, v)
            if it["family"] == "chair" and k == "back_height":
                sh = it["params"]["seat_height"]
                lo_hi = (sh, sh + v)
            wb = it["family"] in WALL_BACKED
            got, best = plane_views(rows, mine, pose, AXIS[k], lo_hi, wb)
            if got:
                mpp = min(z / c.focal_px() for c, _, z in got)
            else:
                # the two ends in different photos: chained through the room
                mpp = 1.5 * max(best)
            if not math.isfinite(mpp):
                tol[k] = None
                continue
            # rounded up to 0.1 mm, so the 3 px floor survives the rounding
            tol[k] = math.ceil(round(float(np.clip(3 * mpp, *TOL_P)) * 1e4, 6)) / 1e4
        out[it["id"]] = tol
    return out


def kitchen_accept(tol) -> list[str]:
    """Problems against the kitchen acceptance (see the module docstring)."""
    boxes = scenes.kitchen_scene()
    packed = render._pack(boxes)
    cams = scenes.kitchen_cams(np.random.default_rng([scenes.SEED_V2, 7]))
    rows = [(None, c, boxes, packed) for c in cams]
    problems = []
    print("kitchen item    param          views  best_px_per_tol")
    for it in scenes.kitchen_items():
        pre = it["id"] + ":"
        mine = [b for b in boxes if b.part.startswith(pre)]
        pose = (it["pose"]["xyz"], it["pose"]["yaw"])
        for k, v in it["params"].items():
            lo_hi = None
            if it["family"] == "chair" and k == "seat_height":
                lo_hi = (0.0, v)
            if it["family"] == "chair" and k == "back_height":
                sh = it["params"]["seat_height"]
                lo_hi = (sh, sh + v)
            wb = it["family"] in WALL_BACKED
            got, _ = plane_views(rows, mine, pose, AXIS[k], lo_hi, wb)
            t = tol[it["id"]][k]
            px = max((t * c.focal_px() / z for c, _, z in got), default=0.0)
            print(f"{it['id']:16s}{k:14s}{len(got):6d}{px:9.2f}")
            if t is None or px < 3.0 - 1e-6:
                problems.append(
                    f"kitchen {it['id']}.{k}: best single view {px:.2f} px per tol_p"
                )
        # boxes no photo can see (inside a carcass, behind a door) do not count
        hits = np.array(
            [
                [
                    bool(
                        seen(
                            cam, boxes, packed, inner_points(b), lambda x, b=b: x is b
                        )[0].any()
                    )
                    for b in mine
                ]
                for cam in cams
            ]
        )
        outer = hits.any(0)
        n = int((hits[:, outer].sum(1) >= 0.5 * outer.sum()).sum())
        if n < 2:
            problems.append(f"kitchen {it['id']}: {n} photos see half of its boxes")
    b6 = next(i for i in scenes.kitchen_items() if i["id"] == "base_6")
    mine = [b for b in boxes if b.part.startswith("base_6:")]
    got, _ = plane_views(
        rows, mine, (b6["pose"]["xyz"], b6["pose"]["yaw"]), AXIS["height"], None, True
    )
    if not got:
        problems.append("kitchen base_6.height: no photo sees both ends")
    return problems


def main() -> int:
    views = unit_views()
    problems = []
    print("fact            unit  ok  views  angle   span_px")
    for fact, where, ok, n, ang, span in audit_facts(views) + audit_clips():
        print(f"{fact:16s}{where:6s}{int(ok):3d}{n:6d}{ang:8.1f}{span:9.2f}")
        if not ok:
            problems.append(f"{fact}: {n} views, {ang:.1f} deg, {span:.2f} px")
    for rule, code, ok, n, ang, span in audit_rules(views):
        print(f"{rule:30s}{code:4s}{int(ok):3d}{n:4d}{ang:7.1f}{span:7.2f}")
        if not ok:
            problems.append(
                f"{rule} on {code}: {n} views, {ang:.1f} deg, {span:.2f} px"
            )
    print("where                 view    target            frac   sq_px  corners")
    for where, view, name, frac, sq, n, ok in audit_targets(views):
        print(f"{where:22s}{view:8s}{name:18s}{frac:5.2f}{sq:8.1f}{n:8d}")
        if not ok:
            problems.append(f"{where} {view}: {name} {frac:.2f} visible")
    print("kitchen photo  mat                frac   sq_px  corners")
    for photo, name, frac, sq, n, ok in kitchen_targets():
        if frac > 0:
            print(
                f"{photo:15s}{name:18s}{frac:5.2f}{sq:8.1f}{n:8d}{'' if ok else '  partial'}"
            )
    for code, n in audit_edges(views):
        if n < 2:
            problems.append(f"{code}: {n} wide views with long edges on all axes")
    tol = kitchen_tol_p()
    for iid, t in tol.items():
        for k, v in t.items():
            if v is None:
                problems.append(f"kitchen {iid}.{k}: no photo sees both ends")
    print("kitchen tol_p:", {i: t for i, t in tol.items()})
    problems += kitchen_accept(tol)
    for p in problems:
        print("FAIL", p)
    print("audit", "failed" if problems else "passed")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
