"""Envelope fits per family in a showroom folder's room frame.

Room frame (showroom_geom): x along the back wall, y toward the wall, z up
from the floor. A box is b = (x0, x1, y0, y1, z0, z1); y0 is the front.

Every family fits one axis-aligned box by edge alignment over the four wide
views (showroom_box.box_score), searched coarse to fine: a seed grid at
sigma 4 px, the best three refined at sigma 2 px, then 1 px. The box is
the carcass envelope for cabinets and bookcases (z0 = floor), the slab for
worktops and table tops, and the seat slab for chairs (the chair back top is
a second, one-parameter fit). The front plane of cabinets is then checked
by multi-view photo-consistency (front_sweep): bars stand proud of the
doors, so the peak nearest the edge fit is taken.

Seeds use only what units.md says about the showroom (unit centred on the
mat within about a quarter metre, front about a metre from the mat centre)
and broad family ranges; no size is assumed beyond the seed grid.
"""

from __future__ import annotations

import itertools

import numpy as np
from scipy import ndimage

from . import showroom_box as sb
from . import showroom_geom as sg

FLOOR_SKIP = {
    ("z", 0, 0),
    ("z", 1, 0),
    ("x", 0, 0),
    ("y", 0, 0),
    ("y", 1, 0),
    ("x", 1, 0),
}

# family -> (widths, heights, depth, z0s, thickness or None)
SEEDS = {
    "base_cabinet": {"w": (0.6,), "h": (0.85,), "d": 0.56, "z0": (0.0,)},
    "tall_cabinet": {"w": (0.7,), "h": (2.1, 2.3), "d": 0.58, "z0": (0.0,)},
    "shelf_bookcase": {"w": (0.9,), "h": (1.2, 1.5, 1.8), "d": 0.3, "z0": (0.0,)},
    "wall_cabinet": {"w": (0.5,), "h": (0.45, 0.75), "d": 0.35, "z0": (0.9, 1.1)},
    "worktop": {"w": (2.3, 2.8, 3.4), "h": (0.04,), "d": 0.62, "z0": (0.86,)},
    "table": {"w": (1.0, 1.25, 1.45), "h": (0.05,), "d": 0.8, "z0": (0.69,)},
    "chair": {"w": (0.5,), "h": (0.45,), "d": 0.48, "z0": (0.0,)},
}
XC = (-0.15, 0.0, 0.15)
Y0 = (0.85, 1.0)


def _skip(fam):
    return FLOOR_SKIP if SEEDS[fam]["z0"][0] == 0.0 else set()


def _free(fam):
    return [0, 1, 2, 3, 5] if SEEDS[fam]["z0"][0] == 0.0 else list(range(6))


def seeds(fam):
    s = SEEDS[fam]
    out = []
    for w in s["w"]:
        for h in s["h"]:
            for z0 in s["z0"]:
                for xc in XC:
                    for y0 in Y0:
                        out.append(
                            np.array(
                                [xc - w / 2, xc + w / 2, y0, y0 + s["d"], z0, z0 + h]
                            )
                        )
    return out


LENW = {"shelf_bookcase"}
# A top-edge run reaching this far past a side means the side is an inner gap
# (narrower than any door, wider than the run's own scatter of 1 to 2 cm).
TRAP_EXT = 0.2
RUNW = {"base_cabinet", "tall_cabinet", "wall_cabinet", "shelf_bookcase"}

# units.md: the unit is centred on the mat within about a quarter metre and its
# front is about a metre from the mat centre; the wide photos are aimed at the
# unit. A box whose centre is more than a quarter metre off the mat, or well
# off the photos' aim point, has drifted onto a neighbour, and a front outside
# the stated range is wrong: both pay a steep linear penalty (score per metre).
XC_MAX = 0.25
AIM_MAX = 0.17
Y0_RANGE = (0.78, 1.15)
PRIOR_K = 3000.0


def aim_x(VG):
    """x of the least-squares meeting point of the views' optical axes (plan)."""
    A, r = np.zeros((2, 2)), np.zeros(2)
    for V in VG:
        d = (V.T[:3, :3].T @ np.array([0, 0, 1.0]))[:2]
        d /= np.linalg.norm(d)
        P = np.eye(2) - np.outer(d, d)
        A += P
        r += P @ V.C[:2]
    return float(np.linalg.solve(A, r)[0])


