"""Edge-alignment scoring of axis-aligned 3D segments and boxes in the room frame.

A view is a gradient image plus its camera (T_cw room->camera, K). A 3D
segment scores the mean of |grad . n| along its projection, where n is the
image normal of the projected segment; samples are spaced about 2 px apart
and the per-sample value is capped so one strong texture edge cannot win.
A box scores the sum of its visible edges over all views. Fits run a
coordinate search on one parameter at a time with a parabolic peak.
"""

import numpy as np
from scipy import ndimage

from . import edges

CAP = 60.0


class ViewGrad:
    def __init__(self, view, sigma=1.0, step=None):
        rel, g, T, K = view
        self.step = step if step is not None else max(2.0, sigma * 1.5)
        self.rel, self.T, self.K = rel, T, np.asarray(K, float)
        if self.K.ndim == 1:
            self.K = np.array([[K[0], 0, K[1]], [0, K[0], K[2]], [0, 0, 1.0]])
        s = ndimage.gaussian_filter(np.asarray(g, np.float32), sigma)
        self.gx = ndimage.sobel(s, 1) / 8.0
        self.gy = ndimage.sobel(s, 0) / 8.0
        self.h, self.w = g.shape
        self.C = -T[:3, :3].T @ T[:3, 3]

    def project(self, P):
        X = (self.T[:3, :3] @ np.asarray(P, float).T).T + self.T[:3, 3]
        z = X[:, 2]
        u = self.K[0, 0] * X[:, 0] / z + self.K[0, 2]
        v = self.K[1, 1] * X[:, 1] / z + self.K[1, 2]
        return np.c_[u, v], z

    step = 2.0

    def segs_score(self, segs, step=2.0, cap=CAP):
        """Weighted sum over segments [(P0, P1, w)] of mean min(|g.n|, cap)."""
        if not segs:
            return 0.0
        E = np.array([[p0, p1] for p0, p1, _ in segs])
        q, z = self.project(E.reshape(-1, 3))
        q = q.reshape(-1, 2, 2)
        z = z.reshape(-1, 2)
        keep = np.all(z > 0.1, 1)
        if not keep.any():
            return 0.0
        d = q[:, 1] - q[:, 0]
        L = np.linalg.norm(d, axis=1)
        ns = np.clip((L / step).astype(int), 2, 2000)
        ns[~keep] = 0
        idx = np.repeat(np.arange(len(segs)), ns)
        if len(idx) == 0:
            return 0.0
        start = np.cumsum(ns) - ns
        t = (np.arange(len(idx)) - start[idx] + 0.5) / ns[idx]
        P = E[idx, 0] + t[:, None] * (E[idx, 1] - E[idx, 0])
        uv, zz = self.project(P)
        dn = d / np.maximum(L, 1e-9)[:, None]
        nrm = np.c_[-dn[:, 1], dn[:, 0]][idx]
        x = uv[:, 0] - 0.5
        y = uv[:, 1] - 0.5
        ok = (x > 2) & (y > 2) & (x < self.w - 3) & (y < self.h - 3) & (zz > 0.1)
        x = np.where(ok, x, 0)
        y = np.where(ok, y, 0)
        gx = ndimage.map_coordinates(self.gx, [y, x], order=1)
        gy = ndimage.map_coordinates(self.gy, [y, x], order=1)
        v = np.where(ok, np.minimum(np.abs(gx * nrm[:, 0] + gy * nrm[:, 1]), cap), 0.0)
        sv = np.bincount(idx, v, len(segs))
        cnt = np.bincount(idx, ok.astype(float), len(segs))
        w = np.array([s[2] for s in segs])
        good = cnt >= 3
        return float(np.sum(w[good] * sv[good] / cnt[good]))

    def seg(self, P0, P1, step=2.0, cap=CAP, signed=False):
        """(mean |g.n| or signed g.n, n samples) along P0->P1, pixel centres at i+0.5."""
        P0 = np.asarray(P0, float)
        P1 = np.asarray(P1, float)
        q, z = self.project(np.array([P0, P1]))
        if np.any(z < 0.1):
            return 0.0, 0
        L = np.linalg.norm(q[1] - q[0])
        n = max(int(L / step), 2)
        t = (np.arange(n) + 0.5) / n
        P = P0 + t[:, None] * (P1 - P0)
        uv, z = self.project(P)
        d = (q[1] - q[0]) / max(L, 1e-9)
        nrm = np.array([-d[1], d[0]])
        x = uv[:, 0] - 0.5
        y = uv[:, 1] - 0.5
        ok = (x > 2) & (y > 2) & (x < self.w - 3) & (y < self.h - 3) & (z > 0.1)
        if ok.sum() < 3:
            return 0.0, 0
        gx = ndimage.map_coordinates(self.gx, [y[ok], x[ok]], order=1)
        gy = ndimage.map_coordinates(self.gy, [y[ok], x[ok]], order=1)
        v = gx * nrm[0] + gy * nrm[1]
        if signed:
            return float(np.mean(np.clip(v, -cap, cap))), int(ok.sum())
        return float(np.mean(np.minimum(np.abs(v), cap))), int(ok.sum())


