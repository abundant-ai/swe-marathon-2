"""Model-based edge measurement and plane orthophotos (numpy and scipy only).

Conventions: a camera pose T_cw (4x4) maps world (or unit-frame) points to
camera coordinates, K = (fx, cx, cy), pixel centres at +0.5, the same as
chequer.py and pose.py.

Edge measurement (SPEC section 4): project a hypothesised 3D segment, sample
intensity profiles every `step` px along its image normal over +-`half` px,
and take the gradient peak to sub-pixel accuracy with a parabola through the
three samples around it. The sign of the gradient must match `polarity`
when one is given, and the step across the edge must exceed
`min_contrast` grey levels. Each sample returns the signed offset of the
found edge from the projected line, which a least-squares caller uses as its
residual: either directly (one search per evaluation, `edge_residuals`) or as
fixed points against a re-projected line (`find_edge_points` once, then
`line_residuals` per evaluation, iterated ICP-style).

Public API:

    smooth_gray(img, sigma=1.0) -> float32 (h, w)
    project(T_cw, K, P) -> (uv (N, 2), depth (N,))
    clip_segment(T_cw, K, seg, shape, near=0.05) -> (2, 2) image segment | None
    find_edge_points(gray, uv_seg, step=3, half=12, polarity=0, min_contrast=4.0)
        -> {"pts": (M, 2) found edge points, "off": (M,) px along normal,
            "base": (M, 2) sample points on the projected line, "n": (2,) normal,
            "grad": (M,) signed peak gradient, "contrast": (M,)}
    line_residuals(pts, T_cw, K, seg) -> (M,) signed px distances of pts to the projected line
    edge_residuals(gray, T_cw, K, seg, **kw) -> (M,) offsets (NaN where no edge passed)
    orthophoto(plane, views, mm_per_px=1.0, boxes=(), chunk=256, reduce="median")
        plane = {"o": (3,), "u": (3,), "v": (3,), "extent": (u0, u1, v0, v1)} in metres;
        pixel (r, c) sits at o + (u0 + (c + .5) s) u + (v1 - (r + .5) s) v, so rows
        run down the plane's v axis;
        views = [(img (h, w) or (h, w, 3), T_cw, K)];
        boxes = [{"c": (3,), "R": (3, 3), "h": (3,)}] occluders (box centre, axes, half sizes)
        -> (ortho (H, W[, 3]) float32 with NaN where no view sees it, count (H, W) int)
    ray_box_t(origin, dirs, box) -> (N,) entry distance along each ray (inf if missed)
"""

from __future__ import annotations

import math

import numpy as np
from scipy import ndimage


def smooth_gray(img, sigma: float = 1.0) -> np.ndarray:
    g = img.astype(np.float32)
    if g.ndim == 3:
        g = g[..., :3] @ np.array([0.299, 0.587, 0.114], np.float32)
    return ndimage.gaussian_filter(g, sigma) if sigma > 0 else g


def _K(K):
    if np.ndim(K) == 2:
        K = np.asarray(K)
        return float(K[0, 0]), float(K[0, 2]), float(K[1, 2])
    return tuple(float(v) for v in K)


def project(T_cw, K, P):
    fx, cx, cy = _K(K)
    P = np.atleast_2d(np.asarray(P, float))
    X = P @ T_cw[:3, :3].T + T_cw[:3, 3]
    z = X[:, 2]
    with np.errstate(divide="ignore", invalid="ignore"):
        uv = np.c_[cx + fx * X[:, 0] / z, cy + fx * X[:, 1] / z]
    return uv, z


