"""Close-up registration by plane orthophotos (closeup.py).

The card fixes the close-up camera against the plane it lies on (floor, top,
front or side). The same plane is also seen by the four wide views, whose
cameras are known in the room frame from the mat. Both are resampled onto the
plane (the wide views as a median orthophoto, the close-up around the card),
and the card centre is the in-plane shift that best correlates the two
(masked normalised cross-correlation of high-passed grey levels). Shadows,
floor and wood texture and the unit's contact lines are the same in both, so
this does not depend on the envelope being exact; the envelope only masks
what it hides.

A flat card can lie in any of four quarter turns; each is tried.
"""

from __future__ import annotations

import numpy as np
from scipy import ndimage

from . import showroom_geom as sg

NORMAL = {
    "floor": (0, 0, 1),
    "top": (0, 0, 1),
    "front": (0, -1, 0),
    "side-": (-1, 0, 0),
    "side+": (1, 0, 0),
}


def plane_of(kind, b, d=0.0):
    """(origin, e1, e2, n) of the card's plane in the room frame, moved d
    along its outward normal n. Plane coordinates (s, t) are room
    coordinates: P = o + s e1 + t e2."""
    o, e1, e2, n = _plane(kind, b)
    return o + d * n, e1, e2, n


def _plane(kind, b):
    x0, x1, y0, _y1, _z0, z1 = b
    X, Y, Z = np.eye(3)
    n = np.array(NORMAL[kind], float)
    if kind == "floor":
        return np.array([0, 0, 0.001]), X, Y, n
    if kind == "top":
        return np.array([0, 0, z1 + 0.001]), X, Y, n
    if kind == "front":
        return np.array([0, y0 - 0.001, 0]), X, Z, n
    if kind == "side-":
        return np.array([x0 - 0.001, 0, 0]), Y, Z, n
    if kind == "side+":
        return np.array([x1 + 0.001, 0, 0]), Y, Z, n
    raise ValueError(kind)


def occluded(C, P, b, shrink=0.004):
    """True where the segment camera C -> point P passes through box b."""
    lo = np.array([b[0], b[2], b[4]]) + shrink
    hi = np.array([b[1], b[3], b[5]]) - shrink
    D = P - C
    with np.errstate(divide="ignore", invalid="ignore"):
        t1 = (lo - C) / D
        t2 = (hi - C) / D
    tn = np.nanmax(np.minimum(t1, t2), -1)
    tf = np.nanmin(np.maximum(t1, t2), -1)
    return (tn < tf) & (tf > 0) & (tn < 0.999)


def highpass(img, sigma):
    a = np.where(np.isfinite(img), img, 0.0)
    m = np.isfinite(img).astype(float)
    bl = ndimage.gaussian_filter(a, sigma)
    bm = ndimage.gaussian_filter(m, sigma)
    with np.errstate(invalid="ignore", divide="ignore"):
        return img - bl / bm


def plane_points(o, e1, e2, ss, ts):
    S, T = np.meshgrid(ss, ts)
    return o + S[..., None] * e1 + T[..., None] * e2


def wide_ortho(views, plane, ss, ts, b):
    """Median orthophoto of the wide views on the plane, NaN where fewer than
    two views see it unoccluded by the envelope."""
    o, e1, e2, n = plane
    P = plane_points(o, e1, e2, ss, ts)
    out = []
    for _, g, T, K in views:
        C = sg.cam_centre(T)
        v = sg.sample(g, T, K, P)
        bad = ((C - P) @ n <= 0) | occluded(C, P, b)
        out.append(np.where(bad, np.nan, v))
    S = np.stack(out)
    m = sg.robust_mean(S, 2)
    with np.errstate(invalid="ignore"):
        spread = np.nanmax(np.abs(S - m), 0)
    m[spread > SPREAD] = np.nan  # views disagree: not on the plane
    return m


SPREAD = 12.0  # grey levels: wide views of a plane point agree to about this


