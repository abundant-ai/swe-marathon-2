"""Kitchen runs, part two: worktop ends and thickness, wall plane, cabinet
fronts, unit gaps segmented to the schedule count, the tall unit and the
wall cabinets.

Everything works on orthophotos of planes in a run frame (see kitchen_runs).
A run coordinate is (s along the run, d out of the fronts, z up).
"""

from __future__ import annotations

import itertools

import numpy as np
from scipy import ndimage

from . import kitchen_geom as kg
from . import kitchen_runs as kr


def P3(frm, s, d, z):
    return np.r_[kr.to_world(frm, s, d), z]


def run_box(frm, s0, s1, d0, d1, z0, z1) -> dict:
    """Occluder box in run coordinates."""
    c = np.r_[kr.to_world(frm, (s0 + s1) / 2, (d0 + d1) / 2), (z0 + z1) / 2]
    return {
        "c": c,
        "R": kg.Rz(frm["yaw"]),
        "h": np.array([(s1 - s0) / 2, (d1 - d0) / 2, (z1 - z0) / 2]),
    }


def plane_ortho(views, frm, d, s0, s1, z0, z1, s, boxes=(), min_n=3):
    med, mad, _n = kg.robust_spread(
        kg.plane_stack(kr.run_plane_v(frm, d, s0, s1, z0, z1), views, s, boxes), min_n
    )
    zv = z1 - (np.arange(med.shape[0]) + 0.5) * s
    sv = s0 + (np.arange(med.shape[1]) + 0.5) * s
    return med, mad, sv, zv


def focus(med, erode=2):
    fill = float(np.nanmedian(med)) if np.isfinite(med).any() else 0.0
    gg = ndimage.gaussian_gradient_magnitude(np.nan_to_num(med, nan=fill), 1.0)
    ok = np.isfinite(med)
    if erode:
        ok = ndimage.binary_erosion(ok, iterations=erode)
    return float(np.mean(gg[ok] ** 2)) if ok.any() else 0.0


# ------------------------------------------------------------------ worktop


def refine_ends(views, w, log=None):
    """Worktop ends and front edge by a multi-view edge fit: the two end lines on
    the front face and the top front edge."""
    frm = {"yaw": w["yaw"], "O": np.asarray(w["O"], float)}
    _a, f = kr.axes(w["yaw"])
    z, df = w["z_top"], w["d_front"]
    up = np.array([0, 0, 1.0])
    nf = np.r_[f, 0]

    def model(x):
        out = []
        for se in (x[0], x[1]):
            out.append(
                {
                    "seg": [P3(frm, se, df, z - 0.004), P3(frm, se, df, z - 0.034)],
                    "facing": (P3(frm, se, df, z), nf),
                }
            )
        out.append(
            {
                "seg": [P3(frm, x[0] + 0.05, x[2], z), P3(frm, x[1] - 0.05, x[2], z)],
                "facing": (P3(frm, 0, x[2], z), up),
            }
        )
        return out

    x, info = kg.fit_edges([w["s_lo"], w["s_hi"], df], model, views, log=log)
    if (
        info.get("n", 0) < 30
        or abs(x[0] - w["s_lo"]) > 0.03
        or abs(x[1] - w["s_hi"]) > 0.03
        or abs(x[2] - df) > 0.02
    ):
        return {
            "s_lo": w["s_lo"],
            "s_hi": w["s_hi"],
            "d_front": df,
            "fit": info,
            "used": "ortho",
        }
    # the end lines sit against neighbours (tall units, walls); average with the ortho ends
    return {
        "s_lo": float((x[0] + w["s_lo"]) / 2),
        "s_hi": float((x[1] + w["s_hi"]) / 2),
        "d_front": float(x[2]),
        "fit": info,
        "used": "edge fit + ortho mean",
    }