def clip_segment(T_cw, K, seg, shape, near: float = 0.05):
    """Image segment of a 3D segment, clipped to z > near and to the image; None if empty."""
    seg = np.asarray(seg, float)
    X = seg @ T_cw[:3, :3].T + T_cw[:3, 3]
    za, zb = X[0, 2], X[1, 2]
    if za < near and zb < near:
        return None
    if za < near or zb < near:
        s = (near - za) / (zb - za)
        Xn = X[0] + s * (X[1] - X[0])
        X = np.array([Xn, X[1]]) if za < near else np.array([X[0], Xn])
    fx, cx, cy = _K(K)
    uv = np.c_[cx + fx * X[:, 0] / X[:, 2], cy + fx * X[:, 1] / X[:, 2]]
    # Liang-Barsky clip to the image rectangle
    h, w = shape[:2]
    p0, d = uv[0], uv[1] - uv[0]
    t0, t1 = 0.0, 1.0
    for p, q in (
        (-d[0], p0[0] - 1),
        (d[0], w - 1 - p0[0]),
        (-d[1], p0[1] - 1),
        (d[1], h - 1 - p0[1]),
    ):
        if abs(p) < 1e-12:
            if q < 0:
                return None
            continue
        r = q / p
        if p < 0:
            t0 = max(t0, r)
        else:
            t1 = min(t1, r)
        if t0 > t1:
            return None
    return np.array([p0 + t0 * d, p0 + t1 * d])


def find_edge_points(
    gray,
    uv_seg,
    step: float = 3.0,
    half: float = 12.0,
    polarity: int = 0,
    min_contrast: float = 4.0,
    sub: float = 0.5,
    trim: float = 0.05,
):
    """Search for an image edge along normals of an image segment (see module doc).
    polarity +1: intensity rises along the normal n = (-dy, dx)/|d|; -1: falls; 0: either."""
    a, b = np.asarray(uv_seg[0], float), np.asarray(uv_seg[1], float)
    d = b - a
    L = float(np.hypot(*d))
    empty = {
        "pts": np.zeros((0, 2)),
        "off": np.zeros(0),
        "base": np.zeros((0, 2)),
        "n": np.zeros(2),
        "grad": np.zeros(0),
        "contrast": np.zeros(0),
    }
    if L < 2 * step:
        return empty
    t_hat = d / L
    n = np.array([-t_hat[1], t_hat[0]])
    s = np.arange(trim * L, (1 - trim) * L + 1e-9, step)
    base = a + s[:, None] * t_hat
    offs = np.arange(-half, half + 1e-9, sub)
    P = base[:, None, :] + offs[None, :, None] * n  # (M, K, 2)
    q = P - 0.5
    h, w = gray.shape
    inside = (
        (q[..., 0] >= 0)
        & (q[..., 1] >= 0)
        & (q[..., 0] <= w - 1)
        & (q[..., 1] <= h - 1)
    )
    rows_ok = inside.all(1)
    if not rows_ok.any():
        return empty
    base, q = base[rows_ok], q[rows_ok]
    prof = ndimage.map_coordinates(
        gray, [q[..., 1].ravel(), q[..., 0].ravel()], order=1
    ).reshape(q.shape[:2])
    g = np.gradient(prof, sub, axis=1)
    score = g * polarity if polarity else np.abs(g)
    k = np.argmax(score[:, 1:-1], axis=1) + 1
    r = np.arange(len(k))
    y0, y1, y2 = score[r, k - 1], score[r, k], score[r, k + 1]
    den = y0 - 2 * y1 + y2
    frac = np.where(np.abs(den) > 1e-9, 0.5 * (y0 - y2) / den, 0.0)
    frac = np.clip(frac, -0.5, 0.5)
    off = offs[k] + frac * sub
    # contrast: mean intensity 2-5 px either side of the peak
    side = np.rint(np.array([2.0, 5.0]) / sub).astype(int)
    lo = np.array(
        [
            prof[i, max(0, kk - side[1]) : max(1, kk - side[0])].mean()
            for i, kk in enumerate(k)
        ]
    )
    hi = np.array(
        [
            prof[i, min(prof.shape[1] - 1, kk + side[0]) : kk + side[1] + 1].mean()
            for i, kk in enumerate(k)
        ]
    )
    contrast = hi - lo
    ok = np.abs(contrast) >= min_contrast
    if polarity:
        ok &= np.sign(contrast) == np.sign(polarity)
    ok &= (k > 1) & (k < len(offs) - 2)
    grad = g[r, k]
    return {
        "pts": (base + off[:, None] * n)[ok],
        "off": off[ok],
        "base": base[ok],
        "n": n,
        "grad": grad[ok],
        "contrast": contrast[ok],
    }


