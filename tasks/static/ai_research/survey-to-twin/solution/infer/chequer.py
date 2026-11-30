"""Chequer target detection (numpy and scipy only).

Two printed targets appear in the survey (units.md):

- the mat: 12 x 9 squares of 50 mm inside a 40 mm coloured border,
- the card: 8 x 6 squares of 25 mm inside a 15 mm red border,

each with a blue tab in the border on one long side at a corner. The board
frame has its origin at the chequer centre, X along the long side, Y along
the short side and Z = X x Y out of the printed face. The tab sits on the -Y
side at the -X end, so the outer corner by the tab is (-HX, -HY).

Method, per colour:

1. Hue masks for the frame colour, plus the blue tab mask. Several candidate
   windows come from the largest connected blobs, closed at two scales.
2. In each window, the quad comes from the convex hull of the filled blob
   (Visvalingam reduction to four vertices). Its sides are refined by RANSAC
   lines through the boundary pixels.
3. The orientation comes from the blue tab where there is one. Otherwise all
   eight labellings are tried.
4. Inner corners are refined by a saddle fit in target-plane coordinates
   through the current homography, so the window follows each square's
   perspective. Four rounds of RANSAC homography follow.
5. The labelling is resolved over a 180 degree turn and one-square shifts,
   scored on chequer parity, frame colour and the tab. After a shift the
   lattice is re-seeded and refined again.
6. Pitfall (a): only inner-lattice corners are kept, |X| <= HX - border - sq
   and likewise for Y. Points on the chequer edge left by a shifted seed are
   dropped.
7. Pitfall (b): for each window and spec the result with the most kept
   corners wins, ties broken on lower RMS.

Public API (all coordinates are continuous pixel coordinates, pixel centres
at +0.5):

    MAT, CARD                            target specs (dicts)
    half_extent(spec) -> (HX, HY)        outer half sizes, metres
    n_inner(spec) -> int                 number of inner corners
    detect_colour(img, colour, specs=(MAT,), hsv=None, seed=0) -> [det]
    detect_image(img, colours, specs, K=None) -> [det]   distinct boards, best spec each

Each det is a dict with: "colour", "spec" ("mat" | "card"), "uv" (N, 2),
"XY" (N, 2), "H" (3, 3) target plane to pixels, "n" (kept corners),
"score" (labelling score) and, when K is given, the pose fields of pose.pnp.
"""

from __future__ import annotations

import numpy as np
from scipy import ndimage
from scipy.spatial import ConvexHull

MAT = {"name": "mat", "sq": 0.050, "border": 0.040, "n": (12, 9)}
CARD = {"name": "card", "sq": 0.025, "border": 0.015, "n": (8, 6)}
SPECS = {"mat": MAT, "card": CARD}

# hue centre (deg), half window (deg), min saturation, min value
COL = {
    "red": (0.0, 14.0, 0.55, 0.20),
    "green": (136.0, 16.0, 0.45, 0.15),
    "yellow": (52.0, 10.0, 0.60, 0.25),
    "purple": (283.0, 16.0, 0.45, 0.15),
    "teal": (181.0, 12.0, 0.45, 0.15),
}
RANSAC_TOL = 1.0  # px


def half_extent(spec):
    nx, ny = spec["n"]
    return nx * spec["sq"] / 2 + spec["border"], ny * spec["sq"] / 2 + spec["border"]


def n_inner(spec) -> int:
    nx, ny = spec["n"]
    return (nx - 1) * (ny - 1)


# ------------------------------------------------------------------ colour


def hsv(img):
    x = img.astype(np.float32) / 255
    mx, mn = x.max(2), x.min(2)
    d = mx - mn + 1e-9
    r, g, b = x[..., 0], x[..., 1], x[..., 2]
    h = (
        np.where(
            mx == r,
            ((g - b) / d) % 6,
            np.where(mx == g, (b - r) / d + 2, (r - g) / d + 4),
        )
        * 60
    )
    return h, d / (mx + 1e-9), mx