def thickness(views, frm, w):
    """Underside of the worktop: the strongest row edge on its front face below the top."""
    s = 0.001
    z1 = w["z_top"] + 0.01
    med, _mad, _sv, zv = plane_ortho(
        views,
        frm,
        w["d_front"],
        w["s_lo"] + 0.05,
        w["s_hi"] - 0.05,
        w["z_top"] - 0.12,
        z1,
        s,
    )
    prof = np.abs(kr.nanmed(kr.row_edges(med), 1))
    ok = (zv > w["z_top"] - 0.08) & (zv < w["z_top"] - 0.015)
    p = np.where(ok, np.nan_to_num(prof, nan=-1), -1)
    k = int(np.argmax(p))
    kk = kr.subpix_peak(p, k)
    zu = float(z1 - (kk + 0.5) * s)
    return {
        "z_under": zu,
        "contrast": float(p[k]),
        "median": float(np.nanmedian(prof[ok])),
    }


def wall_plane(views, frm, w):
    """Back wall offset: a focus peak of vertical planes above the worktop near the
    back crease; with no pronounced peak (plain wall) the crease itself."""
    dc = w["d_crease"]
    st = 0.002
    ds = np.arange(dc - 0.06, dc + 0.02, st)
    fo = []
    for d in ds:
        med, _mad, _, _ = plane_ortho(
            views,
            frm,
            d,
            w["s_lo"] + 0.05,
            w["s_hi"] - 0.05,
            w["z_top"] + 0.15,
            w["z_top"] + 0.5,
            0.003,
        )
        fo.append(focus(med, 0))
    fo = np.array(fo)
    k = int(np.argmax(fo))
    ratio = float(fo[k] / (np.median(fo) + 1e-9))
    if 0 < k < len(fo) - 1 and ratio > 1.08:
        kk = kr.subpix_peak(fo, k)
        return {"wall": float(ds[0] + kk * st), "how": "focus peak", "ratio": ratio}
    return {"wall": float(dc), "how": "worktop back crease", "ratio": ratio}


# ------------------------------------------------------------------ cabinet fronts and gaps


def gap_profile(views, frm, d, S0, S1, bands, k, boxes=(), s=0.001):
    """Per-view valley profile along s, robustly normalised per view and averaged.

    A gap between two fronts is a dark narrow valley in every view; texture
    differs between views, so each view is normalised by its own noise."""
    tot = None
    for z0, z1 in bands:
        st = kg.plane_stack(kr.run_plane_v(frm, d, S0, S1, z0, z1), views, s, boxes)
        sv = S0 + (np.arange(st.shape[2]) + 0.5) * s
        acc = np.zeros(st.shape[2])
        wsum = np.zeros(st.shape[2])
        for i in range(st.shape[0]):
            im = st[i]
            ok = np.isfinite(im)
            if ok.mean() < 0.05:
                continue
            Im = np.where(ok, im, np.nanmedian(im))
            B = ndimage.gaussian_filter1d(Im, 0.8, axis=1)
            v = np.minimum(np.roll(B, k, 1), np.roll(B, -k, 1)) - B
            okc = ok & np.roll(ok, k, 1) & np.roll(ok, -k, 1)
            v[~okc] = np.nan
            cnt = okc.sum(0)
            good = cnt > 0.3 * im.shape[0]
            if good.sum() < 50:
                continue
            q = np.where(good, kr.nanmed(v, 0), np.nan)
            noise = 1.4826 * np.nanmedian(np.abs(q - np.nanmedian(q))) + 1e-6
            acc += np.nan_to_num(np.clip((q - np.nanmedian(q)) / noise, -3, 30))
            wsum += good
        prof = acc / np.maximum(wsum, 1)
        tot = prof if tot is None else np.maximum(tot, prof)
    tot[:8] = 0
    tot[-8:] = 0
    return sv, tot


