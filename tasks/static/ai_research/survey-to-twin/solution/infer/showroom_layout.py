"""Layout features of a showroom unit from its fitted envelope and the four
wide views (room frame of showroom_geom; box b = (x0, x1, y0, y1, z0, z1),
y0 the front).

Two kinds of evidence:

- Orthophotos: a plane of the room frame sampled from every view at 1 mm per
  pixel and combined per pixel by the median over views. Thin dark gaps
  between fronts are dark lines that run across the front ortho
  (continuous_lines); the seam of a jointed worktop is one across the top.
- Line scans: a family of 3D segments (for example horizontal lines across
  the front at each height) scored in every view by the mean image gradient
  normal to the projected segment (line_scores), then the median over views.
  A real 3D edge scores in every view at once; texture and parallax do not.

layout(fam, views_room, box, VGs) -> (labels, features). labels hold the
structure the rules need (door counts, drawer row, flap, upstand, seam,
legs or pedestal, stretchers, slats, divider); features["facts"] holds raw
measurements {NAME: [{"value", "sigma", "src", ...}]} for constants.py.
"""

from __future__ import annotations

import itertools
import warnings

import numpy as np
from scipy import ndimage

from . import showroom_box as sb
from . import showroom_geom as sg
from .emit import TRADE_DEFAULTS_MM

RES = 0.001
CAB = ("base_cabinet", "tall_cabinet", "wall_cabinet")
STRETCHER_H = 0.040  # trade default: stretcher 40 x 20 mm (SPEC section 4)
SHELF_SETBACK = 0.02  # trade default: shelf set-back 20 mm (SPEC section 4)
SLAT_T = 0.015  # trade default: slat 15 mm (SPEC section 4)
# chair stretcher thickness: the twin's trade default (emit.py), used only to
# put the scan line on the stretcher's front face
CH_STR_T = TRADE_DEFAULTS_MM["CH_STR_T"][0] / 1000


def _nanmedian(A, axis=0):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        return np.nanmedian(A, axis)


def _nanmean(A, axis=0):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        return np.nanmean(A, axis)


# ------------------------------------------------------------------ line scans


def line_scores(VG, P0, P1, step=2.0, cap=sb.CAP):
    """Per view and segment: mean |grad . n| along the projected segment
    (n its image normal). P0, P1: (N, 3). Returns (n_views, N), NaN where a
    segment is behind the camera or has fewer than 3 samples in the image."""
    P0 = np.asarray(P0, float)
    P1 = np.asarray(P1, float)
    N = len(P0)
    out = np.full((len(VG), N), np.nan)
    for k, V in enumerate(VG):
        q0, z0 = V.project(P0)
        q1, z1 = V.project(P1)
        keep = (z0 > 0.1) & (z1 > 0.1)
        d = q1 - q0
        L = np.linalg.norm(d, axis=1)
        ns = np.clip((L / step).astype(int), 3, 1000)
        ns[~keep] = 0
        idx = np.repeat(np.arange(N), ns)
        if len(idx) == 0:
            continue
        start = np.cumsum(ns) - ns
        t = (np.arange(len(idx)) - start[idx] + 0.5) / ns[idx]
        P = P0[idx] + t[:, None] * (P1[idx] - P0[idx])
        uv, zz = V.project(P)
        dn = d / np.maximum(L, 1e-9)[:, None]
        nrm = np.c_[-dn[:, 1], dn[:, 0]][idx]
        x = uv[:, 0] - 0.5
        y = uv[:, 1] - 0.5
        ok = (x > 2) & (y > 2) & (x < V.w - 3) & (y < V.h - 3) & (zz > 0.1)
        x = np.where(ok, x, 0)
        y = np.where(ok, y, 0)
        gx = ndimage.map_coordinates(V.gx, [y, x], order=1)
        gy = ndimage.map_coordinates(V.gy, [y, x], order=1)
        v = np.where(ok, np.minimum(np.abs(gx * nrm[:, 0] + gy * nrm[:, 1]), cap), 0.0)
        sv = np.bincount(idx, v, N)
        cnt = np.bincount(idx, ok.astype(float), N)
        good = cnt >= 3
        out[k, good] = sv[good] / cnt[good]
    return out


def scan(VG, P0s, P1s, need=2):
    """Median over views of line_scores; NaN where fewer than `need` views."""
    M = line_scores(VG, P0s, P1s)
    m = _nanmedian(M, 0)
    m[np.isfinite(M).sum(0) < need] = np.nan
    return m


def peaks1d(p, rel=0.0, absmin=0.0, rad=3):
    """Local maxima of p (NaN-safe) above max(rel * max, absmin), at least rad
    apart; returns [(sub-pixel index, value)] sorted by index."""
    p = np.nan_to_num(np.asarray(p, float), nan=-1e9)
    top = p.max()
    out = []
    for i in range(1, len(p) - 1):
        if (
            p[i] >= p[i - 1]
            and p[i] >= p[i + 1]
            and p[i] >= max(rel * top, absmin)
            and p[i] == p[max(0, i - rad) : i + rad + 1].max()
        ):
            a, b, c = p[i - 1], p[i], p[i + 1]
            den = a - 2 * b + c
            off = 0.5 * (a - c) / den if den < 0 else 0.0
            out.append((i + float(np.clip(off, -0.5, 0.5)), float(b)))
    return out


def _fact(facts, name, value, sigma, src, **kw):
    facts.setdefault(name, []).append(
        dict(value=float(value), sigma=float(sigma), src=src, **kw)
    )


