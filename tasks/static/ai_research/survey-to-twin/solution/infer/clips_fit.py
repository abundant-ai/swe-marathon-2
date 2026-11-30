"""Geometry and fitting helpers for the clips stage (numpy, scipy and PIL only).

Frames. Each clip has a check mat in view, so frames.json gives the camera
pose in the mat ("board") frame. From that pose we know which way is up and,
for a mat taped to the wall, the wall normal. Every moving front is modelled
in a local unit frame U with origin O on the front plane:

    ex  along the front (the family's +X, the unit's own right)
    ey  out of the front, towards the room
    ez  up

so a closed front is the slab x in [xa, xb], y in [-t, 0], z in [za, zb].

Gauge. One camera cannot tell a front from a scaled copy of it further away
along the rays: scaling the scene about the camera centre keeps every plane's
normal and every angle. Every quantity this stage reports is an angle or a
ratio, so the front plane is put at a nominal distance and the slab thickness
t is fitted rather than assumed. Drawer travel is divided by a depth measured
in the same frame.

Motions (q >= 0 opens):

    door_lo   vertical axis through (xa, -t), free edge swings towards +y
    door_hi   vertical axis through (xb, -t)
    flap_bot  horizontal axis along ex through (-t, za), top edge comes out
    flap_top  horizontal axis through (-t, zb), bottom edge comes out
    drawer    translation by q along ey
"""

from __future__ import annotations

import math

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage, optimize

from . import edges, pose

KINDS = ("door_lo", "door_hi", "flap_bot", "flap_top", "drawer")

# slab corner i has bits (x: xa|xb, y: -t|0, z: za|zb) = (i & 1, i >> 1 & 1, i >> 2 & 1)
_FACES = [  # (corner ids, outward normal in the slab's own frame)
    ((0, 2, 4, 6), (-1, 0, 0)),
    ((1, 3, 5, 7), (1, 0, 0)),
    ((0, 1, 4, 5), (0, -1, 0)),
    ((2, 3, 6, 7), (0, 1, 0)),
    ((0, 1, 2, 3), (0, 0, -1)),
    ((4, 5, 6, 7), (0, 0, 1)),
]
_EDGES = []
for _a in range(8):
    for _bit in (1, 2, 4):
        _b = _a | _bit
        if _b != _a:
            _EDGES.append((_a, _b))
_EDGE_FACES = [
    tuple(f for f, (ids, _) in enumerate(_FACES) if a in ids and b in ids)
    for a, b in _EDGES
]


# ------------------------------------------------------------------ frames and timeline


def load_frames(survey, rel) -> np.ndarray:
    from . import io

    out = [
        np.clip(io.to_gray(f) + 0.5, 0, 255).astype(np.uint8)
        for _, f in io.iter_clip(survey, rel)
    ]
    return np.stack(out)


def timeline(fr: np.ndarray, min_still: int = 5, quiet_thr: float = 3e-4):
    """Closed start, held openings and the swing frames of each opening.

    Motion is the share of pixels (4x subsampled) that change by more than 8
    grey levels between frames; `base` is the same share against the mean of
    the first frames. A hold is a still run whose picture differs from the
    start; its swing runs back to the last frame that still matched the start.
    """
    s = fr[:, ::4, ::4].astype(np.float32)
    ref = s[:4].mean(0)
    step = (np.abs(np.diff(s, axis=0)) > 8).mean((1, 2))
    base = (np.abs(s - ref) > 8).mean((1, 2))
    n = len(fr)
    quiet = np.r_[step < quiet_thr, False]
    runs = []
    i = 0
    while i < n:
        if quiet[i]:
            j = i
            while j < n - 1 and quiet[j]:
                j += 1
            if j - i + 1 >= min_still:
                runs.append((i, j))
            i = j + 1
        else:
            i += 1
    moving = np.nonzero(step > quiet_thr)[0]
    first = int(moving[0]) if len(moving) else n
    big = float(base.max())
    events = []
    for i, j in runs:
        b = float(base[i : j + 1].mean())
        if b < max(2e-3, 0.25 * big):
            continue
        k = i
        while k > 0 and base[k] > 1e-3:
            k -= 1
        hold = list(range(i + 1, j)) if j - i > 3 else list(range(i, j + 1))
        events.append({"start": int(k), "hold": [int(h) for h in hold], "base": b})
    return {
        "closed": list(range(max(1, min(first, 12)))),
        "first_motion": first,
        "events": events,
    }


