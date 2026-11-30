"""Kitchen stage: the 20-item scene in the datum frame, measured from the kitchen photos.

run(ctx) -> {"scene": {"items": [...]}, "runs": ..., "loose": ..., "provenance": [...]}

Steps (SPEC section 4, kitchen.py):

1. Runs. Each worktop carries a mat (notes: "worktop A", "worktop B"), so the
   worktop top plane, run yaw and run frame come from that board
   (kitchen_runs.worktop_top). kitchen_units.measure_run then fits the worktop
   ends and thickness, the wall plane (worktop back crease or a focus peak on
   the wall), the base-front plane, the base gaps in a front orthophoto
   segmented to the schedule count, the tall unit beyond a run end, and the
   wall cabinets on the upper band (front, gaps, bottoms, tops).
2. Loose items. A plane-sweep height map over the room outside the runs
   gives flat textured tops: the table (largest blob in the 0.6-0.86 m band,
   rectangle fitted on a fine top orthophoto) and the chair seats (blobs in
   the 0.37-0.56 m band), each chair's back side by photo-consistency above
   the seat (kitchen_seats). The bookcase is the longest vertical focus ridge
   left in the room (kitchen_shelf).
3. Items. Class = family. Poses follow the family frames: x across, y from
   the back (y = 0) to the front, z up from the floor; base, tall, wall and
   bookcase origins are the back-centre of the carcass at the wall, the
   worktop's is its back-centre on the underside, the table's the middle of
   its long back edge, a chair's the back edge of its seat.

Every intermediate result is checkpointed as work/kitchen_<part>.json, so a
rerun only recomputes what is missing. Its input is the survey, plus one
constant: a chair's photo-consistent back plane is the plane of its slats and
rails, which sit midway through the back posts, so the chair origin (the back
edge of the seat) lies half a post depth (CHAIR_LEG / 2) behind it. CHAIR_LEG
comes from the constants stage, which measures it on the showroom chairs; the
stage fails when that row is not measured.
The wall-unit fronts' handle bars (kitchen_units.front_bars) give
layout labels ("evidence") that the rules stage adds to the showroom ones.
"""

from __future__ import annotations

import itertools
import json
import math
import time
from pathlib import Path

import numpy as np

from . import frames as fr
from . import kitchen_geom as kg
from . import kitchen_runs as kr
from . import kitchen_seats as ks
from . import kitchen_shelf as ksh
from . import kitchen_units as ku


def _jsonable(o):
    if isinstance(o, dict):
        return {str(k): _jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_jsonable(v) for v in o]
    if isinstance(o, np.ndarray):
        return _jsonable(o.tolist())
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.bool_,)):
        return bool(o)
    return o


def _ckpt(work: Path, name: str, fn, log):
    p = work / f"kitchen_{name}.json"
    if p.exists():
        log(f"kitchen: {name} cached")
        return json.loads(p.read_text())
    t0 = time.time()
    res = _jsonable(fn())
    p.write_text(json.dumps(res, indent=1))
    log(f"kitchen: {name} done in {time.time() - t0:.1f} s")
    return res


def _pose(frm, s, d, z):
    p = kr.to_world(frm, s, d)
    return {"xyz": [float(p[0]), float(p[1]), float(z)], "yaw": float(frm["yaw"])}


def _item(fam, params, pose, src):
    return {
        "family": fam,
        "class": fam,
        "params": {k: float(v) for k, v in params.items()},
        "pose": pose,
        "source": src,
    }


def run_items(run, r):
    """Items of one measured run (dict from kitchen_units.measure_run)."""
    frm = {"yaw": r["yaw"], "O": np.asarray(r["O"], float)}
    wall, front = r["wall"], r["front"]
    depth = front - wall
    out = []
    b = r["base_bounds"]
    for s0, s1 in itertools.pairwise(b):
        out.append(
            _item(
                "base_cabinet",
                {"width": s1 - s0, "height": r["z_under"], "depth": depth},
                _pose(frm, (s0 + s1) / 2, wall, 0.0),
                f"run {run}: front gaps, worktop underside, wall to front",
            )
        )
    out.append(
        _item(
            "worktop",
            {
                "length": r["s_hi"] - r["s_lo"],
                "depth": r["d_front"] - wall,
                "thickness": r["z_top"] - r["z_under"],
            },
            _pose(frm, (r["s_lo"] + r["s_hi"]) / 2, wall, r["z_under"]),
            f"run {run}: worktop mat plane, top-ortho ends and front edge, edge band",
        )
    )
    t = r.get("tall")
    if t:
        out.append(
            _item(
                "tall_cabinet",
                {"width": t["s1"] - t["s0"], "height": t["top"], "depth": depth},
                _pose(frm, (t["s0"] + t["s1"]) / 2, wall, 0.0),
                f"run {run}: column edge fit, top row edge",
            )
        )
    wc = r.get("wall_cab")
    if wc:
        for u in wc["units"]:
            out.append(
                _item(
                    "wall_cabinet",
                    {
                        "width": u["s1"] - u["s0"],
                        "height": u["top"] - u["bottom"],
                        "depth": u["front"] - wall,
                    },
                    _pose(frm, (u["s0"] + u["s1"]) / 2, wall, u["bottom"]),
                    f"run {run}: upper-band gaps, bottom/top row edges, front MAD sweep",
                )
            )
            out[-1]["labels"] = u.get("labels")
    return out


