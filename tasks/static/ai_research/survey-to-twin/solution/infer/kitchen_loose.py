"""Kitchen loose items: table and chairs from a plane-sweep height map, then
rectangle fits on fine orthophotos of their tops.

Everything is in the datum frame. A plane sweep over horizontal planes gives
each floor cell the height where the views agree best (lowest median
absolute deviation over views). Seats and table tops are the textured flat
surfaces that win there; the floor itself is checked at z = 0 so floor
texture that aliases to some height is rejected.
"""

from __future__ import annotations

import math

import numpy as np
from scipy import ndimage

from . import kitchen_geom as kg
from . import kitchen_runs as kr


def hplane(ext, z):
    x0, x1, y0, y1 = ext
    return {
        "o": [0.0, 0.0, z],
        "u": [1.0, 0.0, 0.0],
        "v": [0.0, 1.0, 0.0],
        "extent": (x0, x1, y0, y1),
    }


def sweep_cost(views, ext, s, zs, boxes=(), agg=5):
    """(nz, H, W) aggregated MAD cost of horizontal planes at heights zs."""
    out = []
    for z in zs:
        _, mad, _ = kg.robust_spread(
            kg.plane_stack(hplane(ext, z), views, s, boxes), min_n=4
        )
        out.append(np.where(np.isfinite(mad), mad, 40.0))
    C = np.array(out, np.float32)
    if agg > 1:
        C = ndimage.uniform_filter(C, (1, agg, agg))
    return C


def grid_xy(ext, s, shape):
    x0, _x1, _y0, y1 = ext
    xs = x0 + (np.arange(shape[1]) + 0.5) * s
    ys = y1 - (np.arange(shape[0]) + 0.5) * s
    return xs, ys


def min_rect(P, lo=3, hi=97):
    """Minimum-area rectangle of points (robust percentiles): (theta, centre, half sizes)."""
    best = None
    for th in np.radians(np.arange(0.0, 90.0, 0.5)):
        a = np.array([math.cos(th), math.sin(th)])
        b = np.array([-a[1], a[0]])
        u, v = P @ a, P @ b
        u0, u1 = np.percentile(u, [lo, hi])
        v0, v1 = np.percentile(v, [lo, hi])
        area = (u1 - u0) * (v1 - v0)
        if best is None or area < best[0]:
            best = (
                area,
                th,
                (u0 + u1) / 2 * a + (v0 + v1) / 2 * b,
                ((u1 - u0) / 2, (v1 - v0) / 2),
            )
    return best[1], best[2], np.array(best[3])


def refine_rect(views, z, th, c, h, boxes=(), s=0.002, win=0.04, iters=3, log=None):
    """Edge refinement of a horizontal rectangle at height z.

    th: direction of the rectangle's first axis a; c: centre (2,); h: half sizes
    along (a, b). Each side moves to the strongest edge within +-win of it, and
    the yaw follows the mean slope of the four edge lines."""
    c = np.asarray(c, float).copy()
    h = np.asarray(h, float).copy()
    for it in range(iters):
        fr = {"yaw": th, "O": c}
        m = win + 0.01
        med, _ = kr.ortho_h(
            views, fr, z, -h[0] - m, h[0] + m, -h[1] - m, h[1] + m, s, boxes
        )
        H, W = med.shape
        sv = -h[0] - m + (np.arange(W) + 0.5) * s
        dv = h[1] + m - (np.arange(H) + 0.5) * s
        gs = kr.row_edges(med, axis=1)
        gd = kr.row_edges(med, axis=0)
        new = {}
        slopes = []
        for side in ("s-", "s+", "d-", "d+"):
            if side[0] == "s":
                sel_r = np.abs(dv) < 0.6 * h[1]
                prof = np.abs(kr.nanmed(gs[sel_r], 0))
                coord = sv
                e0 = -h[0] if side == "s-" else h[0]
            else:
                sel_c = np.abs(sv) < 0.6 * h[0]
                prof = np.abs(kr.nanmed(gd[:, sel_c], 1))
                coord = dv
                e0 = -h[1] if side == "d-" else h[1]
            ok = np.abs(coord - e0) <= win
            p = np.where(ok, np.nan_to_num(prof, nan=-1), -1)
            k = int(np.argmax(p))
            kk = kr.subpix_peak(p, k)
            pos = float(coord[0] + (kk) * (coord[1] - coord[0]))
            new[side] = (pos, float(p[k]))
            # per-line slope
            if side[0] == "s":
                ci = k
                rows = np.flatnonzero(sel_r)
                pts = []
                for r in rows[::3]:
                    lo, hi = max(1, ci - 6), min(W - 1, ci + 7)
                    seg = np.abs(gs[r, lo:hi])
                    if np.isfinite(seg).all() and seg.max() > 0:
                        pts.append((dv[r], sv[lo + int(np.argmax(seg))]))
                if len(pts) > 10:
                    P = np.array(pts)
                    sl = np.polyfit(P[:, 0], P[:, 1], 1)[0]
                    slopes.append(-sl)
            else:
                ri = k
                cols = np.flatnonzero(sel_c)
                pts = []
                for cc in cols[::3]:
                    lo, hi = max(1, ri - 6), min(H - 1, ri + 7)
                    seg = np.abs(gd[lo:hi, cc])
                    if np.isfinite(seg).all() and seg.max() > 0:
                        pts.append((sv[cc], dv[lo + int(np.argmax(seg))]))
                if len(pts) > 10:
                    P = np.array(pts)
                    sl = np.polyfit(P[:, 0], P[:, 1], 1)[0]
                    slopes.append(sl)
        s_lo, s_hi = new["s-"][0], new["s+"][0]
        d_lo, d_hi = new["d-"][0], new["d+"][0]
        a, f = kr.axes(th)
        c = c + (s_lo + s_hi) / 2 * a + (d_lo + d_hi) / 2 * f
        h = np.array([(s_hi - s_lo) / 2, (d_hi - d_lo) / 2])
        dth = float(np.median(slopes)) if slopes else 0.0
        if log:
            log(
                f"    rect pass {it}: th {math.degrees(th):.2f} h {h[0]:.4f},{h[1]:.4f} dth {math.degrees(dth):+.3f} "
                f"contrast {[round(new[k][1], 1) for k in new]}"
            )
        th = th + math.atan(dth)
        if abs(dth) < 2e-4 and it > 0:
            break
    return th, c, h, {k: v[1] for k, v in new.items()}


