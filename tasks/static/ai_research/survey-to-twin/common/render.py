"""CPU ray caster for box-built furniture (PRIVATE, author-only).

Copied from the Phase -1 perception probe (experiment/research/image-to-3d-world/probes/render.py).
Changes: boxes carry a `cast` flag so room shells can stay out of the shadow pass, a
`datum_paint` material for the floor datum cross, and screen-space culling in `trace`
(each box is tested only against rays whose 2D footprint can hit it), which makes scenes
with a few hundred boxes affordable. Shading and post-processing are unchanged.

Every solid is an oriented box. A frame is shaded with one shadowed key light,
a hemisphere ambient term, procedural materials, a crevice-darkening pass at
part boundaries, then phone-style post-processing (exposure and white-balance
jitter, vignetting, noise, radial distortion through the ray directions).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

# ---------------------------------------------------------------- geometry


def rot_z(a: float) -> np.ndarray:
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]])


def rot_x(a: float) -> np.ndarray:
    c, s = math.cos(a), math.sin(a)
    return np.array([[1.0, 0.0, 0.0], [0.0, c, -s], [0.0, s, c]])


@dataclass
class Box:
    c: np.ndarray  # centre, world frame
    R: np.ndarray  # columns are the box axes in the world frame
    h: np.ndarray  # half extents along the box axes
    mat: str
    part: str = ""
    cast: bool = True  # False keeps the box out of the shadow pass (room shells)

    def moved(self, Rm: np.ndarray, pivot: np.ndarray) -> Box:
        return Box(
            pivot + Rm @ (self.c - pivot),
            Rm @ self.R,
            self.h.copy(),
            self.mat,
            self.part,
            self.cast,
        )

    def shifted(self, t) -> Box:
        return Box(
            self.c + np.asarray(t, float),
            self.R.copy(),
            self.h.copy(),
            self.mat,
            self.part,
            self.cast,
        )

    def corners(self) -> np.ndarray:
        s = np.array(
            [[i, j, k] for i in (-1, 1) for j in (-1, 1) for k in (-1, 1)], float
        )
        return self.c[None, :] + (s * self.h[None, :]) @ self.R.T


def aabb(x0, x1, y0, y1, z0, z1, mat, part="", cast=True) -> Box:
    lo = np.array([min(x0, x1), min(y0, y1), min(z0, z1)], float)
    hi = np.array([max(x0, x1), max(y0, y1), max(z0, z1)], float)
    return Box((lo + hi) / 2, np.eye(3), (hi - lo) / 2, mat, part, cast)


def place(boxes: list[Box], yaw: float, origin) -> list[Box]:
    Rm = rot_z(yaw)
    o = np.asarray(origin, float)
    return [
        Box(Rm @ b.c + o, Rm @ b.R, b.h.copy(), b.mat, b.part, b.cast) for b in boxes
    ]


# ---------------------------------------------------------------- noise


def _hash(i: np.ndarray, j: np.ndarray, seed: int) -> np.ndarray:
    n = (
        (i.astype(np.int64) * 73856093)
        ^ (j.astype(np.int64) * 19349663)
        ^ ((int(seed) * 83492791) & 0xFFFFFFFF)
    )
    n = n & 0xFFFFFFFF
    n = (n ^ (n >> 13)) * 1274126177
    n = n & 0xFFFFFFFF
    n = n ^ (n >> 16)
    return (n & 0xFFFF).astype(np.float64) / 65535.0


def vnoise(x: np.ndarray, y: np.ndarray, seed: int) -> np.ndarray:
    xi, yi = np.floor(x), np.floor(y)
    xf, yf = x - xi, y - yi
    xf = xf * xf * (3 - 2 * xf)
    yf = yf * yf * (3 - 2 * yf)
    a = _hash(xi, yi, seed)
    b = _hash(xi + 1, yi, seed)
    c = _hash(xi, yi + 1, seed)
    d = _hash(xi + 1, yi + 1, seed)
    return (a * (1 - xf) + b * xf) * (1 - yf) + (c * (1 - xf) + d * xf) * yf


def fbm(x, y, seed, octaves=3):
    tot, amp, norm = 0.0, 1.0, 0.0
    for k in range(octaves):
        tot = tot + amp * vnoise(x * (2**k), y * (2**k), seed + 17 * k)
        norm += amp
        amp *= 0.5
    return tot / norm


# ---------------------------------------------------------------- materials

BASE = {
    "oak_veneer": (0.72, 0.55, 0.36),
    "walnut_veneer": (0.38, 0.25, 0.16),
    "white_lacquer": (0.90, 0.89, 0.86),
    "sage_paint": (0.53, 0.61, 0.51),
    "charcoal_laminate": (0.21, 0.22, 0.23),
    "brushed_steel": (0.64, 0.65, 0.66),
    "black_metal": (0.06, 0.06, 0.06),
    "floor_tile": (0.74, 0.73, 0.70),
    "kitchen_tile": (0.58, 0.54, 0.49),
    "wall": (0.87, 0.86, 0.83),
    "wall_kitchen": (0.83, 0.84, 0.82),
    "grey_felt": (0.45, 0.45, 0.47),
    "datum_paint": (0.72, 0.13, 0.10),
    "concrete": (0.56, 0.55, 0.53),
    "floor_boards": (0.60, 0.46, 0.32),
    "skirting": (0.86, 0.85, 0.82),
    "check_mat": (0.92, 0.92, 0.92),
    "check_mat_green": (0.92, 0.92, 0.92),
    "check_mat_yellow": (0.92, 0.92, 0.92),
    "check_mat_purple": (0.92, 0.92, 0.92),
    "check_mat_teal": (0.92, 0.92, 0.92),
    "check_card": (0.92, 0.92, 0.92),
}
SPEC = {
    "brushed_steel": (0.55, 40.0),
    "black_metal": (0.25, 60.0),
    "white_lacquer": (0.10, 30.0),
    "charcoal_laminate": (0.06, 20.0),
}


_EDGES = None

# printed check targets: nx x ny squares of side sq inside a coloured frame `border` wide,
# with a blue tab on the -y side of the frame, flush with its -x end
CALIBS = {
    "check_mat": {
        "sq": 0.050,
        "border": 0.040,
        "n": (12, 9),
        "frame": (0.72, 0.10, 0.08),
    },
    "check_mat_green": {
        "sq": 0.050,
        "border": 0.040,
        "n": (12, 9),
        "frame": (0.10, 0.48, 0.20),
    },
    "check_mat_yellow": {
        "sq": 0.050,
        "border": 0.040,
        "n": (12, 9),
        "frame": (0.86, 0.70, 0.10),
    },
    "check_mat_purple": {
        "sq": 0.050,
        "border": 0.040,
        "n": (12, 9),
        "frame": (0.46, 0.16, 0.60),
    },
    "check_mat_teal": {
        "sq": 0.050,
        "border": 0.040,
        "n": (12, 9),
        "frame": (0.04, 0.50, 0.52),
    },
    "check_card": {
        "sq": 0.025,
        "border": 0.015,
        "n": (8, 6),
        "frame": (0.72, 0.10, 0.08),
    },
}
TAB_RGB = (0.10, 0.25, 0.75)


def _board_edges() -> np.ndarray:
    """Seam positions (y, metres) of the kitchen floor boards: random widths, fixed seed."""
    global _EDGES
    if _EDGES is None:
        rng = np.random.default_rng(4417)
        w = rng.uniform(0.085, 0.205, 120)
        _EDGES = -6.0 + np.concatenate([[0.0], np.cumsum(w)])
    return _EDGES


def albedo(
    mat: str,
    pl: np.ndarray,
    pw: np.ndarray,
    face_axis: np.ndarray,
    h: np.ndarray,
    tile_offset=(0.0, 0.0),
    seed=0,
) -> np.ndarray:
    """Per-hit albedo in linear RGB. pl: local coords (N,3), pw: world coords (N,3)."""
    n = pl.shape[0]
    base = np.array(BASE[mat], float)
    out = np.tile(base, (n, 1))
    if mat in ("floor_tile", "kitchen_tile"):
        ox, oy = tile_offset
        tx = (pw[:, 0] - ox) / 0.6
        ty = (pw[:, 1] - oy) / 0.6
        fx, fy = tx - np.floor(tx), ty - np.floor(ty)
        jit = _hash(np.floor(tx), np.floor(ty), seed + 5) - 0.5
        stone = fbm(pw[:, 0] * 9, pw[:, 1] * 9, seed + 11)
        out = out * (1 + 0.08 * jit[:, None] + 0.06 * (stone[:, None] - 0.5))
        g = 0.003 / 0.6
        grout = (fx < g) | (fx > 1 - g) | (fy < g) | (fy > 1 - g)
        out[grout] = np.array([0.40, 0.39, 0.37])
    elif mat == "concrete":
        s = fbm(pw[:, 0] * 3, pw[:, 1] * 3, seed + 41)
        fine = fbm(pw[:, 0] * 37, pw[:, 1] * 37, seed + 43)
        out = out * (1 + 0.16 * (s[:, None] - 0.5) + 0.08 * (fine[:, None] - 0.5))
    elif mat == "floor_boards":
        # boards of random widths running along X, seams between them
        edges = _board_edges()
        y = pw[:, 1]
        k = np.searchsorted(edges, y)
        lo = edges[np.clip(k - 1, 0, edges.size - 1)]
        hi = edges[np.clip(k, 0, edges.size - 1)]
        tone = _hash(k.astype(float), np.zeros_like(y), 97) - 0.5
        grain = fbm(pw[:, 0] * 2.0, y * 70 + k * 3.1, seed + 51)
        out = out * (1 + 0.22 * tone[:, None] + 0.14 * (grain[:, None] - 0.5))
        seam = np.minimum(y - lo, hi - y) < 0.0015
        out[seam] = np.array([0.18, 0.13, 0.09])
    elif mat in CALIBS:
        cal = CALIBS[mat]
        sq, bd = cal["sq"], cal["border"]
        nx, ny = cal["n"]
        x, y = pl[:, 0], pl[:, 1]
        hx, hy = nx * sq / 2, ny * sq / 2
        inside = (np.abs(x) < hx) & (np.abs(y) < hy)
        ix = np.floor((x + hx) / sq)
        iy = np.floor((y + hy) / sq)
        out[:] = np.array([0.92, 0.92, 0.92])
        out[inside & (((ix + iy) % 2) == 0)] = np.array([0.05, 0.05, 0.05])
        frame = ~inside
        out[frame] = np.array(cal["frame"])
        tab = frame & (y < -hy) & (x < -hx - bd + 2 * sq)
        out[tab] = np.array(TAB_RGB)
    elif mat in ("wall", "wall_kitchen", "skirting"):
        out = out * (
            1 + 0.025 * (fbm(pw[:, 0] * 6, pw[:, 2] * 6, seed + 3)[:, None] - 0.5)
        )
    elif mat in ("oak_veneer", "walnut_veneer"):
        # grain runs along the longer in-face axis of the box
        u = np.empty(n)
        v = np.empty(n)
        for a in range(3):
            m = face_axis == a
            if not m.any():
                continue
            ax = [k for k in range(3) if k != a]
            long_ax = ax[0] if h[ax[0]] >= h[ax[1]] else ax[1]
            short_ax = ax[1] if long_ax == ax[0] else ax[0]
            u[m] = pl[m, long_ax]
            v[m] = pl[m, short_ax]
        warp = fbm(u * 2.5, v * 12, seed + 7)
        rings = np.sin(2 * np.pi * (v * 38 + 2.2 * warp))
        fine = fbm(u * 60, v * 400, seed + 9)
        k = 0.10 if mat == "oak_veneer" else 0.16
        out = out * (1 + k * rings[:, None] + 0.10 * (fine[:, None] - 0.5))
    elif mat == "brushed_steel":
        s = fbm(pl[:, 0] * 3, pl[:, 1] * 900 + pl[:, 2] * 900, seed + 13)
        out = out * (1 + 0.10 * (s[:, None] - 0.5))
    elif mat in ("white_lacquer", "sage_paint", "charcoal_laminate", "grey_felt"):
        s = fbm(pw[:, 0] * 40 + pw[:, 2] * 3, pw[:, 1] * 40 + pw[:, 2] * 40, seed + 21)
        amp = 0.05 if mat == "charcoal_laminate" else 0.02
        out = out * (1 + amp * (s[:, None] - 0.5))
    return np.clip(out, 0, 1) ** 2.2


# ---------------------------------------------------------------- camera


@dataclass
class Camera:
    pos: np.ndarray
    target: np.ndarray
    f35: float = 26.0  # 35 mm equivalent focal length
    width: int = 1600
    height: int = 1200
    k1: float = 0.0
    roll: float = 0.0
    ppx: float = 0.0  # principal point offset from the image centre, fraction of width
    ppy: float = 0.0
    up: np.ndarray = field(default_factory=lambda: np.array([0.0, 0.0, 1.0]))

    def basis(self):
        f = self.target - self.pos
        f = f / np.linalg.norm(f)
        r = np.cross(f, self.up)
        r = r / np.linalg.norm(r)
        u = np.cross(r, f)
        if self.roll:
            c, s = math.cos(self.roll), math.sin(self.roll)
            r, u = c * r + s * u, -s * r + c * u
        return f, r, u

    def focal_px(self) -> float:
        return self.f35 / 43.27 * math.hypot(self.width, self.height)

    def principal_point(self):
        return (
            self.width / 2 + self.ppx * self.width,
            self.height / 2 + self.ppy * self.width,
        )

    def project(self, pts):
        """World points (N,3) -> continuous pixel coordinates (N,2) and depth (N,). No distortion."""
        f, r, u = self.basis()
        p = np.atleast_2d(np.asarray(pts, float)) - self.pos[None, :]
        z = p @ f
        fp = self.focal_px()
        cx, cy = self.principal_point()
        uv = np.stack([cx + fp * (p @ r) / z, cy - fp * (p @ u) / z], axis=1)
        return uv, z

    def to_json(self):
        return {
            "position_m": [round(float(x), 4) for x in self.pos],
            "look_at_m": [round(float(x), 4) for x in self.target],
            "focal_length_px": round(self.focal_px(), 2),
            "image_size_px": [self.width, self.height],
            "radial_k1": round(self.k1, 4),
        }


# ---------------------------------------------------------------- tracing


def _pack(boxes: list[Box]):
    C = np.stack([b.c for b in boxes])
    R = np.stack([b.R for b in boxes])
    H = np.stack([b.h for b in boxes])
    return C, R, H


def _candidates(uv, rects):
    """Per box, the indices of rays whose 2D footprint lies inside the box's rectangle."""
    order = np.argsort(uv[:, 0], kind="stable")
    us = uv[order, 0]
    vs = uv[order, 1]
    out = []
    for r in rects:
        if r is None:
            out.append(None)
            continue
        lo = int(np.searchsorted(us, r[0], side="left"))
        hi = int(np.searchsorted(us, r[1], side="right"))
        sel = order[lo:hi]
        vv = vs[lo:hi]
        out.append(sel[(vv >= r[2]) & (vv <= r[3])])
    return out