def loose_items(table, chairs, case, post):
    out = []
    if table:
        th, c, h = table["th"], np.asarray(table["c"]), table["h"]
        f = np.array([-math.sin(th), math.cos(th)])
        o = c - h[1] * f
        out.append(
            _item(
                "table",
                {"length": 2 * h[0], "width": 2 * h[1], "height": table["z"]},
                {"xyz": [float(o[0]), float(o[1]), 0.0], "yaw": float(th)},
                "height-map blob, top-ortho rectangle",
            )
        )
    for ch in chairs or []:
        fwd = np.array([-math.sin(ch["yaw"]), math.cos(ch["yaw"])])
        o = np.asarray(ch["origin"], float) - 0.5 * post * fwd
        out.append(
            _item(
                "chair",
                {
                    "seat_width": ch["width"],
                    "seat_height": ch["z"],
                    "back_height": ch["back_top"] - ch["z"],
                },
                {"xyz": [float(o[0]), float(o[1]), 0.0], "yaw": ch["yaw"]},
                "seat blob, per-view lateral seat edges, back plane",
            )
        )
    if case:
        out.append(
            _item(
                "shelf_bookcase",
                {
                    "width": case["width"],
                    "height": case["height"],
                    "depth": case["depth"],
                },
                {
                    "xyz": [case["origin"][0], case["origin"][1], 0.0],
                    "yaw": case["yaw"],
                },
                "focus ridge, front edges, side-panel back edge",
            )
        )
    return out


def _number(items):
    n = {}
    for it in items:
        n[it["family"]] = n.get(it["family"], 0) + 1
        it["id"] = f"{it['family']}_{n[it['family']]}"
    return items