# ------------------------------------------------------------------ orthos


def front_ortho(Vr, b, y=None, pad=0.0):
    x0, x1, y0, _y1, z0, z1 = b
    us = np.arange(x0 - pad, x1 + pad, RES)
    vs = np.arange(z1 + pad, z0 - pad, -RES)
    S = sg.ortho_stack(
        Vr,
        np.array([0.0, y0 if y is None else y, 0.0]),
        np.array([1.0, 0, 0]),
        np.array([0, 0, 1.0]),
        us,
        vs,
    )
    return us, vs, S


def _fill(p):
    p = np.asarray(p, float).copy()
    ok = np.isfinite(p)
    if ok.sum() < 2:
        return np.zeros_like(p)
    idx = np.arange(len(p))
    p[~ok] = np.interp(idx[~ok], idx[ok], p[ok])
    return p


def bright_ridges(S, w=61, z=6.0, agree=5, need=2):
    """Bright ridges across the whole plane (columns): per view the column
    mean less its w-px running mean, peaks over z robust sigmas whose both
    halves of the rows show them too; peaks of different views within agree
    px are merged. Returns [(index, n_views / n_covering, mean depth)] for
    groups seen in at least need views."""
    peaks = []
    ncov = 0
    for I in S:
        halves = []
        for A in (I[: I.shape[0] // 2], I[I.shape[0] // 2 :], I):
            p = _nanmean(A, 0)
            ok = np.isfinite(p)
            if ok.sum() < p.size * 0.7:
                break
            f = _fill(p)
            loc = f - ndimage.uniform_filter1d(f, w, mode="nearest")
            mad = 1.4826 * np.median(np.abs(loc[ok] - np.median(loc[ok]))) + 1e-6
            halves.append((loc, mad))
        if len(halves) < 3:
            continue
        ncov += 1
        loc, mad = halves[2]
        mx = (loc >= np.roll(loc, 1)) & (loc >= np.roll(loc, -1)) & (loc > z * mad)
        for j in np.flatnonzero(mx[w // 2 : -(w // 2)]) + w // 2:
            if all(
                h[0][max(j - 3, 0) : j + 4].max() > 0.5 * z * h[1] for h in halves[:2]
            ):
                # sub-pixel centre: centroid of the ridge above half its height
                lo_, hi_ = j, j
                while lo_ > 0 and loc[lo_ - 1] > 0.5 * loc[j]:
                    lo_ -= 1
                while hi_ < loc.size - 1 and loc[hi_ + 1] > 0.5 * loc[j]:
                    hi_ += 1
                wgt = loc[lo_ : hi_ + 1]
                peaks.append(
                    (
                        float(np.sum(np.arange(lo_, hi_ + 1) * wgt) / wgt.sum()),
                        float(loc[j] / mad),
                    )
                )
    out = []
    peaks.sort()
    while peaks:
        g = [p for p in peaks if abs(p[0] - peaks[0][0]) <= agree]
        peaks = [p for p in peaks if p not in g]
        if len(g) >= need:
            out.append(
                (
                    float(np.median([p[0] for p in g])),
                    len(g) / max(ncov, 1),
                    float(np.mean([p[1] for p in g])),
                )
            )
    return out


def continuous_lines(S, axis, lo=0.1, hi=0.9, nb=8, k=3, z=3.0, need=0.75, edge=15):
    """Thin dark lines that run across the whole plane: for axis=0 vertical
    lines (columns), for axis=1 horizontal lines (rows). Each view's band
    [lo, hi] of the other axis is split into nb bands; a pixel line counts in
    a band when it is a local minimum (within 1 px) of the band profile less
    its (2k+1)-px running mean, deeper than z robust sigmas. The per-view
    fraction of bands is combined by the median over views (views that do
    not cover the line are skipped). Returns [(index, fraction, depth)]."""
    fr = []
    dp = []
    for I in S:
        A = I if axis == 0 else I.T
        H, W = A.shape
        edges_ = np.linspace(int(lo * H), int(hi * H), nb + 1).astype(int)
        cnt = np.zeros(W)
        tot = np.zeros(W)
        dep = np.zeros(W)
        for a, c in itertools.pairwise(edges_):
            p = _nanmean(A[a:c], 0)
            ok = np.isfinite(p)
            if ok.sum() < W * 0.5:
                continue
            f = _fill(p)
            loc = f - ndimage.uniform_filter1d(f, 2 * k + 1, mode="nearest")
            mad = 1.4826 * np.median(np.abs(loc[ok] - np.median(loc[ok]))) + 1e-6
            mn = (loc <= np.roll(loc, 1)) & (loc <= np.roll(loc, -1)) & (loc < -z * mad)
            mn = ndimage.maximum_filter1d(mn.astype(float), 3) > 0
            cnt += mn & ok
            tot += ok
            dep += np.where(mn & ok, -loc / mad, 0)
        with np.errstate(all="ignore"):
            fr.append(np.where(tot >= nb // 2, cnt / np.maximum(tot, 1), np.nan))
            dp.append(np.where(cnt > 0, dep / np.maximum(cnt, 1), 0))
    F = np.array(fr)
    m = np.nan_to_num(_nanmedian(F, 0))
    d = _nanmean(np.array(dp), 0)
    m[np.isfinite(F).sum(0) < 2] = 0
    out = []
    W = len(m)
    i = edge
    while i < W - edge:
        if m[i] >= need:
            j = i
            while j + 1 < W - edge and m[j + 1] >= need:
                j += 1
            seg = np.arange(i, j + 1)
            c = float(np.sum(seg * m[seg]) / np.sum(m[seg]))
            out.append((c, float(m[seg].max()), float(d[seg].max())))
            i = j + 1
        else:
            i += 1
    return out


def front_gaps(Vr, b):
    """Vertical and horizontal dark gaps on the front plane: x (room) of
    vertical gaps and z of horizontal gaps, each (pos, fraction, depth)."""
    us, vs, S = front_ortho(Vr, b)
    vc = continuous_lines(S, 0, need=0.5)
    hr = continuous_lines(S, 1, need=0.5)
    return {
        "vertical": [(float(us[0] + i * RES), n, d) for i, n, d in vc],
        "horizontal": [(float(vs[0] - i * RES), n, d) for i, n, d in hr],
    }


# ------------------------------------------------------------------ cabinets


def bar_blobs(Vr, b, dy=0.032, thr=18.0):
    """Handle bars and their shadows on the front: blobs that differ from
    the front's own grey level in the median ortho on the plane dy in front
    of the doors. Returns [(xc, zc, ex, ez)] of elongated blobs, longest
    first (room metres). dy is only the plane the blobs are looked for on,
    inside the 20 to 40 mm bar window (units.BAR_PROUD); no size is read from
    it, and the stand-off itself comes from units.bar_facts."""
    us, vs, S = front_ortho(Vr, b, y=b[2] - dy)
    M = _nanmedian(np.array(S), 0)
    ok = np.isfinite(M)
    if ok.sum() < 1000:
        return []
    ref = np.median(M[ok])
    D = ndimage.gaussian_filter(np.where(ok, np.abs(M - ref), 0.0), 2.0)
    # the outer 2 cm of the front belongs to the sides and the gaps
    D[:20, :] = D[-20:, :] = 0
    D[:, :20] = D[:, -20:] = 0
    lab, _n = ndimage.label(D > thr)
    out = []
    for k, sl in enumerate(ndimage.find_objects(lab)):
        ez = (sl[0].stop - sl[0].start) * RES
        ex = (sl[1].stop - sl[1].start) * RES
        L, W = max(ex, ez), min(ex, ez)
        if 0.08 <= L <= 0.8 and W <= 0.07 and L >= 3.5 * W:
            m = lab[sl] == k + 1
            zz, xx = np.nonzero(m)
            out.append(
                (
                    float(us[sl[1].start] + xx.mean() * RES),
                    float(vs[sl[0].start] - zz.mean() * RES),
                    ex,
                    ez,
                )
            )
    out.sort(key=lambda t: -max(t[2], t[3]))
    return out


def cabinet_layout(fam, Vr, b, labels, feats, facts):
    x0, x1, _y0, _y1, z0, z1 = b
    w = x1 - x0
    xc = 0.5 * (x0 + x1)
    g = front_gaps(Vr, b)
    feats["front_gaps"] = g
    vert = [(x, n) for x, n, _ in g["vertical"] if x0 + 0.03 < x < x1 - 0.03]
    centre = [x for x, _ in vert if abs(x - xc) < 0.03]
    labels["doors_across"] = 2 if centre else 1
    zmin = z0 + (0.2 if fam != "wall_cabinet" else 0.03)
    hor = [(z, n, d) for z, n, d in g["horizontal"] if zmin < z < z1 - 0.03]
    feats["rows"] = hor

    def best_row(lo, hi):
        # the gap row runs the full width (fraction 1); bar shadows and grain
        # give partial rows: take the most complete row, then the deepest
        rows = [r for r in hor if lo <= z1 - r[0] <= hi]
        return max(rows, key=lambda r: (round(r[1], 2), r[2]))[0] if rows else None

    if fam == "base_cabinet":
        z = best_row(0.08, 0.35)
        labels["drawer"] = z is not None
        if z is not None:
            _fact(
                facts,
                "DRAWER_FRONT",
                z1 - z,
                0.0015,
                "front ortho gap row: seam (gap centre) below the top",
                z_gap=z,
                z_top=z1,
            )
    if fam == "tall_cabinet":
        z = best_row(0.25, 1.4)
        labels["stacked"] = z is not None
        if z is not None:
            _fact(
                facts,
                "TALL_UPPER",
                z1 - z,
                0.0015,
                "front ortho gap row: seam (gap centre) below the top",
                z_gap=z,
                z_top=z1,
            )
    blobs = bar_blobs(Vr, b)
    feats["bars"] = blobs
    if blobs:
        _xb, _zb, ex, ez = blobs[0]
        labels["bar_orientation"] = "horizontal" if ex > ez else "vertical"
    if fam == "wall_cabinet":
        labels["flap"] = labels.get("bar_orientation") == "horizontal"
    if fam == "tall_cabinet" and not labels.get("stacked"):
        # a full-height door: its bar is a vertical blob about a bar long at
        # hand height. The blob is too coarse for the fact (shadow and
        # parallax move it by 30 mm or more): the handle close-up measures it.
        vb = [
            t for t in blobs if t[3] > t[2] and 0.2 < t[3] < 0.34 and 0.6 < t[1] < 1.3
        ]
        feats["bar_blob_z"] = [float(t[1]) for t in vb]
    feats["width"] = w


# ------------------------------------------------------------------ worktop


def worktop_layout(Vr, VG, b, labels, feats, facts):
    x0, x1, y0, y1, _z0, z1 = b
    L = x1 - x0
    xa, xb = x0 + 0.1, x1 - 0.1
    ref = scan(VG, [(xa, y0, z1)], [(xb, y0, z1)])[0]
    zs = np.arange(z1 + 0.02, z1 + 0.25, 0.002)
    yys = np.arange(0.0, 0.05, 0.004)
    best = (0.0, None, None)
    grid = []
    for yy in yys:
        P0 = np.array([(xa, y1 - yy, z) for z in zs])
        P1 = np.array([(xb, y1 - yy, z) for z in zs])
        s = scan(VG, P0, P1)
        grid.append(s)
        j = int(np.nanargmax(np.nan_to_num(s, nan=-1)))
        if np.isfinite(s[j]) and s[j] > best[0]:
            best = (float(s[j]), float(zs[j]), float(yy))
    rat = best[0] / max(ref, 1e-6)
    feats["upstand_scan"] = {
        "ref": float(ref),
        "best": best[0],
        "z": best[1],
        "yy": best[2],
        "ratio": rat,
    }
    # a peak on the edge of the scan grid is the slab's own edge or the wall
    inner = best[1] is not None and best[1] > z1 + 0.03 and best[2] < yys[-2] - 1e-9
    labels["upstand"] = bool(rat > 0.45 and inner)
    if labels["upstand"]:
        _fact(
            facts,
            "UPSTAND_H",
            best[1] - z1,
            0.002,
            "upstand top line scan above the slab",
            z_top=best[1],
            z_slab=z1,
        )
    # seam: a dark line across the top
    us = np.arange(x0 + 0.02, x1 - 0.02, RES)
    vs = np.arange(y0 + 0.03, y1 - (0.06 if labels["upstand"] else 0.03), RES * 2)
    S = sg.ortho_stack(
        Vr, np.array([0, 0, z1]), np.array([1.0, 0, 0]), np.array([0, 1.0, 0]), us, vs
    )
    # the joint between two pieces catches the light: a bright ridge a few mm
    # wide in most views (its centre is the joint); a dark line is the fallback
    cl = bright_ridges(S)
    if not cl:
        cl = continuous_lines(S, 0, need=0.5, lo=0.05, hi=0.95)
    cl = [(float(us[0] + i * RES), n, d) for i, n, d in cl]
    cl = [t for t in cl if x0 + 0.1 < t[0] < x1 - 0.1]
    feats["seam_lines"] = cl
    labels["seam"] = bool(cl)
    if cl:
        xs = max(cl, key=lambda t: (t[1], t[2]))[0]
        _fact(
            facts,
            "SEAM_FRAC",
            (x1 - xs) / L,
            0.003 / L,
            "top ortho seam line: first piece (from the room +x end, unit -x) over the worktop length",
            from_x1=x1 - xs,
            from_x0=xs - x0,
            length=L,
            x_seam=xs,
        )


# ------------------------------------------------------------------ table


def vline_map(VG, xs, ys, za, zb):
    X, Y = np.meshgrid(xs, ys, indexing="ij")
    P0 = np.c_[X.ravel(), Y.ravel(), np.full(X.size, za)]
    P1 = np.c_[X.ravel(), Y.ravel(), np.full(X.size, zb)]
    M = line_scores(VG, P0, P1, step=3.0)
    return M.reshape(len(VG), len(xs), len(ys))


def table_layout(VG, b, labels, feats, facts):
    x0, x1, y0, y1, z0, z1 = b
    # the envelope of a table is its top slab: both faces are fitted lines
    if 0.015 < z1 - z0 < 0.1:
        _fact(
            facts,
            "TOP_T",
            z1 - z0,
            0.001,
            "table slab envelope (top and underside edges, wide views)",
        )
    st = 0.004
    xs = np.arange(x0 + 0.01, x1 - 0.01, st)
    ys = np.arange(y0 + 0.01, y1 - 0.01, st)
    M = vline_map(VG, xs, ys, 0.12, z0 - 0.08)
    E = _nanmedian(M, 0)
    E = np.nan_to_num(E)
    feats["vmap_shape"] = list(E.shape)
    xc, yc = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
    cx = np.abs(xs - xc) < 0.15
    cy = np.abs(ys - yc) < 0.15
    centre = float(E[np.ix_(cx, cy)].max()) if cx.any() and cy.any() else 0.0
    corners = []
    for sx in (xs < xc - 0.2, xs > xc + 0.2):
        for sy in (ys < yc - 0.15, ys > yc + 0.15):
            if sx.any() and sy.any():
                corners.append(float(E[np.ix_(sx, sy)].max()))
    cm = float(np.median(corners)) if corners else 0.0
    feats["leg_scores"] = {"centre": centre, "corners": corners}
    legs = cm > centre
    labels["base"] = "legs" if legs else "pedestal"
    if legs:
        vote = leg_vote(VG, b)
        feats["leg_vote"] = vote
        if vote is not None:
            ins_, s = vote["inset"], vote["section"]
            _fact(
                facts,
                "LEG",
                s,
                0.002,
                "wide-view vertical edge map: four square legs voted jointly",
            )
            _fact(
                facts,
                "LEG_INSET",
                ins_,
                0.002,
                "wide-view vertical edge map: top edge to leg outer face, four legs",
            )
            st_ = stretcher_scan(VG, b, s, ins_)
            feats["stretcher_scan"] = st_
            labels["stretchers"] = st_["present"]
            if st_["present"]:
                _fact(
                    facts,
                    "STRETCHER_Z",
                    st_["z_bottom"],
                    0.003,
                    "horizontal line scan between the legs",
                )
    else:
        i = int(np.argmax(np.where(np.outer(cx, cy), E, 0)))
        i, j = np.unravel_index(i, E.shape)
        px = E[:, max(0, j - 40) : j + 40].max(1) * cx
        pk = peaks1d(px, rel=0.4, rad=3)
        if len(pk) >= 2:
            pk = sorted(sorted(pk, key=lambda t: -t[1])[:2])
            a = np.interp(pk[0][0], np.arange(len(xs)), xs)
            c = np.interp(pk[1][0], np.arange(len(xs)), xs)
            feats["pedestal_x"] = [a, c]
            if 0.05 < c - a < 0.3:
                _fact(
                    facts,
                    "PEDESTAL_COL",
                    c - a,
                    0.004,
                    "wide-view vertical edge map at the column",
                )
        xc = (
            0.5 * sum(feats["pedestal_x"]) if "pedestal_x" in feats else 0.5 * (x0 + x1)
        )
        foot = pedestal_foot(VG, b, xc)
        feats["pedestal_foot"] = foot
        if "x" in foot:
            _fact(
                facts,
                "PEDESTAL_FOOT",
                foot["x"],
                0.003,
                "foot plate: floor-contact edges of its two side faces (wide views)",
            )
        if "y" in foot:
            _fact(
                facts,
                "PEDESTAL_FOOT",
                foot["y"],
                0.004,
                "foot plate: floor-contact edge of its front face, twice its"
                " distance from the top's centre line (wide views)",
            )
        labels["stretchers"] = False


def pedestal_foot(VG, b, xc, st=0.0005, z=0.0005, half=0.05):
    """Foot plate of a pedestal table from the lines where its faces meet the
    floor. Each face is scanned only in the views whose camera is outside it
    (the far faces are hidden, and from the other side the plate's top arris
    lines up with floor lines further out). Lines along x at height z (just
    above the floor) in front of the column find the front face; lines along y
    left and right of the column find the side faces. The plate is centred
    under the column (x) and the top (y). Returns {"x": side to side,
    "y": twice the front face's distance from the top's centre line, "edges"}.
    """
    _x0, _x1, y0, y1, _z0, _z1 = b
    yc = 0.5 * (y0 + y1)
    d = np.arange(0.06, min(0.45, yc - y0), st)
    out = {"xc": float(xc), "yc": float(yc), "edges": {}}
    faces = {
        "front": (
            np.c_[np.full(len(d), xc - half), yc - d],
            np.c_[np.full(len(d), xc + half), yc - d],
            lambda C: C[1] < yc - 0.3,
        ),
        "left": (
            np.c_[xc - d, np.full(len(d), yc - half)],
            np.c_[xc - d, np.full(len(d), yc + half)],
            lambda C: C[0] < xc - 0.3,
        ),
        "right": (
            np.c_[xc + d, np.full(len(d), yc - half)],
            np.c_[xc + d, np.full(len(d), yc + half)],
            lambda C: C[0] > xc + 0.3,
        ),
    }
    for k, (A, B, sees) in faces.items():
        vs = [V for V in VG if sees(V.C)]
        if not vs:
            continue
        zz = np.full((len(d), 1), z)
        p = scan(vs, np.c_[A, zz], np.c_[B, zz], need=min(2, len(vs)))
        if not np.isfinite(p).any():
            continue
        base = float(_nanmedian(p))
        pk = peaks1d(p, rel=0.3, rad=6)
        if pk:
            # the contact line is the strongest edge on the floor
            i, v = max(pk, key=lambda t: t[1])
            if v > 2 * base:
                out["edges"][k] = float(d[0] + i * st)
    e = out["edges"]
    if "left" in e and "right" in e:
        out["x"] = e["left"] + e["right"]
    if "front" in e:
        out["y"] = 2 * e["front"]
    return out


def _vertex(S, i):
    """Sub-cell offset of a parabola through S[i-1], S[i], S[i+1]."""
    if i <= 0 or i >= len(S) - 1:
        return 0.0
    a, c, e = S[i - 1], S[i], S[i + 1]
    den = a - 2 * c + e
    return float(np.clip(0.5 * (a - e) / den, -0.5, 0.5)) if den < 0 else 0.0


def leg_vote(VG, b, st=0.002):
    """Inset and section of four square legs set in from the top's edges.

    The vertical-line map is sampled in the four corner bands in (dx, dy), the
    distance in from the two nearest top edges. Each leg puts its vertical
    arrises at (ins or ins + s) x (ins or ins + s); one (ins, s) pair is voted
    over all sixteen arrises, so a leg face hidden in one view or a stray edge
    in one corner does not decide the section. Heights from 0.3 m up to below
    the apron keep stretchers and feet out of the map."""
    x0, x1, y0, y1, z0, _z1 = b
    d = np.arange(0.006, 0.26, st)
    n = len(d)
    if z0 - 0.08 < 0.4:
        return None
    M = vline_map(VG, np.r_[x0 + d, x1 - d], np.r_[y0 + d, y1 - d], 0.3, z0 - 0.08)
    E = np.nan_to_num(_nanmedian(M, 0))
    C = [E[:n, :n], E[:n, n:], E[n:, :n], E[n:, n:]]
    ins_i = np.arange(0, round(0.2 / st))
    sec_i = np.arange(round(0.03 / st), round(0.13 / st))
    S = np.zeros((len(ins_i), len(sec_i)))
    for a, ia in enumerate(ins_i):
        for k, ib in enumerate(sec_i):
            jb = ia + ib
            if jb < n:
                S[a, k] = sum(c[p, q] for c in C for p in (ia, jb) for q in (ia, jb))
    a, k = np.unravel_index(int(np.argmax(S)), S.shape)
    if S[a, k] <= 0:
        return None
    ins = d[0] + (ins_i[a] + _vertex(S[:, k], a)) * st
    sec = (sec_i[k] + _vertex(S[a, :], k)) * st
    return {"inset": float(ins), "section": float(sec), "score": float(S[a, k])}


def stretcher_scan(VG, b, s, ins):
    """Horizontal lines between the legs along x (front and back pairs) and
    along y (left and right pairs) at each height; the stretcher shows as a
    pair of edges well above the scan median."""
    x0, x1, y0, y1, z0, _z1 = b
    st = 0.002
    zs = np.arange(0.04, z0 - 0.1, st)
    xa, xb = x0 + ins + s, x1 - ins - s
    ya, yb = y0 + ins + s, y1 - ins - s
    lines = []
    for yv in (y0 + ins + s / 2, y1 - ins - s / 2):
        lines.append([((xa, yv, z), (xb, yv, z)) for z in zs])
    for xv in (x0 + ins + s / 2, x1 - ins - s / 2):
        lines.append([((xv, ya, z), (xv, yb, z)) for z in zs])
    profs = []
    for L in lines:
        P0 = np.array([a for a, _ in L])
        P1 = np.array([c for _, c in L])
        profs.append(scan(VG, P0, P1))
    P = np.nanmax(np.array(profs), 0)
    base = float(np.nanmedian(P))
    pk = peaks1d(P, rel=0.0, rad=4)
    pk = [(zs[0] + i * st, v) for i, v in pk]
    top2 = sorted(pk, key=lambda t: -t[1])[:2]
    # a stretcher shows both its faces' edges: two strong rows one section
    # height apart (trade default stretcher 40 x 20 mm, so 15 to 60 mm)
    zz = sorted(z for z, _ in top2)
    present = bool(
        len(top2) == 2
        and min(v for _, v in top2) > 3.0 * base
        and 0.015 <= zz[1] - zz[0] <= 0.06
    )
    out = {"present": present, "base": base, "peaks": top2}
    if present:
        # two estimates of the bottom: the low edge itself, and the top edge
        # less the section height (trade default). The shadowed low edge and
        # the lit top edge blur in opposite senses, so take their mean.
        out["z_bottom"] = float(0.5 * (zz[0] + zz[1] - STRETCHER_H))
        out["z_low_edge"] = float(zz[0])
    return out


# ------------------------------------------------------------------ bookcase


def longest_even_run(zs, tol=0.15):
    """Longest run of consecutive positions whose spacings are within tol of
    the median spacing (drops a stray edge at either end)."""
    if len(zs) < 3:
        return list(zs)
    d = np.diff(zs)
    med = float(np.median(d))
    best, cur = [zs[0]], [zs[0]]
    for i, di in enumerate(d):
        if abs(di - med) <= tol * med:
            cur.append(zs[i + 1])
        else:
            cur = [zs[i + 1]]
        if len(cur) > len(best):
            best = list(cur)
    return best


def bookcase_layout(VG, b, labels, feats, facts):
    x0, x1, y0, _y1, _z0, z1 = b
    xc = 0.5 * (x0 + x1)
    w = x1 - x0
    # vertical edges on the front plane: sides and divider fronts
    xs = np.arange(x0 - 0.02, x1 + 0.02, 0.002)
    P0 = np.c_[xs, np.full(len(xs), y0), np.full(len(xs), 0.15)]
    P1 = np.c_[xs, np.full(len(xs), y0), np.full(len(xs), z1 - 0.1)]
    pv = scan(VG, P0, P1)
    side = max(np.nanmax(pv[xs < x0 + 0.05]), np.nanmax(pv[xs > x1 - 0.05]))
    mid = np.abs(xs - xc) < 0.12 * w
    cm = float(np.nanmax(pv[mid]))
    feats["divider_scan"] = {"side": float(side), "centre": cm}
    labels["divider"] = bool(cm > 0.4 * side)
    if labels["divider"]:
        j = int(np.nanargmax(np.where(mid, pv, -1)))
        feats["divider_x"] = float(xs[j])
    # horizontal edges on the front plane: shelf front edges (top and bottom)
    xa, xb = x0 + 0.04, x1 - 0.04
    if labels["divider"]:
        xb = feats["divider_x"] - 0.03
    zs = np.arange(0.03, z1 - 0.02, 0.001)
    ys = y0 + SHELF_SETBACK
    ph = scan(
        VG,
        np.c_[np.full(len(zs), xa), np.full(len(zs), ys), zs],
        np.c_[np.full(len(zs), xb), np.full(len(zs), ys), zs],
    )
    pk = peaks1d(ph, rel=0.25, rad=6)
    pk = [(zs[0] + i * 0.001, v) for i, v in pk]
    feats["shelf_edges"] = pk
    # pair edges into boards 15-40 mm thick
    zz = [z for z, _ in pk]
    boards = []
    used = set()
    for i in range(len(zz)):
        if i in used:
            continue
        for j in range(i + 1, len(zz)):
            if j not in used and 0.015 <= zz[j] - zz[i] <= 0.04:
                boards.append((zz[i], zz[j]))
                used |= {i, j}
                break
    feats["boards"] = boards
    # one strong edge per shelf front (the edge facing the camera); weak
    # partner edges are not needed for the spacing
    cand = [(z, v) for z, v in pk if 0.15 < z < z1 - 0.1]
    vmax = max((v for _, v in cand), default=0.0)
    single = []
    for z, v in cand:
        if v >= 0.5 * vmax and (not single or z - single[-1] > 0.12):
            single.append(z)
    inner = [(z, z) for z in longest_even_run(single)]
    src = "bookcase front: one front edge per shelf, slope against index"
    labels["shelf_count"] = len(inner)
    if len(inner) >= 2:
        tops = np.array([t for _, t in inner])
        k = np.arange(len(tops))
        A = np.c_[k, np.ones(len(k))]
        coef, *_ = np.linalg.lstsq(A, tops, rcond=None)
        res = tops - A @ coef
        sig = float(
            np.sqrt(np.sum(res**2) / max(len(k) - 2, 1))
            / np.sqrt(max(np.sum((k - k.mean()) ** 2), 1))
        )
        _fact(
            facts,
            "SHELF_PITCH",
            coef[0],
            max(sig, 0.001),
            src,
            tops=[float(t) for t in tops],
            count=len(tops),
        )


# ------------------------------------------------------------------ chair


def back_rails(VG, b, back_top, yb, feats, facts, half=0.10):
    """Chair back rails from horizontal edges on the slat plane across the
    middle of the back. Between the seat and the low rail the wall shows
    through, so the lowest edge clear of the seat is the low rail's lower
    face; the strongest edge in the upper half is the top rail's lower face
    (the slats end on it)."""
    x0, x1, _y0, _y1, _z0, z1 = b
    xc = 0.5 * (x0 + x1)
    zr = np.arange(z1 + 0.02, back_top - 0.02, 0.001)
    if len(zr) < 50:
        return
    P0 = np.c_[np.full(len(zr), xc - half), np.full(len(zr), yb), zr]
    P1 = np.c_[np.full(len(zr), xc + half), np.full(len(zr), yb), zr]
    pk = [(zr[0] + i * 0.001, v) for i, v in peaks1d(scan(VG, P0, P1), rel=0.3, rad=4)]
    feats["back_hedges"] = pk
    mid = 0.5 * (z1 + back_top)
    low = [z for z, _ in pk if z1 + 0.04 <= z < mid]
    up = [(z, v) for z, v in pk if z >= mid]
    src = "chair back: horizontal edges on the slat plane (wide views)"
    if low:
        _fact(facts, "LOW_RAIL_Z", low[0] - z1, 0.003, src + ", lowest above the seat")
    if up:
        zt = max(up, key=lambda t: t[1])[0]
        _fact(
            facts,
            "BACK_RAIL_H",
            back_top - zt,
            0.003,
            src + ", strongest in the upper half",
        )


def chair_legs(VG, b, st=0.001):
    """Section of a chair's four square legs, which stand flush in the seat's
    corners. The vertical-line map is sampled in the four corner bands in
    (dx, dy), the distance in from the two nearest envelope edges, between the
    floor and just under the seat. For each section s a leg puts its arrises
    at (i or i + s) x (j or j + s) with (i, j) near the corner; each corner's
    best sum is normalised and the four corners vote on one s."""
    x0, x1, y0, y1, _z0, z1 = b
    d = np.arange(-0.015, 0.08, st)
    n = len(d)
    M = vline_map(VG, np.r_[x0 + d, x1 - d], np.r_[y0 + d, y1 - d], 0.03, z1 - 0.06)
    E = np.nan_to_num(_nanmedian(M, 0))
    C = [E[:n, :n], E[:n, n:], E[n:, :n], E[n:, n:]]
    ss = np.arange(round(0.015 / st), round(0.07 / st))
    lim = round(0.03 / st)  # outer arris within 15 mm of the envelope edge
    tot = np.zeros(len(ss))
    for c in C:
        best = np.array(
            [
                (c[: n - s, : n - s] + c[s:, : n - s] + c[: n - s, s:] + c[s:, s:])[
                    :lim, :lim
                ].max()
                for s in ss
            ]
        )
        if best.max() > 0:
            tot += best / best.max()
    k = int(np.argmax(tot))
    if tot[k] <= 0:
        return None
    return {"section": float((ss[k] + _vertex(tot, k)) * st), "votes": float(tot[k])}


def chair_stretcher_z(VG, b, leg, st=0.001):
    """Height of the underside of the cross stretcher. It runs along x between
    the side stretchers at mid-depth; the scan line sits on its front face
    (half the trade-default thickness ahead of the centre line), where the
    bottom and top arrises are the two strongest horizontal edges. A line on
    the centre line would read low, as the front arris of the underside is
    seen below it from the raised camera."""
    x0, x1, y0, y1, _z0, z1 = b
    y = 0.5 * (y0 + y1) - 0.5 * CH_STR_T
    zs = np.arange(0.03, z1 - 0.1, st)
    P0 = np.c_[np.full(len(zs), x0 + leg), np.full(len(zs), y), zs]
    P1 = np.c_[np.full(len(zs), x1 - leg), np.full(len(zs), y), zs]
    pk = peaks1d(scan(VG, P0, P1), rel=0.3, rad=4)
    if not pk:
        return None
    two = sorted(pk, key=lambda t: -t[1])[:2]
    i, _v = min(two)
    return {
        "z": float(zs[0] + i * st),
        "peaks": [(float(zs[0] + j * st), v) for j, v in two],
    }


def chair_layout(VG, b, back_top, labels, feats, facts):
    x0, x1, y0, y1, _z0, z1 = b
    _fact(facts, "SEAT_D", y1 - y0, 0.003, "chair envelope depth (wide views)")
    # slats: vertical edges on the back plane between the seat and the back top
    za, zb = z1 + 0.12, back_top - 0.12
    if zb - za > 0.05:
        st = 0.001
        xs = np.arange(x0 + 2 * st, x1 - 2 * st, st)
        # the slat plane: the depth behind the envelope back where the edge
        # peaks are strongest on average (a plane off the slats doubles them)
        best = None
        for dy in np.arange(0.01, 0.0401, 0.005):
            yb = y1 - dy
            P0 = np.c_[xs, np.full(len(xs), yb), np.full(len(xs), za)]
            P1 = np.c_[xs, np.full(len(xs), yb), np.full(len(xs), zb)]
            pk = peaks1d(scan(VG, P0, P1), rel=0.35, rad=4)
            if pk:
                m = float(np.mean([v for _, v in pk]))
                if best is None or m > best[0]:
                    best = (m, yb, [(xs[0] + i * 0.001, v) for i, v in pk])
        _m, yb, pk = best if best else (0.0, y1, [])
        feats["back_vedges"] = pk
        feats["back_plane_y"] = float(yb)
        back_rails(VG, b, back_top, yb, feats, facts)
        inner = [x for x, _ in pk if x0 + 0.045 < x < x1 - 0.045]
        widths, k = [], 0
        while k + 1 < len(inner):
            d = inner[k + 1] - inner[k]
            if 0.03 <= d <= 0.12:
                widths.append(d)
                k += 2
            else:
                k += 1
        labels["slat_count"] = len(widths)
        if widths:
            # each view sees a slat's side face too, which widens the edge
            # pair by thickness x tan(view angle); the slat thickness has no
            # direct view, so the trade default is used
            xc = 0.5 * (x0 + x1)
            tans = [abs(v.C[0] - xc) / max(abs(yb - v.C[1]), 0.3) for v in VG]
            corr = SLAT_T * float(np.mean(tans))
            _fact(
                facts,
                "SLAT_W",
                np.median(widths) - corr,
                0.003,
                "chair back: vertical edge pairs on the slat plane, less the side-face parallax"
                " (slat 15 mm trade default)",
                n=len(widths),
                raw=float(np.median(widths)),
                corr=corr,
            )
    # stretcher: horizontal lines between the legs below the seat
    zs = np.arange(0.05, z1 - 0.12, 0.002)
    leg = 0.04
    lines = [
        ((x0 + leg, yv, z), (x1 - leg, yv, z))
        for yv in (y0 + leg / 2, y1 - leg / 2, 0.5 * (y0 + y1))
        for z in zs
    ]
    lines += [
        ((xv, y0 + leg, z), (xv, y1 - leg, z))
        for xv in (x0 + leg / 2, x1 - leg / 2)
        for z in zs
    ]
    P0 = np.array([a for a, _ in lines])
    P1 = np.array([c for _, c in lines])
    s = scan(VG, P0, P1).reshape(5, len(zs))
    # An H stretcher shows on the cross line and on both side lines at one
    # height; clutter seen through the legs peaks on one line at a time. The
    # consensus is the median of those three lines, each max-filtered over
    # +-4 mm, against its own median level.
    H = ndimage.maximum_filter1d(np.nan_to_num(s[2:5]), 5, axis=1)
    C = np.median(H, 0)
    base = float(np.median(C))
    top = float(C.max())
    feats["chair_stretcher"] = {
        "base": base,
        "top": top,
        "z": float(zs[int(np.argmax(C))]),
        "line_max": [float(v) for v in np.nanmax(s, 1)],
    }
    labels["stretcher"] = bool(top > 2.5 * base)
    legs = chair_legs(VG, b)
    feats["chair_legs"] = legs
    if legs and 0.015 < legs["section"] < 0.07:
        _fact(
            facts,
            "CHAIR_LEG",
            legs["section"],
            0.002,
            "chair legs: square arris vote in the four seat corners (wide views)",
        )
        if labels["stretcher"]:
            sz = chair_stretcher_z(VG, b, legs["section"])
            feats["chair_stretcher"]["underside"] = sz
            if sz:
                _fact(
                    facts,
                    "CH_STR_Z",
                    sz["z"],
                    0.003,
                    "chair cross stretcher: lower arris of its front face (wide views,"
                    f" {CH_STR_T * 1000:.0f} mm thickness trade default)",
                )


# ------------------------------------------------------------------ entry


def layout(fam, Vr, b, VGs, extra=None):
    extra = extra or {}
    labels, feats, facts = {}, {}, {}
    VG = VGs[1]
    try:
        if fam in CAB:
            cabinet_layout(fam, Vr, b, labels, feats, facts)
        elif fam == "worktop":
            worktop_layout(Vr, VG, b, labels, feats, facts)
        elif fam == "table":
            table_layout(VG, b, labels, feats, facts)
        elif fam == "shelf_bookcase":
            bookcase_layout(VG, b, labels, feats, facts)
        elif fam == "chair":
            chair_layout(VG, b, extra.get("back_top", b[5] + 0.4), labels, feats, facts)
    except Exception as e:  # noqa: BLE001 - a failed feature must not lose the envelope
        feats["error"] = f"{type(e).__name__}: {e}"
    feats["facts"] = facts
    return labels, feats