def blue_mask(img):
    r, g, b = (img[..., i].astype(np.float32) for i in range(3))
    return (b > 90) & (b > 1.8 * r) & (b > 1.3 * g)


def colour_mask(hsv_, colour):
    h, s, v = hsv_
    hc, hw, smin, vmin = COL[colour]
    return (np.abs((h - hc + 180) % 360 - 180) < hw) & (s > smin) & (v > vmin)


def chroma(img, m):
    """Mean normalised rgb of the mask pixels, measured from the photo itself."""
    p = img[m].astype(float)
    if len(p) < 20:
        return np.array([0.33, 0.33, 0.33])
    c = p.mean(0)
    return c / c.sum()


# ------------------------------------------------------------------ geometry


def homography(src, dst):
    src, dst = np.asarray(src, float), np.asarray(dst, float)

    # normalise for conditioning
    def norm(p):
        c = p.mean(0)
        s = np.sqrt(2) / max(np.sqrt(((p - c) ** 2).sum(1)).mean(), 1e-12)
        return np.array([[s, 0, -s * c[0]], [0, s, -s * c[1]], [0, 0, 1.0]])

    Ts, Td = norm(src), norm(dst)
    s = apply_h(Ts, src)
    d = apply_h(Td, dst)
    A = np.zeros((2 * len(s), 9))
    A[0::2, 0:2] = -s
    A[0::2, 2] = -1
    A[0::2, 6:8] = d[:, :1] * s
    A[0::2, 8] = d[:, 0]
    A[1::2, 3:5] = -s
    A[1::2, 5] = -1
    A[1::2, 6:8] = d[:, 1:] * s
    A[1::2, 8] = d[:, 1]
    _, _, Vt = np.linalg.svd(A)
    H = np.linalg.inv(Td) @ Vt[-1].reshape(3, 3) @ Ts
    return H / H[2, 2]


def apply_h(H, xy):
    xy = np.asarray(xy, float)
    p = xy @ H[:, :2].T + H[:, 2]
    return p[:, :2] / p[:, 2:]


def quad_from_blob(pts):
    hull = ConvexHull(pts)
    P = pts[hull.vertices].astype(float)
    while len(P) > 4:  # Visvalingam: drop the vertex with the smallest triangle
        a = np.roll(P, 1, 0)
        c = np.roll(P, -1, 0)
        area = np.abs(
            (P[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1])
            - (c[:, 0] - a[:, 0]) * (P[:, 1] - a[:, 1])
        )
        P = np.delete(P, int(np.argmin(area)), 0)
    return P


def _fit_line(pts, rng, it=300, tol=1.0):
    n = len(pts)
    if n < 6:
        return None
    best = None
    for _ in range(it):
        i, j = rng.choice(n, 2, replace=False)
        d = pts[j] - pts[i]
        L = np.linalg.norm(d)
        if L < 3:
            continue
        nrm = np.array([-d[1], d[0]]) / L
        inl = np.abs((pts - pts[i]) @ nrm) < tol
        if best is None or inl.sum() > best.sum():
            best = inl
    if best is None:
        return None
    P = pts[best]
    c = P.mean(0)
    _, _, Vt = np.linalg.svd(P - c)
    nrm = Vt[1]
    return nrm, float(nrm @ c), int(best.sum())


def _intersect(l1, l2):
    return np.linalg.solve(np.array([l1[0], l2[0]]), [l1[1], l2[1]])


