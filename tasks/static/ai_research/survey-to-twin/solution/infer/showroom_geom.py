"""Shared geometry for the showroom stages (units.py, closeup.py).

Frames used here:

- mat frame: the folder frame from frames.py (origin at the mat centre, z = 0
  on the printed mat top, so the floor is z = -MAT_TOP).
- room frame ("r"): the mat frame turned about z by the wall yaw `phi`, so
  that r-x runs along the wall and r-y points toward the wall. Its z is
  shifted so that z = 0 is the floor. p_mat = Rz(phi) @ p_r + (0, 0, -MAT_TOP).

Views are (rel, gray float32, T_cw camera<-mat, K = (fx, cx, cy)).
"""

from __future__ import annotations

import itertools

import numpy as np
from scipy import ndimage

from . import chequer, frames, io, pose

N_WIDE = 4
FLOOR = -frames.MAT_TOP


# ------------------------------------------------------------------ views


def mat_cam(survey, index, rel, img=None):
    """Re-detect the mat alone in a wide photo (works around detect_image's
    card-lattice tie that drops the mat in a few wide views)."""
    if img is None:
        img = io.load_rgb(survey, rel)
    K = io.K_of(index, rel)
    try:
        dets = chequer.detect_image(img, specs=(chequer.MAT,), K=K)
    except Exception:  # noqa: BLE001
        return None
    best = None
    for d in dets:
        if d.get("spec") != "mat" or "R" not in d and "rvec" not in d:
            continue
        if d.get("kept", 0) < 30 or d.get("rms", 9) > 0.6:
            continue
        if best is None or (d["kept"], -d["rms"]) > (best["kept"], -best["rms"]):
            best = d
    if best is None:
        return None
    if "rvec" in best:
        rv = np.asarray(best["rvec"], float)
    else:
        rv = pose.rotvec(np.asarray(best["R"], float))
    return {
        "rvec": list(map(float, rv)),
        "t": list(map(float, np.ravel(best["t"]))),
        "rms": float(best["rms"]),
        "kept": int(best["kept"]),
    }


def wide_cams(survey, index, fu, photos, redetect=True):
    """Mat-frame cameras of the wide views {rel: cam dict}, re-detecting misses."""
    out = {}
    for rel in photos[:N_WIDE]:
        d = fu["cams"].get(rel)
        if d is None and redetect:
            d = mat_cam(survey, index, rel)
        if d is not None:
            out[rel] = d
    return out


def load_views(survey, index, cams, colour=False):
    out = []
    for rel, d in cams.items():
        img = io.load_rgb(survey, rel) if colour else io.load_gray(survey, rel)
        out.append(
            (rel, np.asarray(img, np.float32), frames.as_T(d), io.K_of(index, rel))
        )
    return out


def Rz(phi):
    c, s = np.cos(phi), np.sin(phi)
    return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]])


def to_room(views, phi):
    """Re-express view cameras in the room frame (T_cw camera<-room)."""
    M = np.eye(4)
    M[:3, :3] = Rz(phi)
    M[2, 3] = FLOOR
    return [(rel, g, T @ M, K) for rel, g, T, K in views]


def cam_centre(T):
    return -T[:3, :3].T @ T[:3, 3]


# ------------------------------------------------------------------ sampling


def sample(img, T, K, P, order=1):
    """Bilinear samples of img at the projections of points P (..., 3); NaN outside."""
    fx, cx, cy = K
    X = P @ T[:3, :3].T + T[:3, 3]
    z = X[..., 2]
    with np.errstate(divide="ignore", invalid="ignore"):
        u = cx + fx * X[..., 0] / z - 0.5
        v = cy + fx * X[..., 1] / z - 0.5
    h, w = img.shape[:2]
    ok = (z > 0.05) & (u >= 0) & (v >= 0) & (u <= w - 1) & (v <= h - 1)
    out = ndimage.map_coordinates(
        img, [np.where(ok, v, 0).ravel(), np.where(ok, u, 0).ravel()], order=order
    ).reshape(u.shape)
    return np.where(ok, out, np.nan)


