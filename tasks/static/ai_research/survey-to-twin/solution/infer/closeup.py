"""Stage `closeup`: metric measurements in the close-up photos.

Each close-up carries the check card (frames.json gives camera <- card).
The card fixes a metric plane and the room axes (showroom_close); its centre
in the room frame of units.json comes from aligning the unit's envelope
edges. Measurements are then 1D edge sweeps between nearby parallel edges in
that frame (showroom_cmeas).

Shot roles follow units.md: after the four wide views, a corner close-up,
then for cabinets a handle shot and for tall cabinets a bar shot; a few
folders end with a detail shot. Card placement (units.md): corner close-ups
have the card on the floor, or taped to the front (wall units) or on the
worktop; handle and bar shots have it taped to the front; detail shots have
it on the floor unless the unit gives a top or shelf to put it on.

Output (closeup.json):

    {"shots": {rel: {"folder", "family", "role", "plane", "c", "axes",
                     "score", "meas": {...}}},
     "facts": {NAME: [{"value", "sigma", "src", "folder", "rel"}]}}
"""

from __future__ import annotations

import json
import time

import numpy as np

from . import frames
from . import showroom_close as sc
from . import showroom_geom as sg
from . import showroom_plane as sp

CABINETS = ("base_cabinet", "tall_cabinet", "wall_cabinet")
CARD_T = frames.MAT_TOP  # printed target thickness, as frames.py uses for the mat


def shot_plan(fam, photos):
    """[(rel, role, kind)] for the close-ups of a folder."""
    rest = photos[4:]
    out = []
    if fam in CABINETS:
        roles = ["close", "handle", "bar"]
    else:
        roles = ["close", "detail"]
    for rel, role in zip(rest, roles):
        if role == "close":
            kind = {"wall_cabinet": "front", "worktop": "top"}.get(fam, "floor")
        elif role in ("handle", "bar"):
            kind = "front"
        else:
            kind = {"worktop": "top", "shelf_bookcase": "shelf"}.get(fam, "floor")
        out.append((rel, role, kind))
    return out


CARD_HALF = (
    0.115,
    0.09,
)  # half the card's outer size: 8 x 6 squares of 25 mm plus a 15 mm border (units.md)
STAND = ("base_cabinet", "tall_cabinet", "shelf_bookcase")


def _search(cl, b, kind, A, fam, w=None, segs=None):
    """Search box for the card centre: the card lies outside the unit's solid
    footprint on the floor (cabinets and bookcases), inside a front it is
    taped to, or on a top."""
    x0, x1, y0, y1, z0, z1 = b
    cl.A = A
    m = 0.05
    if kind == "floor":
        ylo, yhi = (y0 - 0.75, y0 - 0.06) if fam in STAND else (y0 - 0.7, y1 + 0.1)
        rng = {0: (x0 - 0.4, x1 + 0.4), 1: (ylo, yhi)}
        c0 = [0.0, 0.0, CARD_T]
    elif kind == "top":
        rng = {0: (x0 + m, x1 - m), 1: (y0 + m, y1 - m)}
        c0 = [0.0, 0.0, z1 + CARD_T]
    elif kind == "front":
        rng = {0: (x0 + m, x1 - m), 2: (z0 + m, z1 - m)}
        c0 = [0.0, y0 - CARD_T, 0.0]
    elif kind in ("side-", "side+"):
        rng = {1: (y0 + 0.02, y1 + 0.02), 2: (z0 + m, z1 - m)}
        c0 = [x0 - CARD_T if kind == "side-" else x1 + CARD_T, 0.0, 0.0]
    else:  # shelf: card inside the unit
        rng = {0: (x0 + m, x1 - m), 1: (y0, y1), 2: (z0 + m, z1 - m)}
        c0 = [0.0, 0.0, 0.0]
    free = tuple(rng)
    c0 = np.array(c0, float)
    for ax, (lo, hi) in rng.items():
        hi = max(hi, lo + 0.02)
        c0[ax] = 0.5 * (lo + hi)
        rng[ax] = (lo, hi)
    coarse = tuple(0.5 * (rng[ax][1] - rng[ax][0]) for ax in free)
    st = 0.02 if len(free) == 2 else 0.03
    spans = [coarse, (0.03,) * len(free), (0.006,) * len(free)]
    return sc.register(cl, b, c0, free, spans, (st, 0.004, 0.001), w, segs)


def front_segs(u, b):
    """Front-plane lines from the wide-view layout: horizontal and vertical
    gap rows (at least half the width or height long)."""
    x0, x1, y0, _y1, z0, z1 = b
    g = (u.get("features") or {}).get("front_gaps") or {}
    out = []
    for z, frac, _ in g.get("horizontal", []):
        if frac >= 0.75 and z0 + 0.03 < z < z1 - 0.03:
            out.append((np.array([x0, y0, z]), np.array([x1, y0, z])))
    for x, frac, _ in g.get("vertical", []):
        if frac >= 0.5 and x0 + 0.03 < x < x1 - 0.03:
            out.append((np.array([x, y0, z0]), np.array([x, y0, z1])))
    return out


