"""Close-up measurements for closeup.py (one folder per call, Pool-safe).

Every measurement is a difference of two edges that lie on one plane, read
from an orthophoto of the close-up on that plane. The card gives the camera
against the plane it lies on exactly; the registration (showroom_plane) only
says where the plane sits in the unit's envelope, and an error there moves
both edges together.

- Corner close-up (cabinets): the side panel facing the camera, x = x0 or
  x1. On it the door's edge is a band from the door front (y0) to the
  carcass front: DOOR_T. Below the side panel the carcass stands on the
  plinth: the panel's bottom edge is PLINTH over the floor. Under the panel
  the floor runs back to the plinth's front face; that floor line meets the
  side plane at the plinth front, whatever the panel's exact x, so its
  image line extrapolated to z = 0 gives PLINTH_SET from the carcass front.
- Corner close-up (bookcase): the front plane; the side panel's front edge is
  a band T wide at the corner.
- Corner close-up (table): the face of the top nearest the camera; the top's
  edge band is TOP_T.
- Worktop close-ups (card on the top): when the camera stands beyond one end,
  that end's plane x = x0 or x1 shows the slab's end face with the
  upstand's end face standing on it. The upstand's end face runs from the
  arris it shares with the upstand's front face back to the wall:
  UPSTAND_T. Its top and the crease line give UPSTAND_H.
- Handle and bar shots: the card is taped to the front, so the front's own
  plane is known without any registration. The door's edges are on it. The
  bar stands proud of it, so its outline is corrected for parallax with the
  stand-off the units stage measured (fused over the cabinets' front sweeps,
  closeup.bar_depth) and the trade-default section: each outline extreme is
  the projection of the bar's front or back face, whichever lies on the far
  side from the camera. With no measured stand-off the outline is used as
  imaged (no correction).
"""

from __future__ import annotations

import numpy as np
from scipy import ndimage

from . import frames, io
from . import showroom_close as sc
from . import showroom_geom as sg
from .constants import RANGES

CARD_T = frames.MAT_TOP
DEBUG = None  # dev: a dict to receive the handle-shot arrays
CARD_OUT = (
    0.13,
    0.13,
)  # half extent masked around the card centre (either card orientation)


# ------------------------------------------------------------ 1D edges


def _nan_smooth(a, sigma, axis=0):
    m = np.isfinite(a)
    a0 = np.where(m, a, 0.0)
    num = ndimage.gaussian_filter1d(a0, sigma, axis=axis)
    den = ndimage.gaussian_filter1d(m.astype(float), sigma, axis=axis)
    with np.errstate(invalid="ignore", divide="ignore"):
        out = num / den
    out[den < 0.3] = np.nan
    return out


def profile(O, axis, sel=None):
    """Colour profile of an ortho (nt, ns, 3): the median over the other axis
    (rows or columns picked by the boolean sel)."""
    if axis == 1:  # along s: median over rows
        A = O if sel is None else O[sel]
        return np.nanmedian(A, 0)
    A = O if sel is None else O[:, sel]
    return np.nanmedian(A, 1)


def edges1d(p, r, sigma=1.0):
    """Edges of a colour profile p (n, 3) sampled every r: [(pos index
    (sub-sample), magnitude, gradient vector)], strongest first."""
    q = _nan_smooth(np.asarray(p, float), sigma, 0)
    d = np.gradient(q, axis=0) / r
    g = np.sqrt(np.nansum(d * d, 1))
    g[~np.all(np.isfinite(d), 1)] = 0.0
    out = []
    for i in range(1, len(g) - 1):
        if g[i] > 0 and g[i] >= g[i - 1] and g[i] > g[i + 1]:
            a, b, c = g[i - 1], g[i], g[i + 1]
            den = a - 2 * b + c
            off = 0.5 * (a - c) / den if den < 0 else 0.0
            out.append((i + float(np.clip(off, -0.5, 0.5)), float(b), d[i]))
    out.sort(key=lambda e: -e[1])
    return out


def _sub_first(es, lo, hi, frac=0.35, gmin=0.0, toward=1):
    """First edge (going in direction toward) in [lo, hi] (indices) at least
    frac of the strongest edge there."""
    sel = [e for e in es if lo <= e[0] <= hi]
    if not sel:
        return None
    top = max(e[1] for e in sel)
    ok = [e for e in sel if e[1] >= max(frac * top, gmin)]
    return min(ok, key=lambda e: toward * e[0]) if ok else None


def _fact(facts, name, value, sigma, src):
    facts.setdefault(name, []).append(
        {"value": float(value), "sigma": float(sigma), "src": src}
    )


# ------------------------------------------------------------ orthophotos


def ortho(rgb, T, K, o, e1, e2, ss, ts):
    """(nt, ns, 3) samples of rgb on the plane o + s e1 + t e2; NaN outside."""
    S, Tt = np.meshgrid(ss, ts)
    P = o + S[..., None] * e1 + Tt[..., None] * e2
    return np.stack([sg.sample(rgb[..., k], T, K, P) for k in range(3)], -1)


# ------------------------------------------------------------ corner: side panel