def ortho_stack(views, o, u, v, us, vs):
    """Per-view samples on the plane points o + a u + b v for a in us, b in vs.
    Returns (n_views, len(vs), len(us)); row 0 is vs[0]."""
    A, B = np.meshgrid(us, vs)
    P = o + A[..., None] * u + B[..., None] * v
    return np.stack([sample(g, T, K, P) for _, g, T, K in views])


def robust_mean(S, min_n=2):
    with np.errstate(all="ignore"):
        import warnings

        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            m = np.nanmedian(S, 0)
    m[np.isfinite(S).sum(0) < min_n] = np.nan
    return m


# ------------------------------------------------------------------ edges / VPs


def edge_pixels(g, thr=10.0, step=1, sigma=1.2):
    gs = ndimage.gaussian_filter(g, sigma)
    gx = ndimage.sobel(gs, 1) / 8
    gy = ndimage.sobel(gs, 0) / 8
    m = np.hypot(gx, gy)
    mm = m[::step, ::step]
    ys, xs = np.nonzero(mm > thr)
    ys, xs = ys * step, xs * step
    return (
        np.c_[xs + 0.5, ys + 0.5],
        np.c_[gx[ys, xs], gy[ys, xs]] / m[ys, xs, None],
        m[ys, xs],
    )


def edge_pixels_nms(g, thr=10.0, sigma=1.0):
    """Thin edges: gradient-magnitude maxima along the gradient direction, with a
    parabolic sub-pixel offset. Returns (uv pixel-centre coords, unit gradient,
    magnitude)."""
    gs = ndimage.gaussian_filter(g, sigma)
    gx = ndimage.sobel(gs, 1) / 8
    gy = ndimage.sobel(gs, 0) / 8
    m = np.hypot(gx, gy)
    _h, _w = m.shape
    ys, xs = np.nonzero(m[1:-1, 1:-1] > thr)
    ys, xs = ys + 1, xs + 1
    mg = m[ys, xs]
    nx, ny = gx[ys, xs] / mg, gy[ys, xs] / mg
    a = ndimage.map_coordinates(m, [ys + ny, xs + nx], order=1)
    b = ndimage.map_coordinates(m, [ys - ny, xs - nx], order=1)
    k = (mg >= a) & (mg > b)
    ys, xs, mg, nx, ny, a, b = ys[k], xs[k], mg[k], nx[k], ny[k], a[k], b[k]
    den = a - 2 * mg + b
    off = np.where(den < 0, 0.5 * (b - a) / np.where(den < 0, den, -1), 0.0)
    off = np.clip(off, -0.5, 0.5)
    uv = np.c_[xs + 0.5 + off * nx, ys + 0.5 + off * ny]
    return uv, np.c_[nx, ny], mg


def quad_mask(uv, T, K, hx=0.40, hy=0.33, z=0.0, yaw=0.0):
    """Points of uv inside the projected rectangle |x| < hx, |y| < hy (turned by
    yaw) at height z in the frame of T."""
    fx, cx, cy = K
    C = np.array([[-hx, -hy, z], [hx, -hy, z], [hx, hy, z], [-hx, hy, z]])
    C = C @ Rz(yaw).T
    X = C @ T[:3, :3].T + T[:3, 3]
    if np.any(X[:, 2] <= 0.05):
        return np.zeros(len(uv), bool)
    q = np.c_[cx + fx * X[:, 0] / X[:, 2], cy + fx * X[:, 1] / X[:, 2]]
    cr = []
    for i in range(4):
        a, b = q[i], q[(i + 1) % 4]
        cr.append((b[0] - a[0]) * (uv[:, 1] - a[1]) - (b[1] - a[1]) * (uv[:, 0] - a[0]))
    cr = np.stack(cr)
    return np.all(cr > 0, 0) | np.all(cr < 0, 0)


def vp_of(T, K, d):
    fx, cx, cy = K
    dc = T[:3, :3] @ np.asarray(d, float)
    return np.array([fx * dc[0] + cx * dc[2], fx * dc[1] + cy * dc[2], dc[2]])


