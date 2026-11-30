"""Kitchen loose items with a flat textured top: the table and the chairs.

A plane-sweep height map over the room (kitchen_loose.sweep_cost) gives
candidate tops; each is fitted with a rectangle on a fine orthophoto of the
top (kitchen_loose.refine_rect). A chair's back is the side whose vertical
plane is photo-consistent above the seat while planes just in front of and
behind it are not.
"""

from __future__ import annotations

import math

import numpy as np
from scipy import ndimage

from . import kitchen_geom as kg
from . import kitchen_loose as kl
from . import kitchen_runs as kr
from . import kitchen_units as ku


def in_boxes(X, Y, boxes, margin=0.0):
    m = np.zeros(X.shape, bool)
    for b in boxes:
        R = np.asarray(b["R"])
        q = np.stack([X - b["c"][0], Y - b["c"][1]], -1)
        u = q @ R[:2, 0]
        v = q @ R[:2, 1]
        m |= (np.abs(u) < b["h"][0] + margin) & (np.abs(v) < b["h"][1] + margin)
    return m


def height_map(views1, ext, s=0.02, zs=None, exclude=()):
    zs = np.arange(0.36, 0.961, 0.005) if zs is None else zs
    C = kl.sweep_cost(views1, ext, s, zs)
    C0 = kl.sweep_cost(views1, ext, s, [0.0])[0]
    k = np.argmin(C, 0)
    best = np.take_along_axis(C, k[None], 0)[0]
    conf = np.median(C, 0) / (best + 0.5)
    xs, ys = kl.grid_xy(ext, s, k.shape)
    X, Y = np.meshgrid(xs, ys)
    excl = in_boxes(X, Y, exclude, 0.05)
    notfloor = (C0 > 1.5 * best) & ~excl
    return {
        "zs": zs,
        "k": k,
        "z": zs[k],
        "conf": conf,
        "notfloor": notfloor,
        "excl": excl,
        "X": X,
        "Y": Y,
    }


def blobs(hm, zc, min_area, tol=0.011, nf_frac=0.2):
    """Connected level sets |z - zc| < tol outside the excluded boxes that are mostly not floor.

    notfloor itself is patchy on a textured top (the floor plane can be locally consistent
    through it), so it only vets whole components instead of masking pixels."""
    z, conf, nf, _X, _Y = (hm[q] for q in ("z", "conf", "notfloor", "X", "Y"))
    excl = hm.get("excl", np.zeros(z.shape, bool))
    m = ndimage.binary_opening(
        (conf > 1.5) & ~excl & (np.abs(z - zc) < tol), iterations=1
    )
    lab, n = ndimage.label(m)
    out = []
    for i in range(1, n + 1):
        msk = lab == i
        a = int(msk.sum())
        if a >= min_area and nf[msk].mean() >= nf_frac:
            out.append((a, msk))
    return sorted(out, key=lambda q: -q[0])


def find_table(views, hm, log=None):
    zs, k, z, conf, nf, X, Y = (
        hm[q] for q in ("zs", "k", "z", "conf", "notfloor", "X", "Y")
    )
    mm = (conf > 2) & nf & (z > 0.6) & (z < 0.86)
    hist = np.bincount(k[mm], minlength=len(zs))
    zt = zs[int(np.argmax(hist))]
    bl = blobs(hm, zt, 30)
    if not bl:
        return None
    msk = bl[0][1]
    P = np.c_[X[msk], Y[msk]]
    zt = float(np.median(z[msk]))
    th, c, h = kl.min_rect(P)
    th, c, h, _ = kl.refine_rect(views, zt, th, c, h, win=0.2)
    zt, _ = kl.refine_z(views, th, c, h, zt)
    th, c, h, con = kl.refine_rect(views, zt, th, c, h, win=0.02)
    if h[1] > h[0]:
        th += math.pi / 2
        h = h[::-1]
    th = (th + math.pi / 2) % math.pi - math.pi / 2
    if log:
        log(
            f"  table: top z {zt:.4f} centre {np.round(c, 4).tolist()} size {2 * h[0]:.4f} x {2 * h[1]:.4f} "
            f"yaw {math.degrees(th):.2f}"
        )
    return {
        "th": float(th),
        "c": [float(v) for v in c],
        "h": [float(v) for v in h],
        "z": float(zt),
        "contrast": {q: float(v) for q, v in con.items()},
    }


def side_vec(th, side):
    a, f = kr.axes(th)
    return {"s-": -a, "s+": a, "d-": -f, "d+": f}[side]