def corner_side(rgb, T, K, b, fam):
    """DOOR_T, PLINTH, PLINTH_SET from the side panel facing the camera."""
    x0, x1, y0, _y1, z0, _z1 = b
    C = sg.cam_centre(T)
    if C[0] < x0 - 0.03:
        xs = x0
    elif C[0] > x1 + 0.03:
        xs = x1
    else:
        return {}, {"why": "camera in front of the unit"}
    r = 0.0005
    stand = fam != "wall_cabinet"
    zb = 0.0 if stand else z0
    ys = np.arange(y0 - 0.08, y0 + 0.30, r)
    zs = np.arange(zb, zb + 0.30, r)
    O = ortho(
        rgb,
        T,
        K,
        np.array([xs, 0.0, 0.0]),
        np.array([0.0, 1.0, 0.0]),
        np.array([0.0, 0.0, 1.0]),
        ys,
        zs,
    )
    facts, meas = {}, {"xs": float(xs)}
    if DEBUG is not None:
        DEBUG["side"] = (O, ys, zs)
    # door edge band: two edges near y0, 10-60 mm apart, median over rows above the plinth
    rows = (zs > zb + (0.11 if stand else 0.03)) & (zs < zb + 0.28)
    p = profile(O, 1, rows)
    es = edges1d(p, r)
    lo, hi = np.searchsorted(ys, [y0 - 0.06, y0 + 0.12])
    cand = [e for e in es[:12] if lo <= e[0] <= hi]
    best = None
    for i, ea in enumerate(cand):
        for eb in cand[i + 1 :]:
            a, c = sorted((ea, eb), key=lambda e: e[0])
            w = (c[0] - a[0]) * r
            if 0.010 <= w <= 0.06:
                s = min(a[1], c[1])
                if best is None or s > best[0]:
                    best = (s, a, c)
    if best is None:
        return facts, dict(meas, why="no door band")
    s, a, c = best
    gmax = cand[0][1]
    ya, yc = ys[0] + a[0] * r, ys[0] + c[0] * r
    meas.update(door_band=[float(ya), float(yc)], band_score=float(s / gmax))
    # the band's front edge is the door face, which the envelope front fits
    if s / gmax > 0.25 and abs(ya - y0) < 0.015:
        _fact(facts, "DOOR_T", yc - ya, 0.0008, "corner side band")
    if not stand:
        return facts, meas
    # plinth: the side panel's bottom edge. Just behind the front corner the
    # recess under the panel shows floor and shadow, whatever the finish: take
    # the strongest colour edge there, on both a near and a deeper strip
    lo, hi = np.searchsorted(zs, [0.03, 0.16])
    cands = []
    for a_, b_ in ((0.007, 0.05), (0.03, 0.09)):
        q = profile(O, 0, (ys > yc + a_) & (ys < yc + b_))
        ez = [e for e in edges1d(q, r) if lo <= e[0] <= hi]
        if ez:
            cands.append(ez[0])
    pl = None
    if cands:
        zc = [c[0] for c in cands]
        if len(zc) == 1 or abs(zc[0] - zc[1]) * r < 0.004:
            pl = max(cands, key=lambda e: e[1])
    if pl is None:
        return facts, dict(meas, why="no plinth edge")
    zp = zs[0] + pl[0] * r
    meas["plinth_z"] = float(zp)
    _fact(facts, "PLINTH", zp - CARD_T, 0.0012, "corner side panel bottom")
    # plinth set-back: the floor line under the carcass (dark plinth face above,
    # brighter floor below), extrapolated along the side plane to z = 0
    pts = []
    G = np.nanmean(O, -1)
    Gs = _nan_smooth(_nan_smooth(G, 1.5, 0), 1.0, 1)
    dz = np.gradient(Gs, axis=0) / r  # + where brighter going up
    ihi = int(np.searchsorted(zs, zp - 0.004))
    for j in np.where((ys > yc + 0.005) & (ys < yc + 0.29))[0]:
        col = -dz[2:ihi, j]  # dark above, bright below: negative going up
        if not np.any(np.isfinite(col)):
            continue
        col = np.where(np.isfinite(col), col, -np.inf)
        k = int(np.argmax(col))
        if col[k] < 1500.0:  # grey levels per metre: about 30 levels over 20 mm
            continue
        pts.append((ys[j], zs[2 + k], col[k]))
    if len(pts) < 30:
        return facts, dict(meas, why="no floor line", n_floor=len(pts))
    P = np.array(pts)
    line = _robust_line(P[:, 0], P[:, 1])
    if line is None:
        return facts, meas
    m, q0, inl = line  # z = m y + q0
    if m >= -0.05 or inl < 25:
        return facts, dict(meas, why="floor line slope", slope=float(m))
    yp = (0.0 - q0) / m
    meas.update(floor_line=[float(m), float(q0)], n_floor=int(inl))
    _fact(facts, "PLINTH_SET", yp - yc, 0.002, "corner floor line under the panel")
    return facts, meas


def _robust_line(y, z, iters=200, tol=0.0015, seed=0):
    """RANSAC then least squares: z = m y + q. Returns (m, q, inliers)."""
    rng = np.random.default_rng(seed)
    n = len(y)
    best = None
    for _ in range(iters):
        i, j = rng.choice(n, 2, replace=False)
        if abs(y[j] - y[i]) < 0.01:
            continue
        m = (z[j] - z[i]) / (y[j] - y[i])
        q = z[i] - m * y[i]
        inl = np.abs(z - (m * y + q)) < tol
        if best is None or inl.sum() > best.sum():
            best = inl
    if best is None or best.sum() < 10:
        return None
    m, q = np.polyfit(y[best], z[best], 1)
    return float(m), float(q), int(best.sum())