def toward(uv, vp):
    dv = vp[:2][None, :] - uv * vp[2]
    return dv / (np.linalg.norm(dv, axis=1, keepdims=True) + 1e-12)


def yaw_edges(views):
    E = []
    for _, g, T, K in views:
        uv, gd, m = edge_pixels(g, thr=12.0, step=2, sigma=1.5)
        keep = ~quad_mask(uv, T, K, 0.42, 0.35)
        E.append((uv[keep], gd[keep], np.minimum(m[keep], 40), T, K))
    return E


def _yaw_score(E, phis, tol):
    out = np.zeros(len(phis))
    for uv, gd, w, T, K in E:
        for i, phi in enumerate(phis):
            sc = 0.0
            for a in (phi, phi + np.pi / 2):
                dv = toward(uv, vp_of(T, K, [np.cos(a), np.sin(a), 0.0]))
                sc += np.sum(w * (np.abs(np.sum(gd * dv, 1)) < tol))
            out[i] += sc
    return out


def wall_yaw(views, lo=-0.3, hi=0.3):
    """Manhattan yaw of the room in the mat frame from horizontal vanishing points."""
    E = yaw_edges(views)
    phis = np.arange(lo, hi, 0.005)
    s = _yaw_score(E, phis, 0.02)
    p0 = phis[int(np.argmax(s))]
    fine = np.arange(p0 - 0.006, p0 + 0.0061, 0.0005)
    sf = _yaw_score(E, fine, 0.01)
    # parabolic peak
    i = int(np.argmax(sf))
    if 0 < i < len(sf) - 1:
        a, b, c = sf[i - 1], sf[i], sf[i + 1]
        den = a - 2 * b + c
        off = 0.5 * (a - c) / den if den < 0 else 0.0
    else:
        off = 0.0
    phi = float(fine[i] + off * 0.0005)
    # fold into (-pi/4, pi/4]
    phi = (phi + np.pi / 4) % (np.pi / 2) - np.pi / 4
    return phi


# ------------------------------------------------------------------ 3D line segments


def rays_room(uv, T, K):
    fx, cx, cy = K
    r = np.c_[(uv[:, 0] - cx) / fx, (uv[:, 1] - cy) / fx, np.ones(len(uv))]
    return r @ T[:3, :3]  # rows of R^T r


AXES = {0: (1, 2), 1: (0, 2), 2: (0, 1)}


class ViewEdges:
    """Edge pixels of one room-frame view, shared by the three axes."""

    def __init__(self, view, thr=10.0, sigma=1.0, mask=None):
        self.rel, g, self.T, self.K = view
        uv, gd, m = edge_pixels_nms(g, thr=thr, sigma=sigma)
        if mask is not None:
            k = ~mask(uv, self.T, self.K)
            uv, gd, m = uv[k], gd[k], m[k]
        self.uv, self.gd, self.m = uv, gd, m
        self.r = rays_room(uv, self.T, self.K)
        self.C = cam_centre(self.T)