# ------------------------------------------------------------------ support and unit frame


def board_pose(fj):
    return pose.Tm(pose.rotm(fj["rvec"]), np.asarray(fj["t"], float))


def support(T_cb):
    """Up direction, mount and wall normal (board coords) from the mat pose."""
    R, t = T_cb[:3, :3], T_cb[:3, 3]
    C = -R.T @ t
    cam_up = -R[1, :]
    if abs(cam_up[2]) >= abs(cam_up[1]):
        up = np.array([0.0, 0.0, 1.0]) * np.sign(cam_up[2])
        return {"mount": "floor", "up": up, "C": C, "normal": None}
    up = np.array([0.0, 1.0, 0.0]) * np.sign(cam_up[1])
    nz = np.array([0.0, 0.0, 1.0]) * np.sign(C[2])
    return {"mount": "wall", "up": up, "C": C, "normal": nz}


def frame_from(ex, ez, O, C):
    """board <- U for a front direction ex, up ez, origin O; ey faces the camera."""
    ex = ex - (ex @ ez) * ez
    ex = ex / np.linalg.norm(ex)
    ey = np.cross(ez, ex)
    if ey @ (C - O) < 0:
        ex, ey = -ex, -ey
    T = np.eye(4)
    T[:3, 0], T[:3, 1], T[:3, 2], T[:3, 3] = ex, ey, ez, O
    return T


def yawed(T_bU, psi):
    """Rotate the U frame about its own z axis through O by psi."""
    c, s = math.cos(psi), math.sin(psi)
    Rz = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1.0]])
    T = T_bU.copy()
    T[:3, :3] = T_bU[:3, :3] @ Rz
    return T


def pixel_rays(T_cb, K, uv):
    """Rays (board coords) through pixels uv: (centre, unit directions)."""
    fx, cx, cy = K
    R, t = T_cb[:3, :3], T_cb[:3, 3]
    C = -R.T @ t
    d = np.c_[(uv[:, 0] - cx) / fx, (uv[:, 1] - cy) / fx, np.ones(len(uv))]
    d = d @ R
    return C, d / np.linalg.norm(d, axis=1, keepdims=True)


def floor_yaws(img, T_cb, K, up, roi):
    """Candidate front directions (angle of ex in the board XY plane) from
    horizontal edges inside the moving region: the strongest direction mod 90
    degrees, then the two perpendicular choices."""
    from . import edges

    segs = edges.segments(img, 6.0, min_len=35.0, mask=roi, max_segments=150)
    R = T_cb[:3, :3]
    fx, cx, cy = K
    Km = np.array([[fx, 0, cx], [0, fx, cy], [0, 0, 1.0]])
    up_c = R @ up
    ang, wt = [], []
    for s in segs:
        p0 = np.asarray(s["p0"], float) + 0.5
        p1 = np.asarray(s["p1"], float) + 0.5
        L = float(np.hypot(*(p1 - p0)))
        if L < 30:
            continue
        a = np.linalg.solve(Km, np.r_[p0, 1.0])
        b = np.linalg.solve(Km, np.r_[p1, 1.0])
        n = np.cross(a, b)
        n /= np.linalg.norm(n)
        if abs(n @ up_c) < 0.25:  # the plane holds the vertical: a vertical edge
            continue
        hd = np.cross(n, up_c)
        hd = R.T @ (hd / np.linalg.norm(hd))
        ang.append(math.degrees(math.atan2(hd[1], hd[0])) % 90.0)
        wt.append(L)
    if not ang:
        return [], 0
    ang, wt = np.array(ang), np.array(wt)
    bins = np.zeros(180)
    np.add.at(bins, (ang * 2).astype(int) % 180, wt)
    sm = ndimage.gaussian_filter1d(bins, 1.5, mode="wrap")
    peak = (np.argmax(sm) + 0.5) / 2
    dif = (ang - peak + 45) % 90 - 45
    sel = np.abs(dif) < 2.0
    if sel.any():
        peak = peak + float(np.average(dif[sel], weights=wt[sel]))
    return [math.radians(peak), math.radians(peak + 90.0)], len(ang)