def peaks(sv, prof, n=14, sep=0.015):
    step = sv[1] - sv[0]
    out = []
    for i in np.argsort(-prof):
        if prof[i] <= 0:
            break
        if all(abs(i - j) * step > sep for j, _ in out):
            out.append((int(i), float(prof[i])))
        if len(out) >= n:
            break
    return [(float(sv[0] + kr.subpix_peak(prof, i) * step), p) for i, p in out]


def segment(pk, lo, hi, n_units, min_w=0.25, mid_tol=0.012):
    """Choose n_units-1 gaps between lo and hi from candidate peaks.

    Score: strength of the chosen gaps minus strong peaks left unexplained.
    A peak within mid_tol of a unit's midpoint is a door-pair meeting line and
    is explained."""
    inner = [(p, v) for p, v in pk if lo + min_w * 0.8 < p < hi - min_w * 0.8]
    if n_units <= 1:
        return [lo, hi], {"gaps": [], "score": 0.0}
    if len(inner) < n_units - 1:
        return list(np.linspace(lo, hi, n_units + 1)), {
            "gaps": [],
            "score": -1.0,
            "why": "too few peaks",
        }
    vmax = max(v for _, v in inner)
    best = None
    for comb in itertools.combinations(sorted(inner), n_units - 1):
        b = [lo] + [p for p, _ in comb] + [hi]
        wid = np.diff(b)
        if wid.min() < min_w:
            continue
        mids = (np.array(b[:-1]) + np.array(b[1:])) / 2
        sc = sum(v for _, v in comb)
        for p, v in inner:
            if any(abs(p - q) < 1e-9 for q, _ in comb):
                continue
            if np.min(np.abs(mids - p)) <= mid_tol:
                sc += v  # a door pair meeting on the unit centre line
            elif v > 0.3 * vmax:
                sc -= v
        if best is None or sc > best[0]:
            best = (sc, b)
    if best is None:
        return list(np.linspace(lo, hi, n_units + 1)), {
            "gaps": [],
            "score": -1.0,
            "why": "no admissible split",
        }
    return best[1], {"score": float(best[0])}


def front_plane(views, frm, w, boxes, log=None):
    """Cabinet front offset d. A MAD sweep below the handles; if it has a clear
    minimum that is the front, otherwise the offset where unit gaps are sharpest."""
    s = 0.002
    ds = np.arange(w["d_front"] - 0.16, w["d_front"] + 1e-4, 0.004)
    mads = []
    for d in ds:
        _med, mad, _, _ = plane_ortho(
            views, frm, d, w["s_lo"] + 0.03, w["s_hi"] - 0.03, 0.09, 0.27, s, boxes
        )
        mads.append(float(np.nanmedian(mad)))
    mads = np.array(mads)
    k = int(np.argmin(mads))
    ratio = float(mads[k] / np.median(mads))
    if log:
        log(
            f"    front MAD sweep min {mads[k]:.2f} at {ds[k]:+.3f} (ratio {ratio:.2f})"
        )
    if 0 < k < len(ds) - 1 and ratio < 0.75:
        kk = kr.subpix_peak(-mads, k)
        return {"d": float(ds[0] + kk * 0.004), "how": "MAD minimum", "ratio": ratio}
    # gap sharpness sweep
    zb = [(0.1, min(0.68, w["z_under"] - 0.05))]
    res = []
    for d in np.arange(w["d_front"] - 0.135, w["d_front"] - 0.06, 0.004):
        _sv, prof = gap_profile(
            views, frm, d, w["s_lo"] - 0.03, w["s_hi"] + 0.03, zb, 3, boxes, s=0.002
        )
        top = sorted(prof)[-6:]
        res.append((float(np.mean(top)), float(d)))
    vals = np.array([r[0] for r in res])
    k = int(np.argmax(vals))
    kk = kr.subpix_peak(vals, k)
    d = res[0][1] + kk * 0.004
    if log:
        log(f"    front gap sweep best {vals[k]:.2f} at {d:+.3f}")
    return {"d": float(d), "how": "gap sharpness", "ratio": ratio}