def prior(p, aim=0.0):
    xc = 0.5 * (p[0] + p[1])
    e = max(0.0, abs(xc) - XC_MAX) + max(0.0, abs(xc - aim) - AIM_MAX)
    e += max(0.0, Y0_RANGE[0] - p[2]) + max(0.0, p[2] - Y0_RANGE[1])
    return PRIOR_K * e


def edge_profile(V, P0, P1, n):
    """|grad . normal| at n points along the projected 3D line P0->P1 (NaN
    where outside the image or behind the camera)."""
    P0, P1 = np.asarray(P0, float), np.asarray(P1, float)
    t = (np.arange(n) + 0.5) / n
    P = P0 + t[:, None] * (P1 - P0)
    q, z = V.project(np.array([P0, P1]))
    if np.any(z < 0.1):
        return np.full(n, np.nan)
    d = q[1] - q[0]
    d = d / max(np.linalg.norm(d), 1e-9)
    uv, zz = V.project(P)
    x, y = uv[:, 0] - 0.5, uv[:, 1] - 0.5
    ok = (x > 2) & (y > 2) & (x < V.w - 3) & (y < V.h - 3) & (zz > 0.1)
    gx = ndimage.map_coordinates(
        V.gx, [np.where(ok, y, 0), np.where(ok, x, 0)], order=1
    )
    gy = ndimage.map_coordinates(
        V.gy, [np.where(ok, y, 0), np.where(ok, x, 0)], order=1
    )
    v = np.minimum(np.abs(-gx * d[1] + gy * d[0]), sb.CAP)
    return np.where(ok, v, np.nan)


def top_run(VG, b, reach=0.45, st=0.005, rel=0.35, gap=0.03):
    """Extent along x of the unit's top edges: the run of strong edge response
    along the top front (and, seen from above, top back) edge lines that
    contains the box centre. Door and drawer gaps cut the front face but not
    its top edge, so the run ends at the unit's sides."""
    x0, x1, y0, y1, _z0, z1 = b
    xs = np.arange(x0 - reach, x1 + reach, st)
    rows = []
    for V in VG:
        for y in (y0, y1):
            if y == y1 and V.C[2] < z1:
                continue
            rows.append(edge_profile(V, (xs[0], y, z1), (xs[-1] + st, y, z1), len(xs)))
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        prof = np.nanmedian(np.array(rows), 0)
    prof = ndimage.uniform_filter1d(np.nan_to_num(prof), 3)
    inside = (xs > x0 + 0.05) & (xs < x1 - 0.05)
    if inside.sum() < 5:
        return x0, x1
    thr = rel * np.median(prof[inside])
    strong = prof > thr
    ng = round(gap / st)
    c = int(np.argmin(np.abs(xs - 0.5 * (x0 + x1))))
    lo = hi = c
    k = c
    while k > 0 and (strong[k - 1] or strong[max(0, k - ng) : k].any()):
        k -= 1
        if strong[k]:
            lo = k
    k = c
    while k < len(xs) - 1 and (strong[k + 1] or strong[k + 1 : k + 1 + ng].any()):
        k += 1
        if strong[k]:
            hi = k
    return float(xs[lo] - 0.5 * st), float(xs[hi] + 0.5 * st)