# ------------------------------------------------------------ corner: bookcase, table


def band_pair(p, r, lo, hi, wmin, wmax):
    """Strongest pair of edges in [lo, hi] (indices) wmin..wmax apart."""
    es = [e for e in edges1d(p, r) if lo <= e[0] <= hi][:12]
    if len(es) < 2:
        return None
    best = None
    for i, ea in enumerate(es):
        for eb in es[i + 1 :]:
            a, c = sorted((ea, eb), key=lambda e: e[0])
            w = (c[0] - a[0]) * r
            if wmin <= w <= wmax:
                s = min(a[1], c[1])
                if best is None or s > best[0]:
                    best = (s, a[0], c[0], s / es[0][1])
    return best


def corner_front_band(rgb, T, K, b):
    """Bookcase side panel front edge (T) on the front plane y = y0."""
    x0, x1, y0, _y1, z0, z1 = b
    C = sg.cam_centre(T)
    r = 0.0005
    near = x0 if abs(C[0] - x0) < abs(C[0] - x1) else x1
    xs = np.arange(near - 0.08, near + 0.08, r)
    zs = np.arange(z0 + 0.15, min(z1, C[2] + 1.0) - 0.05, r)
    O = ortho(
        rgb,
        T,
        K,
        np.array([0.0, y0, 0.0]),
        np.array([1.0, 0, 0]),
        np.array([0.0, 0, 1.0]),
        xs,
        zs,
    )
    p = profile(O, 1)
    lo, hi = np.searchsorted(xs, [near - 0.06, near + 0.06])
    bp = band_pair(p, r, lo, hi, 0.01, 0.05)
    if bp is None:
        return {}, {"why": "no panel band"}
    _s, ia, ic, rel = bp
    facts = {}
    if rel > 0.25:
        _fact(facts, "T", (ic - ia) * r, 0.0008, "bookcase corner panel edge")
    return facts, {
        "band": [float(xs[0] + ia * r), float(xs[0] + ic * r)],
        "band_score": float(rel),
    }


def corner_top_band(rgb, T, K, b):
    """Table top edge band (TOP_T) on the face of the top facing the camera."""
    x0, x1, y0, y1, _z0, z1 = b
    C = sg.cam_centre(T)
    faces = [
        (y0 - C[1], "y", y0, (x0, x1)),
        (C[1] - y1, "y", y1, (x0, x1)),
        (x0 - C[0], "x", x0, (y0, y1)),
        (C[0] - x1, "x", x1, (y0, y1)),
    ]
    gap, ax, v, (a0, a1) = max(faces, key=lambda f: f[0])
    if gap < 0.05:
        return {}, {"why": "camera over the top"}
    r = 0.0005
    us = np.arange(a0 + 0.03, a1 - 0.03, r)
    zs = np.arange(z1 - 0.14, z1 + 0.05, r)
    if ax == "y":
        o, e1 = np.array([0.0, v, 0.0]), np.array([1.0, 0, 0])
    else:
        o, e1 = np.array([v, 0.0, 0.0]), np.array([0.0, 1.0, 0])
    O = ortho(rgb, T, K, o, e1, np.array([0.0, 0, 1.0]), us, zs)
    p = profile(O, 0)
    lo, hi = np.searchsorted(zs, [z1 - 0.13, z1 + 0.04])
    bp = band_pair(p, r, lo, hi, 0.015, 0.10)
    if bp is None:
        return {}, {"why": "no top band"}
    _s, ia, ic, rel = bp
    za, zc = zs[0] + ia * r, zs[0] + ic * r
    # the face plane comes from the envelope and may sit off the true face: the
    # ortho is then scaled about the camera foot. The band's upper edge is the
    # top's arris at the (well measured) height z1, which gives the scale.
    k = (zc - C[2]) / (z1 - C[2]) if abs(z1 - C[2]) > 0.15 else 1.0
    facts = {}
    meas = {
        "band": [float(za), float(zc)],
        "band_score": float(rel),
        "face": f"{ax}={v:.3f}",
        "scale": float(k),
    }
    if DEBUG is not None:
        DEBUG["top"] = (O, us, zs)
    # the arris must sit at the slab top: otherwise the pair is an apron or a shadow
    if rel > 0.25 and 0.85 < k < 1.15 and abs(zc - z1) < 0.006:
        _fact(facts, "TOP_T", (zc - za) / k, 0.0015, "table corner top edge band")
    return facts, meas


