"""Close-up geometry for closeup.py: the card's metric plane, a room-aligned
local frame and its registration to the unit's envelope.

A close-up has no mat, only the check card (camera <- card from frames.json).
The card lies flat on the floor or a top, or is taped to a front, with its
edges square to the unit, so the card fixes the room axes up to a quarter
turn. The axes are chosen here from the camera:

- flat card: z is the card normal; y (toward the wall) is the card axis
  nearest the camera's forward direction on the plane;
- taped card: y is into the face (minus the card normal); z (up) is the card
  axis nearest the camera's up direction.

The card centre c in the room frame of units.json is then found by aligning
the unit's envelope edges with the image gradient (a 2D search on the card
plane, coarse to fine). Measurements use edges close to each other, so the
envelope's own errors only shift where the sweeps look.
"""

from __future__ import annotations

import numpy as np
from scipy import ndimage

from . import frames, io
from . import showroom_box as sb


def local_axes(Tcc, kind):
    """A (3x3): columns are the room axes x, y, z in card coordinates."""
    R = Tcc[:3, :3]  # camera <- card
    fwd = R.T @ np.array([0.0, 0.0, 1.0])  # camera forward in card coords
    up = R.T @ np.array([0.0, -1.0, 0.0])  # camera up in card coords
    ax = [np.array([1.0, 0, 0]), np.array([0, 1.0, 0])]
    cand = [s * a for a in ax for s in (1.0, -1.0)]
    if kind == "flat":
        z = np.array([0.0, 0, 1.0])
        y = max(cand, key=lambda a: float(a @ fwd))
    else:
        y = np.array([0.0, 0, -1.0])
        z = max(cand, key=lambda a: float(a @ up))
    x = np.cross(y, z)
    return np.c_[x, y, z]


def turn(A, k):
    """Flat-card axes turned k quarter turns about the card normal."""
    x, y, z = A.T
    for _ in range(k % 4):
        x, y = y, -x
    return np.c_[x, y, z]


def side_axes(A, sign):
    """Axes for a card taped to a side panel: the card faces -x (sign -1, the
    x0 side) or +x (sign +1). From the front-card axes A (y into the face),
    turn a quarter about z."""
    x, y, z = A.T
    if sign < 0:  # face normal -x: into the face is +x
        return np.c_[-y, x, z]
    return np.c_[y, -x, z]


def T_room(Tcc, A, c):
    """camera <- room for card centre c (room) and axes A."""
    T = np.eye(4)
    T[:3, :3] = A
    T[:3, 3] = -A @ np.asarray(c, float)
    return Tcc @ T


def view(survey, index, rel, Tcc, A, c, img=None):
    g = io.load_gray(survey, rel) if img is None else img
    return (rel, np.asarray(g, np.float32), T_room(Tcc, A, c), io.K_of(index, rel))


class Close:
    """One close-up: gray image, camera <- card, axes; gradients by sigma."""

    def __init__(self, survey, index, rel, card, kind):
        self.rel = rel
        self.g = np.asarray(io.load_gray(survey, rel), np.float32)
        self.K = io.K_of(index, rel)
        self.Tcc = frames.as_T(card)
        self.kind = kind
        self.A = local_axes(self.Tcc, "flat" if kind == "flat" else "front")
        self._vg = {}

    def VG(self, c, sigma=1.0, A=None):
        A = self.A if A is None else A
        key = sigma
        if key not in self._vg:
            self._vg[key] = sb.ViewGrad(
                (self.rel, self.g, T_room(self.Tcc, A, c), self.K), sigma
            )
        V = self._vg[key]
        V.T = T_room(self.Tcc, A, c)
        V.C = -V.T[:3, :3].T @ V.T[:3, 3]
        return V


def box_segments(b):
    return [
        (np.asarray(P0, float), np.asarray(P1, float))
        for P0, P1, _, _ in sb.box_edges(b)
    ]


def _clip_cam(X0, X1, zn=0.05):
    """Clip camera-frame segments to z >= zn; returns (X0, X1, keep)."""
    z0, z1 = X0[:, 2], X1[:, 2]
    keep = (z0 >= zn) | (z1 >= zn)
    dz = np.where(np.abs(z1 - z0) == 0, 1e-12, z1 - z0)
    t = np.clip((zn - z0) / dz, 0, 1)
    P = X0 + t[:, None] * (X1 - X0)
    X0 = np.where((z0 >= zn)[:, None], X0, P)
    X1 = np.where((z1 >= zn)[:, None], X1, P)
    return X0, X1, keep


def _clip_rect(q0, q1, lo, hi):
    """Liang-Barsky clip of 2D segments to the box [lo, hi]; (q0, q1, keep)."""
    d = q1 - q0
    t0 = np.zeros(len(q0))
    t1 = np.ones(len(q0))
    keep = np.ones(len(q0), bool)
    for k in range(2):
        for p, qv in ((-d[:, k], q0[:, k] - lo[k]), (d[:, k], hi[k] - q0[:, k])):
            par = np.abs(p) == 0
            keep &= ~(par & np.signbit(qv) & (qv != 0))  # parallel and outside
            r = np.where(par, 0.0, qv / np.where(par, 1.0, p))
            neg = (p != 0) & np.signbit(p)
            pos = (p != 0) & ~np.signbit(p)
            t0 = np.where(neg, np.maximum(t0, r), t0)
            t1 = np.where(pos, np.minimum(t1, r), t1)
    keep &= t0 <= t1
    return q0 + t0[:, None] * d, q0 + t1[:, None] * d, keep