def fit_box(VGs, fam, top=3, lenw=None):
    """VGs: {sigma: [ViewGrad]} with sigmas 4, 2, 1. Returns (box, score).
    Bookcases weight each edge by its length: the open front is full of
    shelf and divider edges, and only the outer box has long ones."""
    skip, free = _skip(fam), _free(fam)
    thin = SEEDS[fam]["h"][0] < 0.1
    zspan = 0.03 if thin else 0.12
    lw = (fam in LENW) if lenw is None else lenw
    aim = aim_x(VGs[4])

    def f(VG):
        return lambda p: sb.box_score(VG, p, skip=skip, lenw=lw) - prior(p, aim)

    cand = []
    for s0 in seeds(fam):
        spans = [0.12] * 4 + [zspan, zspan]
        x, s = sb.coord_fit(
            f(VGs[4]), s0, [0.01] * 6, spans, free=free, rounds=4, fine=0.004
        )
        if x[1] - x[0] < 0.1 or x[3] - x[2] < 0.05 or x[5] - x[4] < 0.01:
            continue
        cand.append((s, x))
    cand.sort(key=lambda t: -t[0])
    picked = []
    for s, x in cand:
        if all(np.abs(x - y).max() > 0.02 for _, y in picked):
            picked.append((s, x))
        if len(picked) == top:
            break
    if fam in RUNW:
        more = []
        for _, x in picked:
            a, c = top_run(VGs[2], x)
            if abs(a - x[0]) > 0.03 or abs(c - x[1]) > 0.03:
                y = x.copy()
                y[0], y[1] = a, c
                more.append((0.0, y))
        picked += more

    def refine(x):
        x, _ = sb.coord_fit(
            f(VGs[2]), x, [0.004] * 6, [0.04] * 6, free=free, rounds=3, fine=0.002
        )
        return sb.coord_fit(
            f(VGs[1]), x, [0.002] * 6, [0.015] * 6, free=free, rounds=3, fine=0.001
        )

    done = [refine(x) for _, x in picked]
    best = max(done, key=lambda t: t[1])
    if fam == "chair":
        x, s = chair_refit(VGs, best, f, free)
        if SEAT_Z[0] <= x[5] <= SEAT_Z[1] and x[1] - x[0] <= SEAT_W_MAX:
            return x, s
        return chair_search(VGs, done, f, free)
    if fam not in RUNW:
        return best
    # A box whose top edge carries on well past one of its sides has locked
    # onto a door or column gap inside a wider unit: the inner door edges
    # score as well as the carcass sides do. The top edge of the carcass runs
    # unbroken across all its doors, so such a box is replaced by its top-edge
    # run, refined, and only boxes that end where their top edge ends compete.
    ok = []
    for x, s in done:
        a, c = top_run(VGs[2], x)
        if max(x[0] - a, c - x[1]) <= TRAP_EXT:
            ok.append((x, s))
            continue
        y = x.copy()
        y[0], y[1] = min(a, x[0]), max(c, x[1])
        y, sy = refine(y)
        a, c = top_run(VGs[2], y)
        if max(y[0] - a, c - y[1]) <= TRAP_EXT:
            ok.append((y, sy))
    return max(ok, key=lambda t: t[1]) if ok else best


SEAT_W_MAX = 0.8  # wider than any single chair seat
# Seat heights of chairs made for sitting at a table, adult or child, fall
# well inside this range; a seat box topping out outside it sits on a
# stretcher or a rail.
SEAT_Z = (0.35, 0.60)


def chair_refit(VGs, best, f, free, tol=0.02):
    """Seat box held to the chair back. The seat-box edges below the seat are
    legs and floor, easily matched by a neighbouring chair or a stand; the top
    of the back is seen against the bare wall, and its posts stand on the seat
    corners, so its top-edge run gives the seat's sides. Each side may stray
    `tol` from the run (the run's own scatter is about 1 cm); the box is then
    refitted from the run, both from the first fit's depth and from the seed
    fronts, and the best of these and the first fit (if it agrees) is kept."""
    b, _s = best
    bt, _ = chair_back_top(VGs[1], b)
    a, c = top_run(VGs[2], np.array([b[0], b[1], b[3] - 0.03, b[3], 0.0, bt]), rel=0.5)

    def g(VG):
        h = f(VG)
        return lambda p: (
            h(p)
            - PRIOR_K * (max(0.0, abs(p[0] - a) - tol) + max(0.0, abs(p[1] - c) - tol))
        )

    d = SEEDS["chair"]["d"]
    starts = [np.array([a, c, b[2], b[3], b[4], b[5]])]
    for y0 in Y0:
        x, _ = sb.coord_fit(
            g(VGs[4]),
            np.array([a, c, y0, y0 + d, 0.0, b[5]]),
            [0.01] * 6,
            [0.12] * 6,
            free=free,
            rounds=4,
            fine=0.004,
        )
        starts.append(x)
    out = []
    for x in [b] + starts:
        x, _ = sb.coord_fit(
            g(VGs[2]), x, [0.004] * 6, [0.04] * 6, free=free, rounds=3, fine=0.002
        )
        out.append(
            sb.coord_fit(
                g(VGs[1]), x, [0.002] * 6, [0.015] * 6, free=free, rounds=3, fine=0.001
            )
        )
    return max(out, key=lambda t: t[1])