def local_top_mask(views, c, z, R=0.45, s=0.01, dz=0.04, boxes=()):
    """Cells around c where the plane at z is photo-consistent and clearly better
    than the planes dz above and below: (mask, xs, ys)."""
    ext = (c[0] - R, c[0] + R, c[1] - R, c[1] + R)
    mads = []
    for zz in (z - dz, z, z + dz):
        _, mad, _ = kg.robust_spread(
            kg.plane_stack(hplane(ext, zz), views, s, boxes), min_n=3
        )
        mads.append(ndimage.uniform_filter(np.where(np.isfinite(mad), mad, 60.0), 3))
    lo, mid, hi = mads
    m = (mid < 0.6 * np.minimum(lo, hi)) & (mid < 12.0)
    m = ndimage.binary_opening(m, iterations=1)
    lab, n = ndimage.label(m)
    if n == 0:
        return m, None
    H, W = m.shape
    xs, ys = grid_xy(ext, s, (H, W))
    # keep the component nearest c
    cy, cx = (c[1] - ys[0]) / -s, (c[0] - xs[0]) / s
    best, bd = 0, 1e9
    for i in range(1, n + 1):
        rr, cc = np.nonzero(lab == i)
        if len(rr) < 30:
            continue
        dd = np.min((rr - cy) ** 2 + (cc - cx) ** 2)
        if dd < bd:
            best, bd = i, dd
    if best == 0:
        return m, None
    keep = lab == best
    X, Y = np.meshgrid(xs, ys)
    return keep, np.c_[X[keep], Y[keep]]


def refine_z(views, th, c, h, z0, span=0.02, step=0.001, s=0.005, boxes=()):
    """Height of a flat textured top by a fine sweep of the inner 70% of the rectangle."""
    fr = {"yaw": th, "O": np.asarray(c, float)}
    zs = np.arange(z0 - span, z0 + span + 1e-9, step)
    cost = []
    for z in zs:
        _, mad = kr.ortho_h(
            views, fr, z, -0.7 * h[0], 0.7 * h[0], -0.7 * h[1], 0.7 * h[1], s, boxes
        )
        cost.append(np.nanmean(mad) if np.isfinite(mad).any() else np.inf)
    cost = np.array(cost)
    k = int(np.argmin(cost))
    kk = kr.subpix_peak(-cost, k)
    return float(zs[0] + kk * step), cost


def side_score(views, th, c, h, z0, z1, inset=0.015, s=0.004, boxes=()):
    """Median MAD on the vertical plane just inside each side: {side: mad}."""
    a, f = kr.axes(th)
    out = {}
    for side, (n, ext, half) in {
        "s-": (-a, h[0], h[1]),
        "s+": (a, h[0], h[1]),
        "d-": (-f, h[1], h[0]),
        "d+": (f, h[1], h[0]),
    }.items():
        o = np.asarray(c, float) + (ext - inset) * n
        u = np.array([-n[1], n[0]])
        pl = {
            "o": [o[0], o[1], 0.0],
            "u": [u[0], u[1], 0.0],
            "v": [0.0, 0.0, 1.0],
            "extent": (-0.85 * half, 0.85 * half, z0, z1),
        }
        _med, mad, _ = kg.robust_spread(kg.plane_stack(pl, views, s, boxes))
        out[side] = float(np.nanmedian(mad)) if np.isfinite(mad).any() else 99.0
    return out


def back_top(views, th, c, h, side, z0, z1, inset=0.015, s=0.002, boxes=()):
    """Top of a chair back: the highest strong row edge on the back plane."""
    a, f = kr.axes(th)
    n, half = {"s-": (-a, h[1]), "s+": (a, h[1]), "d-": (-f, h[0]), "d+": (f, h[0])}[
        side
    ]
    ext = h[0] if side[0] == "s" else h[1]
    o = np.asarray(c, float) + (ext - inset) * n
    u = np.array([-n[1], n[0]])
    pl = {
        "o": [o[0], o[1], 0.0],
        "u": [u[0], u[1], 0.0],
        "v": [0.0, 0.0, 1.0],
        "extent": (-0.8 * half, 0.8 * half, z0, z1),
    }
    med, mad, _ = kg.robust_spread(kg.plane_stack(pl, views, s, boxes))
    g = kr.row_edges(med)
    prof = np.abs(kr.nanmed(g, 1))
    mrow = kr.nanmed(mad, 1)
    zv = z1 - (np.arange(len(prof)) + 0.5) * s
    return zv, prof, mrow
