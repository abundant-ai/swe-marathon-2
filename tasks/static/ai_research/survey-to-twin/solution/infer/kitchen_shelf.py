"""Kitchen bookcase: a tall open-front box standing on the floor against a wall.

Search: vertical planes parallel to the room axes are swept across the room
in a band between the base-unit tops and the wall-unit bottoms. A real
surface brings its texture into focus at one offset over a run of columns.
A plain painted box has little texture of its own, so the longest ridges
outside the fitted runs, table and chairs are re-ranked by the two
continuous side edges a free-standing box shows. Then the outer side-panel
edges and the front plane are fitted to image edges, the top is where the
side edges stop, and the depth is the distance to the wall line on the
floor beside the box (a side-panel back edge if no wall line shows).
"""

from __future__ import annotations

import math

import numpy as np
from scipy import ndimage

from . import kitchen_geom as kg
from . import kitchen_runs as kr
from . import kitchen_seats as ks


def _plane(n, off, lat0, lat1, z0, z1):
    u = np.array([-n[1], n[0]])
    o = off * n
    return {
        "o": [o[0], o[1], 0.0],
        "u": [u[0], u[1], 0.0],
        "v": [0.0, 0.0, 1.0],
        "extent": (lat0, lat1, z0, z1),
    }


def _ortho(views, n, off, lat0, lat1, z0, z1, s, boxes=()):
    med, mad, _ = kg.robust_spread(
        kg.plane_stack(_plane(n, off, lat0, lat1, z0, z1), views, s, boxes)
    )
    lv = lat0 + (np.arange(med.shape[1]) + 0.5) * s
    zv = z1 - (np.arange(med.shape[0]) + 0.5) * s
    return med, mad, lv, zv


def _colfocus(med):
    fill = float(np.nanmedian(med)) if np.isfinite(med).any() else 0.0
    g = ndimage.gaussian_gradient_magnitude(np.nan_to_num(med, nan=fill), 1.0) ** 2
    ok = np.isfinite(med)
    g[~ok] = 0
    cnt = ok.sum(0)
    return np.where(cnt > 0.5 * med.shape[0], g.sum(0) / np.maximum(cnt, 1), 0.0)


def search(
    views,
    yaw,
    ext,
    exclude,
    band=(1.0, 1.4),
    step=0.03,
    s=0.01,
    log=None,
    all_ridges=False,
    tol=3,
    camc=None,
    min_behind=1.5,
):
    """Best focus ridge over the two plane families: (n, offset, lateral lo, hi, score).

    With all_ridges, every ridge at least 0.4 m long, best first."""
    x0, x1, y0, y1 = ext
    corners = np.array([[x0, y0], [x0, y1], [x1, y0], [x1, y1]])
    found = []
    for n in kr.axes(yaw):
        u = np.array([-n[1], n[0]])
        on, ou = corners @ n, corners @ u
        offs = np.arange(on.min(), on.max(), step)
        F = []
        for off in offs:
            med, _, lv, _ = _ortho(
                views, n, off, ou.min(), ou.max(), band[0], band[1], s
            )
            F.append(_colfocus(med))
        F = np.array(F)
        O, L = np.meshgrid(offs, lv, indexing="ij")
        X, Y = O * n[0] + L * u[0], O * n[1] + L * u[1]
        bad = (
            ks.in_boxes(X, Y, exclude, 0.1) | (X < x0) | (X > x1) | (Y < y0) | (Y > y1)
        )
        cov = F > 0  # the plane is seen by enough views in this column
        F[bad] = 0
        # column-wise sharpness against the covered planes of the same column
        colmed = np.nanmedian(np.where(cov, F, np.nan), 0, keepdims=True)
        floor = 0.2 * float(np.median(F[F > 0])) if (F > 0).any() else 1.0
        sharp = F / np.maximum(np.nan_to_num(colmed, nan=floor), floor)
        # every local focus maximum along the column counts, not only the strongest one:
        # an object nearer the cameras must not hide one behind it
        peak = (sharp == ndimage.maximum_filter1d(sharp, 2 * tol + 1, axis=0)) & (
            sharp > 1.8
        )
        peak &= cov.sum(0, keepdims=True) >= 10
        # which side the cameras are on, per offset
        cam_side = (
            np.sign(float(camc @ n) - offs) if camc is not None else np.ones(len(offs))
        )
        nb = [round(d / step) for d in (0.12, 0.5)]
        for k in range(len(offs)):
            # an open front focuses broadly (front edges, shelf lips, back panel): group +-tol
            win = slice(max(0, k - tol), k + tol + 1)
            col = peak[win].any(0)
            col = ndimage.binary_closing(col, iterations=3)
            lab, nl = ndimage.label(col)
            for i in range(1, nl + 1):
                idx = np.flatnonzero(lab == i)
                length = (idx[-1] - idx[0] + 1) * s
                if length < 0.4:
                    continue
                front = float(np.mean(sharp[win][:, idx].max(0)))
                # a box against a wall has its back panel (or the wall) in focus behind
                # the front; a wall has nothing behind it
                js = k - cam_side[k] * np.arange(nb[0], nb[1] + 1)
                js = js[(js >= 0) & (js < len(offs))].astype(int)
                behind = float(np.mean(sharp[js][:, idx].max(0))) if len(js) else 0.0
                score = length * front
                o_r = float(np.median(offs[win][np.argmax(sharp[win][:, idx], 0)]))
                found.append(
                    (n, o_r, float(lv[idx[0]]), float(lv[idx[-1]]), score, behind)
                )
    found.sort(key=lambda q: -q[4])
    if log:
        for q in found[:6]:
            log(
                f"  ridge: normal {np.round(q[0], 3).tolist()} offset {q[1]:+.3f} "
                f"lateral {q[2]:+.3f}..{q[3]:+.3f} score {q[4]:.1f} behind {q[5]:.2f}"
            )
    found = [q[:5] for q in found if q[5] >= min_behind]
    if log and found:
        q = found[0]
        log(
            f"  bookcase ridge: normal {np.round(q[0], 3).tolist()} offset {q[1]:+.3f} "
            f"lateral {q[2]:+.3f}..{q[3]:+.3f} score {q[4]:.1f}"
        )
    return found if all_ridges else (found[0] if found else None)