def upstand_end(rgb, T, K, b):
    """UPSTAND_T and UPSTAND_H on the end face of a worktop's upstand.

    The ortho is on the end plane x = x0 or x1 (from the envelope). Both
    edges of each measurement lie on that plane; if the plane sits a little
    off the real end face the ortho is scaled about the camera by
    (plane distance) / (face distance), which is within 2% for a 1 cm
    error at the usual 0.5 m or more. Along y, in a band through the
    upstand, the strongest edge is the end face against the wall (the
    back), and the next edge in front of it is the arris with the
    upstand's front face. Up a column inside the end face, the top is the
    strongest edge above the slab and the crease the strongest near it.
    """
    x0, x1, _y0, y1, _z0, z1 = b
    C = sg.cam_centre(T)
    if C[0] > x1 + 0.1:
        xe = x1
    elif C[0] < x0 - 0.1:
        xe = x0
    else:
        return {}, {"why": "no end face in view"}
    r = 0.0005
    ys = np.arange(y1 - 0.09, y1 + 0.04, r)
    zs = np.arange(z1 - 0.06, z1 + 0.20, r)
    O = ortho(
        rgb,
        T,
        K,
        np.array([xe, 0.0, 0.0]),
        np.array([0.0, 1, 0]),
        np.array([0.0, 0, 1]),
        ys,
        zs,
    )

    def band(za, zb):
        i0, i1 = np.searchsorted(zs, [za, zb])
        return edges1d(np.nanmedian(O[i0:i1], 0), r, 1.0)

    def back_and_arris(es):
        if not es:
            return None
        back = es[0]  # strongest: wood against the wall
        front = [e for e in es[1:] if 0.004 / r <= back[0] - e[0] <= 0.05 / r]
        if not front:
            return None
        arris = max(front, key=lambda e: e[1])
        return back, arris, arris[1] / back[1]

    first = back_and_arris(band(z1 + 0.03, z1 + 0.08))
    if first is None:
        return {}, {"why": "no upstand end face"}
    back, arris, _ = first
    # column inside the end face: its top and the crease with the slab
    j0, j1 = round(arris[0]) + 3, round(back[0]) - 3
    if j1 <= j0:
        return {}, {"why": "end face too thin to read"}
    col = edges1d(np.nanmedian(O[:, j0:j1], 1), r, 1.0)
    iz1 = (z1 - zs[0]) / r
    up = [e for e in col if e[0] > iz1 + 0.04 / r]
    near = [e for e in col if abs(e[0] - iz1) < 0.02 / r]
    if not up or not near:
        return {}, {"why": "no upstand top or crease"}
    top, crease = max(up, key=lambda e: e[1]), max(near, key=lambda e: e[1])
    zc, zt = zs[0] + crease[0] * r, zs[0] + top[0] * r
    # second pass: the band between crease and top
    again = back_and_arris(band(zc + 0.01, zt - 0.01))
    if again is not None:
        back, arris, _ = again
    # the slab's own end face ends at the same back (the upstand stands flush)
    sl = band(zc - 0.03, zc - 0.005)
    slab_back = sl[0][0] if sl else np.nan
    t = (back[0] - arris[0]) * r
    meas = {
        "end": float(xe),
        "back": float(ys[0] + back[0] * r),
        "arris": float(ys[0] + arris[0] * r),
        "arris_rel": float(arris[1] / back[1]),
        "slab_back": float(ys[0] + slab_back * r) if np.isfinite(slab_back) else None,
        "crease": float(zc),
        "top": float(zt),
    }
    facts = {}
    flush_tol = 0.002
    flush = np.isfinite(slab_back) and abs(slab_back - back[0]) * r < flush_tol
    if flush and arris[1] / back[1] > 0.1 and 0.005 < t < 0.05:
        _fact(
            facts,
            "UPSTAND_T",
            t,
            0.001,
            "worktop end: upstand end face, front arris to wall",
        )
    if flush and 0.04 < zt - zc < 0.3:
        _fact(
            facts,
            "UPSTAND_H",
            zt - zc,
            0.0015,
            "worktop end: upstand end face, crease to top",
        )
    return facts, meas


# ------------------------------------------------------------ handle shots


def _unparallax(u_meas, cu, d, is_max, bar):
    """True coordinate of a bar outline extreme along one in-plane axis:
    u_meas = cu + (u - cu) d / (d - h), with h the front face (extreme on the
    far side from the camera foot cu) or the back face. bar = (stand-off,
    section) in metres; a stand-off of None leaves the outline as imaged."""
    standoff, section = bar
    if standoff is None:
        return u_meas
    hf = standoff
    hb = standoff - section
    far = (u_meas - cu) > 0 if is_max else (u_meas - cu) < 0
    h = hf if far else hb
    return cu + (u_meas - cu) * (d - h) / d


def _crossing(prof, lo, hi, level, rising):
    """Sub-sample index where prof crosses level between lo and hi."""
    for i in range(max(lo, 0), min(hi, len(prof) - 1)):
        a, c = prof[i], prof[i + 1]
        if not (np.isfinite(a) and np.isfinite(c)):
            continue
        if (rising and a < level <= c) or (not rising and a >= level > c):
            return i + (level - a) / (c - a)
    return None


def _ridge(Os, k, axis):
    """Colour distance of each pixel to both neighbours k samples away along
    axis (the smaller of the two): high on a thin object, low on an edge."""
    n = Os.shape[axis]
    lo = np.take(Os, np.clip(np.arange(n) - k, 0, n - 1), axis)
    hi = np.take(Os, np.clip(np.arange(n) + k, 0, n - 1), axis)
    dl = np.sqrt(np.sum((Os - lo) ** 2, -1))
    dh = np.sqrt(np.sum((Os - hi) ** 2, -1))
    return np.fmin(dl, dh)


RIDGE_MIN = 45.0  # colour distance of a bar to the front on both sides of it