def vplane(views, c, n, off, half, z0, z1, s=0.004, boxes=()):
    """Median and MAD of the vertical plane through c + off*n, facing n, half-width half."""
    o = np.asarray(c, float) + off * n
    u = np.array([-n[1], n[0]])
    pl = {
        "o": [o[0], o[1], 0.0],
        "u": [u[0], u[1], 0.0],
        "v": [0.0, 0.0, 1.0],
        "extent": (-half, half, z0, z1),
    }
    med, mad, _ = kg.robust_spread(kg.plane_stack(pl, views, s, boxes))
    return med, mad


def _sides(h):
    return {
        "s-": (h[0], h[1]),
        "s+": (h[0], h[1]),
        "d-": (h[1], h[0]),
        "d+": (h[1], h[0]),
    }


def chair_back(views, th, c, h, z, boxes=(), log=None):
    out = {}
    for side, (ext, lat) in _sides(h).items():
        n = side_vec(th, side)
        m = {}
        for off in (-0.10, -0.015, 0.06):
            _, mad = vplane(
                views, c, n, ext + off, 0.8 * lat, z + 0.12, z + 0.38, 0.004, boxes
            )
            m[off] = float(np.nanmedian(mad)) if np.isfinite(mad).any() else 99.0
        out[side] = m[-0.015] / max(min(m[-0.10], m[0.06]), 1e-3)
    side = min(out, key=out.get)
    if log:
        log(
            f"    back side selectivity {[(q, round(v, 2)) for q, v in out.items()]} -> {side}"
        )
    return side, out


def chair_back_plane(views, th, c, h, z, side, boxes=()):
    """Offset of the back from the seat centre along the side normal: MAD minimum."""
    n = side_vec(th, side)
    ext, lat = _sides(h)[side]
    offs = np.arange(ext - 0.12, ext + 0.1, 0.004)
    mads = []
    for off in offs:
        _, mad = vplane(views, c, n, off, 0.8 * lat, z + 0.08, z + 0.38, 0.003, boxes)
        mads.append(float(np.nanmedian(mad)) if np.isfinite(mad).any() else 99.0)
    mads = np.array(mads)
    k = int(np.argmin(mads))
    return float(offs[0] + kr.subpix_peak(-mads, k) * 0.004), mads


def chair_top(views, th, c, h, z, side, off, boxes=()):
    """Top of the back: the row edge on the back plane that the median ortho and the
    per-view edge profiles agree on (geometric mean of the two, each scaled to its max).

    The median ortho alone can lock onto a texture or shadow edge a little above the
    real top when the views see the back from one side; that edge sits at different
    heights in different views, so the per-view mean does not peak there."""
    n = side_vec(th, side)
    _, lat = _sides(h)[side]
    s = 0.002
    z0, z1 = z + 0.15, z + 0.8
    med, mad = vplane(views, c, n, off - 0.005, 0.7 * lat, z0, z1, s, boxes)
    med = np.where(np.isfinite(mad), med, np.nan)
    prof = np.abs(kr.nanmed(kr.row_edges(med), 1))
    p = np.nan_to_num(prof, nan=0.0)
    thr = 0.45 * p.max()
    cand = [
        i
        for i in range(1, len(p) - 1)
        if p[i] >= thr and p[i] >= p[i - 1] and p[i] >= p[i + 1]
    ]
    i = min(cand) if cand else int(np.argmax(p))  # first row = highest z
    top = float(z1 - (kr.subpix_peak(p, i) + 0.5) * s)
    rows = np.flatnonzero(np.isfinite(mad).any(1))
    cover = z1 - (rows.min() + 0.5) * s if len(rows) else z0
    o = np.asarray(c, float) + (off - 0.005) * n
    u = np.array([-n[1], n[0]])
    half = 0.7 * lat
    pl = {
        "o": [o[0], o[1], 0.0],
        "u": [u[0], u[1], 0.0],
        "v": [0.0, 0.0, 1.0],
        "extent": (-half, half, z0, z1),
    }
    _zv, pv, _ = ku.plane_view_rows(views, pl, z1, s, boxes)
    if top <= cover - 0.03 and pv.max() > 0 and p.max() > 0:
        both = np.sqrt(
            ndimage.maximum_filter1d(p, 5)
            / p.max()
            * ndimage.maximum_filter1d(pv, 5)
            / pv.max()
        )
        k = int(np.argmax(both))
        w0 = max(k - 4, 1)
        j = w0 + int(np.argmax(pv[w0 : k + 5]))
        if 0 < j < len(pv) - 1:
            top = float(z1 - (kr.subpix_peak(pv, j) + 0.5) * s)
    if top > cover - 0.03:
        # the 3-view coverage ends at (or below) the edge: use per-view row edges, highest strong peak
        base = float(np.median(pv[pv > 0])) if (pv > 0).any() else 0.0
        cand = [
            j
            for j in range(1, len(pv) - 1)
            if pv[j] >= pv[j - 1] and pv[j] >= pv[j + 1] and pv[j] > 7 * base
        ]
        if cand:
            j = min(cand)
            top = float(z1 - (kr.subpix_peak(pv, j) + 0.5) * s)
    return top, p