def edge_weights(fam):
    """Box edges that are real lines: a cabinet's plinth is set back, so the
    front-bottom edge of its envelope is not drawn on anything."""
    w = np.ones(12)
    if fam in CABINETS[:2]:
        w[0] = 0.0  # ("x", y0, z0)
    return w


def plane_range(kind, b, fam):
    """Search range of the card centre in plane coordinates (room axes)."""
    x0, x1, y0, y1, z0, z1 = b
    m = 0.05
    if kind == "floor":
        ylo, yhi = (y0 - 0.75, y0 - 0.06) if fam in STAND else (y0 - 0.7, y1 + 0.1)
        return (x0 - 0.4, x1 + 0.4), (ylo, yhi)
    if kind == "top":
        return (x0 + m, max(x1 - m, x0 + m)), (y0 + m, max(y1 - m, y0 + m))
    if kind == "front":
        return (x0 + m, x1 - m), (z0 + m, z1 - m)
    return (y0 + 0.02, max(y1 - 0.02, y0 + 0.04)), (z0 + m, z1 - m)


def wide_views(survey, index, u):
    """The folder's wide views with room-frame cameras."""
    return sg.to_room(sg.load_views(survey, index, u["cams"]), u["phi"])


def register_shot(survey, index, rel, card, kind, u, views=None):
    """Card centre (room) and axes for one close-up; None if it fails."""
    b = np.array(u["box"], float)
    fam = u["family"]
    flat = kind in ("floor", "top", "shelf")
    cl = sc.Close(survey, index, rel, card, "flat" if flat else "front")
    A0 = cl.A
    if flat:
        tries = [(kind, sc.turn(A0, k)) for k in range(4)]
    else:
        tries = [(kind, A0)]
        if fam == "wall_cabinet":
            tries += [("side-", sc.side_axes(A0, -1)), ("side+", sc.side_axes(A0, 1))]
    if kind != "shelf":
        views = wide_views(survey, index, u) if views is None else views
        return sp.register(cl, views, b, tries, lambda k: plane_range(k, b, fam))
    segs = front_segs(u, b) if fam in CABINETS else []
    w = edge_weights(fam)
    best = None
    for k, A in tries:
        try:
            c, s = _search(cl, b, k, A, fam, w, segs)
        except Exception:  # noqa: BLE001, S112 - a failed seed just drops out
            continue
        if best is None or s > best["score"]:
            best = {"c": [float(v) for v in c], "A": A, "plane": k, "score": float(s)}
    return best


def bar_depth(units_out):
    """(stand-off or None, section) for the handle shots' parallax: the
    stand-off fused from the units stage's BAR_STANDOFF facts (front sweeps)
    and the trade-default bar section."""
    from .constants import fuse
    from .emit import TRADE_DEFAULTS_MM

    section = TRADE_DEFAULTS_MM["BAR_SECTION"][0] / 1000.0
    facts = (units_out.get("facts") or {}).get("BAR_STANDOFF") or []
    if not facts:
        return None, section
    cands = [dict(f, sources=[f.get("folder", "")]) for f in facts]
    return float(fuse(cands)["value"]), section


def run(ctx):
    t0 = time.time()
    fr = ctx.get("frames")["units"]
    units_out = ctx.get("units")
    units = units_out["units"]
    parts = ctx.work / "closeup_parts"
    parts.mkdir(exist_ok=True)
    from . import showroom_cmeas as cm

    bar = bar_depth(units_out)
    ctx.log(f"closeup: bar stand-off {bar[0]}, section {bar[1]} (parallax)")
    jobs, shots = [], {}
    for folder in sorted(ctx.index["units"]):
        if folder not in units or folder not in fr:
            continue
        p = parts / f"{folder}.json"
        if p.exists():
            shots.update(json.loads(p.read_text()))
            continue
        jobs.append((ctx.survey, ctx.index, fr[folder], folder, units[folder], bar))
    ctx.log(f"closeup: {len(jobs)} folders to measure")
    for folder, out in ctx.pool.imap_unordered(cm.measure_folder, jobs, chunksize=1):
        (parts / f"{folder}.json").write_text(json.dumps(out, indent=1, default=float))
        shots.update(out)
        ctx.log(f"closeup: {folder} {len(out)} shots")
    facts = {}
    for rel, s in shots.items():
        for name, items in s.get("facts", {}).items():
            for it in items:
                facts.setdefault(name, []).append(dict(it, folder=s["folder"], rel=rel))
    return {"shots": shots, "facts": facts, "s": round(time.time() - t0, 1)}