def handle_shot(rgb, Tcc, A, K, fam, role, bar, stacked=True):
    """Bar and door-edge facts in the plane of the front the card is taped to.
    Local frame: x along the front, y into it, z up, origin at the card.
    bar = (stand-off or None, section), see _unparallax."""
    T = sc.T_room(Tcc, A, np.zeros(3))
    C = sg.cam_centre(T)
    yf = CARD_T
    d = yf - C[1]
    if d < 0.15:
        return {}, {"why": "camera behind the plane"}
    r = 0.001
    ss = np.arange(-0.75, 0.75, r)
    ts = np.arange(-0.75, 0.75, r)
    o, e1, e2 = np.array([0.0, yf, 0.0]), np.array([1.0, 0, 0]), np.array([0.0, 0, 1.0])
    O = ortho(rgb, T, K, o, e1, e2, ss, ts)
    S, Tt = np.meshgrid(ss, ts)
    card = (np.abs(S) < CARD_OUT[0]) & (np.abs(Tt) < CARD_OUT[1])
    O[card] = np.nan
    Os = np.stack(
        [_nan_smooth(_nan_smooth(O[..., k], 1.0, 0), 1.0, 1) for k in range(3)], -1
    )
    bars = []
    for vertical in (True, False):
        # smooth along the bar direction first: wood grain and noise average out
        Ob = np.stack(
            [_nan_smooth(Os[..., k], 4.0, 0 if vertical else 1) for k in range(3)], -1
        )
        R = _ridge(Ob, 22, 1 if vertical else 0)
        m = np.where(np.isfinite(R), R > RIDGE_MIN, False)
        m = ndimage.binary_opening(m, np.ones((9, 1) if vertical else (1, 9), bool))
        lab, _ = ndimage.label(m)
        for i, sl in enumerate(ndimage.find_objects(lab), 1):
            if sl is None:
                continue
            mm = lab[sl] == i
            hs = (sl[1].stop - sl[1].start) * r
            ht = (sl[0].stop - sl[0].start) * r
            L, W = (ht, hs) if vertical else (hs, ht)
            if (
                0.08 <= L <= 0.55
                and 0.006 <= W <= 0.045
                and mm.sum() * r * r > 0.5 * L * W
            ):
                bars.append((float(R[sl][mm].mean() * L), sl, vertical))
    if DEBUG is not None:
        DEBUG.update(O=O, bars=bars)
    if not bars:
        return {}, {"why": "no bar"}
    facts, meas = {}, {"bars": []}
    bars = _merge_parts(bars, r)
    bars.sort(key=lambda x: -x[0])
    for _, sl, vertical in bars[:2]:
        out = _one_bar(
            Os, ss, ts, sl, vertical, C, d, r, fam, role, facts, bar, stacked
        )
        gaps = [door_gap(rgb, T, K, out, e) for e in out.get("edge_at", [])]
        seen = []  # both arrises of one gap find the same dip: count it once
        for g in gaps:
            if "w" in g and all(abs(g["centre"] - c) > 0.003 for c in seen):
                seen.append(g["centre"])
                _fact(facts, "REV", g["w"], 0.001, f"{role} shot gap between fronts")
        if gaps:
            out["gaps"] = gaps
        meas["bars"].append(out)
    return facts, meas


def door_gap(rgb, T, K, bar, at):
    """Width of the gap between two fronts at an opening edge found beside a
    bar: a fine profile across it, in rows clear of the bar. Both fronts lie in
    the plane, so their arrises sit at true positions; the gap is a few camera
    pixels wide, so its width is the darkness deficit over its depth (the
    blur spreads the dip but keeps its area)."""
    r = 0.0002
    across = np.arange(at - 0.01, at + 0.01, r)
    o = np.array([0.0, CARD_T, 0.0])
    ex, ez = np.array([1.0, 0, 0]), np.array([0.0, 0, 1.0])
    lo, hi = bar["u"]
    if bar["vertical"]:  # gap runs up the front: rows above the bar
        rows = [np.arange(hi + 0.02, hi + 0.07, 0.001)]
        prof = [np.nanmedian(ortho(rgb, T, K, o, ex, ez, across, z), 0) for z in rows]
    else:  # gap runs along the front: columns beyond each end of the bar
        rows = [
            np.arange(lo - 0.07, lo - 0.02, 0.001),
            np.arange(hi + 0.02, hi + 0.07, 0.001),
        ]
        prof = [np.nanmedian(ortho(rgb, T, K, o, ez, ex, across, x), 0) for x in rows]
    p = np.nanmedian(np.stack(prof), 0).mean(1)
    if not np.all(np.isfinite(p)):
        return {"why": "gap off the image"}
    n = round(0.003 / r)
    bl, br = float(np.median(p[:n])), float(np.median(p[-n:]))
    noise = max(float(np.std(p[:n])), float(np.std(p[-n:])), 0.5)
    base = 0.5 * (bl + br)
    i = int(np.argmin(p[n:-n])) + n
    depth = base - float(p[i])
    meas = {"at": float(at), "depth": depth, "sides": [bl, br]}
    if depth < max(8.0, 6.0 * noise) or abs(bl - br) > 0.25 * depth:
        meas["why"] = "no dark line between two like fronts"
        return meas
    # the dip: contiguous run around the minimum below the base
    a, b = i, i
    while a > n and base - p[a - 1] > 0.1 * depth:
        a -= 1
    while b < len(p) - n - 1 and base - p[b + 1] > 0.1 * depth:
        b += 1
    w = float(np.sum(base - p[a : b + 1]) * r / depth)
    meas.update(centre=float(across[i]), w=w)
    lo, hi = (v * 1e-3 for v in RANGES["REV"])
    if not lo < w < hi:
        meas["why"] = "gap width outside the REV range"
        del meas["w"]
    return meas


