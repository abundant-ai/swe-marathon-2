"""Kitchen runs: worktop tops, run frames, wall planes, fronts and gaps.

A run frame is {"yaw", "O"}: a = (cos yaw, sin yaw) runs along the run (the
units' own +X), f = (-sin yaw, cos yaw) points out of the fronts, and a run
coordinate (s, d) is (a . (p - O), f . (p - O)) in plan.
"""

from __future__ import annotations

import math

import numpy as np
from scipy import ndimage

from . import chequer
from . import kitchen_geom as kg


def axes(yaw):
    return np.array([math.cos(yaw), math.sin(yaw)]), np.array(
        [-math.sin(yaw), math.cos(yaw)]
    )


def run_plane_h(fr, z, s0, s1, d0, d1):
    """Horizontal plane at height z in run coordinates: columns along a, rows from +d (top) down."""
    a, f = axes(fr["yaw"])
    O = np.asarray(fr["O"], float)
    return {
        "o": [O[0], O[1], z],
        "u": [a[0], a[1], 0.0],
        "v": [f[0], f[1], 0.0],
        "extent": (s0, s1, d0, d1),
    }


def run_plane_v(fr, d, s0, s1, z0, z1):
    """Vertical plane at run offset d, seen from the front: columns along a, rows from top down."""
    a, f = axes(fr["yaw"])
    O = np.asarray(fr["O"], float) + d * f
    return {
        "o": [O[0], O[1], 0.0],
        "u": [a[0], a[1], 0.0],
        "v": [0.0, 0.0, 1.0],
        "extent": (s0, s1, z0, z1),
    }


def to_world(fr, s, d):
    a, f = axes(fr["yaw"])
    return np.asarray(fr["O"], float) + s * a + d * f


def mat_mask_h(fr, z, s0, s1, d0, d1, s, boards, margin=0.02):
    """True where a horizontal run plane pixel lies on a board (mat) footprint at about this z."""
    P = kg.plane_points(run_plane_h(fr, z, s0, s1, d0, d1), s)
    m = np.zeros(P.shape[:2], bool)
    for T in boards:
        if abs(T[2, 3] - z) > 0.05:
            continue
        hx, hy = chequer.half_extent(chequer.MAT)
        q = (P - T[:3, 3]) @ T[:3, :3]
        m |= (np.abs(q[..., 0]) < hx + margin) & (np.abs(q[..., 1]) < hy + margin)
    return m


def dominant_angle(img, mask=None):
    """Dominant edge direction (radians, mod pi/2) from a structure tensor histogram."""
    g = ndimage.gaussian_filter(np.nan_to_num(img, nan=np.nanmedian(img)), 1.0)
    gx = ndimage.sobel(g, 1)
    gy = ndimage.sobel(g, 0)
    w = np.hypot(gx, gy)
    ok = np.isfinite(img)
    if mask is not None:
        ok &= ~mask
    ok = ndimage.binary_erosion(ok, iterations=3)
    th = np.arctan2(gy, gx)[ok] % (np.pi / 2)
    ww = w[ok]
    bins = np.linspace(0, np.pi / 2, 181)
    h, _ = np.histogram(th, bins, weights=ww)
    h = ndimage.gaussian_filter1d(h, 1.5, mode="wrap")
    k = int(np.argmax(h))
    return (bins[k] + bins[k + 1]) / 2


def subpix_peak(p, k):
    if 0 < k < len(p) - 1:
        den = p[k - 1] - 2 * p[k] + p[k + 1]
        if abs(den) > 1e-12:
            return k + float(np.clip(0.5 * (p[k - 1] - p[k + 1]) / den, -0.5, 0.5))
    return float(k)


def row_edges(img, axis=0, sigma=1.0):
    """Signed derivative of the image along `axis` (rows by default), NaN-safe."""
    g = ndimage.gaussian_filter(np.nan_to_num(img, nan=0.0), sigma)
    okm = ndimage.gaussian_filter(np.isfinite(img).astype(float), sigma)
    with np.errstate(all="ignore"):
        g = g / okm
    out = np.gradient(g, axis=axis)
    out[~np.isfinite(img)] = np.nan
    return out


def nanmed(a, axis=None):
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        return np.nanmedian(a, axis)


def peak_near(prof, k0, win, sign=0):
    """Index (sub-px) of the strongest |prof| (or signed) peak within k0 +- win."""
    lo, hi = max(1, int(k0 - win)), min(len(prof) - 1, int(k0 + win) + 1)
    p = np.nan_to_num(prof * sign if sign else np.abs(prof), nan=-1e9)
    if hi <= lo:
        return float(k0)
    k = lo + int(np.argmax(p[lo:hi]))
    return subpix_peak(p, k)


# ------------------------------------------------------------------ worktop from the top ortho


def ortho_h(views, fr, z, s0, s1, d0, d1, s, boxes=()):
    st = kg.plane_stack(run_plane_h(fr, z, s0, s1, d0, d1), views, s, boxes)
    med, mad, _n = kg.robust_spread(st)
    return med, mad


