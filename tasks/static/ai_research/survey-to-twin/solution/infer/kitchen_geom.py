"""Geometry helpers for the kitchen stage: views, plane stacks and box models.

A view is (img, T_cw, K) as in edges.py. A box is {"c", "R", "h"} (centre,
axes as columns, half sizes), the occluder format of edges.orthophoto.
"""

from __future__ import annotations

import math

import numpy as np
from scipy import ndimage

from . import frames, io
from .edges import project, ray_box_t


def load_views(survey, index, kframes, rgb: bool = False, sigma: float = 0.0) -> dict:
    """{rel: (img, T_cw, K)} for every kitchen photo with a camera."""
    out = {}
    for rel, cam in kframes["cams"].items():
        img = io.load_rgb(survey, rel) if rgb else io.load_gray(survey, rel)
        img = np.asarray(img, np.float32)
        if sigma and not rgb:
            img = ndimage.gaussian_filter(img, sigma)
        out[rel] = (img, frames.as_T(cam), io.K_of(index, rel))
    return out


def cam_centre(T) -> np.ndarray:
    return -T[:3, :3].T @ T[:3, 3]


def Rz(yaw: float) -> np.ndarray:
    c, s = math.cos(yaw), math.sin(yaw)
    return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]])


def box(lo, hi, yaw: float = 0.0, t=(0.0, 0.0, 0.0)) -> dict:
    """World box from a family-local min/max corner and a pose."""
    lo, hi = np.asarray(lo, float), np.asarray(hi, float)
    R = Rz(yaw)
    return {"c": R @ ((lo + hi) / 2) + np.asarray(t, float), "R": R, "h": (hi - lo) / 2}


def plane_points(plane, s):
    o, u, v = (np.asarray(plane[k], float) for k in ("o", "u", "v"))
    u0, u1, v0, v1 = plane["extent"]
    W = max(1, round((u1 - u0) / s))
    H = max(1, round((v1 - v0) / s))
    cu = u0 + (np.arange(W) + 0.5) * s
    rv = v1 - (np.arange(H) + 0.5) * s
    return o + cu[None, :, None] * u + rv[:, None, None] * v  # (H, W, 3)


def visible(P, T, K, shape, boxes=(), eps: float = 0.006):
    """(uv, ok) for world points P (N, 3) in one view, rays checked against boxes."""
    uv, z = project(T, K, P)
    h, w = shape[:2]
    q = uv - 0.5
    ok = (
        (z > 0.05)
        & (q[:, 0] >= 0)
        & (q[:, 1] >= 0)
        & (q[:, 0] <= w - 1)
        & (q[:, 1] <= h - 1)
    )
    if len(boxes) and ok.any():
        cam = cam_centre(T)
        idx = np.flatnonzero(ok)
        dv = P[idx] - cam
        dist = np.linalg.norm(dv, axis=1)
        dv /= dist[:, None]
        blocked = np.zeros(len(idx), bool)
        for b in boxes:
            blocked |= ray_box_t(cam, dv, b) < dist - eps
        ok[idx[blocked]] = False
    return uv, ok


def sample(img, uv):
    q = uv - 0.5
    if img.ndim == 2:
        return ndimage.map_coordinates(img, [q[:, 1], q[:, 0]], order=1)
    return np.stack(
        [
            ndimage.map_coordinates(img[..., c], [q[:, 1], q[:, 0]], order=1)
            for c in range(img.shape[2])
        ],
        -1,
    )


def plane_stack(plane, views, s, boxes=()):
    """Per-view samples of a plane grid: (n_views, H, W[, C]) float32, NaN where unseen."""
    P = plane_points(plane, s)
    H, W = P.shape[:2]
    Pf = P.reshape(-1, 3)
    C = views[0][0].shape[2] if views[0][0].ndim == 3 else 0
    st = np.full((len(views), H * W) + ((C,) if C else ()), np.nan, np.float32)
    for i, (img, T, K) in enumerate(views):
        uv, ok = visible(Pf, T, K, img.shape, boxes)
        if ok.any():
            st[i, ok] = sample(img, uv[ok])
    return st.reshape((len(views), H, W) + ((C,) if C else ()))


def robust_spread(st, min_n: int = 3):
    """Median and median absolute deviation over views (axis 0); NaN where fewer than min_n."""
    with np.errstate(all="ignore"):
        import warnings

        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            med = np.nanmedian(st, 0)
            mad = np.nanmedian(np.abs(st - med[None]), 0)
    n = np.isfinite(st).sum(0)
    if st.ndim == 4:
        n = n[..., 0]
        mad = mad.mean(-1)
    mad = np.where(n >= min_n, mad, np.nan)
    return med, mad, n


# ------------------------------------------------------------------ edge search on 3D segments


def seg_samples(
    seg, T, K, shape, boxes=(), step_px=3.0, facing=None, eps=0.01, margin=14
):
    """Visible sample points of a 3D segment in one view.

    facing: optional (point, normal) of a face the edge bounds; the view must be on
    the normal side. Returns (uv (M, 2), tangent (M, 2)) or None."""
    seg = np.asarray(seg, float)
    if facing is not None:
        p, nrm = facing
        if np.dot(cam_centre(T) - np.asarray(p, float), nrm) <= 0:
            return None
    uv2, z2 = project(T, K, seg)
    if (z2 <= 0.1).any():
        return None
    L = float(np.hypot(*(uv2[1] - uv2[0])))
    if not np.isfinite(L) or L < 4 * step_px:
        return None
    t = np.linspace(0.02, 0.98, max(3, int(L / step_px)))
    P = seg[0] + t[:, None] * (seg[1] - seg[0])
    uv, _z = project(T, K, P)
    h, w = shape[:2]
    ok = (
        (uv[:, 0] > margin)
        & (uv[:, 1] > margin)
        & (uv[:, 0] < w - margin)
        & (uv[:, 1] < h - margin)
    )
    if len(boxes) and ok.any():
        cam = cam_centre(T)
        idx = np.flatnonzero(ok)
        dv = P[idx] - cam
        dist = np.linalg.norm(dv, axis=1)
        dv /= dist[:, None]
        blocked = np.zeros(len(idx), bool)
        for b in boxes:
            blocked |= ray_box_t(cam, dv, b) < dist - eps
        ok[idx[blocked]] = False
    if ok.sum() < 3:
        return None
    tan = (uv2[1] - uv2[0]) / L
    return uv[ok], np.repeat(tan[None], ok.sum(), 0)