def line_residuals(pts, T_cw, K, seg) -> np.ndarray:
    """Signed px distance of image points to the projection of the infinite 3D line through seg."""
    uv, _ = project(T_cw, K, seg)
    d = uv[1] - uv[0]
    L = np.hypot(*d)
    if not np.isfinite(L) or L < 1e-9:
        return np.full(len(pts), np.nan)
    n = np.array([-d[1], d[0]]) / L
    return (np.asarray(pts, float) - uv[0]) @ n


def edge_residuals(gray, T_cw, K, seg, **kw) -> np.ndarray:
    """Per-sample offset (px) of the found edge from the projected segment."""
    useg = clip_segment(T_cw, K, seg, gray.shape)
    if useg is None:
        return np.zeros(0)
    return find_edge_points(gray, useg, **kw)["off"]


# ------------------------------------------------------------------ orthophotos


def ray_box_t(origin, dirs, box) -> np.ndarray:
    """Entry distance of rays origin + t dirs into an oriented box (inf when missed)."""
    R, c, hh = (
        np.asarray(box["R"], float),
        np.asarray(box["c"], float),
        np.asarray(box["h"], float),
    )
    o = (np.asarray(origin, float) - c) @ R
    dd = np.asarray(dirs, float) @ R
    with np.errstate(divide="ignore", invalid="ignore"):
        t1 = (-hh - o) / dd
        t2 = (hh - o) / dd
    tmin = np.nanmax(np.minimum(t1, t2), axis=1)
    tmax = np.nanmin(np.maximum(t1, t2), axis=1)
    hit = (tmax >= np.maximum(tmin, 0)) & np.isfinite(tmin)
    return np.where(hit, np.maximum(tmin, 0), np.inf)


def orthophoto(
    plane,
    views,
    mm_per_px: float = 1.0,
    boxes=(),
    chunk: int = 256,
    reduce: str = "median",
    eps: float = 0.004,
):
    s = mm_per_px / 1000.0
    o, u, v = (np.asarray(plane[k], float) for k in ("o", "u", "v"))
    u0, u1, v0, v1 = plane["extent"]
    W = max(1, round((u1 - u0) / s))
    H = max(1, round((v1 - v0) / s))
    colour = any(np.ndim(img) == 3 for img, _, _ in views)
    C = 3 if colour else 1
    out = np.full((H, W, C), np.nan, np.float32)
    cnt = np.zeros((H, W), np.int32)
    cu = u0 + (np.arange(W) + 0.5) * s
    imgs = [
        np.asarray(img, np.float32)
        if np.ndim(img) == 3
        else np.asarray(img, np.float32)[..., None]
        for img, _, _ in views
    ]
    for r0 in range(0, H, chunk):
        r1 = min(H, r0 + chunk)
        rv = v1 - (np.arange(r0, r1) + 0.5) * s
        P = o + cu[None, :, None] * u + rv[:, None, None] * v  # (h, W, 3)
        Pf = P.reshape(-1, 3)
        stack = np.full((len(views), len(Pf), C), np.nan, np.float32)
        for i, ((_, T, K), img) in enumerate(zip(views, imgs)):
            uv, z = project(T, K, Pf)
            h, w = img.shape[:2]
            q = uv - 0.5
            ok = (
                (z > 0.05)
                & (q[:, 0] >= 0)
                & (q[:, 1] >= 0)
                & (q[:, 0] <= w - 1)
                & (q[:, 1] <= h - 1)
            )
            if boxes and ok.any():
                cam = -T[:3, :3].T @ T[:3, 3]
                dv = Pf[ok] - cam
                dist = np.linalg.norm(dv, axis=1)
                dv = dv / dist[:, None]
                blocked = np.zeros(len(dv), bool)
                for b in boxes:
                    blocked |= ray_box_t(cam, dv, b) < dist - eps
                idx = np.flatnonzero(ok)
                ok[idx[blocked]] = False
            if not ok.any():
                continue
            for c in range(C):
                stack[i, ok, c] = ndimage.map_coordinates(
                    img[..., c], [q[ok, 1], q[ok, 0]], order=1
                )
        valid = np.isfinite(stack[..., 0])
        cnt[r0:r1] = valid.sum(0).reshape(r1 - r0, W)
        with np.errstate(all="ignore"):
            import warnings

            with warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)
                red = (
                    np.nanmedian(stack, 0)
                    if reduce == "median"
                    else np.nanmean(stack, 0)
                )
        out[r0:r1] = red.reshape(r1 - r0, W, C)
    return (out if colour else out[..., 0]), cnt