def beyond_end(views, frm, w, front, side, boxes):
    """Photo-consistency of the front plane above the worktop just past one end
    (a tall unit continues the fronts there; open wall does not)."""
    e = w["s_hi"] if side > 0 else w["s_lo"]
    s0, s1 = (e + 0.05, e + 0.45) if side > 0 else (e - 0.45, e - 0.05)
    med, mad, _, _ = plane_ortho(
        views, frm, front, s0, s1, w["z_top"] + 0.15, w["z_top"] + 0.9, 0.004, boxes
    )
    return {
        "mad": float(np.nanmedian(mad)) if np.isfinite(mad).any() else 99.0,
        "focus": focus(med),
    }


def column_edges(views, frm, d, s0, s1, z0, z1, s=0.002, boxes=()):
    med, mad, sv, zv = plane_ortho(views, frm, d, s0, s1, z0, z1, s, boxes)
    prof = np.abs(kr.nanmed(kr.row_edges(med, axis=1), 0))
    return sv, prof, med, mad, zv


def row_profile(views, frm, d, s0, s1, z0, z1, s=0.002, boxes=()):
    med, mad, _sv, zv = plane_ortho(views, frm, d, s0, s1, z0, z1, s, boxes)
    med = np.where(
        np.isfinite(mad), med, np.nan
    )  # rows seen by fewer than 3 views end the profile
    prof = np.abs(kr.nanmed(kr.row_edges(med), 1))
    return zv, prof, kr.nanmed(mad, 1)


def view_row_profile(views, frm, d, s0, s1, z0, z1, s=0.002, boxes=(), pad=4):
    """Row-edge strength on a run plane, taken per view and then averaged over the views that
    see each row with margin. Unlike row_profile it keeps edges seen by only one or two views
    (the top of a wall cabinet sits above most camera frusta)."""
    return plane_view_rows(
        views, kr.run_plane_v(frm, d, s0, s1, z0, z1), z1, s, boxes, pad
    )


def plane_view_rows(views, plane, z1, s=0.002, boxes=(), pad=4):
    """view_row_profile for any vertical plane dict whose v axis is +z and whose top is z1."""
    st = kg.plane_stack(plane, views, s, boxes)
    if st.ndim == 4:
        st = st.mean(-1)
    rows = []
    for g in st:
        ok = ndimage.binary_erosion(np.isfinite(g), np.ones((2 * pad + 1, 1), bool))
        if ok.sum() < 20:
            continue
        e = np.where(ok, np.abs(kr.row_edges(g)), np.nan)
        cov = ok.mean(1)
        rows.append(np.where(cov > 0.5, kr.nanmed(e, 1), np.nan))
    zv = z1 - (np.arange(st.shape[1]) + 0.5) * s
    if not rows:
        return zv, np.zeros(len(zv)), np.zeros(len(zv))
    R = np.array(rows)
    with np.errstate(all="ignore"):
        import warnings

        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            prof = np.nanmean(R, 0)
    return zv, np.nan_to_num(prof), np.isfinite(R).sum(0)


def lowest_peak(coord, prof, lo, hi, k_med=7.0):
    """Lowest-z local maximum in [lo, hi] standing k_med times above the profile median
    (coord descending: row 0 is the highest z). Falls back to the strongest."""
    p = np.nan_to_num(prof)
    base = float(np.median(p[p > 0])) if (p > 0).any() else 0.0
    ok = (coord >= min(lo, hi)) & (coord <= max(lo, hi))
    cand = [
        i
        for i in range(1, len(p) - 1)
        if ok[i] and p[i] >= p[i - 1] and p[i] >= p[i + 1] and p[i] > k_med * base
    ]
    if not cand:
        return strongest(coord, prof, lo, hi)
    i = max(cand)  # largest row index = lowest z
    return float(coord[0] + kr.subpix_peak(p, i) * (coord[1] - coord[0])), float(
        p[i] / max(base, 1e-6)
    )