def axis_segments(E, axis, tol=0.06, bin_rad=1e-3, min_len=25, gap=6):
    """Image segments of 3D lines along room axis `axis` in one view.

    Returns rows (theta, len_px, n, lam0, lam1, pol): theta is the angle of the
    plane through the camera and the line, seen in the plane of the other two
    axes (p, q) = AXES[axis]; lam = r_axis / |r_pq| at the segment ends (so the
    3D line at pq-distance s from the camera spans C_axis + s * lam); pol is the
    mean gradient sign across the line."""
    e = np.zeros(3)
    e[axis] = 1.0
    vp = vp_of(E.T, E.K, e)
    dv = toward(E.uv, vp)
    k = np.abs(np.sum(E.gd * dv, 1)) < tol
    if k.sum() < min_len:
        return np.zeros((0, 6))
    uv, gd, r, dv = E.uv[k], E.gd[k], E.r[k], dv[k]
    p, q = AXES[axis]
    th = np.arctan2(r[:, q], r[:, p])
    lam = r[:, axis] / np.hypot(r[:, p], r[:, q])
    t = np.sum(uv * dv, 1)
    nrm = np.c_[-dv[:, 1], dv[:, 0]]
    pol = np.sign(np.sum(gd * nrm, 1))
    out = []
    for off in (0.0, 0.25, 0.5, 0.75):
        b = np.floor(th / bin_rad + off).astype(np.int64)
        o = np.lexsort((t, b))
        bs, ts = b[o], t[o]
        brk = np.r_[True, (np.diff(bs) != 0) | (np.diff(ts) > gap)]
        rid = np.cumsum(brk) - 1
        n = np.bincount(rid)
        first = np.flatnonzero(brk)
        last = np.r_[first[1:] - 1, len(ts) - 1]
        ln = ts[last] - ts[first]
        ok = ln >= min_len
        thm = np.bincount(rid, weights=th[o]) / n
        pm = np.bincount(rid, weights=pol[o]) / n
        lo = lam[o]
        out.append(np.c_[thm, ln, n, lo[first], lo[last], pm][ok])
    S = np.concatenate(out)
    S = S[np.argsort(-S[:, 1])]
    keep = []
    for i, s in enumerate(S):
        a0, a1 = sorted((s[3], s[4]))
        dup = False
        for j in keep:
            u = S[j]
            b0, b1 = sorted((u[3], u[4]))
            if abs(u[0] - s[0]) < 0.8 * bin_rad and min(a1, b1) > max(a0, b0):
                dup = True
                break
        if not dup:
            keep.append(i)
    S = S[keep]
    S[:, 3:5] = np.sort(S[:, 3:5], 1)
    return S


def _grid_index(v, lo, cell, n):
    i = np.floor((v - lo) / cell).astype(int)
    return i, (i >= 0) & (i < n)


def triangulate(
    Es,
    segs,
    axis,
    prange,
    qrange,
    arange,
    cell=0.003,
    smax=6.0,
    min_views=2,
    peak_frac=0.0,
    min_score=60.0,
):
    """3D lines along `axis` from per-view segments: rasterise each segment's
    plane trace in the (p, q) grid, combine views (sum of the top three, each
    capped at twice the third), take peaks and refine each by least squares on
    the contributing traces. Returns a list of dicts
    {axis, p, q, a0, a1, score, views, pol}."""
    p, q = AXES[axis]
    ps = np.arange(prange[0], prange[1], cell)
    qs = np.arange(qrange[0], qrange[1], cell)
    G = []
    for E, S in zip(Es, segs):
        g = np.zeros((len(qs), len(ps)))
        C = E.C
        st = np.arange(0.2, smax, cell * 0.7)
        for th, ln, n, l0, l1, pol in S:
            P = C[p] + st * np.cos(th)
            Q = C[q] + st * np.sin(th)
            a_lo = C[axis] + st * l0
            a_hi = C[axis] + st * l1
            ok = (a_lo > arange[0] - 0.02) & (a_hi < arange[1] + 0.02)
            ip, okp = _grid_index(P, ps[0], cell, len(ps))
            iq, okq = _grid_index(Q, qs[0], cell, len(qs))
            ok &= okp & okq
            if ok.any():
                np.maximum.at(g, (iq[ok], ip[ok]), ln)
        G.append(ndimage.maximum_filter(g, 3))
    G = np.stack(G)
    srt = np.sort(G, 0)
    k = min(3, len(G))
    top = srt[-k:]
    score = np.minimum(top, 2 * top[0]).sum(0) if k >= 2 else top.sum(0)
    if k >= 2:
        score[srt[-min_views] <= 0] = 0
    iy, ix = peaks2d(score, max(min_score, peak_frac * score.max()), size=5)
    lines = []
    for a, b in zip(iy, ix):
        P0, Q0 = ps[b] + cell / 2, qs[a] + cell / 2
        L = _refine_line(Es, segs, axis, P0, Q0, arange)
        if L is None:
            continue
        L["score"] = float(score[a, b])
        L["q_"] = L["q"]
        if any(
            abs(L["p"] - M["p"]) < 0.003
            and abs(L["q"] - M["q"]) < 0.004
            and min(L["a1"], M["a1"]) > max(L["a0"], M["a0"])
            for M in lines
        ):
            continue
        lines.append(L)
    return lines