# ------------------------------------------------------------------ slab model


class Slab:
    def __init__(self, xa, xb, za, zb, t):
        self.xa, self.xb, self.za, self.zb, self.t = xa, xb, za, zb, t

    def vec(self):
        return np.array([self.xa, self.xb, self.za, self.zb, self.t])

    @classmethod
    def of(cls, v):
        return cls(*[float(x) for x in v[:5]])

    def corners(self):
        i = np.arange(8)
        x = np.where(i & 1, self.xb, self.xa)
        y = np.where(i >> 1 & 1, 0.0, -self.t)
        z = np.where(i >> 2 & 1, self.zb, self.za)
        return np.c_[x, y, z]


def motion(slab: Slab, kind: str, q: float):
    """(R, p, d): moved point = R (X - p) + p + d, in U coords."""
    if kind == "drawer":
        return np.eye(3), np.zeros(3), np.array([0.0, q, 0.0])
    if kind in ("door_lo", "door_hi"):
        a = q if kind == "door_lo" else -q
        c, s = math.cos(a), math.sin(a)
        R = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1.0]])
        px = slab.xa if kind == "door_lo" else slab.xb
        return R, np.array([px, -slab.t, 0.0]), np.zeros(3)
    a = -q if kind == "flap_bot" else q
    c, s = math.cos(a), math.sin(a)
    R = np.array([[1.0, 0, 0], [0, c, -s], [0, s, c]])
    pz = slab.za if kind == "flap_bot" else slab.zb
    return R, np.array([0.0, -slab.t, pz]), np.zeros(3)


def moved_corners(slab, kind, q):
    R, p, d = motion(slab, kind, q)
    return (slab.corners() - p) @ R.T + p + d, R


def visible_ids(P, R, C_U):
    """Corner-id pairs of the edges that bound at least one camera-facing face."""
    front = []
    for ids, nrm in _FACES:
        n = R @ np.asarray(nrm, float)
        front.append(float(n @ (C_U - P[list(ids)].mean(0))) > 0)
    return [
        (a, b)
        for (a, b), (f1, f2) in zip(_EDGES, _EDGE_FACES)
        if front[f1] or front[f2]
    ]


def visible_edges(slab, kind, q, C_U):
    P, R = moved_corners(slab, kind, q)
    return [(P[a], P[b]) for a, b in visible_ids(P, R, C_U)]


# ------------------------------------------------------------------ image measures


def block4(img):
    h, w = img.shape
    h4, w4 = h // 4, w // 4
    return img[: h4 * 4, : w4 * 4].reshape(h4, 4, w4, 4).mean((1, 3))


def hull(uv):
    pts = sorted(map(tuple, np.asarray(uv, float)))
    if len(pts) < 3:
        return None

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lo, hi = [], []
    for p in pts:
        while len(lo) >= 2 and cross(lo[-2], lo[-1], p) <= 0:
            lo.pop()
        lo.append(p)
    for p in reversed(pts):
        while len(hi) >= 2 and cross(hi[-2], hi[-1], p) <= 0:
            hi.pop()
        hi.append(p)
    return np.array(lo[:-1] + hi[:-1])


def slab_polygon(slab, kind, q, T_cU, K):
    P, _ = moved_corners(slab, kind, q)
    uv, z = edges.project(T_cU, K, P)
    if (z < 0.05).any() or not np.isfinite(uv).all():
        return None
    return hull(uv)


