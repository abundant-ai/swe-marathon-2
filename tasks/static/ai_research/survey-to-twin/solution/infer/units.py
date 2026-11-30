"""Stage `units`: per showroom folder, the unit's envelope and layout features.

Per folder (one Pool(2) job each, checkpointed as work/units_parts/<folder>.json):

1. Wide views: the four wide photos with their mat-frame cameras from
   frames.json; a wide photo that frames.py left without a mat is re-detected
   with the mat spec alone (showroom_geom.mat_cam).
2. Room frame: the wall yaw phi from horizontal vanishing directions
   (showroom_geom.wall_yaw). p_mat = Rz(phi) p_room + (0, 0, -MAT_TOP); x runs
   along the wall, y toward the wall, z = 0 is the floor.
3. Envelope: showroom_fit.fit_box (edge alignment over the wide views, coarse
   to fine). Units against the wall take their back plane from the floor
   crease beside them (showroom_fit.back_crease). Cabinets then take their
   front plane from the multi-view photo-consistency sweep (doors, not bars).
   Chairs hold their sides to the top of the back (showroom_fit.chair_refit)
   and take their front from the seat slab's lower edge (seat_front).
4. Layout features from per-view orthophotos (showroom_layout).

Output (units.json):

    {"frame": "room: p_mat = Rz(phi) p + (0, 0, -0.001); y0 = front",
     "units": {folder: {
        "family": str, "phi": float, "views": [rel, ...],
        "box": [x0, x1, y0, y1, z0, z1],      # room frame, metres
        "dims": {...},                          # family params, metres:
            # cabinets/bookcase: width, height, depth
            # worktop: length, depth, thickness, z (slab bottom)
            # table: length, width, height
            # chair: seat_width, seat_height, back_height, seat_depth
        "score": float, "front": {...},        # front-plane sweep detail
        "labels": {...}, "features": {...}}},  # see showroom_layout
     "facts": {NAME: [{"value", "sigma", "folder", "src"}]}}

Facts are raw per-unit measurements for constants.py to fuse.
"""

from __future__ import annotations

import json
import time

import numpy as np

from . import showroom_box as sb
from . import showroom_fit as sf
from . import showroom_geom as sg

CABINETS = ("base_cabinet", "tall_cabinet", "wall_cabinet")
WALLED = CABINETS + ("shelf_bookcase",)
# Base and tall kitchen carcasses are made at least this deep (worktop
# carcass depths run from about 0.5 m up); wall units and bookcases are not.
DEEP_MIN = 0.45
# Bar handles stand proud of the doors by some 20 to 40 mm (common bar
# stock). The window only decides which sweep peak is the bar and which the
# door; the stand-off itself is read from the two peaks (bar_facts).
BAR_PROUD = (0.02, 0.04)
# one-sigma error of a stand-off read off one front sweep: two 1 mm sweep
# steps, one for each peak
BAR_SIGMA = 0.002


def dims_of(fam, b, extra):
    w, d, h = b[1] - b[0], b[3] - b[2], b[5] - b[4]
    if fam == "worktop":
        return {"length": w, "depth": d, "thickness": h, "z": b[4]}
    if fam == "table":
        return {"length": w, "width": d, "height": b[5]}
    if fam == "chair":
        return {
            "seat_width": w,
            "seat_height": b[5],
            "back_height": extra["back_top"] - b[5],
            "seat_depth": d,
        }
    return {"width": w, "height": h, "depth": d}


def pick_front(peaks, rel=0.5, weak=0.25, proud=BAR_PROUD):
    """Door plane among the front-sweep peaks [(dy, score)]. Bar handles stand
    proud of the doors by a stand-off in the range `proud` (common bar stock),
    so the most forward strong peak is a bar when a peak (or the edge-fit
    plane itself, dy = 0) lies that far behind it; the door is then the plane
    nearest the middle of the range behind the bar. This only picks a peak:
    the door plane is the peak's own depth. bar_facts then reads the bar's
    stand-off from the two peaks."""
    if not peaks:
        return None
    top = max(s for _, s in peaks)
    f = min(d for d, s in peaks if s >= rel * top)
    cands = [d for d, s in peaks if s >= weak * top] + [0.0]
    lo, hi = proud
    behind = [d for d in cands if lo <= d - f <= hi]
    if behind:
        return min(behind, key=lambda d: abs(d - f - (lo + hi) / 2))
    return f