def _merge_parts(bars, r, gap=14):
    """Seen obliquely a bar splits into strips (its lit face, its side face,
    its shadow): merge parallel strips side by side that share most of their
    length into one outline."""
    n = len(bars) + 1
    while len(bars) < n:  # until no strip joins another
        n = len(bars)
        bars = _merge_once(bars, r, gap)
    return bars


def _merge_once(bars, r, gap):
    bars = sorted(bars, key=lambda x: -x[0])
    out = []
    for sc_, sl, vertical in bars:
        a, c = (0, 1) if vertical else (1, 0)  # a: along, c: across
        for k, (s2, sl2, v2) in enumerate(out):
            if v2 != vertical:
                continue
            ov = min(sl[a].stop, sl2[a].stop) - max(sl[a].start, sl2[a].start)
            short = min(sl[a].stop - sl[a].start, sl2[a].stop - sl2[a].start)
            g = max(sl[c].start, sl2[c].start) - min(sl[c].stop, sl2[c].stop)
            wid = (max(sl[c].stop, sl2[c].stop) - min(sl[c].start, sl2[c].start)) * r
            if ov > 0.5 * short and g <= gap and wid <= 0.04:
                u = [None, None]
                u[a] = slice(
                    min(sl[a].start, sl2[a].start), max(sl[a].stop, sl2[a].stop)
                )
                u[c] = slice(
                    min(sl[c].start, sl2[c].start), max(sl[c].stop, sl2[c].stop)
                )
                out[k] = (s2 + sc_, tuple(u), v2)
                break
        else:
            out.append((sc_, sl, vertical))
    return out


def _side_crossing(pv, base, peak, from_hi):
    """Half-level crossing of the outermost strip of an across profile, seen
    from one side: the level is set by that strip's own peak."""
    q = pv[::-1] if from_hi else pv
    qq = np.nan_to_num(q, nan=-np.inf)
    idx = np.flatnonzero(qq > base + max(0.12 * (peak - base), 10.0))
    if not idx.size:
        return None
    i = int(idx[0])
    while i + 1 < len(q) and qq[i + 1] >= qq[i]:
        i += 1
    x = _crossing(q, 0, i + 1, 0.5 * (base + q[i]), True)
    if x is None:
        return None
    return (len(q) - 1 - x) if from_hi else x