def search_edges(gray, uv, tan, half=10.0, polarity=0, min_contrast=3.0, sub=0.5):
    """Gradient peak along the normal n = (-ty, tx) at each sample: found points (M, 2) and weights."""
    n = np.c_[-tan[:, 1], tan[:, 0]]
    offs = np.arange(-half, half + 1e-9, sub)
    P = uv[:, None, :] + offs[None, :, None] * n[:, None, :]
    q = P - 0.5
    h, w = gray.shape
    prof = ndimage.map_coordinates(
        gray,
        [np.clip(q[..., 1], 0, h - 1).ravel(), np.clip(q[..., 0], 0, w - 1).ravel()],
        order=1,
    ).reshape(q.shape[:2])
    g = np.gradient(prof, sub, axis=1)
    sc = g * polarity if polarity else np.abs(g)
    k = np.argmax(sc[:, 1:-1], axis=1) + 1
    r = np.arange(len(k))
    y0, y1, y2 = sc[r, k - 1], sc[r, k], sc[r, k + 1]
    den = y0 - 2 * y1 + y2
    frac = np.clip(np.where(np.abs(den) > 1e-9, 0.5 * (y0 - y2) / den, 0.0), -0.5, 0.5)
    off = offs[k] + frac * sub
    s2, s5 = round(2 / sub), round(5 / sub)
    K_ = prof.shape[1]
    lo_i = np.clip(k[:, None] - np.arange(s2, s5 + 1)[None], 0, K_ - 1)
    hi_i = np.clip(k[:, None] + np.arange(s2, s5 + 1)[None], 0, K_ - 1)
    contrast = prof[r[:, None], hi_i].mean(1) - prof[r[:, None], lo_i].mean(1)
    ok = (np.abs(contrast) >= min_contrast) & (k > 2) & (k < K_ - 3)
    if polarity:
        ok &= np.sign(contrast) == np.sign(polarity)
    pts = uv + off[:, None] * n
    return pts[ok], np.abs(g[r, k])[ok]


def line_dist(pts, T, K, seg):
    """Signed px distance of image points to the projected infinite line of a 3D segment."""
    uv, _ = project(T, K, np.asarray(seg, float))
    d = uv[1] - uv[0]
    L = np.hypot(*d)
    if not np.isfinite(L) or L < 1e-9:
        return np.full(len(pts), np.nan)
    nrm = np.array([-d[1], d[0]]) / L
    return (pts - uv[0]) @ nrm


def fit_edges(
    x0,
    model,
    views,
    boxes=(),
    halves=(12, 8, 5, 4),
    f_scale=1.0,
    lower=None,
    upper=None,
    min_contrast=3.0,
    log=None,
):
    """ICP-style multi-view edge fit.

    model(x) -> list of dicts {"seg": (2, 3), "pol": +1/-1/0 (gradient sign along
    the image normal of seg[0] -> seg[1]), "facing": (p, n) or None, "w": weight}.
    Each round searches edges near the current projection in every view, then
    least-squares the point-to-line distances over x (Huber). Returns (x, info)."""
    from scipy.optimize import least_squares

    x = np.asarray(x0, float).copy()
    info = {"n": 0}
    sol = None
    for half in halves:
        obs = []  # (view i, edge j, pts, w)
        for j, e in enumerate(model(x)):
            for i, (img, T, K) in enumerate(views):
                smp = seg_samples(
                    e["seg"], T, K, img.shape, boxes, facing=e.get("facing")
                )
                if smp is None:
                    continue
                pts, _ = search_edges(
                    img, smp[0], smp[1], half, e.get("pol", 0), min_contrast
                )
                if len(pts) >= 3:
                    obs.append((i, j, pts, e.get("w", 1.0)))
        if not obs:
            return x, {"n": 0}

        def res(xx, obs=obs):
            m = model(xx)
            out = []
            for i, j, pts, w in obs:
                _, T, K = views[i]
                out.append(w * line_dist(pts, T, K, m[j]["seg"]))
            return np.nan_to_num(np.concatenate(out), nan=50.0)

        kw = {}
        if lower is not None:
            kw["bounds"] = (lower, upper)
        sol = least_squares(res, x, loss="huber", f_scale=f_scale, x_scale="jac", **kw)
        x = sol.x
        r = res(x)
        info = {
            "n": len(r),
            "rms_in": float(np.sqrt(np.mean(np.minimum(r**2, 9 * f_scale**2)))),
            "inlier": float(np.mean(np.abs(r) < 2 * f_scale)),
            "views": len({i for i, *_ in obs}),
        }
        if log:
            log(f"    fit half={half}: x={np.round(x, 4).tolist()} {info}")
    if sol is not None:
        J = sol.jac
        inl = np.abs(sol.fun) < 2 * f_scale
        if inl.sum() > len(x):
            Ji = J[inl]
            cov = np.linalg.pinv(Ji.T @ Ji) * max(info["rms_in"], 0.3) ** 2
            info["sd"] = np.sqrt(np.clip(np.diag(cov), 0, None)).tolist()
    return x, info