def poly_mask(shape4, polys):
    im = Image.new("L", (shape4[1], shape4[0]), 0)
    dr = ImageDraw.Draw(im)
    for P in polys:
        if P is None or len(P) < 3:
            continue
        dr.polygon([(float(u) / 4, float(v) / 4) for u, v in P], fill=1)
    return np.asarray(im, bool)


def shadow_mask(G, C, lo=0.3, hi=0.93, smooth=0.02):
    """Block-4 mask of change that looks like a cast shadow: the image got
    darker by a locally constant ratio and no new edge appeared."""
    r = (G + 1.0) / (C + 1.0)
    m1 = ndimage.uniform_filter(r, 5)
    m2 = ndimage.uniform_filter(r * r, 5)
    sd = np.sqrt(np.maximum(m2 - m1 * m1, 0.0))
    gG = np.hypot(*np.gradient(ndimage.gaussian_filter(G, 1.0)))
    gC = np.hypot(*np.gradient(ndimage.gaussian_filter(C, 1.0)))
    sh = (r > lo) & (r < hi) & (sd < smooth) & (gG <= gC * r + 2.0)
    return block4(sh.astype(np.float32)) > 0.5


def change_mask(G4, C4, thr=9.0):
    m = np.abs(G4 - C4) > thr
    return ndimage.binary_opening(m, iterations=1)


def moved_mask(G, C, thr=9.0):
    """Block-4 change mask of a full-resolution frame against the closed
    mean, with cast-shadow change removed."""
    raw = ndimage.binary_opening(np.abs(block4(G) - block4(C)) > thr, iterations=1)
    keep = raw & ~shadow_mask(G, C)
    # a revealed dark interior also looks like a shadow, but it is joined to
    # real new edges; a cast shadow on the wall is a blob of its own
    lab, n = ndimage.label(raw, structure=np.ones((3, 3)))
    if n == 0:
        return raw
    size = ndimage.sum(raw, lab, np.arange(1, n + 1))
    real = ndimage.sum(keep, lab, np.arange(1, n + 1))
    ok = np.concatenate([[False], real > 0.3 * size])
    return ok[lab]


def iou(slab, kind, q, T_cU, K, obs, nobs=None):
    P = slab_polygon(slab, kind, q, T_cU, K)
    P0 = slab_polygon(slab, kind, 0.0, T_cU, K)
    if P is None or P0 is None:
        return 0.0
    pm = poly_mask(obs.shape, [P, P0])
    inter = np.count_nonzero(pm & obs)
    no = np.count_nonzero(obs) if nobs is None else nobs
    return inter / max(no + np.count_nonzero(pm) - inter, 1)


def q_grid(kind, scale):
    if kind == "drawer":
        return np.arange(0.0, 1.3 * scale, 0.01 * scale)
    return np.radians(np.arange(0.0, 179.0, 2.0))


def best_q(slab, kind, T_cU, K, obs, scale, qs=None):
    qs = q_grid(kind, scale) if qs is None else qs
    no = np.count_nonzero(obs)
    v = np.array([iou(slab, kind, q, T_cU, K, obs, no) for q in qs])
    j = int(np.argmax(v))
    return float(qs[j]), float(v[j])


def fit_iou(slab, kind, q0, T_cU, K, obs, scale):
    """Nelder-Mead on (xa, xb, za, zb, q) maximising the change-mask IoU."""
    no = np.count_nonzero(obs)
    t = slab.t
    qs = scale * 0.1 if kind == "drawer" else math.radians(15)
    v0 = np.r_[slab.vec()[:4], q0]
    W = max(slab.xb - slab.xa, 1e-3)
    H = max(slab.zb - slab.za, 1e-3)
    simplex = [v0]
    for k, dlt in enumerate((0.15 * W, 0.15 * W, 0.15 * H, 0.15 * H, qs)):
        v = v0.copy()
        v[k] += dlt
        simplex.append(v)

    def f(v):
        if v[1] - v[0] < 0.02 * W or v[3] - v[2] < 0.02 * H or v[4] < 0:
            return 1.0
        return 1.0 - iou(Slab(v[0], v[1], v[2], v[3], t), kind, v[4], T_cU, K, obs, no)

    res = optimize.minimize(
        f,
        v0,
        method="Nelder-Mead",
        options={
            "initial_simplex": np.array(simplex),
            "maxfev": 500,
            "xatol": 1e-4,
            "fatol": 1e-4,
        },
    )
    v = res.x
    return Slab(v[0], v[1], v[2], v[3], t), float(v[4]), 1.0 - float(res.fun)