def trace(
    orig: np.ndarray, dirs: np.ndarray, C, R, H, tmin_eps=1e-5, uv=None, rects=None
):
    """orig (N,3) or (3,), dirs (N,3). Returns t, id, axis, sign.

    uv (N,2) and rects (one (u0, u1, v0, v1) or None per box) enable culling: box k is only
    tested against the rays whose uv lies inside rects[k]. The rectangles must be conservative.
    """
    n = dirs.shape[0]
    best_t = np.full(n, np.inf)
    best_id = np.full(n, -1, np.int32)
    best_ax = np.zeros(n, np.int8)
    best_sg = np.zeros(n, np.int8)
    shared_origin = orig.ndim == 1
    cand = _candidates(uv, rects) if rects is not None else None
    for k in range(C.shape[0]):
        idx = None if cand is None else cand[k]
        if idx is not None and idx.size == 0:
            continue
        Rk = R[k]
        dsub = dirs if idx is None else dirs[idx]
        dl = dsub @ Rk
        if shared_origin:
            ol = (orig - C[k]) @ Rk
            ol = np.broadcast_to(ol, dl.shape)
        else:
            ol = ((orig if idx is None else orig[idx]) - C[k]) @ Rk
        m = dl.shape[0]
        with np.errstate(divide="ignore", invalid="ignore"):
            inv = 1.0 / dl
            t1 = (-H[k] - ol) * inv
            t2 = (H[k] - ol) * inv
        tn = np.minimum(t1, t2)
        tf = np.maximum(t1, t2)
        tn = np.where(np.isnan(tn), -np.inf, tn)
        tf = np.where(np.isnan(tf), np.inf, tf)
        ax = np.argmax(tn, axis=1)
        t_near = tn[np.arange(m), ax]
        t_far = tf.min(axis=1)
        cur = best_t if idx is None else best_t[idx]
        hit = (t_far >= t_near) & (t_near > tmin_eps) & (t_near < cur)
        if hit.any():
            tgt = hit if idx is None else idx[hit]
            best_t[tgt] = t_near[hit]
            best_id[tgt] = k
            best_ax[tgt] = ax[hit]
            best_sg[tgt] = np.where(dl[hit, ax[hit]] > 0, -1, 1)
    return best_t, best_id, best_ax, best_sg