def post_score(VG, p, bt, a, c):
    """Edge alignment of a chair's back on the seat box p: the two back posts,
    standing at the ends a and c of the back's top-edge run and rising from
    the seat top at the seat's back to the top of the back bt, and the back's
    top edge. The posts sit at the back's own ends, not the seat's sides, so
    a seat wider or narrower than its back is not pulled to the back."""
    _x0, _x1, _y0, y1, _z0, z1 = p
    segs = [
        ((a, y1, z1), (a, y1, bt)),
        ((c, y1, z1), (c, y1, bt)),
        ((a, y1, bt), (c, y1, bt)),
    ]
    segs = [(np.array(u, float), np.array(v, float), 1.0) for u, v in segs]
    return sum(V.segs_score(segs, V.step) for V in VG)


def chair_search(VGs, done, f, free, tol=0.02):
    """Seat box held to the chair back. The seat-box edges below the seat are
    legs and floor, easily matched by a neighbouring chair or a stand, so the
    seat box alone can settle on a stretcher or straddle two chairs. The top
    of the back is seen against the bare wall, and its posts stand on the
    seat's back corners. For each first fit, the back top above it
    (chair_back_top) and its top-edge run give the seat's sides; each side
    may stray `tol` from the run (the run's own scatter is about 1 cm). The
    box is refitted from the run, from the first fit and from the seed
    fronts, scoring the back posts and top edge with the seat box
    (post_score); that ties the seat's back and top to the back, which the
    seat-box edges alone leave loose. The fit with the best total wins, and a
    box wider than any seat (SEAT_W_MAX) or topping out outside the seat
    heights (SEAT_Z) loses."""
    d, h = SEEDS["chair"]["d"], SEEDS["chair"]["h"][0]
    out, runs = [], []
    for b, _s in done:
        bt, _ = chair_back_top(VGs[1], b)
        a, c = top_run(
            VGs[2], np.array([b[0], b[1], b[3] - 0.03, b[3], 0.0, bt]), rel=0.5
        )
        if any(
            max(abs(a - a2), abs(c - c2), abs(bt - t2)) < 0.01 for a2, c2, t2 in runs
        ):
            continue
        runs.append((a, c, bt))

        def g(VG, a=a, c=c, bt=bt, posts=True):
            h_ = f(VG)
            return lambda p: (
                h_(p)
                + (post_score(VG, p, bt, a, c) if posts else 0.0)
                - PRIOR_K
                * (
                    max(0.0, abs(p[0] - a) - tol)
                    + max(0.0, abs(p[1] - c) - tol)
                    + max(0.0, SEAT_Z[0] - p[5], p[5] - SEAT_Z[1])
                    + max(0.0, p[1] - p[0] - SEAT_W_MAX)
                )
            )

        starts = [b, np.array([a, c, b[2], b[3], b[4], b[5]])]
        for y0, z in itertools.product(Y0, sorted({b[5], h})):
            x, _ = sb.coord_fit(
                g(VGs[4]),
                np.array([a, c, y0, y0 + d, 0.0, z]),
                [0.01] * 6,
                [0.12] * 6,
                free=free,
                rounds=4,
                fine=0.004,
            )
            starts.append(x)
        for x in starts:
            x, _ = sb.coord_fit(
                g(VGs[2]), x, [0.004] * 6, [0.04] * 6, free=free, rounds=3, fine=0.002
            )
            x, s = sb.coord_fit(
                g(VGs[1], posts=False),
                x,
                [0.002] * 6,
                [0.015] * 6,
                free=free,
                rounds=3,
                fine=0.001,
            )
            out.append((x, f(VGs[1])(x), s + post_score(VGs[1], x, bt, a, c)))
    x, s, _ = max(out, key=lambda t: t[2])
    return x, s


SEAT_T = 0.025  # trade default: chair seat 25 mm (SPEC section 4)


def seat_front(VG, b, lo=0.30, hi=0.70, st=0.001):
    """Front of a chair seat, swept in y between lo and hi in front of the
    back: the seat slab's lower front edge (SEAT_T below the seat top), which
    has the shadow under the seat behind it. The top front edge has the seat
    top behind it, and the box fit's front corners fall on the legs and floor
    clutter, so both drift by 6 to 8 cm. Returns the y of the strongest
    median-over-views response, or None."""
    import warnings

    from .showroom_layout import line_scores, peaks1d

    x0, x1, _y0, y1, _z0, z1 = b
    ys = np.arange(y1 - hi, y1 - lo, st)
    z = z1 - SEAT_T
    P0 = np.c_[np.full(len(ys), x0 + 0.04), ys, np.full(len(ys), z)]
    P1 = np.c_[np.full(len(ys), x1 - 0.04), ys, np.full(len(ys), z)]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        p = np.nanmedian(line_scores(VG, P0, P1), 0)
    pk = peaks1d(p, rel=0.5, rad=5)
    if not pk:
        return None
    i, _v = max(pk, key=lambda t: t[1])
    return float(ys[0] + i * st)