def _refine_line(
    Es,
    segs,
    axis,
    P0,
    Q0,
    arange,
    tol=1.0e-3,
    res_tol=0.0015,
    min_views=3,
    min_cover=0.03,
):
    p, q = AXES[axis]
    X = np.array([P0, Q0])
    cand = []
    for vi, (E, S) in enumerate(zip(Es, segs)):
        C = E.C[[p, q]]
        d = X - C
        s = np.hypot(*d)
        th = np.arctan2(d[1], d[0])
        dd = np.abs((S[:, 0] - th + np.pi) % (2 * np.pi) - np.pi)
        for jj in np.flatnonzero(dd < tol + 0.003 / max(s, 0.3)):
            t_ = S[jj, 0]
            cand.append((vi, np.array([-np.sin(t_), np.cos(t_)]), C, jj))
    if len({c[0] for c in cand}) < min_views:
        return None
    keep = list(range(len(cand)))
    for _ in range(3):
        A = np.array([cand[k][1] for k in keep])
        b = np.array([cand[k][1] @ cand[k][2] for k in keep])
        w = np.sqrt([segs[cand[k][0]][cand[k][3], 1] for k in keep])
        X = np.linalg.lstsq(A * w[:, None], b * w, rcond=None)[0]
        res = np.array([abs(c[1] @ X - c[1] @ c[2]) for c in cand])
        new = [k for k in range(len(cand)) if res[k] < res_tol]
        if len({cand[k][0] for k in new}) < min_views:
            return None
        if new == keep:
            break
        keep = new
    used = []
    for k in keep:
        vi, _n, C, jj = cand[k]
        E = Es[vi]
        S = segs[vi]
        s = np.hypot(*(X - C))
        lo = E.C[axis] + s * S[jj, 3]
        hi = E.C[axis] + s * S[jj, 4]
        if hi < arange[0] - 0.02 or lo > arange[1] + 0.02:
            continue
        used.append((vi, lo, hi, S[jj, 5], S[jj, 1], res[k]))
    if len({u[0] for u in used}) < min_views:
        return None
    iv = [(u[1], u[2]) for u in used]
    a0, a1, cover = _support_extent(iv, [u[0] for u in used], need=min_views)
    if cover < min_cover:
        return None
    w = np.array([u[4] for u in used])
    return {
        "axis": axis,
        "p": float(X[0]),
        "q": float(X[1]),
        "a0": a0,
        "a1": a1,
        "cover": cover,
        "views": sorted({u[0] for u in used}),
        "n": len(used),
        "rms_mm": float(
            np.sqrt(np.average(np.array([u[5] for u in used]) ** 2, weights=w)) * 1000
        ),
        "len_px": float(w.sum()),
        "pol": float(np.average([u[3] for u in used], weights=w)),
        "iv": [(int(u[0]), float(u[1]), float(u[2]), float(u[3])) for u in used],
    }


def _support_extent(iv, vid, need=2):
    """Extent along the line covered by intervals of at least `need` distinct
    views, and the covered length."""
    ev = sorted({x for a, b in iv for x in (a, b)})
    best = None
    cover = 0.0
    for a, b in itertools.pairwise(ev):
        m = 0.5 * (a + b)
        cov = {v for (lo, hi), v in zip(iv, vid) if lo <= m <= hi}
        if len(cov) >= need:
            cover += b - a
            best = (a, b) if best is None else (min(best[0], a), max(best[1], b))
    if best is None:
        return 0.0, 0.0, 0.0
    return float(best[0]), float(best[1]), float(cover)


def peaks2d(S, thr, size=7):
    mx = ndimage.maximum_filter(S, size=size)
    ys, xs = np.nonzero((S == mx) & (S > thr))
    o = np.argsort(-S[ys, xs])
    return ys[o], xs[o]