def _strongest(coord, prof, lo, hi):
    ok = (coord >= min(lo, hi)) & (coord <= max(lo, hi))
    p = np.where(ok, np.nan_to_num(prof, nan=-1), -1)
    k = int(np.argmax(p))
    return float(coord[0] + kr.subpix_peak(p, k) * (coord[1] - coord[0])), float(p[k])


def side_edges(views, ridge, s=0.005, win=0.15, z=(0.2, 1.0), cz=(0.15, 1.2), k=4.0):
    """The two front side edges of a ridge: continuous vertical lines near its ends.

    For each end, the column (within +-win) with the largest signed-median horizontal
    derivative over the rows in z, and the fraction of rows in cz where that column
    (+-1 px) carries an edge k times the row's median. A free-standing box shows both
    side edges from the plinth up; a focus artefact or a wall texture does not.
    Returns (score, [lateral lo, lateral hi])."""
    n = np.asarray(ridge[0], float)
    off, l0, l1 = ridge[1], ridge[2], ridge[3]
    med, _mad, lv, zv = _ortho(
        views, n, off, l0 - win - 0.05, l1 + win + 0.05, 0.0, 2.4, s
    )
    D = kr.row_edges(med, axis=1)
    A = np.abs(D)
    R = A / np.maximum(kr.nanmed(A, 1)[:, None], 1e-3)
    band = (zv > z[0]) & (zv < z[1])
    rows = (zv > cz[0]) & (zv < cz[1])
    score, lat = np.inf, []
    for lc in (l0, l1):
        w = np.flatnonzero(np.abs(lv - lc) <= win)
        prof = np.nan_to_num(np.abs(kr.nanmed(D[band][:, w], 0)), nan=-1.0)
        c = int(w[int(np.argmax(prof))])
        Rc = np.nan_to_num(R[rows, max(0, c - 1) : c + 2], nan=0.0).max(1)
        score = min(score, float(prof.max()) * float(np.mean(Rc > k)))
        lat.append(float(lv[c]))
    return score, lat


def pick(views, ridges, top=60, log=None):
    """The ridge whose two ends carry the best pair of continuous side edges.

    Focus ridges rank surfaces by textured length; a plain painted box scores low
    there and long focus artefacts high, so the first `top` distinct ridges are
    re-ranked by their side edges."""
    seen, best = set(), None
    for q in ridges:
        key = (
            round(float(q[0][0])),
            round(float(q[0][1])),
            round(q[1] / 0.1),
            round(q[2] / 0.2),
            round(q[3] / 0.2),
        )
        if key in seen:
            continue
        seen.add(key)
        if len(seen) > top:
            break
        sc, lat = side_edges(views, q)
        if best is None or sc > best[0]:
            best = (sc, (q[0], q[1], lat[0], lat[1], q[4]))
    if log and best:
        q = best[1]
        log(
            f"  bookcase pick: normal {np.round(q[0], 3).tolist()} offset {q[1]:+.3f} "
            f"sides {q[2]:+.3f}..{q[3]:+.3f} side-edge score {best[0]:.2f}"
        )
    return best[1] if best else None