def worktop_top(views, Tb, boards, camc, log=print):
    """Worktop plane, yaw, front edge, back crease and ends from orthophotos of
    the plane through the mat lying on it.

    Tb: world <- board of the mat on the worktop. Returns a dict in a run frame
    whose O is the mat centre: yaw, O, z_top, d_front, d_crease, s_lo, s_hi."""
    z = float(Tb[2, 3] - frames_mat_top())
    c = Tb[:2, 3].copy()
    # 1. coarse ortho, dominant direction
    s = 0.005
    R = 1.6
    fr0 = {"yaw": 0.0, "O": c}
    med, _ = ortho_h(views, fr0, z, -R, R, -R, R, s)
    m = mat_mask_h(fr0, z, -R, R, -R, R, s, boards)
    th_w = -dominant_angle(med, m)
    to = camc - c
    cands = [th_w + k * math.pi / 2 for k in range(4)]
    fdirs = [np.array([math.cos(t), math.sin(t)]) for t in cands]
    f = fdirs[int(np.argmax([fd @ to for fd in fdirs]))]
    yaw = math.atan2(-f[0], f[1])
    log(f"  worktop plane z={z:.4f}, coarse yaw {math.degrees(yaw):.2f} deg")
    s = 0.002
    # mat footprint in run coordinates
    hx, hy = chequer.half_extent(chequer.MAT)
    corners = (
        np.array([[sx * hx, sy * hy, 0, 1] for sx in (-1, 1) for sy in (-1, 1)]) @ Tb.T
    )
    for it in range(3):
        fr = {"yaw": yaw, "O": c}
        a, fv = axes(yaw)
        ms = (corners[:, :2] - c) @ a
        md = (corners[:, :2] - c) @ fv
        # 2. rows: signed d-derivative over columns beside the mat
        D0, D1 = -0.95, 0.95
        S0, S1 = ms.min() - 0.45, ms.max() + 0.45
        med, _ = ortho_h(views, fr, z, S0, S1, D0, D1, s)
        mm = mat_mask_h(fr, z, S0, S1, D0, D1, s, boards)
        g = row_edges(med)
        g[ndimage.binary_dilation(mm, iterations=4)] = np.nan
        H = med.shape[0]
        dv = D1 - (np.arange(H) + 0.5) * s
        prof = np.abs(nanmed(g, 1))
        pf = np.where(dv > md.max() + 0.01, prof, -1)
        pb = np.where(dv < md.min() - 0.01, prof, -1)
        k_f = subpix_peak(np.nan_to_num(pf, nan=-1), int(np.nanargmax(pf)))
        k_b = subpix_peak(np.nan_to_num(pb, nan=-1), int(np.nanargmax(pb)))
        d_front = float(D1 - (k_f + 0.5) * s)
        d_crease = float(D1 - (k_b + 0.5) * s)
        # 3. ends: column derivative over the worktop rows
        E0, E1 = -2.4, 2.4
        r0, r1 = d_crease + 0.03, d_front - 0.03
        medc, _ = ortho_h(views, fr, z, E0, E1, r0, r1, s)
        mmc = mat_mask_h(fr, z, E0, E1, r0, r1, s, boards)
        gc = row_edges(medc, axis=1)
        gc[ndimage.binary_dilation(mmc, iterations=4)] = np.nan
        cprof = np.abs(nanmed(gc, 0))
        sv = E0 + (np.arange(medc.shape[1]) + 0.5) * s
        pl = np.where(sv < ms.min() - 0.01, cprof, -1)
        ph = np.where(sv > ms.max() + 0.01, cprof, -1)
        k_lo = subpix_peak(np.nan_to_num(pl, nan=-1), int(np.nanargmax(pl)))
        k_hi = subpix_peak(np.nan_to_num(ph, nan=-1), int(np.nanargmax(ph)))
        s_lo = float(E0 + (k_lo + 0.5) * s)
        s_hi = float(E0 + (k_hi + 0.5) * s)
        # 4. front edge per column -> slope -> yaw correction
        F0, F1 = d_front - 0.03, d_front + 0.03
        medf, _ = ortho_h(views, fr, z, s_lo + 0.03, s_hi - 0.03, F0, F1, s)
        mmf = mat_mask_h(fr, z, s_lo + 0.03, s_hi - 0.03, F0, F1, s, boards)
        gf = row_edges(medf)
        gf[ndimage.binary_dilation(mmf, iterations=4)] = np.nan
        sgn = np.sign(nanmed(gf[medf.shape[0] // 2 - 3 : medf.shape[0] // 2 + 4], None))
        ks, ss = [], []
        for cc in range(0, medf.shape[1], 3):
            col = gf[:, cc] * sgn
            if np.isfinite(col).mean() < 0.9:
                continue
            k = int(np.nanargmax(col))
            if 2 <= k < len(col) - 2:
                ks.append(subpix_peak(np.nan_to_num(col, nan=-1e9), k))
                ss.append(s_lo + 0.03 + (cc + 0.5) * s)
        ks, ss = np.array(ks), np.array(ss)
        dd = F1 - (ks + 0.5) * s
        A = np.c_[ss, np.ones_like(ss)]
        keep = np.ones(len(ss), bool)
        floor_tol = 0.0015  # residual cut never tighter than this
        for _ in range(4):
            coef = np.linalg.lstsq(A[keep], dd[keep], rcond=None)[0]
            r = dd - A @ coef
            keep = np.abs(r) < max(3 * 1.4826 * np.median(np.abs(r[keep])), floor_tol)
        slope = float(coef[0])
        log(
            f"  pass {it}: yaw {math.degrees(yaw):.3f} front {d_front:+.4f} crease {d_crease:+.4f} "
            f"s {s_lo:+.4f}..{s_hi:+.4f}; slope {slope:+.5f} ({keep.sum()}/{len(keep)} cols)"
        )
        out = {
            "yaw": yaw,
            "O": c.tolist(),
            "z_top": z,
            "d_front": d_front,
            "d_crease": d_crease,
            "s_lo": s_lo,
            "s_hi": s_hi,
            "front_line": [float(coef[1]), slope],
            "front_contrast": float(prof[round(k_f)]),
            "crease_contrast": float(prof[round(k_b)]),
        }
        if abs(slope) < 3e-4:
            break
        yaw = yaw + math.atan(slope)
    return out


def frames_mat_top():
    from . import frames

    return frames.MAT_TOP