def footprint_iou(P, P0, m):
    """IoU of the closed + moved footprint with a change mask. Where the moved
    front covers its own closed place the image may or may not change (same
    board, other shading), so those pixels count for neither side."""
    a = poly_mask(m.shape, [P0])
    b = poly_mask(m.shape, [P])
    care = ~(a & b)
    pm = (a | b) & care
    mm = m & care
    inter = np.count_nonzero(pm & mm)
    return inter / max(np.count_nonzero(pm) + np.count_nonzero(mm) - inter, 1)


def _iou_masks(slab, kind, qs, T_cU, K, masks, counts):
    """IoU of the (closed + moved) footprint with each mask, q per mask."""
    P0 = slab_polygon(slab, kind, 0.0, T_cU, K)
    if P0 is None:
        return np.zeros(len(masks))
    out = []
    for q, m, no in zip(qs, masks, counts):
        P = slab_polygon(slab, kind, q, T_cU, K)
        if P is None:
            out.append(0.0)
            continue
        out.append(footprint_iou(P, P0, m))
    return np.array(out)


def joint_score(ious):
    """Hold IoU (first) and the mean swing IoU, weighted equally."""
    return 0.5 * ious[0] + 0.5 * (
        float(np.mean(ious[1:])) if len(ious) > 1 else ious[0]
    )


def fit_rect_iou(slab, kind, T_cU, K, masks, scale, rounds=3, frac=0.4, n=21, qs=None):
    """Coordinate search on the four sides of the closed front and on the
    per-mask motion values (masks[0] the hold, the rest the swing, each swing
    value at most the hold value), maximising joint_score."""
    counts = [np.count_nonzero(m) for m in masks]
    t = slab.t
    v = slab.vec()[:4].copy()
    grid = q_grid(kind, scale)
    dq = grid[1] - grid[0]
    # an event is a front that moved: the held value cannot be near zero, or
    # any blob of change is "explained" by a still rectangle
    qmin = 0.1 * scale if kind == "drawer" else math.radians(20.0)

    def search_q(v, qs, local):
        sl = Slab(*v, t)
        out = list(qs)
        P0 = slab_polygon(sl, kind, 0.0, T_cU, K)
        if P0 is None:
            return out
        for k in range(len(masks)):
            cap = out[0] * 1.05 + 1e-9 if k else np.inf
            cand = (
                grid
                if not local
                else np.linspace(max(0.0, out[k] - 2 * dq), out[k] + 2 * dq, 9)
            )
            cand = cand[cand <= cap]
            if not k:
                cand = cand[cand >= qmin]
            if not len(cand):
                cand = np.array([min(max(out[k], qmin if not k else 0.0), cap)])
            best, bq = -1.0, out[k]
            for q in cand:
                P = slab_polygon(sl, kind, q, T_cU, K)
                if P is None:
                    continue
                s = footprint_iou(P, P0, masks[k])
                if s > best:
                    best, bq = s, float(q)
            out[k] = bq
        return out

    if qs is None:
        qs = search_q(v, [0.0] * len(masks), False)
    best = joint_score(_iou_masks(Slab(*v, t), kind, qs, T_cU, K, masks, counts))
    for r in range(rounds):
        W, H = v[1] - v[0], v[3] - v[2]
        for j in range(4):
            rng = (W if j < 2 else H) * frac
            base = v[j]
            for dlt in np.linspace(-rng, rng, n):
                w = v.copy()
                w[j] = base + dlt
                if w[1] - w[0] < 0.1 * W or w[3] - w[2] < 0.1 * H:
                    continue
                s = joint_score(
                    _iou_masks(Slab(*w, t), kind, qs, T_cU, K, masks, counts)
                )
                if s > best:
                    best = s
                    v[j] = w[j]
        qs = search_q(v, qs, r > 0)
        best = joint_score(_iou_masks(Slab(*v, t), kind, qs, T_cU, K, masks, counts))
        frac *= 0.4
    ious = _iou_masks(Slab(*v, t), kind, qs, T_cU, K, masks, counts)
    return Slab(*v, t), qs, ious