def seam_strength(sl, Vr, b, y):
    """Door seams and drawer gaps are thin dark lines that line up across the
    views only on the plane they lie in: total fraction x depth of the
    continuous lines on the front ortho at depth y."""
    bb = np.array(b, float)
    bb[2] = y
    _us, _vs, S = sl.front_ortho(Vr, bb)
    return float(
        sum(
            n * d
            for axis in (0, 1)
            for _i, n, d in sl.continuous_lines(S, axis, need=0.5)
        )
    )


def seam_front(sl, Vr, b, f, gain=1.5, step=0.001, k=5):
    """Fallback when no sweep peak lies 20 to 40 mm behind the forward peak f
    (dy relative to b[2]). On a plain door the photo-consistency sweep may
    lock on the bars alone (furniture in front of the unit hides the rest),
    so test the seams instead. The seam strength is sampled every mm and
    averaged over k mm (a single plane is noisy); when the best plane 15 to
    45 mm behind f is `gain` times stronger than f itself, f was the bar
    plane and the doors lie on that plane. Returns (dy or None, detail)."""
    y0 = float(b[2])
    h = k // 2
    ds = f + step * np.arange(-h, 45 + h + 1)
    c = np.array([seam_strength(sl, Vr, b, y0 + d) for d in ds])
    m = np.convolve(c, np.ones(k) / k, mode="valid")
    dm = ds[h : len(ds) - h]
    near = float(m[0])
    win = np.nonzero(dm >= f + 0.015 - 1e-9)[0]
    i = int(win[np.argmax(m[win])])
    info = {"near": round(near, 1), "back": round(float(m[i]), 1), "at": float(dm[i])}
    return (float(dm[i]) if m[i] > gain * near else None), info


def fit_folder(args):
    survey, index, fu, folder = args
    t0 = time.time()
    fam = index["units"][folder]["family"]
    photos = index["units"][folder]["photos"]
    cams = sg.wide_cams(survey, index, fu, photos)
    V = sg.load_views(survey, index, cams)
    phi = sg.wall_yaw(V)
    Vr = sg.to_room(V, phi)
    VGs = {s: [sb.ViewGrad(v, float(s)) for v in Vr] for s in (4, 2, 1)}
    b, score = sf.fit_box(VGs, fam)
    b = np.array(b, float)
    extra, front = {}, {}
    if fam == "shelf_bookcase":
        # sides and top from the panel edges (the edge fit can hold a
        # neighbour's edge, an inner panel face or the top's underside)
        b, extra["panels"] = sf.bookcase_panels(VGs[1], b)
    if fam in WALLED:
        # the back face is the floor crease behind the unit (backs to the
        # wall); the edge fit sees the back only past the sides and often
        # stops on an inner panel or the front itself
        # A base or tall carcass is at least DEEP_MIN deep, so a strong floor
        # line nearer the front is a shadow or a neighbour's plinth. Past that
        # depth the strongest line is the crease: the shadow can outdo the
        # crease by three times, which hides it under back_crease's relative
        # cut, and once the shadow is out of the window that cut would only
        # pass the flat response of the wall face above the crease.
        if fam in ("base_cabinet", "tall_cabinet"):
            yb, sc = sf.back_crease(VGs[2], b, min_depth=DEEP_MIN, rel=1.0)
        else:
            yb, sc = sf.back_crease(VGs[2], b)
        extra["back_crease"] = {"y": yb, "score": sc, "edge_y1": float(b[3])}
        if yb is not None:
            b[3] = yb
    if fam == "chair":
        yf = sf.seat_front(VGs[1], b)
        extra["seat_front"] = {"y": yf, "edge_y0": float(b[2])}
        if yf is not None:
            b[2] = yf
        extra["back_top"], _ = sf.chair_back_top(VGs[1], b)
    if fam in CABINETS:
        dys, sc = sf.front_sweep(sf.highpass(Vr), b, lo=-0.07, hi=0.03)
        pk = sf.sweep_peaks(dys, sc)
        dy = pick_front(pk)
        front = {"edge_y0": float(b[2]), "peaks": pk, "dy": dy}
        if dy is not None and dy == min(
            d for d, s in pk if s >= 0.5 * max(s for _, s in pk)
        ):
            from . import showroom_layout as sl

            ds, front["seam"] = seam_front(sl, Vr, b, dy)
            if ds is not None:
                dy = front["dy"] = ds
        if dy is not None:
            b[2] += dy
    out = {
        "family": fam,
        "phi": phi,
        "views": list(cams),
        "cams": cams,
        "box": [float(v) for v in b],
        "dims": {k: float(v) for k, v in dims_of(fam, b, extra).items()},
        "score": float(score),
        "front": front,
        "extra": extra,
    }
    try:
        from . import showroom_layout as sl
    except ImportError:
        sl = None
    if sl is not None:
        out["labels"], out["features"] = sl.layout(fam, Vr, b, VGs, extra)
    out["s"] = round(time.time() - t0, 1)
    return folder, out