def _view_peaks(g, coord, lo, hi, rel=0.1, floor=1.5):
    """Sub-pixel |g| peaks of one view's lateral edge profile with lo <= |coord| <= hi.

    The relative threshold is taken per side, so a strong edge on one side does
    not hide the other."""
    gg = np.nan_to_num(np.abs(g), nan=0.0)
    step = coord[1] - coord[0]
    out = []
    for ok in ((coord >= lo) & (coord <= hi), (coord <= -lo) & (coord >= -hi)):
        if not ok.any():
            continue
        thr = max(floor, rel * float(gg[ok].max()))
        for j in np.flatnonzero(ok):
            if (
                0 < j < len(gg) - 1
                and gg[j] >= thr
                and gg[j] >= gg[j - 1]
                and gg[j] > gg[j + 1]
            ):
                out.append(
                    (float(coord[0] + kr.subpix_peak(gg, j) * step), float(gg[j]))
                )
    return out


def lateral_edges(
    views, th, c, h, z, side, boxes=(), s=0.002, inner=0.15, outer=0.36, log=None
):
    """Lateral seat edges (the sides that are not the back or the front) by per-view consensus.

    The edge of the seat top lies at the seat height, so it projects to the same
    place on the horizontal plane through the top in every view. Beyond it each
    view sees the seat's side face or the floor, and where that band ends depends
    on the view's height and distance. In the median orthophoto those band ends
    are often stronger than the real edge, so every view's lateral edge profile is
    peak-picked on its own and each side takes the position that the most views
    agree on (Gaussian vote, sigma 2 mm, one vote per view). Returns lateral
    coordinates (lo, hi) relative to c along the lateral axis, the axis, and the
    vote counts, or None where fewer than two views agree."""
    lat_is_s = side[0] == "d"
    a, f = kr.axes(th)
    hd = h[1] if lat_is_s else h[0]  # half depth: rows used for the profile
    R = outer + 0.01
    fr = {"yaw": th, "O": np.asarray(c, float)}
    if lat_is_s:
        pl = kr.run_plane_h(fr, z, -R, R, -0.6 * hd, 0.6 * hd)
    else:
        pl = kr.run_plane_h(fr, z, -0.6 * hd, 0.6 * hd, -R, R)
    st = kg.plane_stack(pl, views, s, boxes)
    if lat_is_s:
        coord = -R + (np.arange(st.shape[2]) + 0.5) * s
    else:
        coord = R - (np.arange(st.shape[1]) + 0.5) * s
    peaks = []
    for im in st:
        fin = np.isfinite(im)
        if fin.mean() < 0.05:
            continue
        if lat_is_s:
            g = kr.nanmed(kr.row_edges(im, axis=1), 0)
            cov = fin.mean(0)
        else:
            g = kr.nanmed(kr.row_edges(im, axis=0), 1)
            cov = fin.mean(1)
        g = np.where(cov >= 0.3, g, np.nan)
        peaks.append(_view_peaks(g, coord, inner, outer))
    grid = np.arange(-outer, outer + 1e-9, 0.0005)
    sig = 0.002
    vote = np.zeros_like(grid)
    for pk in peaks:
        if not pk:
            continue
        P = np.array([p for p, _ in pk])
        S = np.minimum(1.0, np.array([q for _, q in pk]) / 3.0)
        k = np.exp(-0.5 * ((grid[:, None] - P[None]) / sig) ** 2) * S[None]
        vote += k.max(1)
    res = {"axis": (a if lat_is_s else f).tolist(), "lo": None, "hi": None}
    for name, sel in (("lo", (grid <= -inner)), ("hi", (grid >= inner))):
        v = np.where(sel, vote, -1.0)
        j = int(np.argmax(v))
        if v[j] < 2.0:
            continue
        # refine: mean of the peaks (one per view) within 2 mm of the vote maximum
        near = []
        for pk in peaks:
            d = [p for p, _ in pk if abs(p - grid[j]) <= 0.003]
            if d:
                near.append(min(d, key=lambda p: abs(p - grid[j])))
        res[name] = float(np.mean(near))
        res[name + "_votes"] = float(v[j])
        res[name + "_views"] = len(near)
    if log:
        log(
            f"    lateral consensus lo {res['lo']} ({res.get('lo_votes', 0):.1f} votes) "
            f"hi {res['hi']} ({res.get('hi_votes', 0):.1f} votes) from {sum(1 for p in peaks if p)} views"
        )
    return res