def main_blob(mask4):
    """Largest connected part of a change mask (after closing small gaps)."""
    m = ndimage.binary_closing(mask4, iterations=2)
    lab, n = ndimage.label(m)
    if n <= 1:
        return m & mask4 if n else mask4
    sizes = ndimage.sum(m, lab, range(1, n + 1))
    return (lab == 1 + int(np.argmax(sizes))) & mask4


def rect_from_mask(mask4, T_cb, T_bU, K):
    """Robust extent (xa, xb, za, zb) on the plane y = 0 of the masked pixels."""
    v, u = np.nonzero(main_blob(mask4))
    if len(u) < 20:
        return None
    uv = np.c_[u * 4 + 2.0, v * 4 + 2.0]
    C, d = pixel_rays(T_cb, K, uv)
    T_Ub = pose.inv(T_bU)
    Cu = T_Ub[:3, :3] @ C + T_Ub[:3, 3]
    du = d @ T_Ub[:3, :3].T
    with np.errstate(divide="ignore", invalid="ignore"):
        lam = -Cu[1] / du[:, 1]
    ok = np.isfinite(lam) & (lam > 0)
    if ok.sum() < 20:
        return None
    P = Cu + lam[ok, None] * du[ok]
    xa, xb = np.percentile(P[:, 0], [3, 97])
    za, zb = np.percentile(P[:, 2], [3, 97])
    return [float(xa), float(xb), float(za), float(zb)]


def snap_rect(G, rect, T_cU, K, frac=0.2, n=81, rounds=2):
    """Move each side of the closed front to the strongest straight image edge
    nearby (mean step across the projected side, searched along its normal)."""
    v = np.array(rect, float)
    for _ in range(rounds):
        W, H = v[1] - v[0], v[3] - v[2]
        for j in range(4):
            rng = (W if j < 2 else H) * frac
            best, bs = v[j], -1.0
            for dlt in np.linspace(-rng, rng, n):
                w = v.copy()
                w[j] += dlt
                if j < 2:
                    seg = np.array([[w[j], 0, w[2]], [w[j], 0, w[3]]])
                else:
                    seg = np.array([[w[0], 0, w[j]], [w[1], 0, w[j]]])
                s2 = edges.clip_segment(T_cU, K, seg, G.shape)
                if s2 is None:
                    continue
                sc = line_strength(G, s2)
                if sc > bs:
                    bs, best = sc, w[j]
            v[j] = best
        frac *= 0.4
    return [float(x) for x in v]