def _panel_sides(
    views, n, off, l0, l1, s=0.002, win=0.08, z=(0.2, 1.8), gap=(0.015, 0.045)
):
    """Outer front edges of the two side panels.

    A side panel's front face is a strip bounded by two parallel edges (outer and
    inner); which of them is stronger depends on the light. Near each end take the
    strongest column edge and its strongest partner at a panel-thickness spacing;
    the more outward of the two is the side."""
    med, _mad, lv, _zv = _ortho(
        views, n, off, l0 - win - gap[1] - 0.02, l1 + win + gap[1] + 0.02, z[0], z[1], s
    )
    prof = np.nan_to_num(np.abs(kr.nanmed(kr.row_edges(med, axis=1), 0)), nan=0.0)
    out, thick = [], []
    for lc, sgn in ((l0, -1.0), (l1, 1.0)):
        w = np.flatnonzero(np.abs(lv - lc) <= win)
        c = int(w[int(np.argmax(prof[w]))])
        d = np.abs(lv - lv[c])
        cand = [
            j
            for j in np.flatnonzero((d >= gap[0]) & (d <= gap[1]))
            if 0 < j < len(prof) - 1
            and prof[j] >= prof[j - 1]
            and prof[j] >= prof[j + 1]
        ]
        j = max(cand, key=lambda i: prof[i]) if cand else c
        pick_j = j if sgn * (lv[j] - lv[c]) > 0 else c
        out.append(float(lv[0] + kr.subpix_peak(prof, pick_j) * s))
        thick.append(float(abs(lv[j] - lv[c])))
    return out[0], out[1], thick


def _top(views, n, off, lo, hi, s=0.005, k=4.0, zr=(0.0, 2.6), win=0.1, frac=0.5):
    """Top of the box: where the side edges stop running upwards, refined to the
    strongest row edge across the front within +-6 cm."""
    med, _mad, lv, zv = _ortho(views, n, off, lo - 0.08, hi + 0.08, zr[0], zr[1], s)
    A = np.abs(kr.row_edges(med, axis=1))
    R = A / np.maximum(kr.nanmed(A, 1)[:, None], 1e-3)
    m = max(1, round(win / s))
    tops = []
    for lc in (lo, hi):
        c = int(np.argmin(np.abs(lv - lc)))
        on = np.nan_to_num(R[:, max(0, c - 1) : c + 2], nan=0.0).max(1) > k
        sm = np.convolve(on.astype(float), np.ones(m) / m, mode="same")
        ok = np.flatnonzero(sm >= frac)
        if ok.size:
            tops.append(float(zv[ok.min()]) + 0.5 * win)  # rows run downwards
    if not tops:
        return None, []
    z0, half = max(tops), 0.06
    st = 0.002
    med, _mad, _lv, zv = _ortho(
        views, n, off, lo + 0.04, hi - 0.04, z0 - half, z0 + half, st
    )
    rp = np.nan_to_num(np.abs(kr.nanmed(kr.row_edges(med), 1)))
    i = int(np.argmax(rp))
    return float(zv[0] - kr.subpix_peak(rp, i) * st), tops


def _wall_behind(
    views, n, off, lo, hi, out, s=0.004, band=0.37, gap=0.03, near=0.1, far=0.9
):
    """Depth of the wall behind the front: the floor/wall junction on the floor
    beside the box, where the floor stops (strongest edge across the floor ortho
    along the depth direction). One reading per side: (depth, contrast)."""
    u = np.array([-n[1], n[0]])
    v = -np.asarray(out, float)
    res = []
    for a, b in ((lo - gap - band, lo - gap), (hi + gap, hi + gap + band)):
        p0 = off * n
        pl = {
            "o": [p0[0], p0[1], 0.0],
            "u": [v[0], v[1], 0.0],
            "v": [u[0], u[1], 0.0],
            "extent": (near, far, a, b),
        }
        med, _mad, _ = kg.robust_spread(kg.plane_stack(pl, views, s))
        if not np.isfinite(med).any():
            continue
        dv = near + (np.arange(med.shape[1]) + 0.5) * s
        prof = np.nan_to_num(np.abs(kr.nanmed(kr.row_edges(med, axis=1), 0)), nan=0.0)
        j = int(np.argmax(prof))
        res.append((float(dv[0] + kr.subpix_peak(prof, j) * s), float(prof[j])))
    return res