def ransac_h(src, dst, rng, tol=RANSAC_TOL, it=400):
    """RANSAC homography, all minimal samples solved in one batched SVD."""
    src, dst = np.asarray(src, float), np.asarray(dst, float)
    n = len(src)
    if n < 5:
        return homography(src, dst), np.ones(n, bool)
    # condition both point sets once
    cs, cd = src.mean(0), dst.mean(0)
    ss = np.sqrt(2) / max(np.sqrt(((src - cs) ** 2).sum(1)).mean(), 1e-12)
    sd = np.sqrt(2) / max(np.sqrt(((dst - cd) ** 2).sum(1)).mean(), 1e-12)
    s_, d_ = (src - cs) * ss, (dst - cd) * sd
    idx = np.argsort(rng.random((it, n)), axis=1)[:, :4]
    S, D = s_[idx], d_[idx]  # (it, 4, 2)
    A = np.zeros((it, 8, 9))
    A[:, 0::2, 0:2] = -S
    A[:, 0::2, 2] = -1
    A[:, 0::2, 6:8] = D[..., :1] * S
    A[:, 0::2, 8] = D[..., 0]
    A[:, 1::2, 3:5] = -S
    A[:, 1::2, 5] = -1
    A[:, 1::2, 6:8] = D[..., 1:] * S
    A[:, 1::2, 8] = D[..., 1]
    _, _, Vt = np.linalg.svd(A)
    Hs = Vt[:, -1].reshape(it, 3, 3)
    p = np.einsum("kij,nj->kni", Hs, np.c_[s_, np.ones(n)])
    with np.errstate(divide="ignore", invalid="ignore"):
        q = p[..., :2] / p[..., 2:]
        err = np.linalg.norm(q - d_, axis=2) / sd
    inl = np.nan_to_num(err, nan=np.inf) < tol
    k = int(np.argmax(inl.sum(1)))
    best = inl[k]
    if best.sum() < 4:
        best = np.ones(n, bool)
    return homography(src[best], dst[best]), best


def subpix_rect(gs, H, XY, sq, n=21, frac=0.42):
    """Saddle refinement in the target plane: a patch sampled on a grid in target
    coordinates through H, so the window follows the perspective of each square.
    gs: smoothed grey image. Returns (N, 2) pixel coords, NaN where it failed."""
    t = np.linspace(-frac * sq, frac * sq, n)
    step = t[1] - t[0]
    ox, oy = np.meshgrid(t, t)
    off = np.c_[ox.ravel(), oy.ravel()]
    W = np.exp(-(off**2).sum(1) / (2 * (0.5 * frac * sq) ** 2))
    XY = np.asarray(XY, float)
    N = len(XY)
    out = np.full((N, 2), np.nan)
    if N == 0:
        return out
    hmax, wmax = gs.shape[0] - 2, gs.shape[1] - 2
    d = np.zeros((N, 2))
    ok = np.ones(N, bool)
    live = np.ones(N, bool)
    for _ in range(10):
        a = np.flatnonzero(live & ok)
        if len(a) == 0:
            break
        P = (XY[a] + d[a])[:, None, :] + off[None]  # (m, n*n, 2)
        q = apply_h(H, P.reshape(-1, 2)).reshape(len(a), -1, 2) - 0.5
        inside = (
            (q[..., 0].min(1) >= 1)
            & (q[..., 1].min(1) >= 1)
            & (q[..., 0].max(1) <= wmax)
            & (q[..., 1].max(1) <= hmax)
            & np.isfinite(q).all((1, 2))
        )
        ok[a[~inside]] = False
        a, P, q = a[inside], P[inside], q[inside]
        if len(a) == 0:
            break
        v = ndimage.map_coordinates(gs, [q[..., 1].ravel(), q[..., 0].ravel()], order=1)
        v = v.reshape(len(a), n, n)
        gy_, gx_ = np.gradient(v, step, axis=(1, 2))
        Gx, Gy = gx_.reshape(len(a), -1), gy_.reshape(len(a), -1)
        a11 = (W * Gx * Gx).sum(1)
        a12 = (W * Gx * Gy).sum(1)
        a22 = (W * Gy * Gy).sum(1)
        b1 = (W * (Gx * Gx * P[..., 0] + Gx * Gy * P[..., 1])).sum(1)
        b2 = (W * (Gx * Gy * P[..., 0] + Gy * Gy * P[..., 1])).sum(1)
        tr, det = a11 + a22, a11 * a22 - a12 * a12
        disc = np.sqrt(np.maximum(tr * tr / 4 - det, 0))
        lmax, lmin = tr / 2 + disc, tr / 2 - disc
        good = (lmin > 0) & (lmax < 1e3 * lmin)  # condition number <= 1e3
        ok[a[~good]] = False
        a, a11, a12, a22, b1, b2, det = (
            x[good] for x in (a, a11, a12, a22, b1, b2, det)
        )
        sx = (a22 * b1 - a12 * b2) / det
        sy = (a11 * b2 - a12 * b1) / det
        sh = np.c_[sx, sy] - (XY[a] + d[a])
        d[a] += sh
        live[a[np.linalg.norm(sh, axis=1) < 1e-4 * sq]] = False
    fin = ok & (np.linalg.norm(d, axis=1) <= 0.35 * sq)
    if fin.any():
        out[fin] = apply_h(H, XY[fin] + d[fin])
    return out