def strongest(coord, prof, lo, hi):
    ok = (coord >= min(lo, hi)) & (coord <= max(lo, hi))
    if not ok.any():
        return None, 0.0
    p = np.where(ok, np.nan_to_num(prof, nan=-1), -1)
    k = int(np.argmax(p))
    kk = kr.subpix_peak(p, k)
    return float(coord[0] + kk * (coord[1] - coord[0])), float(p[k])


def tall_unit(views, views_s, frm, w, front, side, inner, boxes, log=None):
    """Outer side and top of a tall unit beyond the run end at `inner`."""
    s0, s1 = (inner + 0.25, inner + 1.1) if side > 0 else (inner - 1.1, inner - 0.25)
    sv, prof, *_ = column_edges(
        views, frm, front, s0, s1, w["z_top"] + 0.1, w["z_top"] + 0.9, 0.002, boxes
    )
    outer, con = strongest(sv, prof, s0, s1)
    _a, f = kr.axes(frm["yaw"])
    nf = np.r_[f, 0]

    def model(x):
        return [
            {
                "seg": [P3(frm, x[0], front, 0.15), P3(frm, x[0], front, 2.0)],
                "facing": (P3(frm, x[0], front, 1.0), nf),
            }
        ]

    x, info = kg.fit_edges([outer], model, views_s, boxes=boxes)
    if log:
        log(f"    tall outer: column edge {outer:+.4f}, edge fit {x[0]:+.4f} ({info})")
    if info.get("n", 0) >= 20 and abs(x[0] - outer) < 0.02:
        outer = float(x[0])
    lo, hi = sorted((inner, outer))
    zv, rp, _ = row_profile(
        views, frm, front, lo + 0.04, hi - 0.04, w["z_top"] + 0.6, 2.6, 0.002, boxes
    )
    top, tcon = strongest(zv, rp, w["z_top"] + 0.7, 2.55)
    if log:
        log(
            f"    tall: outer {outer:+.4f} (contrast {con:.1f}), top {top:.4f} (contrast {tcon:.1f})"
        )
    return {"s0": lo, "s1": hi, "top": top}