def run(ctx):
    work = Path(ctx.work)
    log = ctx.log
    index = ctx.index if ctx.index is not None else ctx.get("index")
    k = index["kitchen"]
    sched = k["schedule"]
    kf = ctx.get("frames")["kitchen"]
    have = {}
    row = ((ctx.get("constants") or {}).get("constants") or {}).get("CHAIR_LEG") or {}
    if row.get("status") != "measured" or row.get("value") is None:
        raise RuntimeError(
            "kitchen: CHAIR_LEG is not measured (constants stage); the chair origins"
            " need the back-post depth"
        )
    post = float(row["value"])
    have["constants"] = f"CHAIR_LEG {post:.4f} (measured)"
    views = list(kg.load_views(ctx.survey, index, kf).values())
    views_s = list(kg.load_views(ctx.survey, index, kf, sigma=0.8).values())
    boards = [fr.as_T(b) for b in kf["boards"].values()]
    C = np.array([kg.cam_centre(T) for _, T, _ in views])
    camc = C[:, :2].mean(0)
    log(
        f"kitchen: {len(views)} views, camera centres x {C[:, 0].min():.2f}..{C[:, 0].max():.2f} "
        f"y {C[:, 1].min():.2f}..{C[:, 1].max():.2f}"
    )

    # 1. runs, one per worktop mat
    runs = {}
    for col, m in k["mats"].items():
        if not m["where"].startswith("worktop"):
            continue
        run_id = m["where"].split()[-1]
        w = _ckpt(
            work,
            f"top_{run_id}",
            lambda col=col: kr.worktop_top(
                views, fr.as_T(kf["boards"][col]), boards, camc, log=log
            ),
            log,
        )
        runs[run_id] = _ckpt(
            work,
            f"run_{run_id}",
            lambda w=w, run_id=run_id: ku.measure_run(
                views, views_s, w, sched.get(run_id, {}), log
            ),
            log,
        )
    # handle bars on the wall-unit fronts: layout labels the rules stage
    # adds to the showroom ones (a lone horizontal bar is a flap)
    for run_id, r in sorted(runs.items()):
        if not r.get("wall_cab"):
            continue
        frm = {"yaw": r["yaw"], "O": np.asarray(r["O"], float)}
        bars = _ckpt(
            work,
            f"bars_{run_id}",
            lambda r=r, frm=frm: [
                ku.front_bars(views, frm, u) for u in r["wall_cab"]["units"]
            ],
            log,
        )
        for u, b in zip(r["wall_cab"]["units"], bars, strict=True):
            u["bars"], u["labels"] = b, ku.bar_labels(b)
            log(
                f"kitchen: run {run_id} wall unit {u['s0']:+.3f}..{u['s1']:+.3f} bars {b} -> {u['labels']}"
            )
    run_boxes = []
    for r in runs.values():
        frm = {"yaw": r["yaw"], "O": np.asarray(r["O"], float)}
        s0, s1 = r["s_lo"], r["s_hi"]
        if r.get("tall"):
            s0, s1 = min(s0, r["tall"]["s0"]), max(s1, r["tall"]["s1"])
        run_boxes.append(
            ku.run_box(frm, s0, s1, r["wall"] - 0.1, r["d_front"], 0.0, 2.6)
        )

    # 2. loose items
    loose = sched.get("loose", {})
    ext = (
        C[:, 0].min() - 0.5,
        C[:, 0].max() + 0.5,
        C[:, 1].min() - 0.5,
        C[:, 1].max() + 0.5,
    )
    hm_p = work / "kitchen_hmap.npz"
    if hm_p.exists():
        z = np.load(hm_p)
        hm = {q: z[q] for q in z.files}
    else:
        views1 = list(kg.load_views(ctx.survey, index, kf, sigma=1.0).values())
        t0 = time.time()
        hm = ks.height_map(views1, ext, exclude=run_boxes)
        np.savez_compressed(hm_p, **hm)
        log(f"kitchen: height map in {time.time() - t0:.1f} s")
        del views1
    table = None
    if loose.get("table"):
        table = _ckpt(work, "table", lambda: ks.find_table(views, hm, log), log)
    chairs = []
    if loose.get("chair"):

        def _chairs():
            views1 = list(kg.load_views(ctx.survey, index, kf, sigma=1.0).values())
            return ks.find_chairs(views, views1, hm, table, loose["chair"], log)

        chairs = _ckpt(work, "chairs", _chairs, log)
    case = None
    if loose.get("shelf_bookcase"):

        def _case():
            ex = [dict(b) for b in run_boxes]
            if table:
                ex.append(
                    {
                        "c": np.r_[table["c"], 0.4],
                        "R": kg.Rz(table["th"]),
                        "h": np.r_[table["h"], 0.4],
                    }
                )
            for ch in chairs:
                ex.append(
                    {
                        "c": np.r_[ch["c"], 0.4],
                        "R": kg.Rz(ch["th"]),
                        "h": np.r_[ch["h"], 0.4],
                    }
                )
            yaw = next(iter(runs.values()))["yaw"] if runs else 0.0
            ridges = ksh.search(
                views, yaw, ext, ex, log=log, all_ridges=True, camc=camc
            )
            ridge = ksh.pick(views, ridges, log=log)
            if ridge is None:
                return None
            res = ksh.fit(views, views_s, ridge, camc, log)
            res["ridge"] = [list(map(float, ridge[0])), *ridge[1:]]
            return res

        case = _ckpt(work, "bookcase", _case, log)

    # 3. items
    items = []
    for run_id in sorted(runs):
        items += run_items(run_id, runs[run_id])
    items += loose_items(table, chairs, case, post)
    _number(items)
    counts = {}
    for it in items:
        counts[it["family"]] = counts.get(it["family"], 0) + 1
    want = {}
    for grp in sched.values():
        for fam, n in grp.items():
            want[fam] = want.get(fam, 0) + n
    if counts != want:
        log(f"kitchen: WARNING item counts {counts} differ from the schedule {want}")
    log(f"kitchen: {len(items)} items {counts}")
    return {
        "scene": {
            "items": [
                {q: it[q] for q in ("id", "class", "family", "params", "pose")}
                for it in items
            ]
        },
        "provenance": [
            {"id": it["id"], "source": "measured: " + it["source"]} for it in items
        ],
        "runs": runs,
        "loose": {"table": table, "chairs": chairs, "bookcase": case},
        "inputs": have,
        # layout labels read off kitchen fronts (bars), for the rules stage
        "evidence": [
            {
                "id": it["id"],
                "family": it["family"],
                "dims": it["params"],
                "labels": it["labels"],
            }
            for it in items
            if it.get("labels")
        ],
    }
