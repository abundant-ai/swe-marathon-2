"""Information audit of the survey (author-only).

Usage: python scripts/audit_information.py [--out DIR]

For every scored fact in tests/truth.json this lists the survey files that
show it, how many pixels its tolerance spans in the best of them, how many
independent views show it, and a verdict:

  visible         seen, and the tolerance spans 2 px or more in the best view
  weak            seen, but the tolerance spans under 2 px in every view
  not visible     no view shows the feature that carries the fact

Blocks:
  C   the 27 ledger constants (22 from the unit photos, 5 opening limits from
      the clip hold frames), the 13 rule switches on both bracket units, and
      the hinge side
  U   signature fields that no ledger fact tags (structure checks), with the
      hidden maker value they depend on
  J   the joints in each clip: opening limit at its tolerance and hinge line
  S   the 20 kitchen items: each parameter at its tol_p, and the pose (xy,
      yaw, z), plus the datum cross and the wall-B angle the poses rest on

Seeing a feature uses audit_visibility.seen (true private cameras, 40 px
margin, the first surface on the ray within 15 mm of the point). A view
counts when it sees two points of the feature. Two spans are reported:
"range" is tol * focal / depth as in audit_visibility, and "axis" projects a
step of the tolerance along the axis the fact is measured on, so it drops
when that axis runs towards the camera. The verdict uses the axis span where
the fact has an axis and the range span otherwise. For a clip limit the axis
span is the largest image motion between the open stop and the stop less its
tolerance, taken over a 15 x 15 grid of points on each face of the front and
kept only where the clip camera sees the point at the stop (the note also
gives the 90th percentile).
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "common"))
sys.path.insert(0, str(ROOT / "scripts"))

import audit_visibility as av
import make_media
import maker
import render
import scenes

WEAK_PX = 2.0
SURVEY = ROOT / "environment" / "resources" / "survey"
MK = maker.MAKER
LOCAL = {"x": 0, "y": 1, "z": 2}
CAB = av.CAB

# fact -> measurement axis in the unit frame ("long" = the part's long axis)
FACT_AXIS = {
    "T": "x",
    "DOOR_T": "y",
    "PLINTH": "z",
    "PLINTH_SET": "y",
    "BAR_LEN": "long",
    "BAR_TOP_OFFSET": "z",
    "WALL_BAR_BOTTOM": "z",
    "BAR_FIXED_Z": "z",
    "FLAP_BAR_OFFSET": "z",
    "BAR_EDGE": "x",
    "DRAWER_FRONT": "z",
    "TALL_UPPER": "z",
    "UPSTAND_H": "z",
    "SEAM_FRAC": "x",
    "TOP_T": "z",
    "LEG": "x",
    "LEG_INSET": "x",
    "PEDESTAL_COL": "x",
    "STRETCHER_Z": "z",
    "SEAT_D": "y",
    "SLAT_W": "x",
    "SHELF_PITCH": "z",
}

# untagged signature fields: (family, field, what it rests on, tolerance,
# families, units or None, part test, axis, where: "photos" or "clips")
_top_shelf = {"S1": "shelf3", "S2": "shelf3"}
STRUCT = [
    (
        "cabinets",
        "bbox (front)",
        f"BAR_STANDOFF {MK.BAR_STANDOFF}",
        0.006,
        CAB,
        None,
        lambda n: n.endswith("_handle"),
        "y",
        "photos",
    ),
    (
        "cabinets",
        "fronts (rects)",
        f"REV {MK.REV} reveal, under the 5 mm tol",
        0.005,
        CAB,
        None,
        lambda n: (
            n[:4] in ("door", "flap", "draw")
            and "_" not in n.replace("drawer0_front", "d")
        ),
        "x",
        "photos",
    ),
    (
        "cabinets",
        "back_panel",
        "presence; start within 30 mm of the back",
        0.030,
        CAB,
        None,
        lambda n: n == "back",
        "y",
        "clips",
    ),
    (
        "base",
        "drawer_boxes",
        "presence; depth >= half the carcass",
        None,
        ("base_cabinet",),
        None,
        lambda n: n.endswith("_box"),
        "y",
        "clips",
    ),
    (
        "worktop",
        "upstand_t",
        f"UPSTAND_T {MK.UPSTAND_T}",
        0.004,
        ("worktop",),
        None,
        lambda n: n == "upstand",
        "y",
        "photos",
    ),
    (
        "worktop",
        "upstand_place",
        "ends, back face, seat on the top",
        0.006,
        ("worktop",),
        None,
        lambda n: n == "upstand",
        "x",
        "photos",
    ),
    (
        "table",
        "leg_count",
        f"one leg section ({MK.LEG})",
        MK.LEG,
        ("table",),
        None,
        lambda n: n == "legs",
        "x",
        "photos",
    ),
    (
        "table",
        "pedestal_foot",
        f"foot >= 1.5 x column ({MK.PEDESTAL_FOOT} vs {1.5 * MK.PEDESTAL_COL:.3f})",
        MK.PEDESTAL_FOOT - 1.5 * MK.PEDESTAL_COL,
        ("table",),
        None,
        lambda n: n == "pedestal",
        "x",
        "photos",
    ),
    (
        "table",
        "stretcher_span",
        f"ends inside the legs ({MK.LEG})",
        MK.LEG,
        ("table",),
        None,
        lambda n: n == "stretchers",
        "x",
        "photos",
    ),
    (
        "chair",
        "leg_count",
        f"one leg section ({MK.CHAIR_LEG})",
        MK.CHAIR_LEG,
        ("chair",),
        None,
        lambda n: n == "legs",
        "x",
        "photos",
    ),
    (
        "chair",
        "leg_section",
        f"CHAIR_LEG {MK.CHAIR_LEG}",
        0.004,
        ("chair",),
        None,
        lambda n: n == "legs",
        "x",
        "photos",
    ),
    (
        "chair",
        "leg_footprint",
        "legs flush with the seat (SEAT_D)",
        0.006,
        ("chair",),
        None,
        lambda n: n == "legs",
        "y",
        "photos",
    ),
    (
        "chair",
        "back_post_count",
        "two posts",
        MK.CHAIR_LEG,
        ("chair",),
        None,
        lambda n: n == "back_posts",
        "x",
        "photos",
    ),
    (
        "chair",
        "back_post_top",
        "seat_height + back_height",
        0.006,
        ("chair",),
        None,
        lambda n: n == "back_posts",
        "z",
        "photos",
    ),
    (
        "chair",
        "back_post_base",
        f"starts in the seat (SEAT_T {MK.SEAT_T} +/- 6 mm)",
        MK.SEAT_T + 0.012,
        ("chair",),
        None,
        lambda n: n == "seat",
        "z",
        "photos",
    ),
    (
        "chair",
        "back_rail_span",
        f"LOW_RAIL_Z {MK.LOW_RAIL_Z}",
        0.006,
        ("chair",),
        None,
        lambda n: n == "back_rails",
        "z",
        "photos",
    ),
    (
        "chair",
        "chair_stretcher_z",
        f"CH_STR_Z {MK.CH_STR_Z}",
        0.006,
        ("chair",),
        None,
        lambda n: n == "stretcher",
        "z",
        "photos",
    ),
    (
        "chair",
        "chair_stretcher_span",
        f"ends inside the legs ({MK.CHAIR_LEG})",
        MK.CHAIR_LEG,
        ("chair",),
        None,
        lambda n: n == "stretcher",
        "y",
        "photos",
    ),
    (
        "bookcase",
        "shelf_heights",
        "shelf k: e_plinth + e_T + (k+1) e_pitch <= 5 mm x (k+1)",
        None,
        ("shelf_bookcase",),
        ("S1", "S2"),
        None,
        "z",
        "photos",
    ),
    (
        "bookcase",
        "divider_place",
        "PLINTH + T and height - T",
        0.006,
        ("shelf_bookcase",),
        None,
        lambda n: n == "divider",
        "z",
        "photos",
    ),
    (
        "bookcase",
        "back_panel",
        "presence; start within 30 mm of the back",
        0.030,
        ("shelf_bookcase",),
        None,
        lambda n: n == "back",
        "y",
        "photos",
    ),
]


# ---------------------------------------------------------------- helpers


def _unit_axis(u, axis, boxes=None):
    yaw = scenes.unit_pose(u)[1]
    if axis == "long":
        b = boxes[0]
        return b.R[:, int(np.argmax(b.h))]
    e = np.zeros(3)
    e[LOCAL[axis]] = 1.0
    return render.rot_z(yaw) @ e


def _axis_span(cam, c, e, tol):
    uv, z = cam.project(np.array([c, c + tol * e]))
    if (z <= 0).any():
        return 0.0
    return float(np.linalg.norm(uv[1] - uv[0]))


def _face_grid(n=15) -> np.ndarray:
    """Box-local points in [-1, 1]^3 on the six faces of a box, n x n per face."""
    g = np.linspace(-1.0, 1.0, n)
    a, b = (x.ravel() for x in np.meshgrid(g, g, indexing="ij"))
    out = []
    for axis in range(3):
        i, j = [k for k in range(3) if k != axis]
        for sgn in (-1.0, 1.0):
            p = np.empty((a.size, 3))
            p[:, axis] = sgn
            p[:, i] = a
            p[:, j] = b
            out.append(p)
    return np.concatenate(out)


FACE_GRID = _face_grid()


def _surface_points(boxes) -> np.ndarray:
    """FACE_GRID on every box, in world coordinates; same order for the same boxes."""
    return np.concatenate(
        [b.c[None, :] + (FACE_GRID * b.h[None, :]) @ b.R.T for b in boxes]
    )


def _range_span(cam, z, tol):
    return float(tol * cam.focal_px() / z)


def _max_angle(views):
    ang = 0.0
    for i in range(len(views)):
        for j in range(i + 1, len(views)):
            ang = max(
                ang, av._angle(views[i][0], views[i][1], views[j][0], views[j][1])
            )
    return ang


def _verdict(n, span):
    if n == 0:
        return "not visible"
    return "visible" if span >= WEAK_PX else "weak"


def _part_views(rows, names, label):
    """[(cam, centre, depth, file)] for rows seeing two points of the parts."""
    out = []
    for view, cam, boxes, packed, *_ in rows:
        own = [b for b in boxes if b.part in names]
        if not own:
            continue
        pts = np.concatenate([av.inner_points(b) for b in own])
        m, z = av.seen(cam, boxes, packed, pts, lambda b, names=names: b.part in names)
        if m.sum() >= 2:
            out.append((cam, pts[m].mean(0), float(z[m].mean()), label(view)))
    return out


def _row(block, fact, tol, unit, views, e=None, note="", tol_txt=None):
    if views:
        rng = [_range_span(c, z, tol) for c, _, z, _ in views]
        ax = (
            [_axis_span(c, p, e, tol) for c, p, _, _ in views] if e is not None else rng
        )
        k = int(np.argmax(ax))
        best_file, rspan, aspan = views[k][3], max(rng), ax[k]
    else:
        best_file, rspan, aspan = "-", 0.0, 0.0
    return {
        "block": block,
        "fact": fact,
        "tol": tol_txt or f"{tol * 1000:.1f} mm",
        "unit": unit,
        "best_file": best_file,
        "files": sorted({v[3] for v in views}),
        "views": len(views),
        "angle": round(_max_angle([(c, p) for c, p, _, _ in views]), 1),
        "range_px": round(rspan, 2),
        "axis_px": round(aspan, 2) if e is not None else None,
        "verdict": _verdict(len(views), aspan),
        "note": note,
    }


def _best_unit(cands):
    """Pick the unit whose best view spans most, preferring two views or more."""
    return max(cands, key=lambda r: (r["views"] >= 2, r["axis_px"] or r["range_px"]))


# ---------------------------------------------------------------- file names


def unit_files():
    return {(s["unit"], s["view"]): s["rel"] for s in make_media.unit_shots()}


def clip_files():
    return {c["spec"]["id"]: c["mp4"] for c in make_media.clip_specs()}


# ---------------------------------------------------------------- C: constants


def audit_constants(views, files):
    rows = []
    for fact, (tol, fams, test) in av.FACTS.items():
        cands = []
        for u in scenes.UNITS:
            if u["family"] not in fams:
                continue
            if fact in av.FACT_UNITS and u["code"] not in av.FACT_UNITS[fact]:
                continue
            ub = [b for b in scenes.unit_boxes(u) if test(b.part)]
            names = {b.part for b in ub}
            if not names:
                continue
            code = u["code"]
            vs = _part_views(views[code], names, lambda v, c=code: files[(c, v)])
            e = _unit_axis(u, FACT_AXIS[fact], ub)
            cands.append(_row("C", fact, tol, code, vs, e))
        r = _best_unit(cands)
        r["units_seen"] = sum(c["views"] >= 1 for c in cands)
        rows.append(r)
    return rows


def _holds(spec):
    """[(joint, t_from, t_to)] for each stop held open in a clip."""
    out = []
    tl = spec["timeline"]
    for i, (jn, t0, t1, f0, f1) in enumerate(tl):
        if f1 == 1.0:
            nxt = next((r for r in tl[i + 1 :] if r[0] == jn), None)
            out.append((jn, t1, nxt[1] if nxt else spec["seconds"]))
    return out


def audit_clip_limits(cfiles, views, files):
    """Opening limits (C) and joints (J) from the clip hold frames."""
    crow, jrow = [], []
    by_joint = {
        "door0_hinge": "door0",
        "flap0_hinge": "flap0",
        "drawer0_slide": "drawer0_front",
    }
    deg_fact = {
        "base_door_drawer": "BASE_DOOR_DEG",
        "wall_door": "WALL_DOOR_DEG",
        "wall_flap": "FLAP_DEG",
        "tall_door": "TALL_DOOR_DEG",
    }
    for spec in scenes.CLIPS:
        u = scenes.unit_by_code(spec["unit"])
        _, joints = maker.build(u["family"], u["params"])
        jt = {j["name"]: j for j in joints}
        cam = scenes.clip_camera(spec)
        for jn, ta, tb in _holds(spec):
            state = scenes.clip_state(spec, 0.5 * (ta + tb))
            part = by_joint[jn]
            boxes = scenes.showroom_scene(u, state, scenes.clip_target(spec))
            packed = render._pack(boxes)
            own = [b for b in boxes if b.part == part]
            ipts = np.concatenate([av.inner_points(b) for b in own])
            m, z = av.seen(cam, boxes, packed, ipts, lambda b, p=part: b.part == p)
            prism = jt[jn]["type"] == "prismatic"
            depth = u["params"]["depth"]
            tol = 0.02 * depth if prism else math.radians(2.5)
            less = dict(state)
            less[jn] = state[jn] - tol
            moved = [
                b
                for b in scenes.showroom_scene(u, less, scenes.clip_target(spec))
                if b.part == part
            ]
            # motion of the front's seen surface: a grid on every face, kept
            # where the clip camera sees it at the stop
            pts = _surface_points(own)
            ms, _ = av.seen(cam, boxes, packed, pts, lambda b, p=part: b.part == p)
            uv1, _ = cam.project(pts[ms])
            uv2, _ = cam.project(_surface_points(moved)[ms])
            step = np.linalg.norm(uv1 - uv2, axis=1)
            seen_ok = m.sum() >= 2 and ms.sum() >= 2
            motion = float(step.max()) if seen_ok else 0.0
            motion_p90 = float(np.percentile(step, 90)) if seen_ok else 0.0
            f0 = math.ceil(ta * spec["fps"])
            f1 = math.floor(tb * spec["fps"])
            label = f"{cfiles[spec['id']]} {ta:.1f}-{tb:.1f} s (frames {f0}-{f1})"
            n = 1 if m.sum() >= 2 else 0
            zc = float(z[m].mean()) if n else 1.0
            lever = float(sorted(2 * own[0].h)[1])
            rng = (tol if prism else tol * lever) * cam.focal_px() / zc if n else 0.0
            fact = "RUNNER_EXT" if prism else deg_fact[spec["id"]]
            tol_txt = f"{tol * 1000:.1f} mm travel" if prism else "2.5 deg"
            seen_txt = (
                f"; {int(ms.sum())}/{len(ms)} surface points seen, "
                f"motion p90 {motion_p90:.2f} px, max {motion:.2f} px"
            )
            base = {
                "unit": spec["unit"],
                "best_file": label,
                "files": [label],
                "views": n,
                "angle": 0.0,
            }
            crow.append(
                {
                    "block": "C",
                    "fact": fact,
                    "tol": tol_txt,
                    **base,
                    "range_px": round(rng, 2),
                    "axis_px": round(motion, 2),
                    "verdict": _verdict(n, motion),
                    "note": (
                        f"hold frames, open stop {math.degrees(jt[jn]['upper']):.1f} deg"
                        if not prism
                        else f"hold frames, travel {jt[jn]['upper']:.3f} m"
                    )
                    + seen_txt,
                }
            )
            # joint origin: the hinge (or slide) line sits on the front's own
            # edge at the carcass front, so the photos of the closed unit place
            # it; the clip shows which edge it turns about
            orng = 0.006 * cam.focal_px() / zc if n else 0.0
            code = spec["unit"]
            oax = {"door0": "x", "flap0": "z", "drawer0_front": "z"}[part]
            pv = _part_views(views[code], {part}, lambda v, c=code: files[(c, v)])
            jr = _row("J", f"{code} {jn} origin", 0.006, code, pv, _unit_axis(u, oax))
            jr["note"] = (
                f"front edge in the photos; pivot edge in the clip "
                f"({orng:.1f} px per 6 mm there)"
            )
            jrow.append(jr)
            jrow.append(
                {
                    "block": "J",
                    "fact": f"{spec['unit']} {jn} upper",
                    "tol": tol_txt,
                    **base,
                    "range_px": round(rng, 2),
                    "axis_px": round(motion, 2),
                    "verdict": _verdict(n, motion),
                    "note": f"same stop as {fact}" + seen_txt,
                }
            )
    return crow, jrow


def audit_rule_rows(views, files):
    rows = []
    br = scenes.brackets()
    for fam, rule, param, attr, _ in scenes.RULES:
        lo, hi, sw = br[f"{fam}.{rule}"]
        per = []
        for val in (lo, hi):
            u = next(
                v
                for v in scenes.UNITS
                if v["family"] == fam and v["params"][param] == val
            )
            code = u["code"]
            names = {b.part for b in scenes.unit_boxes(u)}
            own = lambda b, names=names: b.part in names
            lo_hi = (0.0, val) if (fam == "chair" and param == "seat_height") else None
            got = av.dim_views(
                views[code], own, scenes.unit_pose(u), av.AXIS[param], lo_hi
            )
            cams = {id(c): v for v, c, *_ in views[code]}
            vs = [(c, p, z, files[(code, cams[id(c)])]) for c, p, z in got]
            e = _unit_axis(u, "xyz"[av.AXIS[param]])
            per.append(_row("C", attr, av.RULE_TOL, code, vs, e))
        worst = min(per, key=lambda r: (r["views"] >= 2, r["axis_px"]))
        r = dict(worst)
        r["unit"] = f"{per[0]['unit']}/{per[1]['unit']}"
        r["note"] = (
            f"{fam}.{rule}: {param} {lo}/{hi}, switch {sw}; "
            f"spans {per[0]['axis_px']}/{per[1]['axis_px']} px"
        )
        r["files"] = per[0]["files"] + per[1]["files"]
        rows.append(r)
    # hinge side: which edge of a single door carries the hinge and the bar
    cands = []
    for u in scenes.UNITS:
        if u["family"] not in CAB:
            continue
        ub = scenes.unit_boxes(u)
        if {b.part for b in ub} & {"door1", "flap0"} or "door0" not in {
            b.part for b in ub
        }:
            continue
        code = u["code"]
        door = next(b for b in ub if b.part == "door0")
        tol = float(door.h[0])  # bar on one half of the door or the other
        vs = _part_views(views[code], {"door0_handle"}, lambda v, c=code: files[(c, v)])
        cands.append(
            _row(
                "C",
                "SINGLE_HINGE",
                tol,
                code,
                vs,
                _unit_axis(u, "x"),
                note="categorical: bar side, half a door width",
                tol_txt=f"half door, {tol * 1000:.0f} mm",
            )
        )
    rows.append(_best_unit(cands))
    return rows


# ---------------------------------------------------------------- U: structure


def audit_structure(views, files, cfiles):
    rows = []
    for grp, field, rests, tol, fams, units, test, axis, where in STRUCT:
        cands = []
        for u in scenes.UNITS:
            if u["family"] not in fams or (units and u["code"] not in units):
                continue
            code = u["code"]
            ub = scenes.unit_boxes(u)
            if field == "shelf_heights":
                names = {_top_shelf[code]}
            else:
                names = {b.part for b in ub if test(b.part)}
            if not names:
                continue
            e = _unit_axis(u, axis)
            if where == "photos":
                vs = _part_views(views[code], names, lambda v, c=code: files[(c, v)])
                t = tol
                if field == "shelf_heights":
                    # the top shelf sits k pitches up and is scored to 5 mm x (k+1)
                    tops = sorted(
                        {
                            round(float(b.corners()[:, 2].max()), 4)
                            for b in ub
                            if b.part.startswith("shelf")
                        }
                    )
                    top = max(
                        float(b.corners()[:, 2].max()) for b in ub if b.part in names
                    )
                    k = tops.index(round(top, 4))
                    t = 0.005 * (k + 1)
            else:
                vs = []
                for spec in scenes.CLIPS:
                    if spec["unit"] != code:
                        continue
                    cam = scenes.clip_camera(spec)
                    for jn, ta, tb in _holds(spec):
                        st = scenes.clip_state(spec, 0.5 * (ta + tb))
                        boxes = scenes.showroom_scene(u, st, scenes.clip_target(spec))
                        rows_ = [("hold", cam, boxes, render._pack(boxes))]
                        lab = f"{cfiles[spec['id']]} {ta:.1f}-{tb:.1f} s"
                        vs += _part_views(rows_, names, lambda v, lab=lab: lab)
                t = tol if tol is not None else 0.5 * u["params"]["depth"]
            cands.append(_row("U", f"{grp} {field}", t, code, vs, e, note=rests))
        r = _best_unit(cands)
        r["units_seen"] = sum(c["views"] >= 1 for c in cands)
        rows.append(r)
    return rows


# ---------------------------------------------------------------- S: kitchen


def audit_kitchen(truth):
    boxes = scenes.kitchen_scene()
    packed = render._pack(boxes)
    rng = np.random.default_rng([scenes.SEED_V2, 7])
    cams = scenes.kitchen_cams(rng)
    kfiles = [s["rel"] for s in make_media.kitchen_shots()]
    rows4 = [(None, c, boxes, packed) for c in cams]
    rows5 = [(kfiles[i], c, boxes, packed) for i, c in enumerate(cams)]
    tol_p = {it["id"]: it["tol_p"] for it in truth["S"]["items"]}
    out = []
    for it in scenes.kitchen_items():
        iid = it["id"]
        pre = iid + ":"
        mine = [b for b in boxes if b.part.startswith(pre)]
        pose = (it["pose"]["xyz"], it["pose"]["yaw"])
        wb = it["family"] in av.WALL_BACKED
        for k, v in it["params"].items():
            lo_hi = None
            if it["family"] == "chair" and k == "seat_height":
                lo_hi = (0.0, v)
            if it["family"] == "chair" and k == "back_height":
                sh = it["params"]["seat_height"]
                lo_hi = (sh, sh + v)
            got, best = av.plane_views(rows4, mine, pose, av.AXIS[k], lo_hi, wb)
            tol = tol_p[iid][k]
            if got:
                idx = [next(i for i, c in enumerate(cams) if c is g[0]) for g in got]
                mpp = [z / c.focal_px() for c, _, z in got]
                j = int(np.argmin(mpp))
                span, bf, note = tol / mpp[j], kfiles[idx[j]], "both ends in one photo"
                files_ = sorted(kfiles[i] for i in idx)
            else:
                span = tol / max(best) if math.isfinite(max(best)) else 0.0
                bf, note, files_ = (
                    "two photos",
                    "ends in different photos (chained)",
                    [],
                )
            out.append(
                {
                    "block": "S",
                    "fact": f"{iid}.{k}",
                    "tol": f"{tol * 1000:.1f} mm",
                    "unit": iid,
                    "best_file": bf,
                    "files": files_,
                    "views": len(got),
                    "angle": 0.0,
                    "range_px": round(span, 2),
                    "axis_px": None,
                    "verdict": _verdict(len(got) or (1 if span else 0), span),
                    "note": note,
                }
            )
        # pose: the item's own parts seen in each photo
        names = {b.part for b in mine}
        vs = _part_views(rows5, names, lambda v: v)
        ext = max(it["params"].get(n, 0.0) for n in ("width", "length", "seat_width"))
        ext = max(ext, it["params"].get("depth", 0.0))
        yaw_tol = math.radians(3.0)
        r_xy = _row("S", f"{iid} pose xy", 0.04, iid, vs, note="footprint centre")
        r_yaw = _row(
            "S",
            f"{iid} pose yaw",
            yaw_tol * ext,
            iid,
            vs,
            note=f"3 deg over its {ext:.2f} m extent",
            tol_txt="3 deg",
        )
        zr = _row("S", f"{iid} pose z", 0.02, iid, vs)
        if it["pose"]["xyz"][2] == 0.0:
            zr["note"] = "stands on the floor"
        out += [r_xy, r_yaw, zr]
    # the datum cross the poses are expressed from
    vs = _part_views(rows5, {"datum"}, lambda v: v)
    out.append(
        _row(
            "S",
            "datum cross (origin)",
            0.04,
            "datum",
            vs,
            note="world origin; 4 cm pose tolerance",
        )
    )
    # the wall-B angle: the farthest wall-B item sits ~2.4 m from the corner
    far = max(
        math.hypot(
            it["pose"]["xyz"][0] - scenes.ROOM["x"][1] + 0.0,
            it["pose"]["xyz"][1] - scenes.NORTH_Y,
        )
        for it in scenes.kitchen_items()
        if it["id"] in ("base_5", "base_6", "base_7")
    )
    ang = 0.04 / far
    wt = {b.part for b in boxes if b.part.startswith("worktop_2:")}
    vs = _part_views(rows5, wt, lambda v: v)
    run = scenes.kitchen_items()
    L = next(i for i in run if i["id"] == "worktop_2")["params"]["length"]
    out.append(
        _row(
            "S",
            "wall-B angle (94 deg, plan says 90)",
            ang * L,
            "worktop_2",
            vs,
            note=f"{math.degrees(ang):.2f} deg keeps an item {far:.2f} m out "
            "within 4 cm; span over the 1.79 m run",
            tol_txt=f"{math.degrees(ang):.2f} deg",
        )
    )
    return out


# ---------------------------------------------------------------- output


def _fmt(r):
    ax = "-" if r["axis_px"] is None else f"{r['axis_px']:.1f}"
    return (
        f"| {r['block']} | {r['fact']} | {r['tol']} | {r['unit']} | {r['best_file']} "
        f"| {r['views']} | {r['range_px']:.1f} | {ax} | {r['verdict']} |"
    )


def markdown(rows, s_compact=True):
    head = (
        "| block | fact | tol | unit | best file | views | range px | axis px | verdict |\n"
        "|---|---|---|---|---|---|---|---|---|"
    )
    lines = [head]
    srows = [r for r in rows if r["block"] == "S"]
    for r in rows:
        if r["block"] != "S" or not s_compact:
            lines.append(_fmt(r))
    if s_compact:
        lines.append("")
        lines.append(
            "| item | params: views, min span px | xy span px | yaw span px | "
            "z span px | photos | verdict |"
        )
        lines.append("|---|---|---|---|---|---|---|")
        items = []
        for r in srows:
            iid = r["unit"]
            if iid not in items:
                items.append(iid)
        for iid in items:
            mine = [r for r in srows if r["unit"] == iid]
            ps = [r for r in mine if "." in r["fact"] and "pose" not in r["fact"]]
            pose = {r["fact"].split()[-1]: r for r in mine if "pose" in r["fact"]}
            other = [r for r in mine if r not in ps and "pose" not in r["fact"]]
            if ps:
                worst = min(ps, key=lambda r: r["range_px"])
                pv = f"{min(r['views'] for r in ps)}, {worst['range_px']:.1f} ({worst['fact'].split('.')[1]})"
                verdicts = {r["verdict"] for r in mine}
                v = (
                    "not visible"
                    if "not visible" in verdicts
                    else "weak"
                    if "weak" in verdicts
                    else "visible"
                )
                lines.append(
                    f"| {iid} | {pv} | {pose['xy']['range_px']:.1f} | "
                    f"{pose['yaw']['range_px']:.1f} | {pose['z']['range_px']:.1f} | "
                    f"{pose['xy']['views']} | {v} |"
                )
            for r in other:
                lines.append(
                    f"| {r['fact']} | - | {r['range_px']:.1f} | - | - | "
                    f"{r['views']} | {r['verdict']} |"
                )
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args()
    truth = json.loads((ROOT / "tests" / "truth.json").read_text())
    views = av.unit_views()
    files = unit_files()
    cfiles = clip_files()
    missing = [
        f
        for f in list(files.values()) + list(cfiles.values())
        if not (SURVEY / f).exists()
    ]
    if missing:
        print("missing survey files:", missing[:5])
    c_rows = audit_constants(views, files)
    clip_c, j_rows = audit_clip_limits(cfiles, views, files)
    rule_rows = audit_rule_rows(views, files)
    u_rows = audit_structure(views, files, cfiles)
    s_rows = audit_kitchen(truth)
    rows = c_rows + clip_c + rule_rows + u_rows + j_rows + s_rows
    ledger = set(truth["ledger"])
    covered = {r["fact"] for r in c_rows + clip_c + rule_rows}
    print("ledger facts without a row:", sorted(ledger - covered) or "none")
    print(markdown(rows, s_compact=False))
    bad = [r for r in rows if r["verdict"] != "visible"]
    counts = {
        v: sum(r["verdict"] == v for r in rows)
        for v in ("visible", "weak", "not visible")
    }
    print("verdicts:", counts)
    for r in bad:
        print(
            f"{r['verdict'].upper():12s} {r['block']} {r['fact']} on {r['unit']}: "
            f"{r['views']} views, range {r['range_px']} px, axis {r['axis_px']} px; {r['note']}"
        )
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "information_audit.json").write_text(json.dumps(rows, indent=1))
        (args.out / "information_audit.md").write_text(markdown(rows) + "\n")
        (args.out / "information_audit_full.md").write_text(
            markdown(rows, False) + "\n"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