# ------------------------------------------------------------------ detection


def _detect_window(img, gray, m, blue, spec, fr, rng):
    """One target in the mask window, or None: (uv, XY, H, count, score)."""
    sq, bd = spec["sq"], spec["border"]
    nx, ny = spec["n"]
    hx, hy = nx * sq / 2, ny * sq / 2
    lab, n = ndimage.label(ndimage.binary_closing(m | blue, iterations=2))
    if n == 0:
        return None
    idx = np.arange(1, n + 1)
    sizes = ndimage.sum(np.ones_like(lab), lab, idx)
    k = int(np.argmax(sizes)) + 1
    sl = ndimage.find_objects(lab)
    y0, y1, x0, x1 = (
        sl[k - 1][0].start,
        sl[k - 1][0].stop,
        sl[k - 1][1].start,
        sl[k - 1][1].stop,
    )
    py, px = (y1 - y0) * 0.6 + 10, (x1 - x0) * 0.6 + 10
    keep = np.zeros(n + 1, bool)
    for i in range(1, n + 1):
        if sizes[i - 1] < max(15, 0.02 * sizes[k - 1]):
            continue
        s_ = sl[i - 1]
        if (
            s_[0].stop > y0 - py
            and s_[0].start < y1 + py
            and s_[1].stop > x0 - px
            and s_[1].start < x1 + px
        ):
            keep[i] = True
    blob = keep[lab]
    if blob.sum() < 200:
        return None
    filled = ndimage.binary_fill_holes(ndimage.binary_closing(blob, iterations=4))
    ys, xs = np.nonzero(filled)
    try:
        Q = quad_from_blob(np.c_[xs + 0.5, ys + 0.5])
    except Exception:  # noqa: BLE001  # degenerate hull
        return None
    bnd = filled & ~ndimage.binary_erosion(filled)
    by_, bx_ = np.nonzero(bnd)
    B = np.c_[bx_ + 0.5, by_ + 0.5]
    lines = []
    for i in range(4):
        a_, b_ = Q[i], Q[(i + 1) % 4]
        d = b_ - a_
        L = np.linalg.norm(d)
        if L < 8:
            break
        d = d / L
        nrm = np.array([-d[1], d[0]])
        tpar = (B - a_) @ d / L
        dist = np.abs((B - a_) @ nrm)
        sel = (dist < max(4.0, 0.03 * L)) & (tpar > 0.08) & (tpar < 0.92)
        ln = _fit_line(B[sel], rng)
        if ln is None:
            break
        lines.append(ln)
    if len(lines) == 4:
        try:
            Q = np.array([_intersect(lines[(i - 1) % 4], lines[i]) for i in range(4)])
        except np.linalg.LinAlgError:
            pass
    bl = blue & blob
    bc = None
    if bl.sum() >= 5:
        by, bx = np.nonzero(bl)
        bc = np.array([bx.mean() + 0.5, by.mean() + 0.5])
    outer = np.array(
        [
            [-hx - bd, -hy - bd],
            [hx + bd, -hy - bd],
            [hx + bd, hy + bd],
            [-hx - bd, hy + bd],
        ]
    )
    tab = np.array([[-hx - bd / 2, -hy - bd / 2]])
    cands = []
    for flip in (False, True):
        q = Q[::-1] if flip else Q
        for s in range(4):
            try:
                H = homography(outer, np.roll(q, s, 0))
            except np.linalg.LinAlgError:
                continue
            o3 = apply_h(H, np.array([[0.0, 0.0], [0.01, 0.0], [0.0, 0.01]]))
            a1, a2 = o3[1] - o3[0], o3[2] - o3[0]
            if a1[0] * a2[1] - a1[1] * a2[0] >= 0:
                continue
            dd = np.linalg.norm(apply_h(H, tab)[0] - bc) if bc is not None else 0.0
            cands.append((dd, H))
    cands.sort(key=lambda c: c[0])
    if bc is not None:
        cands = cands[:1]
    results = []
    for _, H in cands:
        r_ = _finish(img, gray, H, nx, ny, sq, bd, hx, hy, fr, rng)
        if r_ is not None:
            results.append(r_)
    if not results:
        return None
    results.sort(key=lambda r: (-r[3], -r[4]))
    return results[0]