# ------------------------------------------------------------------ straight segments
# Greedy polarity Hough for straight edge segments, used by the clip stage
# to read the front direction off the floor. A segment is a dict: p0, p1
# (end points in pixels), line (a, b, c) with a*x + b*y + c = 0 and
# a^2 + b^2 = 1, pol (gradient direction in degrees), length, n, rms, mag
# and mom.


def gradients(img: np.ndarray, sigma: float = 1.0):
    g = ndimage.gaussian_filter(img.astype(np.float64), sigma)
    gx = ndimage.sobel(g, axis=1) / 8.0
    gy = ndimage.sobel(g, axis=0) / 8.0
    return g, gx, gy


def edge_points(img: np.ndarray, thresh: float, sigma: float = 1.0, mask=None):
    """Sub-pixel edge points (x, y, gradient angle, magnitude) after non-maximum suppression."""
    _, gx, gy = gradients(img, sigma)
    mag = np.hypot(gx, gy)
    ang = np.arctan2(gy, gx)
    q = (np.round(ang / (np.pi / 4)) % 4).astype(
        int
    )  # 0: x, 1: diag, 2: y, 3: anti-diag
    off = {0: (0, 1), 1: (1, 1), 2: (1, 0), 3: (1, -1)}
    keep = mag > thresh
    if mask is not None:
        keep &= mask
    nms = np.zeros_like(keep)
    H, W = mag.shape
    pad = np.pad(mag, 1)
    for k, (dy, dx) in off.items():
        sel = keep & (q == k)
        a = pad[1 + dy : 1 + dy + H, 1 + dx : 1 + dx + W]
        b = pad[1 - dy : 1 - dy + H, 1 - dx : 1 - dx + W]
        nms |= sel & (mag >= a) & (mag > b)
    nms[:2, :] = nms[-2:, :] = False
    nms[:, :2] = nms[:, -2:] = False
    ys, xs = np.nonzero(nms)
    a = ang[ys, xs]
    c, s = np.cos(a), np.sin(a)
    m0 = mag[ys, xs]
    coords_p = np.stack([ys + s, xs + c])
    coords_m = np.stack([ys - s, xs - c])
    mp = ndimage.map_coordinates(mag, coords_p, order=1)
    mm = ndimage.map_coordinates(mag, coords_m, order=1)
    den = mp - 2 * m0 + mm
    t = np.where(den < -1e-9, 0.5 * (mm - mp) / den, 0.0)
    t = np.clip(t, -0.5, 0.5)
    return np.stack([xs + t * c, ys + t * s, a, m0], axis=1)


def _fit(pts, w):
    """Weighted total least squares line through pts: (a, b, c), unit normal."""
    m = (pts * w[:, None]).sum(0) / w.sum()
    d = pts - m
    C = (d * w[:, None]).T @ d
    _, vecs = np.linalg.eigh(C)
    nrm = vecs[:, 0]
    return np.array([nrm[0], nrm[1], -nrm @ m])