def close_ortho(g, Tcc, K, A, plane, ss, ts, b=None, c=None, card=(0.13, 0.13)):
    """Close-up resampled on the card plane around the card centre: (s, t)
    are offsets along e1, e2 from the centre; A = room axes in card
    coordinates. The card itself is masked, and with b and c the points the
    envelope hides from the camera."""
    _o, e1, e2, _ = plane
    S, T = np.meshgrid(ss, ts)
    P = S[..., None] * (A @ e1) + T[..., None] * (A @ e2)
    v = sg.sample(g, Tcc, K, P)
    v[(np.abs(S) < card[0]) & (np.abs(T) < card[1])] = np.nan
    if b is not None:
        Tr = np.eye(4)
        Tr[:3, :3] = A
        Tr[:3, 3] = -A @ c
        C = sg.cam_centre(Tcc @ Tr)
        Pr = c + S[..., None] * e1 + T[..., None] * e2
        v[occluded(C, Pr, b)] = np.nan
    return v


def _fcorr(a, b, shape):
    """Full cross-correlation sum_x a[x + k - (h_b - 1)] b[x] via FFT."""
    Fa = np.fft.rfft2(a, shape)
    Fb = np.fft.rfft2(b[::-1, ::-1], shape)
    return np.fft.irfft2(Fa * Fb, shape)


def masked_ncc(I, T, min_frac=0.4):
    """Masked NCC (Padfield 2012) of template T over image I (NaN = invalid).
    Index k places T[0, 0] at I[k - (h_t - 1)] (per axis)."""
    Mi = np.isfinite(I).astype(float)
    Mt = np.isfinite(T).astype(float)
    I0 = np.where(Mi > 0, I, 0.0)
    T0 = np.where(Mt > 0, T, 0.0)
    shape = (I.shape[0] + T.shape[0] - 1, I.shape[1] + T.shape[1] - 1)
    n = _fcorr(Mi, Mt, shape)
    sI = _fcorr(I0, Mt, shape)
    sT = _fcorr(Mi, T0, shape)
    sIT = _fcorr(I0, T0, shape)
    sII = _fcorr(I0 * I0, Mt, shape)
    sTT = _fcorr(Mi, T0 * T0, shape)
    nn = np.maximum(n, 1.0)
    num = sIT - sI * sT / nn
    dI = np.maximum(sII - sI * sI / nn, 1e-9)
    dT = np.maximum(sTT - sT * sT / nn, 1e-9)
    ncc = num / np.sqrt(dI * dT)
    ncc[n < min_frac * Mt.sum()] = -1.0
    return ncc, n


def _ncc_map(W, ss_w, ts_w, C, ss_c, ts_c, res, srange, min_frac):
    ncc, _ = masked_ncc(W, C, min_frac)
    hn, wn = ncc.shape
    cs = ss_w[0] + (np.arange(wn) - (C.shape[1] - 1)) * res - ss_c[0]
    ct = ts_w[0] + (np.arange(hn) - (C.shape[0] - 1)) * res - ts_c[0]
    if srange is not None:
        (a0, a1), (b0, b1) = srange
        ncc[:, (cs < a0) | (cs > a1)] = -1.0
        ncc[(ct < b0) | (ct > b1), :] = -1.0
    return ncc, cs, ct


def top_peaks(
    W, ss_w, ts_w, C, ss_c, ts_c, res, srange=None, k=4, sep=0.06, min_frac=0.4
):
    """Up to k local NCC maxima at least sep apart: [(s, t, ncc)]."""
    ncc, cs, ct = _ncc_map(W, ss_w, ts_w, C, ss_c, ts_c, res, srange, min_frac)
    size = max(3, round(sep / res) | 1)
    mx = ndimage.maximum_filter(ncc, size=size, mode="constant", cval=-1.0)
    ys, xs = np.nonzero((ncc == mx) & (ncc > -1.0))
    o = np.argsort(-ncc[ys, xs])[:k]
    return [(float(cs[xs[i]]), float(ct[ys[i]]), float(ncc[ys[i], xs[i]])) for i in o]


def match(W, ss_w, ts_w, C, ss_c, ts_c, res, srange=None, min_frac=0.4):
    """Best placement of the close-up ortho C in the wide ortho W: returns
    (s, t, ncc), the card centre in plane coordinates, limited to srange
    ((s_lo, s_hi), (t_lo, t_hi)) if given."""
    ncc, cs, ct = _ncc_map(W, ss_w, ts_w, C, ss_c, ts_c, res, srange, min_frac)
    hn, wn = ncc.shape
    i, j = np.unravel_index(int(np.argmax(ncc)), ncc.shape)
    best = float(ncc[i, j])
    di = dj = 0.0
    if 0 < i < hn - 1 and 0 < j < wn - 1:  # sub-pixel peak
        a, m, c = ncc[i - 1, j], ncc[i, j], ncc[i + 1, j]
        di = 0.5 * (a - c) / (a - 2 * m + c) if (a - 2 * m + c) < 0 else 0.0
        a, c = ncc[i, j - 1], ncc[i, j + 1]
        dj = 0.5 * (a - c) / (a - 2 * m + c) if (a - 2 * m + c) < 0 else 0.0
    return cs[0] + (j + dj) * res, ct[0] + (i + di) * res, best