def edge_offsets(G, a, b, step=3.0, half=8.0, sub=0.5, min_contrast=4.0, trim=0.0):
    """Vectorised gradient-peak search along the normals of image segment a-b.
    Returns (base points, offsets with NaN where no edge passed, unit normal)."""
    a, b = np.asarray(a, float), np.asarray(b, float)
    d = b - a
    L = float(np.hypot(*d))
    if not np.isfinite(L) or L < 2 * step + 2 * trim:
        return None
    t = d / L
    n = np.array([-t[1], t[0]])
    s = np.arange(trim + 0.5 * step, L - trim, step)
    base = a + s[:, None] * t
    offs = np.arange(-half, half + 1e-9, sub)
    q = base[:, None, :] + offs[None, :, None] * n - 0.5
    h, w = G.shape
    ok_row = (
        (q[..., 0].min(1) >= 0)
        & (q[..., 1].min(1) >= 0)
        & (q[..., 0].max(1) <= w - 1)
        & (q[..., 1].max(1) <= h - 1)
    )
    if not ok_row.any():
        return None
    base, q = base[ok_row], q[ok_row]
    prof = ndimage.map_coordinates(
        G, [q[..., 1].ravel(), q[..., 0].ravel()], order=1
    ).reshape(q.shape[:2])
    ag = np.abs(np.gradient(prof, sub, axis=1))
    k = np.argmax(ag[:, 1:-1], axis=1) + 1
    r = np.arange(len(k))
    y0, y1, y2 = ag[r, k - 1], ag[r, k], ag[r, k + 1]
    den = y0 - 2 * y1 + y2
    with np.errstate(divide="ignore", invalid="ignore"):
        frac = np.where(np.abs(den) > 1e-9, 0.5 * (y0 - y2) / den, 0.0)
    off = offs[k] + np.clip(frac, -0.5, 0.5) * sub
    cs = np.c_[np.zeros(len(prof)), np.cumsum(prof, 1)]
    m = prof.shape[1]
    s0, s1 = round(1.5 / sub), round(4 / sub)
    lo0, lo1 = np.clip(k - s1, 0, m), np.clip(k - s0, 0, m)
    hi0, hi1 = np.clip(k + s0, 0, m), np.clip(k + s1 + 1, 0, m)
    lo = (cs[r, lo1] - cs[r, lo0]) / np.maximum(lo1 - lo0, 1)
    hi = (cs[r, hi1] - cs[r, hi0]) / np.maximum(hi1 - hi0, 1)
    good = (np.abs(hi - lo) >= min_contrast) & (k > 2) & (k < m - 3)
    off = np.where(good, off, np.nan)
    return base, off, n


def line_strength(G, s2, step=2.0, lo=0.1, hi=0.9):
    """Median absolute step across an image segment (1.5 px either side)."""
    a, b = s2
    d = b - a
    L = float(np.hypot(*d))
    if L < 6:
        return 0.0
    t = d / L
    n = np.array([-t[1], t[0]])
    s = np.arange(lo * L, hi * L, step)
    base = a + s[:, None] * t - 0.5
    p1 = base + 1.5 * n
    p0 = base - 1.5 * n
    v1 = ndimage.map_coordinates(G, [p1[:, 1], p1[:, 0]], order=1)
    v0 = ndimage.map_coordinates(G, [p0[:, 1], p0[:, 0]], order=1)
    return float(np.median(np.abs(v1 - v0)))


def gather(G, T_cU, K, P, ids, half, trim=4.0):
    """Edge observations for each visible corner pair: (a, b, points)."""
    obs = []
    for a, b in ids:
        s2 = edges.clip_segment(T_cU, K, np.array([P[a], P[b]]), G.shape)
        if s2 is None:
            continue
        r = edge_offsets(G, s2[0], s2[1], step=3.0, half=half, trim=trim)
        if r is None:
            continue
        base, off, nrm = r
        ok = np.isfinite(off) & (np.abs(off) < half - 1)
        if ok.sum() < 3:
            continue
        obs.append((a, b, base[ok] + off[ok, None] * nrm))
    return obs


def _line_res(T, K, A, B, pts):
    uv, _ = edges.project(T, K, np.array([A, B]))
    d = uv[1] - uv[0]
    L = math.hypot(d[0], d[1])
    nn = np.array([-d[1], d[0]]) / max(L, 1e-9)
    return (pts - uv[0]) @ nn