def bar_facts(units, section):
    """BAR_STANDOFF, one fact per cabinet whose front sweep holds both a bar
    peak and the door peak behind it (pick_front chose a sweep peak, not the
    edge-fit plane or a seam fallback). The wide views see each bar from both
    sides, and from either side one outline is the bar's front face and the
    other its back face, so the high-passed views agree best on the bar's
    mid-depth. The front face stands half a section further out than that.
    `section` is the bar section, a trade default (the wide views do not
    resolve it)."""
    out = []
    for folder, u in sorted(units.items()):
        fr = u.get("front") or {}
        pk, dy = fr.get("peaks") or [], fr.get("dy")
        if u.get("family") not in CABINETS or not pk or dy is None:
            continue
        top = max(s for _, s in pk)
        bar = min(d for d, s in pk if s >= 0.5 * top)
        if not any(abs(d - dy) < 1e-9 for d, _ in pk):
            continue
        gap = dy - bar
        if BAR_PROUD[0] <= gap <= BAR_PROUD[1]:
            out.append(
                {
                    "value": gap + section / 2,
                    "sigma": BAR_SIGMA,
                    "src": "front sweep: bar mid-depth to door peak, plus half the section",
                    "folder": folder,
                    "bar_dy": bar,
                    "door_dy": dy,
                }
            )
    return out


def collect_facts(units):
    from .emit import TRADE_DEFAULTS_MM

    facts = {}
    for folder, u in units.items():
        for name, items in u.get("features", {}).get("facts", {}).items():
            for it in items:
                facts.setdefault(name, []).append(dict(it, folder=folder))
    bars = bar_facts(units, TRADE_DEFAULTS_MM["BAR_SECTION"][0] / 1000.0)
    if bars:
        facts["BAR_STANDOFF"] = bars
    return facts


def run(ctx):
    fr = ctx.get("frames")["units"]
    parts = ctx.work / "units_parts"
    parts.mkdir(exist_ok=True)
    units, todo = {}, []
    for folder in sorted(ctx.index["units"]):
        p = parts / f"{folder}.json"
        if p.exists():
            units[folder] = json.loads(p.read_text())
        elif folder in fr:
            todo.append((ctx.survey, ctx.index, fr[folder], folder))
    ctx.log(f"units: {len(todo)} folders to fit, {len(units)} cached")
    for folder, out in ctx.pool.imap_unordered(fit_folder, todo, chunksize=1):
        (parts / f"{folder}.json").write_text(json.dumps(out, indent=1, default=float))
        units[folder] = out
        ctx.log(
            f"units: {folder} {out['family']} {json.dumps({k: round(v, 4) for k, v in out['dims'].items()})} ({out['s']} s)"
        )
    return {
        "frame": "room: p_mat = Rz(phi) p + (0, 0, -0.001); x along the wall, y toward it, y0 = front",
        "units": units,
        "facts": collect_facts(units),
    }