def _screen_rects(boxes, pos, f, r, u, pad=1e-3):
    """Conservative rectangles in (x/z, y/z) camera-plane coordinates; None when a box reaches behind."""
    out = []
    for b in boxes:
        p = b.corners() - pos[None, :]
        z = p @ f
        if (z <= 1e-3).any():
            out.append(None)
            continue
        x = (p @ r) / z
        y = (p @ u) / z
        out.append((x.min() - pad, x.max() + pad, y.min() - pad, y.max() + pad))
    return out


def _light_basis(L):
    a = np.cross(L, [0.0, 0.0, 1.0] if abs(L[2]) < 0.9 else [1.0, 0.0, 0.0])
    a /= np.linalg.norm(a)
    b = np.cross(L, a)
    return a, b


def _light_rects(boxes, a, b, pad=1e-4):
    out = []
    for bx in boxes:
        p = bx.corners()
        pa, pb = p @ a, p @ b
        out.append((pa.min() - pad, pa.max() + pad, pb.min() - pad, pb.max() + pad))
    return out


def render(
    boxes: list[Box],
    cam: Camera,
    light_dir=(0.35, -0.55, 0.76),
    key=0.78,
    amb=0.40,
    tile_offset=(0.0, 0.0),
    seed=0,
    chunk=160_000,
):
    Wd, Ht = cam.width, cam.height
    f, r, u = cam.basis()
    fp = cam.focal_px()
    C, R, H = _pack(boxes)
    L = np.asarray(light_dir, float)
    L = L / np.linalg.norm(L)
    rects = _screen_rects(boxes, cam.pos, f, r, u)
    casters = [b for b in boxes if b.cast]
    Cs, Rs, Hs = _pack(casters)
    la, lb = _light_basis(L)
    lrects = _light_rects(casters, la, lb)
    total = Wd * Ht
    rgb = np.zeros((total, 3))
    ids = np.full(total, -1, np.int32)
    nrm = np.zeros((total, 3))
    kd = (fp / max(Wd, Ht) * 2) ** 2
    for s in range(0, total, chunk):
        e = min(total, s + chunk)
        # ray directions for pixels s..e-1 (row-major), generated per chunk to bound memory
        pix = np.arange(s, e)
        cx, cy = cam.principal_point()
        xd = (pix % Wd + 0.5 - cx) / fp
        yd = (cy - pix // Wd - 0.5) / fp
        r2 = xd * xd + yd * yd
        scale = 1 + cam.k1 * r2 * kd
        xu, yu = xd * scale, yd * scale
        d = f[None, :] + xu[:, None] * r[None, :] + yu[:, None] * u[None, :]
        d /= np.linalg.norm(d, axis=1, keepdims=True)
        dz = d @ f
        uvp = np.stack([(d @ r) / dz, (d @ u) / dz], axis=1)
        t, bid, ax, sg = trace(cam.pos, d, C, R, H, uv=uvp, rects=rects)
        hitm = bid >= 0
        col = np.tile(np.array([0.9, 0.9, 0.92]) ** 2.2, (e - s, 1))
        if hitm.any():
            th, idh, axh, sgh, dh = t[hitm], bid[hitm], ax[hitm], sg[hitm], d[hitm]
            pw = cam.pos[None, :] + th[:, None] * dh
            nl = np.zeros((idh.size, 3))
            nl[np.arange(idh.size), axh] = sgh
            nw = np.einsum("nij,nj->ni", R[idh], nl)
            # shadows
            so = pw + nw * 2e-4
            uvs = np.stack([so @ la, so @ lb], axis=1)
            _, sid, _, _ = trace(
                so, np.tile(L, (idh.size, 1)), Cs, Rs, Hs, uv=uvs, rects=lrects
            )
            lit = (sid < 0).astype(float)
            ndl = np.clip(nw @ L, 0, None)
            hemi = 0.66 + 0.34 * nw[:, 2]
            alb = np.zeros((idh.size, 3))
            spec = np.zeros(idh.size)
            for k in np.unique(idh):
                m = idh == k
                b = boxes[k]
                pl = (pw[m] - b.c) @ b.R
                alb[m] = albedo(
                    b.mat, pl, pw[m], axh[m], b.h, tile_offset, seed + 31 * (k % 7)
                )
                if b.mat in SPEC:
                    ks, ex = SPEC[b.mat]
                    hv = L[None, :] - dh[m]
                    hv /= np.linalg.norm(hv, axis=1, keepdims=True)
                    spec[m] = ks * np.clip((nw[m] * hv).sum(1), 0, 1) ** ex * lit[m]
            shade = amb * hemi + key * ndl * lit
            col[hitm] = alb * shade[:, None] + spec[:, None]
            seg_ids = np.full(e - s, -1, np.int32)
            seg_ids[hitm] = idh
            ids[s:e] = seg_ids
            nn = np.zeros((e - s, 3))
            nn[hitm] = nw
            nrm[s:e] = nn
        rgb[s:e] = col
    img = rgb.reshape(Ht, Wd, 3)
    idm = ids.reshape(Ht, Wd)
    nrm = nrm.reshape(Ht, Wd, 3)
    # crevice darkening where neighbouring pixels belong to different parts with a normal or depth step
    dk = np.ones((Ht, Wd))
    for axis in (0, 1):
        a = idm
        b = np.roll(idm, -1, axis=axis)
        # per-channel dot product of neighbouring normals (same sum order as .sum(-1))
        dot = nrm[..., 0] * np.roll(nrm[..., 0], -1, axis=axis)
        dot += nrm[..., 1] * np.roll(nrm[..., 1], -1, axis=axis)
        dot += nrm[..., 2] * np.roll(nrm[..., 2], -1, axis=axis)
        diff = (a != b) & (dot < 0.98)
        diff2 = a != b
        edge = np.where(diff, 0.72, np.where(diff2, 0.84, 1.0))
        dk = np.minimum(dk, edge)
        dk = np.minimum(dk, np.roll(edge, 1, axis=axis))
    del nrm
    img *= dk[..., None]
    return img, idm


def finish(
    img: np.ndarray, rng: np.random.Generator, exposure=None, noise=0.010, blur=0.0
):
    """Linear float image -> uint8 phone-like frame."""
    from PIL import Image, ImageFilter

    Ht, Wd, _ = img.shape
    ex = exposure if exposure is not None else rng.uniform(0.92, 1.10)
    wb = rng.uniform(0.965, 1.035, size=3)
    yy, xx = np.mgrid[0:Ht, 0:Wd]
    rr = ((xx - Wd / 2) ** 2 + (yy - Ht / 2) ** 2) / ((Wd / 2) ** 2 + (Ht / 2) ** 2)
    vig = 1 - 0.18 * rr
    out = img * ex * wb[None, None, :] * vig[..., None]
    out = 1 - np.exp(-1.6 * out)  # soft shoulder
    out = out / (1 - math.exp(-1.6))
    out = np.clip(out, 0, 1) ** (1 / 2.2)
    out = (
        out + rng.normal(0, noise, out.shape) + rng.normal(0, noise * 0.6, (Ht, Wd, 1))
    )
    im = Image.fromarray((np.clip(out, 0, 1) * 255 + 0.5).astype(np.uint8))
    if blur > 0:
        im = im.filter(ImageFilter.GaussianBlur(blur))
    return im