def _finish(img, gray, H, nx, ny, sq, bd, hx, hy, fr, rng):
    gx, gy = np.meshgrid(np.arange(1, nx), np.arange(1, ny))
    XY = np.c_[(gx.ravel() * sq - hx), (gy.ravel() * sq - hy)]
    for _ in range(4):
        uv = subpix_rect(gray, H, XY, sq)
        good = np.isfinite(uv[:, 0])
        if good.sum() < 8:
            return None
        Hn, inl = ransac_h(XY[good], uv[good], rng)
        gi = np.flatnonzero(good)
        good[:] = False
        good[gi[inl]] = True
        H = Hn
    # labelling: 180-degree turn and one-square shifts, scored on the printed pattern
    ix, iy = np.meshgrid(np.arange(nx), np.arange(ny))
    cen = np.c_[(ix.ravel() + 0.5) * sq - hx, (iy.ravel() + 0.5) * sq - hy]
    dark = ((ix + iy) % 2 == 0).ravel()
    tt = np.linspace(-1, 1, 15)
    band = np.r_[
        np.c_[tt * hx, np.full(15, -hy - bd / 2)],
        np.c_[tt * hx, np.full(15, hy + bd / 2)],
        np.c_[np.full(15, -hx - bd / 2), tt * hy],
        np.c_[np.full(15, hx + bd / 2), tt * hy],
    ]
    tg_ = np.array(
        [
            [-hx - bd + (i + 0.5) * (2 * sq) / 6, -hy - bd + (j + 0.5) * bd / 3]
            for i in range(6)
            for j in range(3)
        ]
    )
    imf = img.astype(np.float32)

    def samp(p):
        q = apply_h(H, p) - 0.5
        ok = (
            (q[:, 0] > 0)
            & (q[:, 1] > 0)
            & (q[:, 0] < img.shape[1] - 1)
            & (q[:, 1] < img.shape[0] - 1)
        )
        v = np.stack(
            [
                ndimage.map_coordinates(imf[..., c], [q[:, 1], q[:, 0]], order=1)
                for c in range(3)
            ],
            1,
        )
        return v, ok

    best = None
    for Rs in (1.0, -1.0):
        for sx in (-1, 0, 1):
            for sy in (-1, 0, 1):
                sft = np.array([sx * sq, sy * sq])
                v, ok = samp(Rs * cen + sft)
                if ok.sum() < 10 or not (~dark & ok).any() or not (dark & ok).any():
                    continue
                g = v.mean(1)
                par = (g[~dark & ok].mean() - g[dark & ok].mean()) / 255
                vb, okb = samp(Rs * band + sft)
                ch = vb / np.maximum(vb.sum(1, keepdims=True), 1.0)
                redness = (0.5 - np.abs(ch - fr).sum(1))[okb].mean() if okb.any() else 0
                vt, okt = samp(Rs * tg_ + sft)
                blu = (
                    float(((vt[:, 2] - vt[:, :2].max(1)) / 255)[okt].max())
                    if okt.any()
                    else 0
                )
                sc = par + redness + blu
                if best is None or sc > best[0]:
                    best = (sc, Rs, sft)
    if best is None:
        return None
    _, Rs, sft = best
    XYt = Rs * (XY - sft)
    Ht = homography(XYt[good], uv[good])
    if (np.abs(sft) > 0).any():
        # the seed lattice was off by a square: re-seed the true inner lattice
        uv2 = subpix_rect(gray, Ht, XY, sq)
        g2 = np.isfinite(uv2[:, 0])
        if g2.sum() >= 8:
            _, inl = ransac_h(XY[g2], uv2[g2], rng)
            gi = np.flatnonzero(g2)
            g2[:] = False
            g2[gi[inl]] = True
            return (
                uv2[g2],
                XY[g2],
                homography(XY[g2], uv2[g2]),
                int(g2.sum()),
                float(best[0]),
            )
    return uv[good], XYt[good], Ht, int(good.sum()), float(best[0])