def find_chairs(views, views1, hm, table, n_chairs, log=None):
    zs, k, z, conf, nf, X, Y = (
        hm[q] for q in ("zs", "k", "z", "conf", "notfloor", "X", "Y")
    )
    boxes = []
    if table:
        boxes = [
            {
                "c": np.r_[table["c"], table["z"] - 0.01],
                "R": kg.Rz(table["th"]),
                "h": np.array([table["h"][0], table["h"][1], 0.01]),
            }
        ]
    band = (conf > 1.5) & nf & (z > 0.37) & (z < 0.56)
    hist = ndimage.gaussian_filter1d(
        np.bincount(k[band], minlength=len(zs)).astype(float), 1.0
    )
    modes = [
        i
        for i in range(1, len(zs) - 1)
        if hist[i] >= hist[i - 1] and hist[i] >= hist[i + 1] and hist[i] > 20
    ]
    cands = []
    for mi in modes:
        for a, msk in blobs(hm, zs[mi], 60):
            if a < 900:  # a seat is well under 0.36 m2
                cands.append((a, float(zs[mi]), np.c_[X[msk], Y[msk]]))
    if log:
        log(
            f"  chair seat modes {[round(float(zs[i]), 3) for i in modes]}, {len(cands)} candidates"
        )
    found = []
    for area, zc, P in sorted(cands, key=lambda q: -q[0]):
        if any(np.hypot(*(P.mean(0) - np.array(f["c"]))) < 0.2 for f in found):
            continue
        _, P2 = kl.local_top_mask(views1, P.mean(0), zc, boxes=boxes)
        if P2 is None:
            continue
        _, c0, h0 = kl.min_rect(P2)
        if not (0.08 < h0.min() and h0.max() < 0.45):
            continue
        if any(np.hypot(*(c0 - np.array(f["c"]))) < 0.2 for f in found):
            continue
        best = None
        for thd in range(0, 90, 6):
            try:
                th2, c2, h2, con = kl.refine_rect(
                    views,
                    zc,
                    math.radians(thd),
                    c0,
                    np.array([0.22, 0.22]),
                    boxes=boxes,
                    win=0.08,
                    iters=2,
                )
            except Exception:  # noqa: BLE001, S112 - a failed fit just drops this candidate
                continue
            sc = sum(con.values())
            if best is None or sc > best[0]:
                best = (sc, th2, c2, h2)
        if best is None:
            continue
        _, th, c, h = best
        try:
            zc2, _ = kl.refine_z(views, th, c, h, zc, boxes=boxes)
            th, c, h, con = kl.refine_rect(
                views, zc2, th, c, h, boxes=boxes, win=0.02, iters=2
            )
        except Exception:  # noqa: BLE001, S112 - a failed fit just drops this candidate
            continue
        if not (0.1 < h.min() and h.max() < 0.4):
            continue
        found.append(
            {
                "th": float(th),
                "c": [float(v) for v in c],
                "h": [float(v) for v in h],
                "z": float(zc2),
                "contrast": float(sum(con.values())),
                "area": area,
            }
        )
        if log:
            log(
                f"   seat z {zc2:.4f} c {np.round(c, 3).tolist()} h {np.round(h, 4).tolist()} "
                f"th {math.degrees(th):.1f} contrast {sum(con.values()):.1f}"
            )
    found = sorted(found, key=lambda f: -f["contrast"])[:n_chairs]
    for f in found:
        th, c, h, zc = f["th"], np.array(f["c"]), np.array(f["h"]), f["z"]
        side, _ = chair_back(views, th, c, h, zc, boxes, log)
        lat = lateral_edges(views, th, c, h, zc, side, boxes, log=log)
        if (
            lat["lo"] is not None
            and lat["hi"] is not None
            and 0.3 < lat["hi"] - lat["lo"] < 0.75
        ):
            c = c + 0.5 * (lat["lo"] + lat["hi"]) * np.asarray(lat["axis"])
            h = h.copy()
            h[0 if side[0] == "d" else 1] = 0.5 * (lat["hi"] - lat["lo"])
            f.update(c=[float(v) for v in c], h=[float(v) for v in h], lateral=lat)
        off, _ = chair_back_plane(views, th, c, h, zc, side, boxes)
        top, _ = chair_top(views, th, c, h, zc, side, off, boxes)
        n = side_vec(th, side)
        fwd = -n
        f.update(
            side=side,
            back_off=off,
            back_top=top,
            width=float(2 * _sides(h)[side][1]),
            origin=[float(v) for v in (c + off * n)],
            yaw=float(math.atan2(-fwd[0], fwd[1])),
        )
        if log:
            log(
                f"    chair back {side} at {off:+.4f}, top {top:.4f}, width {f['width']:.4f}"
            )
    return found