def wall_cabinets(views, frm, w, wall, n_units, base_bounds, boxes, log=None):
    """Wall cabinet run: front offset, unit gaps, bottoms and tops."""
    S0, S1 = base_bounds[0] - 0.15, base_bounds[-1] + 0.15
    ds = np.arange(wall + 0.22, wall + 0.46, 0.004)
    mads = []
    for d in ds:
        _med, mad, _, _ = plane_ortho(
            views,
            frm,
            d,
            base_bounds[0] + 0.03,
            base_bounds[-1] - 0.03,
            1.9,
            2.08,
            0.003,
            boxes,
        )
        mads.append(float(np.nanmedian(mad)))
    mads = np.array(mads)
    k = int(np.argmin(mads))
    front = float(ds[0] + kr.subpix_peak(-mads, k) * 0.004)
    if log:
        log(
            f"    wall cabinets front {front:+.4f} (MAD {mads[k]:.2f}, median {np.median(mads):.2f})"
        )
    # ends: strongest column edges near the base run ends
    sv, cprof, *_ = column_edges(views, frm, front, S0, S1, 1.9, 2.08, 0.002, boxes)
    e0, _ = strongest(sv, cprof, base_bounds[0] - 0.12, base_bounds[0] + 0.12)
    e1, _ = strongest(sv, cprof, base_bounds[-1] - 0.12, base_bounds[-1] + 0.12)
    svg, gp = gap_profile(
        views, frm, front, e0 - 0.02, e1 + 0.02, [(1.9, 2.08)], 3, boxes
    )
    pk = peaks(svg, gp)
    bounds, info = segment(pk, e0, e1, n_units)
    if log:
        log(
            f"    wall cabinets ends {e0:+.4f} {e1:+.4f}; peaks {[(round(p, 4), round(v, 1)) for p, v in sorted(pk)]}"
        )
        log(f"    wall cabinets bounds {[round(b, 4) for b in bounds]}")
    units = []
    for lo, hi in itertools.pairwise(bounds):
        # per-unit front
        st = 0.002
        dd = np.arange(front - 0.03, front + 0.03 + st / 2, st)
        um = []
        for d in dd:
            _med, mad, _, _ = plane_ortho(
                views, frm, d, lo + 0.04, hi - 0.04, 1.9, 2.08, 0.003, boxes
            )
            um.append(float(np.nanmedian(mad)))
        um = np.array(um)
        kk = int(np.argmin(um))
        uf = (
            float(dd[0] + kr.subpix_peak(-um, kk) * st)
            if 0 < kk < len(dd) - 1
            else front
        )
        zv, rp, _ = row_profile(
            views, frm, uf, lo + 0.04, hi - 0.04, w["z_top"] + 0.3, 2.6, 0.002, boxes
        )
        bot, bc = strongest(zv, rp, w["z_top"] + 0.35, 1.88)
        zv2, rp2, _ = view_row_profile(
            views, frm, uf, lo + 0.04, hi - 0.04, bot + 0.1, 2.6, 0.002, boxes
        )
        top, tc = lowest_peak(zv2, rp2, bot + 0.15, 2.55)
        units.append(
            {
                "s0": lo,
                "s1": hi,
                "front": uf,
                "bottom": bot,
                "top": top,
                "contrast": [bc, tc],
            }
        )
        if log:
            log(
                f"    wall unit {lo:+.3f}..{hi:+.3f}: front {uf:+.4f} bottom {bot:.4f} ({bc:.1f}) top {top:.4f} ({tc:.1f})"
            )
    return {"front": front, "bounds": bounds, "units": units, "seg": info}


def measure_run(views, views_s, w, counts, log=None):
    """Everything about one run given its worktop-top measurement `w`."""
    log = log or (lambda m: None)
    frm = {"yaw": w["yaw"], "O": np.asarray(w["O"], float)}
    out = dict(w)
    out.update(refine_ends(views_s, w))
    log(
        f"  ends {out['s_lo']:+.4f} {out['s_hi']:+.4f} front {out['d_front']:+.4f} ({out['used']})"
    )
    out.update(thickness(views, frm, out))
    log(f"  worktop underside z {out['z_under']:.4f}")
    wp = wall_plane(views, frm, out)
    out["wall"], out["wall_how"] = wp["wall"], wp["how"]
    log(f"  wall {out['wall']:+.4f} ({wp['how']}, focus ratio {wp['ratio']:.2f})")
    wt = run_box(
        frm,
        out["s_lo"],
        out["s_hi"],
        out["wall"],
        out["d_front"],
        out["z_under"],
        out["z_top"],
    )
    boxes = [wt]
    fp = front_plane(views, frm, out, boxes, log)
    out["front"], out["front_how"] = fp["d"], fp["how"]
    log(f"  base fronts at d {out['front']:+.4f} ({fp['how']})")
    nb = counts.get("base_cabinet", 0)
    nt = counts.get("tall_cabinet", 0)
    nw = counts.get("wall_cabinet", 0)
    # base gaps
    zu = out["z_under"]
    sv, prof = gap_profile(
        views,
        frm,
        out["front"],
        out["s_lo"] - 0.03,
        out["s_hi"] + 0.03,
        [(0.1, min(0.68, zu - 0.15)), (min(0.72, zu - 0.12), zu - 0.02)],
        3,
        boxes,
    )
    pk = peaks(sv, prof)
    bounds, _info = segment(pk, out["s_lo"], out["s_hi"], nb)
    log(f"  base gap peaks {[(round(p, 4), round(v, 1)) for p, v in sorted(pk)]}")
    log(f"  base bounds {[round(b, 4) for b in bounds]}")
    out["base_bounds"] = [float(b) for b in bounds]
    out["tall"] = None
    if nt:
        sc = {
            sd: beyond_end(views, frm, out, out["front"], sd, boxes) for sd in (-1, 1)
        }
        side = min(sc, key=lambda q: sc[q]["mad"] / (sc[q]["focus"] + 1e-6) ** 0.5)
        log(f"  tall side scores {sc} -> {side:+d}")
        inner = out["s_hi"] if side > 0 else out["s_lo"]
        out["tall"] = tall_unit(
            views, views_s, frm, out, out["front"], side, inner, boxes, log
        )
        out["tall"]["side"] = side
    out["wall_cab"] = None
    if nw:
        tb = []
        if out["tall"]:
            t = out["tall"]
            tb = [
                run_box(frm, t["s0"], t["s1"], out["wall"], out["front"], 0.0, t["top"])
            ]
        out["wall_cab"] = wall_cabinets(
            views, frm, out, out["wall"], nw, out["base_bounds"], boxes + tb, log
        )
    return out