def crease_profile(VG, b, ys, reach=0.40, pad=0.06):
    """Edge response of the floor line y = const, z = 0 in the strips beside
    the unit (pad to reach metres past each side, where the floor meets the
    wall or skirting between the unit and its neighbours): the median over
    views and sides of the mean response along each strip."""
    import warnings

    from .showroom_layout import line_scores

    x0, x1 = b[0], b[1]
    segs = []
    for y in ys:
        segs.append(((x0 - reach, y, 0.0), (x0 - pad, y, 0.0)))
        segs.append(((x1 + pad, y, 0.0), (x1 + reach, y, 0.0)))
    P0 = np.array([a for a, _ in segs], float)
    P1 = np.array([c for _, c in segs], float)
    M = line_scores(VG, P0, P1)
    # a strip hidden behind the unit itself says nothing: drop it where the
    # sight line to either end passes through the box
    # (the unit reaching back to each candidate plane)
    yb = np.repeat(ys, 2)
    for i, V in enumerate(VG):
        M[i] = np.where(seen(V.C, P0, b, yb) & seen(V.C, P1, b, yb), M[i], np.nan)
    M = M.reshape(len(VG), len(ys), 2)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        p = np.nanmedian(M.transpose(1, 0, 2).reshape(len(ys), -1), 1)
    return np.nan_to_num(p)


def seen(C, P, b, yb):
    """True where the segment from C to each point P misses the box b with
    its back at yb (one per point)."""
    lo = np.array([b[0], b[2], b[4]])
    hi = np.c_[np.full(len(P), b[1]), yb, np.full(len(P), b[5])]
    D = P - C
    with np.errstate(divide="ignore", invalid="ignore"):
        t0 = (lo - C) / D
        t1 = (hi - C) / D
    tn = np.nanmax(np.minimum(t0, t1), 1)
    tf = np.nanmin(np.maximum(t0, t1), 1)
    return ~((tn <= tf) & (tf > 0) & (tn < 0.999))


def back_crease(VG, b, min_depth=0.25, span=1.0, st=0.001, rel=0.5):
    """y of the floor crease behind the unit: the strongest floor line at
    least min_depth behind the box front and at most span behind it (the
    deepest local peak within rel of the strongest). The
    floor meets the skirting (or the wall) there; units.md stands base and
    tall cabinets and the bookcase with their backs to the wall, so their
    back face is this plane, and wall cabinets hang just above it. Returns
    (y, score) or (None, 0)."""
    ys = np.arange(b[2] + min_depth, b[2] + span, st)
    p = crease_profile(VG, b, ys)
    if not np.any(p > 0):
        return None, 0.0
    # Shadows, mats and neighbours' plinths draw floor lines in front of the
    # wall, never behind it: the crease is the deepest strong line.
    rad = 5
    pk = [
        i
        for i in range(len(p))
        if p[i] == p[max(0, i - rad) : i + rad + 1].max() and p[i] >= rel * p.max()
    ]
    k = max(pk)
    off = 0.0
    if 0 < k < len(p) - 1:
        a, c, d = p[k - 1], p[k], p[k + 1]
        den = a - 2 * c + d
        off = 0.5 * (a - d) / den if den < 0 else 0.0
    return float(ys[k] + off * st), float(p[k])


def ncc_views(S):
    tot, cnt = 0.0, 0
    for i in range(len(S)):
        for j in range(i + 1, len(S)):
            a, b = S[i], S[j]
            m = np.isfinite(a) & np.isfinite(b)
            if m.sum() < 200:
                continue
            x = a[m] - a[m].mean()
            y = b[m] - b[m].mean()
            d = np.sqrt((x * x).sum() * (y * y).sum())
            if d > 0:
                tot += (x * y).sum() / d
                cnt += 1
    return tot / max(cnt, 1)


def highpass(views, sigma=8.0):
    return [(r, g - ndimage.gaussian_filter(g, sigma), T, K) for r, g, T, K in views]