def base_level(V, frac=0.7):
    """Expected |g.n| off any edge: frac of the mean capped gradient."""
    if getattr(V, "_base", None) is None:
        m = np.minimum(np.hypot(V.gx[::4, ::4], V.gy[::4, ::4]), sb.CAP)
        V._base = frac * float(m.mean())
    return V._base


LMAX = 400.0  # px: one long edge must not outweigh several shorter ones


def seg_sum(V, P0, P1, step=3.0, cap=sb.CAP, base=None):
    """Per segment: mean over its visible samples of min(|g.n|, cap) - base,
    times its visible length in pixels (capped at LMAX)."""
    base = base_level(V) if base is None else base
    R, t = V.T[:3, :3], V.T[:3, 3]
    X0 = P0 @ R.T + t
    X1 = P1 @ R.T + t
    X0, X1, keep = _clip_cam(X0, X1)
    f = V.K[0, 0]
    cx, cy = V.K[0, 2], V.K[1, 2]
    q0 = np.c_[f * X0[:, 0] / X0[:, 2] + cx, f * X0[:, 1] / X0[:, 2] + cy]
    q1 = np.c_[f * X1[:, 0] / X1[:, 2] + cx, f * X1[:, 1] / X1[:, 2] + cy]
    q0, q1, k2 = _clip_rect(q0 - 0.5, q1 - 0.5, (2.0, 2.0), (V.w - 3.0, V.h - 3.0))
    keep &= k2
    N = len(P0)
    out = np.zeros(N)
    d = q1 - q0
    L = np.linalg.norm(d, axis=1)
    ns = np.where(keep, np.clip((L / step).astype(int), 0, 2000), 0)
    idx = np.repeat(np.arange(N), ns)
    if len(idx) == 0:
        return out
    start = np.cumsum(ns) - ns
    tt = (np.arange(len(idx)) - start[idx] + 0.5) / ns[idx]
    uv = q0[idx] + tt[:, None] * d[idx]
    dn = d / np.maximum(L, 1e-9)[:, None]
    nrm = np.c_[-dn[:, 1], dn[:, 0]][idx]
    gx = ndimage.map_coordinates(V.gx, [uv[:, 1], uv[:, 0]], order=1)
    gy = ndimage.map_coordinates(V.gy, [uv[:, 1], uv[:, 0]], order=1)
    v = np.minimum(np.abs(gx * nrm[:, 0] + gy * nrm[:, 1]), cap) - base
    mean = np.bincount(idx, v, N) / np.maximum(ns, 1)
    return mean * np.where(ns > 0, np.minimum(L, LMAX), 0)


def reg_score(V, b, cs, w=None, step=3.0, segs=None):
    """Edge alignment of box b (room) plus extra segments for each candidate
    card centre in cs (V built at cs[0]: shift the geometry by c0 - c)."""
    segs = box_segments(b) + list(segs or [])
    n = len(segs)
    P0 = np.array([s[0] for s in segs])
    P1 = np.array([s[1] for s in segs])
    c0 = np.asarray(cs[0], float)
    allP0 = np.concatenate([P0 - (c - c0) for c in cs])
    allP1 = np.concatenate([P1 - (c - c0) for c in cs])
    M = seg_sum(V, allP0, allP1, step=step).reshape(len(cs), n)
    # hide box edges whose two faces both face away from the camera
    faces = np.array([f for _, _, f, _ in sb.box_edges(b)])
    x0, x1, y0, y1, z0, z1 = b
    C = V.C[None] + (np.asarray(cs, float) - c0)
    fv = np.stack(
        [
            C[:, 0] < x0,
            C[:, 0] > x1,
            C[:, 1] < y0,
            C[:, 1] > y1,
            C[:, 2] < z0,
            C[:, 2] > z1,
        ],
        1,
    )
    vis = fv[:, faces[:, 0]] | fv[:, faces[:, 1]]
    M[:, :12] *= vis if w is None else vis * np.asarray(w, float)
    return M.sum(1)


def register(cl, b, c_init, free, spans, steps, w=None, segs=None):
    """Coarse-to-fine grid search of the card centre over the free room axes
    (indices into xyz) that best aligns box b's edges in the close-up. The
    blur per stage follows the grid step in pixels at the card's distance."""
    c = np.asarray(c_init, float).copy()
    ppm = float(cl.K[0]) / max(float(np.linalg.norm(cl.Tcc[:3, 3])), 0.2)
    best = 0.0
    for span, st in zip(spans, steps):
        sigma = float(np.clip(round(0.5 * st * ppm), 1, 24))
        V = cl.VG(c, sigma)
        grids = [np.arange(-span[i], span[i] + 1e-9, st) for i in range(len(free))]
        mesh = np.meshgrid(*grids, indexing="ij")
        offs = np.stack([m.ravel() for m in mesh], 1)
        cs = np.repeat(c[None], len(offs), 0)
        for i, ax in enumerate(free):
            cs[:, ax] += offs[:, i]
        sc = np.zeros(len(cs))
        for a in range(0, len(cs), 200):
            sc[a : a + 200] = reg_score(
                V, b, [c] + list(cs[a : a + 200]), w, max(2.0, sigma / 2), segs
            )[1:]
        j = int(np.argmax(sc))
        c = cs[j]
        best = float(sc[j])
    return c, best