def joint_refine(
    images,
    slab,
    kind,
    frame_of,
    K,
    q_init,
    fit_psi,
    iters=4,
    half=6.0,
    t_prior=None,
    info=None,
    psi_max=0.15,
):
    """ICP-style least squares of the slab, one motion value per free image and
    (optionally) the yaw psi of the U frame.

    images: list of (G, q) with q None for a fitted value. frame_of(psi) gives
    (T_cU, C_U); psi_max bounds the yaw. Returns (slab, fitted qs, psi, rms px,
    n points)."""
    free = [i for i, (_, q) in enumerate(images) if q is None]
    x = np.r_[slab.vec(), list(q_init), 0.0]
    nq = len(free)
    rms, npts = float("nan"), 0
    for it in range(iters):
        sl = Slab.of(x)
        T, C_U = frame_of(x[-1])
        obs = []
        hh = half if it < iters - 1 else max(3.0, half / 2)
        for i, (G, qf) in enumerate(images):
            q = x[5 + free.index(i)] if qf is None else qf
            P, R = moved_corners(sl, kind, q)
            for a, b, pts in gather(G, T, K, P, visible_ids(P, R, C_U), hh):
                obs.append((i, a, b, pts))
        if not obs:
            break

        def resid(v, obs=obs):
            s2 = Slab.of(v)
            T2, _ = frame_of(v[-1])
            Ps = {}
            out = []
            for i, a, b, pts in obs:
                if i not in Ps:
                    qf = images[i][1]
                    q = v[5 + free.index(i)] if qf is None else qf
                    Ps[i] = moved_corners(s2, kind, q)[0]
                P = Ps[i]
                out.append(_line_res(T2, K, P[a], P[b], pts))
            r = np.concatenate(out)
            extra = []
            if t_prior is not None:
                extra.append(2e3 * (v[4] - t_prior))
            return np.r_[r, extra] if extra else r

        lb = np.full(len(x), -np.inf)
        ub = np.full(len(x), np.inf)
        lb[4], ub[4] = 1e-3, 0.1
        lb[5 : 5 + nq] = 0.0
        if kind != "drawer":
            ub[5 : 5 + nq] = math.pi
        pm = psi_max if fit_psi else 1e-6
        lb[-1], ub[-1] = -pm, pm
        x = np.clip(x, lb + 1e-9, ub - 1e-9)
        res = optimize.least_squares(
            resid,
            x,
            loss="soft_l1",
            f_scale=1.0,
            max_nfev=80,
            bounds=(lb, ub),
            x_scale="jac",
        )
        x = res.x
        npts = sum(len(o[3]) for o in obs)
        f = res.fun[:npts]
        rms = float(np.sqrt(np.mean(np.minimum(f**2, 9.0))))
        if info is not None:
            info["inliers"] = int(np.sum(np.abs(f) < 1.0))
    return Slab.of(x), list(x[5 : 5 + nq]), float(x[-1]), rms, npts


def fit_q(G, slab, kind, T, C_U, K, q0, half=4.0, iters=3):
    """Motion value alone for one image, geometry fixed."""
    q = float(q0)
    rms = float("nan")
    for _ in range(iters):
        P, R = moved_corners(slab, kind, q)
        obs = gather(G, T, K, P, visible_ids(P, R, C_U), half)
        if not obs:
            return q, rms

        def resid(v, obs=obs):
            Pm = moved_corners(slab, kind, v[0])[0]
            return np.concatenate(
                [_line_res(T, K, Pm[a], Pm[b], pts) for a, b, pts in obs]
            )

        res = optimize.least_squares(
            resid, [q], loss="soft_l1", f_scale=1.0, max_nfev=40
        )
        q = float(res.x[0])
        rms = float(np.sqrt(np.mean(np.minimum(res.fun**2, 9.0))))
    return q, rms


def edge_support(G, slab, kind, q, T, C_U, K, tol=1.5, half=4.0):
    """Fraction of samples along the model's visible edges that have an image
    edge within tol px; edges with no image support count against it."""
    P, R = moved_corners(slab, kind, q)
    hit = tot = 0
    for a, b in visible_ids(P, R, C_U):
        s2 = edges.clip_segment(T, K, np.array([P[a], P[b]]), G.shape)
        if s2 is None:
            continue
        r = edge_offsets(G, s2[0], s2[1], step=3.0, half=half, trim=3.0)
        if r is None:
            continue
        off = r[1]
        tot += len(off)
        hit += int(np.sum(np.isfinite(off) & (np.abs(off) < tol)))
    return hit / tot if tot else 0.0