def front_sweep(HP, b, lo=-0.05, hi=0.05, st=0.001, res=0.003, zlo=None):
    """NCC of the front-plane orthos across views for y = y0 + dy."""
    x0, x1, y0, _y1, z0, z1 = b
    us = np.arange(x0 + 0.03, x1 - 0.03, res)
    vs = np.arange(z1 - 0.03, (z0 + 0.08) if zlo is None else zlo, -res)
    dys = np.arange(lo, hi + 1e-9, st)
    sc = []
    for dy in dys:
        S = sg.ortho_stack(
            HP,
            np.array([0, y0 + dy, 0.0]),
            np.array([1.0, 0, 0]),
            np.array([0, 0, 1.0]),
            us,
            vs,
        )
        sc.append(ncc_views(S))
    return dys, np.array(sc)


def sweep_peaks(dys, sc, rel=0.3, rad=4):
    j = int(np.argmax(sc))
    pk = [
        k
        for k in range(1, len(sc) - 1)
        if sc[k] >= sc[k - 1] and sc[k] >= sc[k + 1] and sc[k] > rel * sc[j]
    ]
    pk = [k for k in pk if sc[k] == sc[max(0, k - rad) : k + rad + 1].max()]
    out = []
    for k in pk:
        a, b_, c = sc[k - 1], sc[k], sc[k + 1]
        den = a - 2 * b_ + c
        off = 0.5 * (a - c) / den if den < 0 else 0.0
        out.append((float(dys[k] + off * (dys[1] - dys[0])), float(sc[k])))
    return out


def chair_back_top(VG, seat):
    """Top of the chair back: the highest z where a horizontal line across the
    seat width at the back aligns, scanned from the seat up to 0.7 m above it."""
    x0, x1, _y0, y1, _z0, z1 = seat
    zs = np.arange(z1 + 0.2, z1 + 0.7, 0.002)
    sc = []
    for z in zs:
        segs = [
            ((x0 + 0.01, y1, z), (x1 - 0.01, y1, z), 1.0),
            ((x0 + 0.01, y1 - 0.03, z), (x1 - 0.01, y1 - 0.03, z), 1.0),
        ]
        sc.append(
            sum(
                V.segs_score(
                    [(np.array(a, float), np.array(b, float), w) for a, b, w in segs],
                    V.step,
                )
                for V in VG
            )
        )
    sc = np.array(sc)
    sm = ndimage.uniform_filter1d(sc, 3)
    thr = 0.5 * sm.max()
    # the back top is the highest strong line: above it there is only wall
    ks = np.where(sm > thr)[0]
    k = ks[-1]
    while k + 1 < len(sm) and sm[k + 1] >= sm[k]:
        k += 1
    while k - 1 >= 0 and sm[k - 1] > sm[k]:
        k -= 1
    return float(zs[k]), sc


def front_outline(VG, b, lo=-0.06, hi=0.04, st=0.001):
    """Front-plane sweep on the outline of the fronts: the top edge and the two
    side edges of the front face at y = y0 + dy, scored in every view (median
    over views of the mean edge response). Doors and drawer fronts span the
    unit, so their outline scores at the door plane; a bar has no edge on the
    outline. Returns (dys, score)."""
    import warnings

    from .showroom_layout import line_scores

    x0, x1, y0, _y1, z0, z1 = b
    dys = np.arange(lo, hi + 1e-9, st)
    za = z0 + (0.12 if z0 < 0.05 else 0.03)
    segs = []
    for dy in dys:
        y = y0 + dy
        segs += [
            ((x0 + 0.03, y, z1), (x1 - 0.03, y, z1)),
            ((x0, y, za), (x0, y, z1 - 0.03)),
            ((x1, y, za), (x1, y, z1 - 0.03)),
        ]
    P0 = np.array([a for a, _ in segs])
    P1 = np.array([c for _, c in segs])
    M = line_scores(VG, P0, P1).reshape(len(VG), len(dys), 3)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        s = np.nanmedian(np.nanmean(M, 2), 0)
    return dys, np.nan_to_num(s)


PAIR_GAP = (0.015, 0.045)  # spacing of a side panel's two front edges
SIDE_MOVE = 0.01  # move a side only when the panel pair disagrees by more