def fit(views, views_s, ridge, camc, log=None):
    n, off, l0, l1, _ = ridge
    n = np.asarray(n, float)
    u = np.array([-n[1], n[0]])
    # front offset: focus sweep over the whole height (a first estimate; an open
    # front focuses broadly, so the side-edge fit below sets the final value)
    offs = np.arange(off - 0.045, off + 0.0451, 0.003)
    fo = []
    for o in offs:
        med, _, _, _ = _ortho(views, n, o, l0 + 0.05, l1 - 0.05, 0.1, 1.8, 0.005)
        fo.append(float(np.mean(_colfocus(med))))
    fo = np.array(fo)
    k = int(np.argmax(fo))
    off = float(offs[0] + kr.subpix_peak(fo, k) * 0.003)
    # outward normal: towards the cameras
    mid0 = off * n + 0.5 * (l0 + l1) * u
    out = n if (camc - mid0) @ n > 0 else -n
    lo, hi, thick = _panel_sides(views, n, off, l0, l1)
    top, tops = _top(views, n, off, lo, hi)
    if top is None:
        top = 1.8
    if log:
        log(
            f"  bookcase ortho: front {off:+.4f} sides {lo:+.4f}..{hi:+.4f} "
            f"(panel edges {np.round(thick, 3).tolist()} apart) top {top:.4f} "
            f"(side edges end {np.round(tops, 3).tolist()})"
        )
    # edge fit of the two front side edges: front offset and sides
    nz = np.r_[out, 0.0]

    def P(lat, o, z):
        p = o * n + lat * u
        return np.array([p[0], p[1], z])

    def model(x):
        o, a0, a1 = x
        return [
            {
                "seg": [P(a, o, 0.15), P(a, o, top - 0.05)],
                "facing": (P(a, o, 1.0), nz),
            }
            for a in (a0, a1)
        ]

    x0 = np.array([off, lo, hi])
    x, info = kg.fit_edges(x0, model, views_s)
    if log:
        log(f"  bookcase edge fit: {np.round(x, 4).tolist()} {info}")
    if info.get("n", 0) >= 30 and np.all(np.abs(x - x0) < [0.02, 0.02, 0.02]):
        off, lo, hi = (float(v) for v in x)
        top2, _ = _top(views, n, off, lo, hi)
        if top2 is not None and abs(top2 - top) < 0.03:
            top = top2
    mid = off * n + 0.5 * (lo + hi) * u
    # depth: the box stands against a wall; the wall line on the floor beside it
    walls = _wall_behind(views, n, off, lo, hi, out)
    if log:
        log(
            "  bookcase wall behind (depth, contrast): "
            + str([(round(a, 4), round(b, 2)) for a, b in walls])
        )
    ok = [w for w in walls if w[1] >= 2.0 and 0.15 <= w[0] <= 0.8]
    depth = None
    if ok:
        best = max(ok, key=lambda w: w[1])
        agree = [w[0] for w in ok if abs(w[0] - best[0]) < 0.01]
        depth = float(np.mean(agree))
    if depth is None:
        # fallback: the back edge of a side panel on the plane just inside each side
        best = None
        for lat, sgn in ((lo, 1), (hi, -1)):
            p0 = off * n + (lat + sgn * 0.006) * u
            v = -out
            pl = {
                "o": [p0[0], p0[1], 0.0],
                "u": [v[0], v[1], 0.0],
                "v": [0.0, 0.0, 1.0],
                "extent": (0.0, 0.7, 0.1, top - 0.05),
            }
            st = 0.002
            medp, madp, _ = kg.robust_spread(kg.plane_stack(pl, views, st))
            if not np.isfinite(madp).any():
                continue
            dv = (np.arange(medp.shape[1]) + 0.5) * st
            prof = np.abs(kr.nanmed(kr.row_edges(medp, axis=1), 0))
            dep, con = _strongest(dv, prof, 0.12, 0.6)
            cover = float(np.isfinite(madp).mean())
            if log:
                log(
                    f"  bookcase side at {lat:+.3f}: back edge {dep:.4f} (contrast {con:.1f}, coverage {cover:.2f})"
                )
            if best is None or con * cover > best[1]:
                best = (dep, con * cover)
        depth = best[0] if best else 0.3
    back = mid - depth * out
    yaw = math.atan2(-out[0], out[1])
    return {
        "origin": [float(back[0]), float(back[1])],
        "yaw": float(yaw),
        "width": float(hi - lo),
        "height": float(top),
        "depth": float(depth),
        "front_offset": off,
        "fit": info,
    }