def _inner(XY, spec):
    """Pitfall (a): inner-lattice corners only."""
    hx, hy = half_extent(spec)
    lim_x = hx - spec["border"] - spec["sq"] + 1e-6
    lim_y = hy - spec["border"] - spec["sq"] + 1e-6
    return (np.abs(XY[:, 0]) <= lim_x) & (np.abs(XY[:, 1]) <= lim_y)


def _windows(m, blue):
    """Candidate windows: the top blobs, closed at two scales with two pads."""
    out = []
    for it, pad in ((2, 0.3), (10, 0.05)):
        lab, n = ndimage.label(ndimage.binary_closing(m | blue, iterations=it))
        if n == 0:
            continue
        sizes = ndimage.sum(np.ones_like(lab), lab, np.arange(1, n + 1))
        objs = ndimage.find_objects(lab)
        for k in np.argsort(-sizes)[:4]:
            if sizes[k] < 200:
                continue
            sl = objs[k]
            y0, y1, x0, x1 = sl[0].start, sl[0].stop, sl[1].start, sl[1].stop
            py, px = int((y1 - y0) * pad + 6), int((x1 - x0) * pad + 6)
            box = (max(0, y0 - py), y1 + py, max(0, x0 - px), x1 + px)
            if box not in out:
                out.append(box)
    return out


def detect_colour(img, colour, specs=(MAT,), hsv_=None, gray=None, seed=0):
    """All candidate detections of targets with a `colour` frame, one per window and spec."""
    hsv_ = hsv(img) if hsv_ is None else hsv_
    m = colour_mask(hsv_, colour)
    blue = blue_mask(img)
    if m.sum() < 100:
        return []
    fr = chroma(img, m)
    if gray is None:
        gray = ndimage.gaussian_filter(img.astype(np.float32).mean(2), 0.7)
    outs = []
    full_boxes = []  # windows that already gave a complete board
    for ya, yb, xa, xb in _windows(m, blue):
        if any(_overlap((ya, yb, xa, xb), fb) > 0.8 for fb in full_boxes):
            continue
        win = np.zeros(m.shape, bool)
        win[ya:yb, xa:xb] = True
        for spec in specs:
            rng = np.random.default_rng(seed)
            try:
                r = _detect_window(img, gray, m & win, blue & win, spec, fr, rng)
            except (np.linalg.LinAlgError, ValueError):
                r = None
            if r is None:
                continue
            uv, XY, H, _, score = r
            inb = _inner(XY, spec)
            if inb.sum() < 8:
                continue
            outs.append(
                {
                    "colour": colour,
                    "spec": spec["name"],
                    "uv": uv[inb],
                    "XY": XY[inb],
                    "H": H,
                    "n": int(inb.sum()),
                    "score": score,
                    "window": [int(ya), int(yb), int(xa), int(xb)],
                }
            )
            if inb.sum() >= n_inner(spec):
                full_boxes.append((ya, yb, xa, xb))
    return outs