# ------------------------------------------------------------------ bars


def bar_blobs(med, s=0.002, dark=0.5, margin=0.01):
    """Dark elongated blobs (handle bars) on a front's median ortho: pixels
    darker than `dark` x the front's own grey level below it, 8 to 80 cm
    long, at most 5 cm thick and 3.5 times longer than thick. Returns
    ["vertical" | "horizontal", ...] longest first."""
    ok = np.isfinite(med)
    if ok.mean() < 0.5:
        return []
    ref = float(np.nanmedian(med))
    D = ndimage.gaussian_filter(np.where(ok, ref - med, 0.0), 1.0)
    m = round(margin / s)
    D[:m] = D[-m:] = 0
    D[:, :m] = D[:, -m:] = 0
    lab, _n = ndimage.label(D > dark * ref)
    out = []
    for sl in ndimage.find_objects(lab):
        ez = (sl[0].stop - sl[0].start) * s
        ex = (sl[1].stop - sl[1].start) * s
        L, W = max(ex, ez), min(ex, ez)
        if 0.08 <= L <= 0.8 and W <= 0.05 and L >= 3.5 * W:
            out.append((L, "vertical" if ez > ex else "horizontal"))
    return [o for _L, o in sorted(out, reverse=True)]


# planes 15 to 40 mm in front of a door, 5 mm apart
BAR_PLANES = tuple(0.005 * k for k in range(3, 9))


def front_bars(views, frm, u, boxes=(), offs=BAR_PLANES):
    """Handle bars on one unit's front (u: s0, s1, bottom, top, front). Bars
    stand a few cm proud of the door, so the front is imaged on planes 15 to
    40 mm in front of it; the bar count per orientation is the vote over
    those planes."""
    votes = []
    for off in offs:
        med, _mad, _sv, _zv = plane_ortho(
            views,
            frm,
            u["front"] + off,
            u["s0"],
            u["s1"],
            u["bottom"],
            u["top"],
            0.002,
            boxes,
        )
        b = bar_blobs(med)
        votes.append((b.count("vertical"), b.count("horizontal")))
    nv, nh = max(set(votes), key=votes.count)
    return {
        "vertical": nv,
        "horizontal": nh,
        "agree": votes.count((nv, nh)),
        "planes": len(votes),
    }


def bar_labels(bars):
    """Layout labels a front's bars give: a lone horizontal bar is a flap,
    one or two vertical bars are that many doors across (one bar per door)."""
    nv, nh = bars["vertical"], bars["horizontal"]
    if 2 * bars["agree"] <= bars["planes"]:
        return None
    if nh == 1 and nv == 0:
        return {"flap": True}
    if nh == 0 and nv in (1, 2):
        return {"flap": False, "doors_across": nv}
    return None