def segments(
    img, thresh, min_len=40.0, mask=None, sigma=1.0, max_segments=400, gap=4.0
):
    """Straight edge segments of at least min_len pixels (greedy Hough with polarity)."""
    P = edge_points(img, thresh, sigma, mask)
    if len(P) == 0:
        return []
    x, y, a, m = P.T
    H, W = img.shape
    nth = 720  # 0.5 degree bins over 360 degrees, line normal = gradient direction
    rmax = math.hypot(H, W)
    nr = int(2 * rmax) + 2
    tb = np.round((np.degrees(a) % 360) / 0.5).astype(int) % nth
    alive = np.ones(len(P), bool)

    def votes(idx, sign=1.0):
        acc_t, acc_r = [], []
        for dt in range(-10, 11):
            t = (tb[idx] + dt) % nth
            th = np.radians(t * 0.5)
            r = x[idx] * np.cos(th) + y[idx] * np.sin(th)
            acc_t.append(t)
            acc_r.append(np.round(r + rmax).astype(int))
        t = np.concatenate(acc_t)
        r = np.concatenate(acc_r)
        return np.bincount(t * nr + r, minlength=nth * nr).astype(np.float64) * sign

    acc = votes(np.arange(len(P)))
    out = []
    tries = 0
    while len(out) < max_segments and tries < 20 * max_segments:
        tries += 1
        k = int(acc.argmax())
        if acc[k] < min_len * 0.8:
            break
        t, r = divmod(k, nr)
        th = math.radians(t * 0.5)
        nx, ny, rho = math.cos(th), math.sin(th), r - rmax
        idx = np.nonzero(alive)[0]
        dist = np.abs(x[idx] * nx + y[idx] * ny - rho)
        dang = np.abs((np.degrees(a[idx]) - t * 0.5 + 180) % 360 - 180)
        sel = idx[(dist < 2.0) & (dang < 12)]
        found = False
        if len(sel) >= min_len * 0.6:
            # runs along the line direction
            s = -x[sel] * ny + y[sel] * nx
            order = np.argsort(s)
            sel, s = sel[order], s[order]
            br = np.nonzero(np.diff(s) > gap)[0]
            starts = np.r_[0, br + 1]
            ends = np.r_[br + 1, len(sel)]
            for i0, i1 in zip(starts, ends):
                run = sel[i0:i1]
                if s[i1 - 1] - s[i0] < min_len or len(run) < 0.6 * min_len:
                    continue
                pts = np.stack([x[run], y[run]], 1)
                ln = _fit(pts, m[run])
                # refine: re-collect close points with matching polarity
                for _ in range(2):
                    if ln[0] * nx + ln[1] * ny < 0:
                        ln = -ln
                    cand = np.nonzero(alive)[0]
                    d2 = np.abs(x[cand] * ln[0] + y[cand] * ln[1] + ln[2])
                    s2 = -x[cand] * ln[1] + y[cand] * ln[0]
                    da = np.abs(
                        (
                            np.degrees(a[cand])
                            - math.degrees(math.atan2(ln[1], ln[0]))
                            + 180
                        )
                        % 360
                        - 180
                    )
                    ok = (
                        (d2 < 1.0)
                        & (da < 10)
                        & (s2 >= s[i0] - gap)
                        & (s2 <= s[i1 - 1] + gap)
                    )
                    run = cand[ok]
                    if len(run) < 0.6 * min_len:
                        break
                    pts = np.stack([x[run], y[run]], 1)
                    ln = _fit(pts, m[run])
                if len(run) < 0.6 * min_len:
                    continue
                if ln[0] * nx + ln[1] * ny < 0:
                    ln = -ln
                pts = np.stack([x[run], y[run]], 1)
                s3 = -pts[:, 0] * ln[1] + pts[:, 1] * ln[0]
                lo, hi = s3.min(), s3.max()
                if hi - lo < min_len:
                    continue
                foot = -ln[2] * ln[:2]
                dvec = np.array([-ln[1], ln[0]])
                res = pts @ ln[:2] + ln[2]
                wr = m[run]
                out.append(
                    {
                        "p0": foot + lo * dvec,
                        "p1": foot + hi * dvec,
                        "line": ln,
                        "pol": math.degrees(math.atan2(ln[1], ln[0])) % 360,
                        "length": float(hi - lo),
                        "n": len(run),
                        "rms": float(np.sqrt((res**2).mean())),
                        "mag": float(wr.mean()),
                        "mom": (
                            float(wr.sum()),
                            (pts * wr[:, None]).sum(0),
                            (pts * wr[:, None]).T @ pts,
                        ),
                    }
                )
                acc -= votes(run)
                alive[run] = False
                found = True
        if not found:
            # remove this peak's neighbourhood so the search moves on
            for dt in (-1, 0, 1):
                tt = (t + dt) % nth
                acc[tt * nr + max(r - 2, 0) : tt * nr + min(r + 3, nr)] = 0.0
    return out