def box_edges(b):
    """12 edges of box b = (x0, x1, y0, y1, z0, z1) as (P0, P1, faces) with faces
    the two face ids it borders: 0 -x, 1 +x, 2 -y (front), 3 +y (back), 4 -z, 5 +z."""
    x0, x1, y0, y1, z0, z1 = b
    xs, ys, zs = (x0, x1), (y0, y1), (z0, z1)
    out = []
    for j, y in enumerate(ys):
        for k, z in enumerate(zs):
            out.append(((x0, y, z), (x1, y, z), (2 + j, 4 + k), ("x", j, k)))
    for i, x in enumerate(xs):
        for k, z in enumerate(zs):
            out.append(((x, y0, z), (x, y1, z), (i, 4 + k), ("y", i, k)))
    for i, x in enumerate(xs):
        for j, y in enumerate(ys):
            out.append(((x, y, z0), (x, y, z1), (i, 2 + j), ("z", i, j)))
    return out


def face_visible(b, C):
    x0, x1, y0, y1, z0, z1 = b
    return (C[0] < x0, C[0] > x1, C[1] < y0, C[1] > y1, C[2] < z0, C[2] > z1)


def box_score(
    VG, b, skip=(), weights=None, trims=None, step=None, ext=0.0, lam=0.7, lenw=False
):
    """Sum over views of mean edge alignment of the visible box edges.

    skip: edge keys ("x"|"y"|"z", i, j) to leave out; trims: key -> (t0, t1)
    fractions of the edge to keep. Vectorised: one projection and one
    gradient lookup per view.
    """
    E = box_edges(b)
    tot = 0.0
    for V in VG:
        st = V.step if step is None else step
        vis = face_visible(b, V.C)
        segs = []
        for P0, P1, faces, key in E:
            if key in skip or not (vis[faces[0]] or vis[faces[1]]):
                continue
            P0 = np.asarray(P0, float)
            P1 = np.asarray(P1, float)
            if trims and key in trims:
                t0, t1 = trims[key]
                P0, P1 = P0 + t0 * (P1 - P0), P0 + t1 * (P1 - P0)
            w = 1.0 if weights is None else weights.get(key, 1.0)
            if lenw:
                w *= float(np.linalg.norm(P1 - P0))
            segs.append((P0, P1, w))
            if ext > 0 and lam > 0:
                dv = (P1 - P0) / max(np.linalg.norm(P1 - P0), 1e-9) * ext
                segs.append((P1 + 0.1 * dv, P1 + dv, -lam * w))
                segs.append((P0 - dv, P0 - 0.1 * dv, -lam * w))
        tot += V.segs_score(segs, st)
    return tot


def coord_fit(score, x0, steps, spans, free=None, rounds=3, fine=0.001):
    """Coordinate ascent on score(x): each free parameter scanned over
    +-span at the given step, then refined at `fine` steps around the best
    with a parabolic peak. Spans shrink each round."""
    x = np.array(x0, float)
    free = range(len(x)) if free is None else free
    best = score(x)
    for r in range(rounds):
        for i in free:
            span = spans[i] / (2**r)
            step = max(steps[i] / (2**r), fine)
            vals = x[i] + np.arange(-span, span + 1e-12, step)
            sc = []
            for v in vals:
                y = x.copy()
                y[i] = v
                sc.append(score(y))
            j = int(np.argmax(sc))
            x[i] = vals[j]
            best = sc[j]
        if r == rounds - 1:
            for i in free:
                vals = x[i] + np.arange(-3, 4) * fine
                sc = []
                for v in vals:
                    y = x.copy()
                    y[i] = v
                    sc.append(score(y))
                j = int(np.argmax(sc))
                off = 0.0
                if 0 < j < len(sc) - 1:
                    a, b_, c = sc[j - 1], sc[j], sc[j + 1]
                    den = a - 2 * b_ + c
                    if den < 0:
                        off = 0.5 * (a - c) / den
                x[i] = vals[j] + off * fine
            best = score(x)
    return x, best


__all__ = ["ViewGrad", "box_edges", "box_score", "coord_fit", "edges", "face_visible"]