def _overlap(a, b) -> float:
    """Fraction of box a (y0, y1, x0, x1) inside box b."""
    h = max(0, min(a[1], b[1]) - max(a[0], b[0]))
    w = max(0, min(a[3], b[3]) - max(a[2], b[2]))
    return h * w / max(1, (a[1] - a[0]) * (a[3] - a[2]))


def _same_board(a, b) -> bool:
    """Whether two detections sit on the same printed board (centroid inside the other's hull)."""
    ca, cb = a["uv"].mean(0), b["uv"].mean(0)
    ra = np.ptp(a["uv"], 0).max() / 2
    rb = np.ptp(b["uv"], 0).max() / 2
    return np.linalg.norm(ca - cb) < 0.6 * max(ra, rb)


def detect_image(img, colours=("red",), specs=(MAT,), K=None, seed=0):
    """Distinct boards in an image, each with the spec and window that keep the most
    corners (pitfall b). With K = (fx, cx, cy) each det also gets a pose (pose.pnp)
    and is ranked on (kept / inner corners of its spec, -rms)."""
    from . import pose as _pose

    hsv_ = hsv(img)
    gray = ndimage.gaussian_filter(img.astype(np.float32).mean(2), 0.7)
    cands = []
    for c in colours:
        for d in detect_colour(img, c, specs, hsv_=hsv_, gray=gray, seed=seed):
            spec = SPECS[d["spec"]]
            if K is not None:
                p = _pose.pnp(d["uv"], d["XY"], K, H=d["H"])
                if p is None:
                    continue
                d.update(p)
                key = (round(d["kept"] / n_inner(spec), 3), -d["rms"])
            else:
                key = (round(d["n"] / n_inner(spec), 3), d["score"])
            d["rank"] = key
            cands.append(d)
    cands.sort(key=lambda d: d["rank"], reverse=True)
    out = []
    for d in cands:
        if any(o["colour"] == d["colour"] and _same_board(o, d) for o in out):
            continue
        out.append(d)
    for d in out:
        d.pop("rank", None)
    return out


# ------------------------------------------------------------------ pipeline job

KITCHEN_COLOURS = ("red", "green", "yellow", "purple", "teal")
N_CLIP_MEAN = 5


def det_json(d) -> dict:
    """JSON record of a posed detection (the detect.json schema in frames.py)."""
    from .pose import rotvec

    return {
        "colour": d["colour"],
        "spec": d["spec"],
        "n": int(d["n"]),
        "kept": int(d["kept"]),
        "rms": round(float(d["rms"]), 4),
        "rvec": [float(v) for v in rotvec(d["R"])],
        "t": [float(v) for v in d["t"]],
        "uv": np.round(np.asarray(d["uv"], float), 4).tolist(),
        "XY": np.round(np.asarray(d["XY"], float), 6).tolist(),
    }


def detect_file(arg):
    """Pool job. arg = (rel, kind, survey, K) with kind unit | kitchen | practice | clip.
    Kitchen photos: all five mat colours, mat spec. Others: red, mat and card.
    A clip is read as the mean of its first N_CLIP_MEAN frames.
    Returns (rel, [det_json], seconds, error or None)."""
    import time

    from . import io

    rel, kind, survey, K = arg
    t0 = time.time()
    try:
        img = (
            io.clip_mean(survey, rel, N_CLIP_MEAN)
            if kind == "clip"
            else io.load_rgb(survey, rel)
        )
        if kind == "kitchen":
            cols, specs = KITCHEN_COLOURS, (MAT,)
        else:
            cols, specs = ("red",), (MAT, CARD)
        with np.errstate(all="ignore"):
            dets = detect_image(img, cols, specs, K=K)
        return rel, [det_json(d) for d in dets], round(time.time() - t0, 2), None
    except Exception as e:  # noqa: BLE001  # one bad image must not stop the run
        return rel, [], round(time.time() - t0, 2), f"{type(e).__name__}: {e}"