def _one_bar(Os, ss, ts, sl, vertical, C, d, r, fam, role, facts, bar, stacked=True):
    """Outline extremes of one bar (parallax-corrected) and its nearest door edges."""
    # the front's colour around the bar, then the distance to it
    pad = 40
    big = (
        slice(max(sl[0].start - pad, 0), sl[0].stop + pad),
        slice(max(sl[1].start - pad, 0), sl[1].stop + pad),
    )
    W = Os[big]
    inner = np.zeros(W.shape[:2], bool)
    inner[
        max(sl[0].start - big[0].start - 12, 0) : sl[0].stop - big[0].start + 12,
        max(sl[1].start - big[1].start - 12, 0) : sl[1].stop - big[1].start + 12,
    ] = True
    ok = np.all(np.isfinite(W), -1) & ~inner
    if ok.sum() < 100:
        return {"why": "no front around the bar"}
    col = np.median(W[ok], 0)
    D = np.full(Os.shape[:2], np.nan)
    D[big] = np.sqrt(np.sum((W - col) ** 2, -1))
    # work in (u along the bar, v across): transpose for horizontal bars
    if vertical:
        Du, us, vs, cu, cv, slu, slv = D, ts, ss, C[2], C[0], sl[0], sl[1]
        Ou = Os
    else:
        Du, us, vs, cu, cv, slu, slv = D.T, ss, ts, C[0], C[2], sl[1], sl[0]
        Ou = np.transpose(Os, (1, 0, 2))
    u_lo, u_hi = slu.start, slu.stop
    v_lo, v_hi = slv.start, slv.stop
    L = u_hi - u_lo
    # across: median over the middle 60 % of the length
    mid = slice(u_lo + int(0.2 * L), u_hi - int(0.2 * L))
    pv = np.nanmedian(Du[mid, max(v_lo - 25, 0) : v_hi + 25], 0)
    base = np.nanmedian(np.r_[pv[:6], pv[-6:]])
    peak = np.nanmax(pv)
    lev = 0.5 * (base + peak)
    off = max(v_lo - 25, 0)
    a = _crossing(pv, 0, len(pv) // 2 + 3, lev, True)
    b = _crossing(pv, len(pv) // 2 - 3, len(pv), lev, False)
    if a is None or b is None:
        return {"why": "across outline"}
    va, vb = vs[0] + (off + a) * r, vs[0] + (off + b) * r
    # along: median over the bar's core width
    vc0, vc1 = int(off + a + 2), int(off + b - 1)
    if vc1 <= vc0:
        vc0, vc1 = int(off + a), int(off + b) + 1
    pu = np.nanmedian(Du[max(u_lo - 30, 0) : u_hi + 30, vc0:vc1], 1)
    offu = max(u_lo - 30, 0)
    base_u = np.nanmedian(np.r_[pu[:8], pu[-8:]])
    lev_u = 0.5 * (base_u + np.nanmedian(pu[30:-30]))
    ua = _crossing(pu, 0, 45, lev_u, True)
    ub = _crossing(pu, len(pu) - 45, len(pu), lev_u, False)
    if ua is None or ub is None:
        return {"why": "end outline"}
    ua_m, ub_m = us[0] + (offu + ua) * r, us[0] + (offu + ub) * r
    e_lo = _unparallax(ua_m, cu, d, False, bar)
    e_hi = _unparallax(ub_m, cu, d, True, bar)
    c_lo = _unparallax(va, cv, d, False, bar)
    c_hi = _unparallax(vb, cv, d, True, bar)
    if c_hi - c_lo > 0.04:
        return {"why": "outline too wide for a bar", "v": [float(c_lo), float(c_hi)]}
    # centre: the mid-point of the outline extremes, unless a fainter strip lies
    # beyond the strongest one on the far side (the strong strip is then the
    # cast shadow): the centre then comes from the far outline extreme, the
    # front face's far arris
    far_hi = 0.5 * (va + vb) > cv
    vc = 0.5 * (c_lo + c_hi)
    xf = _side_crossing(pv, base, peak, far_hi)
    if xf is not None and (xf - b if far_hi else a - xf) * r > 0.006:
        vf = vs[0] + (off + xf) * r
        half = 0.5 * bar[1]
        vc = _unparallax(vf, cv, d, far_hi, bar) + (-half if far_hi else half)
    out = {
        "vertical": bool(vertical),
        "u": [float(e_lo), float(e_hi)],
        "v": [float(c_lo), float(c_hi)],
        "u_meas": [float(ua_m), float(ub_m)],
        "d": float(d),
        "vc": float(vc),
        "strips": [int(v_lo), int(v_hi)],
        "far_x": xf,
        "far_hi": bool(far_hi),
    }
    blen = e_hi - e_lo
    if 0.08 < blen < 0.6:
        _fact(facts, "BAR_LEN", blen, 0.0025, f"{role} shot bar ends")
    # door edges: along u beside the bar (both sides of it, off its projected outline)
    vpx_lo, vpx_hi = int(off + a), int(off + b)
    side = np.r_[
        np.arange(vpx_lo - 45, vpx_lo - 12), np.arange(vpx_hi + 12, vpx_hi + 45)
    ]
    side = side[(side >= 0) & (side < Ou.shape[1])]
    pu_door = np.nanmedian(Ou[:, side], 1)
    eu = edges1d(pu_door, r, 1.0)
    i_hi = int(np.searchsorted(us, e_hi))
    i_lo = int(np.searchsorted(us, e_lo))
    gmin = 600.0
    top = _sub_first(eu, i_hi + 25, i_hi + 220, gmin=gmin, toward=1)
    bot = _sub_first(eu, i_lo - 220, i_lo - 25, gmin=gmin, toward=-1)
    if top is not None:
        out["edge_hi"] = float(us[0] + top[0] * r)
    if bot is not None:
        out["edge_lo"] = float(us[0] + bot[0] * r)
    # opening edge: across, beside the bar, rows off the bar's outline
    pa, pb = int(offu + ua), int(offu + ub)
    # a vertical bar's shadow falls below it (light from the ceiling): use the rows above its top
    rows = (
        np.arange(pb + 20, pb + 70)
        if vertical
        else np.r_[np.arange(pa - 70, pa - 20), np.arange(pb + 20, pb + 70)]
    )
    rows = rows[(rows >= 0) & (rows < Ou.shape[0])]
    pv_door = np.nanmedian(Ou[rows, :], 0)
    ev = edges1d(pv_door, r, 1.0)
    j = int(np.searchsorted(vs, vc))
    # the opening edge stands out of the wood grain / paint texture: well above the
    # typical local edge strength, nearest to the bar on either side
    win = [e for e in ev if 30 <= abs(e[0] - j) <= 260]
    dists = []
    if win:

        def stands_out(e):
            nb = [f[1] for f in ev if f is not e and abs(f[0] - e[0]) <= 30]
            return e[1] >= max(2.5 * float(np.median(nb)) if nb else 0.0, 3000.0)

        strong = sorted(
            (abs(vs[0] + e[0] * r - vc), vs[0] + e[0] * r) for e in win if stands_out(e)
        )
        dists = [x[0] for x in strong[:2]]
        out["edge_at"] = [float(x[1]) for x in strong[:2]]
    if dists:
        out["edge_dist"] = [float(x) for x in dists]
    if vertical:
        if dists and min(dists) < 0.16:
            _fact(
                facts, "BAR_EDGE", min(dists), 0.002, f"{role} shot bar to opening edge"
            )
        gt = out.get("edge_hi", np.nan) - e_hi
        gb = e_lo - out.get("edge_lo", np.nan)
        # a full-height tall door has its bar at a fixed height: no door-edge offsets
        tall_ok = fam == "tall_cabinet" and stacked
        if (fam == "base_cabinet" or tall_ok) and 0.03 < gt < 0.2:
            _fact(
                facts, "BAR_TOP_OFFSET", gt, 0.002, f"{role} shot door top to bar top"
            )
        if (fam == "wall_cabinet" or tall_ok) and 0.03 < gb < 0.2:
            _fact(
                facts,
                "WALL_BAR_BOTTOM",
                gb,
                0.002,
                f"{role} shot bar bottom to door bottom",
            )
    elif fam == "wall_cabinet":
        # flap: bar centre below the flap top; v is z here
        pz = np.nanmedian(
            np.transpose(Ou, (1, 0, 2))[
                :,
                int(np.searchsorted(us, e_lo + 0.03)) : int(
                    np.searchsorted(us, e_hi - 0.03)
                ),
            ],
            1,
        )
        ez = edges1d(pz, r, 1.0)
        # start above everything the bar puts on the front: the corrected
        # outline lies below the bar's image (it stands proud, seen from
        # below), and the bar's own top arris is the strongest edge there
        jt = max(int(np.searchsorted(vs, c_hi)), v_hi)
        topz = _sub_first(ez, jt + 10, jt + 200, gmin=gmin, toward=1)
        if topz is not None:
            zt = vs[0] + topz[0] * r
            out["flap_top"] = float(zt)
            g = zt - vc
            if 0.02 < g < 0.2:
                _fact(
                    facts,
                    "FLAP_BAR_OFFSET",
                    g,
                    0.002,
                    f"{role} shot flap top to bar centre",
                )
    return out


# ------------------------------------------------------------ folder driver


def _bar_height(survey, index, rel, card, u, views, m, facts, role):
    from . import closeup as cu

    full = [
        x
        for x in m.get("bars", [])
        if "u" in x and x.get("vertical") and 0.23 < x["u"][1] - x["u"][0] < 0.28
    ]
    if not full:
        return
    reg = cu.register_shot(survey, index, rel, card, "front", u, views)
    if reg is None:
        return
    m["bar_reg"] = {"c": reg["c"], "score": reg["score"]}
    bar = max(full, key=lambda x: x["u"][1] - x["u"][0])
    z = float(reg["c"][2]) + 0.5 * (bar["u"][0] + bar["u"][1])
    m["bar_z"] = z
    if 0.5 < z < 1.6:
        _fact(
            facts,
            "BAR_FIXED_Z",
            z,
            0.004,
            f"{role} shot bar centre, card placed by front registration",
        )


def measure_folder(args):
    """(survey, index, frames of the folder, folder, units.json entry,
    bar = (stand-off or None, section)) -> (folder, {rel: shot record})."""
    from . import closeup as cu

    survey, index, fr, folder, u, bar = args
    fam = u["family"]
    cards = fr.get("cards") or {}
    b = np.array(u["box"], float)
    out = {}
    views = None
    for rel, role, kind in cu.shot_plan(fam, index["units"][folder]["photos"]):
        card = cards.get(rel)
        rec = {
            "folder": folder,
            "family": fam,
            "role": role,
            "plane": kind,
            "facts": {},
        }
        out[rel] = rec
        if card is None:
            rec["why"] = "no card"
            continue
        try:
            rgb = np.asarray(io.load_rgb(survey, rel), np.float32)
            K = io.K_of(index, rel)
            Tcc = frames.as_T(card)
            if role in ("handle", "bar"):
                A = sc.local_axes(Tcc, "front")
                stacked = bool((u.get("labels") or {}).get("stacked", True))
                f, m = handle_shot(rgb, Tcc, A, K, fam, role, bar, stacked)
                rec.update(facts=f, meas=m)
                if fam == "tall_cabinet" and not stacked:
                    # a full-height door's bar sits at a fixed height: place the
                    # card in the room (front plane registration) to read it
                    if views is None:
                        views = cu.wide_views(survey, index, u)
                    _bar_height(survey, index, rel, card, u, views, m, f, role)
                continue
            if fam == "worktop":
                if not (u.get("labels") or {}).get("upstand"):
                    continue
                if views is None:
                    views = cu.wide_views(survey, index, u)
                reg = cu.register_shot(survey, index, rel, card, kind, u, views)
                if reg is None:
                    rec["why"] = "registration failed"
                    continue
                A = np.asarray(reg["A"], float)
                rec.update(
                    c=reg["c"], axes=A.tolist(), score=reg["score"], plane=reg["plane"]
                )
                T = sc.T_room(Tcc, A, np.asarray(reg["c"], float))
                f, m = upstand_end(rgb, T, K, b)
                rec.update(facts=f, meas=m)
                continue
            if role != "close":
                continue
            if fam not in (
                "base_cabinet",
                "tall_cabinet",
                "wall_cabinet",
                "shelf_bookcase",
                "table",
            ):
                continue
            if views is None:
                views = cu.wide_views(survey, index, u)
            reg = cu.register_shot(survey, index, rel, card, kind, u, views)
            if reg is None:
                rec["why"] = "registration failed"
                continue
            A = np.asarray(reg["A"], float)
            rec.update(
                c=reg["c"], axes=A.tolist(), score=reg["score"], plane=reg["plane"]
            )
            T = sc.T_room(Tcc, A, np.asarray(reg["c"], float))
            if fam == "shelf_bookcase":
                f, m = corner_front_band(rgb, T, K, b)
            elif fam == "table":
                f, m = corner_top_band(rgb, T, K, b)
            else:
                f, m = corner_side(rgb, T, K, b, fam)
            rec.update(facts=f, meas=m)
        except Exception as e:  # noqa: BLE001
            rec["why"] = f"error: {e!r}"
    return folder, out