def panel_pairs(VG, b, reach=0.09, st=0.001):
    """Bookcase sides from the front edges of the side panels. Each side
    panel shows two vertical edges on the front plane, its outer and inner
    faces one panel thickness apart; the outer one is the carcass side. The
    edge fit can lock on the inner face or on a neighbour's edge, which only
    some views see; the median over views keeps the panel pair only. Returns
    ({0: x0, 1: x1} outer edges found, detail)."""
    import warnings

    from .showroom_layout import line_scores, peaks1d

    x0, x1, y0, _y1, z0, z1 = b
    out, info = {}, {}
    for k, xc in ((0, x0), (1, x1)):
        xs = np.arange(xc - reach, xc + reach + 1e-9, st)
        P0 = np.c_[xs, np.full(len(xs), y0), np.full(len(xs), z0 + 0.15)]
        P1 = np.c_[xs, np.full(len(xs), y0), np.full(len(xs), z1 - 0.08)]
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            p = np.nanmedian(line_scores(VG, P0, P1), 0)
        pk = [(xs[0] + i * st, v) for i, v in peaks1d(p, rel=0.15, rad=4)]
        best = None
        for (xa, va), (xb, vb) in itertools.combinations(pk, 2):
            if PAIR_GAP[0] <= xb - xa <= PAIR_GAP[1]:
                s = min(va, vb)
                if best is None or s > best[0]:
                    best = (s, xa if k == 0 else xb, xb - xa)
        info[k] = {"peaks": [[round(float(x), 4), round(float(v), 1)] for x, v in pk]}
        if best is not None:
            out[k] = float(best[1])
            info[k].update(outer=round(float(best[1]), 4), gap=round(float(best[2]), 4))
    return out, info


def side_top(VG, xs_out, b, lo=-0.10, hi=0.08, st=0.002, half=0.006):
    """Carcass top from where the outer side edges end. The wide views look
    up at a tall bookcase from below its top, so the front edge of the top
    panel that the edge fit takes as z1 can be its underside; the outer edges
    of the side panels run on up to the real top. Short vertical segments
    (2 * half long) on the outer side edges are scored along z in each view;
    in the views that see an edge clearly (plateau below z1), the edge ends
    where the response drops to half the plateau. Returns (z or None, detail)."""
    from .showroom_layout import line_scores

    y0, z1 = b[2], b[5]
    zs = np.arange(z1 + lo, z1 + hi + 1e-9, st)
    i0 = int(np.searchsorted(zs, z1 - 0.03))
    lines = []
    for x in xs_out:
        P0 = np.c_[np.full(len(zs), x), np.full(len(zs), y0), zs - half]
        P1 = np.c_[np.full(len(zs), x), np.full(len(zs), y0), zs + half]
        M = np.nan_to_num(line_scores(VG, P0, P1))
        lines.append((x, M, np.median(M[:, :i0], 1)))
    top = max(float(pl.max()) for _, _, pl in lines)
    ends, info = [], []
    for x, M, pl in lines:
        for k in range(len(M)):
            if pl[k] < 0.5 * top or pl[k] <= 0:
                continue
            r = M[k] / pl[k]
            i = i0
            while i < len(zs) and r[i] >= 0.5:
                i += 1
            if i >= len(zs) or i == i0:
                continue
            z = zs[i - 1] + st * (r[i - 1] - 0.5) / max(r[i - 1] - r[i], 1e-9)
            ends.append(float(z))
            info.append(
                [round(float(x), 4), k, round(float(pl[k]), 1), round(float(z), 4)]
            )
    if not ends:
        return None, info
    return float(np.median(ends)), info


def bookcase_panels(VG, b):
    """Refine a bookcase envelope from its panel edges: the sides from the
    panel pairs (panel_pairs), then the top from where the outer side edges
    end (side_top) when that lies above the fitted top by 10 mm up to a
    panel-pair spacing (the top panel seen from below). Returns (b, detail)."""
    b = np.array(b, float)
    outer, pinfo = panel_pairs(VG, b)
    detail = {"pairs": pinfo, "edge_x": [float(b[0]), float(b[1])]}
    for k in (0, 1):
        if k in outer and abs(outer[k] - b[k]) > SIDE_MOVE:
            b[k] = outer[k]
    xs = [outer.get(k, b[k]) for k in (0, 1)]
    zt, tinfo = side_top(VG, xs, b)
    detail.update(edge_z1=float(b[5]), side_top=zt, ends=tinfo)
    if zt is not None and 0.01 <= zt - b[5] <= PAIR_GAP[1]:
        b[5] = zt
    return b, detail