DEPTHS = np.arange(-0.04, 0.0401, 0.01)  # envelope face error (front, side)


def _stage(cl, views, b, kind, A, d, st, win, r, H, hp):
    """One local match around plane coords st (window win), with the
    envelope's occlusion masked in the close-up: (s, t, ncc)."""
    plane = plane_of(kind, b, d)
    o, e1, e2, _ = plane
    s, t = st
    sc_ = np.arange(-H, H + 1e-9, r)
    c = o + s * e1 + t * e2
    C = highpass(close_ortho(cl.g, cl.Tcc, cl.K, A, plane, sc_, sc_, b, c), hp / r)
    ss = np.arange(s - H - win, s + H + win + 1e-9, r)
    ts = np.arange(t - H - win, t + H + win + 1e-9, r)
    W = highpass(wide_ortho(views, plane, ss, ts, b), hp / r)
    return match(W, ss, ts, C, sc_, sc_, r, ((s - win, s + win), (t - win, t + win)))


def register(
    cl, views, b, tries, srange_of, H=0.45, res=(0.004, 0.0015), hp=0.03, ncand=6
):
    """Card centre by plane orthophoto matching. tries: [(kind, A)];
    srange_of(kind) -> ((s_lo, s_hi), (t_lo, t_hi)), the card centre's
    search range in plane coordinates. A card taped to a face also searches
    the face's depth (the envelope's face can be off by a few cm).

    The global search cannot mask what the unit hides in the close-up (the
    card centre is unknown), so it keeps the best few peaks; each is then
    re-matched locally with that mask and the best re-matched peak wins.
    Returns {"c", "A", "plane", "score", "depth"} (score = NCC) or None."""
    r = res[0]
    sc_ = np.arange(-H, H + 1e-9, r)
    cand = []
    for kind, A in tries:
        rng = srange_of(kind)
        (a0, a1), (b0, b1) = rng
        ss = np.arange(a0 - H, a1 + H + 1e-9, r)
        ts = np.arange(b0 - H, b1 + H + 1e-9, r)
        for d in DEPTHS if kind not in ("floor", "top") else (0.0,):
            plane = plane_of(kind, b, d)
            C = highpass(close_ortho(cl.g, cl.Tcc, cl.K, A, plane, sc_, sc_), hp / r)
            if np.isfinite(C).sum() < 500:
                continue
            W = highpass(wide_ortho(views, plane, ss, ts, b), hp / r)
            for s, t, q in top_peaks(W, ss, ts, C, sc_, sc_, r, rng, k=3):
                cand.append((q, kind, A, d, (s, t)))
    if not cand:
        return None
    cand.sort(key=lambda x: -x[0])
    best = None
    for q0, kind, A, d, st in cand[:ncand]:
        s, t, q = _stage(cl, views, b, kind, A, d, st, 0.04, r, H, hp)
        if q > -1 and (best is None or q > best[0]):
            best = (q, kind, A, d, (s, t))
    if best is None:
        return None
    q, kind, A, d, st = best
    if kind not in ("floor", "top"):  # face depth to 2.5 mm
        d0 = d
        d_step = 0.0025
        for dd in d_step * np.array((-3, -2, -1, 1, 2, 3)):
            s, t, q2 = _stage(cl, views, b, kind, A, d0 + dd, st, 0.01, r, H, hp)
            if q2 > q:
                d, st, q = d0 + dd, (s, t), q2
    s, t, q2 = _stage(cl, views, b, kind, A, d, st, 0.01, res[1], H, hp)
    if q2 > -1:
        st, q = (s, t), q2
    o, e1, e2, _ = plane_of(kind, b, d)
    c = o + st[0] * e1 + st[1] * e2
    return {
        "c": [float(v) for v in c],
        "A": A,
        "plane": kind,
        "score": float(q),
        "depth": float(d),
    }
