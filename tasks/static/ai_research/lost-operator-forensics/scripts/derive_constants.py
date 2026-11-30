"""Fairness check: recover every hidden constant from what the exhibits show (author-only).

usage: python derive_constants.py checks/exhibit_plotdata.npz [--seed N] [--json OUT]

PLOTDATA is the .npz that make_exhibits.py --plotdata writes. Each plotted value is first
degraded the way a careful reader of the PNG would see it: mapped to rendered pixels,
shifted by uniform noise of +-0.5 px and rounded to a whole pixel. Exhibit 06 is read more
coarsely, with +-2 px of noise on both axes, because the cap tolerance is set from it. Text
in the exhibits (event counts, step labels, the numbers in the dumps) is exact. From that
the script derives

    K and the per-layer offset rule      exhibits 02, 03 (zoom panels)
    the maturity window M                02, 03, 10
    BETA_U and BETA_F                    04
    the utility family                   05 (replayed from the recipe in its title)
    (RHO0, RHO1) and the settle rule     02, 03, 10 (exact counts)
    CAPG and CAPP                        06 (capped ranks only, half gain once settled)

and prints the feasible set for each one: every value inside it reproduces every pixel to
within the reading error (or every count exactly). Rival settle rules (another threshold,
another rate factor) must leave an empty rate polygon. The worst relative cap miss over the
corners of the 06 box sets TOL_CAPPED (1.5 times it). Only the last table compares against
the hidden operator, to show that the truth lies inside each box.
"""

from __future__ import annotations

import argparse
import itertools
import json
import math
import sys
from pathlib import Path

import numpy as np

TASK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TASK / "common"))
from stream import Net

RUNS = {"e02": (128, 3), "e03": (96, 4), "e10_c": (384, 2)}
CAP_NOISE_PX = 2.0  # exhibit 06 reading error, before rounding
OFFSET_RULES = {
    "floor(i*K/d)": lambda i, K, d: (i * K) // d,
    "round(i*K/d)": lambda i, K, d: round(i * K / d),
    "ceil(i*K/d)": lambda i, K, d: -((-i * K) // d),
    "i*floor(K/d)": lambda i, K, d: i * (K // d),
}


# --------------------------------------------------------------------------- pixels
def to_px(v, geo, axis="y"):
    lo, hi = (geo[2], geo[3]) if axis == "y" else (geo[0], geo[1])
    p0, p1 = (geo[6], geo[7]) if axis == "y" else (geo[4], geo[5])
    log = axis == "y" and geo[8] > 0
    f = (
        (np.log10(v) - math.log10(lo)) / (math.log10(hi) - math.log10(lo))
        if log
        else ((np.asarray(v) - lo) / (hi - lo))
    )
    return p0 + f * (p1 - p0)


def from_px(p, geo, axis="y"):
    lo, hi = (geo[2], geo[3]) if axis == "y" else (geo[0], geo[1])
    p0, p1 = (geo[6], geo[7]) if axis == "y" else (geo[4], geo[5])
    f = (np.asarray(p) - p0) / (p1 - p0)
    if axis == "y" and geo[8] > 0:
        return 10 ** (math.log10(lo) + f * (math.log10(hi) - math.log10(lo)))
    return lo + f * (hi - lo)


def read(v, geo, rng, axis="y", noise=0.5):
    """What a reader measures: the rendered pixel, with +-noise px of error, rounded."""
    p = to_px(v, geo, axis)
    return np.round(p + rng.uniform(-noise, noise, np.shape(p)))


# --------------------------------------------------------------------------- schedule
def schedule(d, rng):
    """K and offset rule from the zoom panels: event steps read off a 2.5 px/step axis."""
    steps = {}
    for key, (_, depth) in RUNS.items():
        if key.startswith("e10"):
            continue
        ev = d[f"{key}_events"]
        geo = d[f"px_{key[1:]}_zoom"]
        early = ev[ev[:, 0] <= 800]
        t_read = np.rint(
            from_px(read(early[:, 0].astype(float), geo, rng, "x"), geo, "x")
        )
        steps[key] = (depth, early[:, 1], t_read.astype(int), early[:, 3])
    gaps = []
    for depth, layer, t, _ in steps.values():
        for i in range(depth):
            ts = np.sort(t[layer == i])
            gaps += list(np.diff(ts))
    K = int(np.median(gaps))
    assert all(g == K for g in gaps), f"inconsistent gaps {sorted(set(gaps))}"
    rules = []
    for name, rule in OFFSET_RULES.items():
        ok = all(
            int(tt) % K == rule(int(i), K, depth)
            for depth, layer, t, _ in steps.values()
            for i, tt in zip(layer, t)
        )
        if ok:
            rules.append(name)
    # exhibit 10 numbers its events per layer; their steps follow from K and the offsets
    return K, rules, steps


def maturity_window(d, K):
    """M is above every step whose event replaced nothing although all units were original,
    and at most the first step that replaced something."""
    lo, hi = 0, 10**9
    for key in RUNS:
        ev = d[f"{key}_events"]
        depth = RUNS[key][1]
        for i in range(depth):
            e = ev[ev[:, 1] == i]
            first = int(e[e[:, 3] > 0][0, 0])
            hi = min(hi, first)
            lo = max(lo, int(e[(e[:, 3] == 0) & (e[:, 0] < first)][:, 0].max()) + 1)
    # replaced units come back after 227, 454 or 681 steps; every M in (454, 681] treats
    # them the same, so the window above is the whole answer
    assert 2 * K < lo and hi <= 3 * K
    return lo, hi


def rho_polygon(d, K, M, shift=0, factor=0.5):
    """Each layer's counts pin rho_i to an interval; rho_i = RHO0 + RHO1 * i / (d - 1).

    A layer is settled from the event after its running count reaches width + shift; from
    then on its rate is factor * rho_i, with the carry kept. The truth is shift 0, factor
    1/2. With the carry kept, floor(rho_i * W_k) = N_k after every event k, where W_k sums
    the eligible counts weighted 1 (unsettled) or factor (settled) and N_k is the running
    count, so every event bounds rho_i to [N_k / W_k, (N_k + 1) / W_k).
    """
    cons = []
    for key, (width, depth) in RUNS.items():
        ev = d[f"{key}_events"]
        for i in range(depth):
            births = {0: width}
            SW, SN = 0.0, 0
            settled = False
            lo, hi = 0.0, 1.0
            for t, _, _, n in ev[ev[:, 1] == i]:
                ripe = sorted(b for b in births if t - b >= M)
                E = sum(births[b] for b in ripe)
                left = int(n)
                for b in ripe:
                    take = min(left, births[b])
                    births[b] -= take
                    left -= take
                births = {b: c for b, c in births.items() if c}
                if n:
                    births[int(t)] = int(n)
                SW += E * (factor if settled else 1.0)
                SN += int(n)
                if SW:
                    lo, hi = max(lo, SN / SW), min(hi, (SN + 1) / SW)
                if not settled and SN >= width + shift:
                    settled = True
            x = i / (depth - 1) if depth > 1 else 0.0
            cons.append((x, lo, hi, f"{key} L{i}"))
    # half-planes  lo <= R0 + x R1 <= hi; vertices of their intersection
    lines = [(x, v) for x, lo, hi, _ in cons for v in (lo, hi)]
    verts = []
    for (x1, v1), (x2, v2) in itertools.combinations(lines, 2):
        if abs(x1 - x2) < 1e-12:
            continue
        r1 = (v1 - v2) / (x1 - x2)
        r0 = v1 - x1 * r1
        if all(lo - 1e-12 <= r0 + x * r1 <= hi + 1e-12 for x, lo, hi, _ in cons):
            verts.append((r0, r1))
    verts = sorted({(round(a, 12), round(b, 12)) for a, b in verts})
    return cons, verts


def settle_rivals(d, K, M) -> dict:
    """Vertex counts of the rate polygon under rival settle rules (each must be 0)."""
    out = {}
    for shift in (-3, -2, -1, 1, 2, 3):
        out[f"threshold width{shift:+d}"] = len(rho_polygon(d, K, M, shift=shift)[1])
    for factor in (1.0, 0.25, 0.4, 0.6, 0.75):
        out[f"settled factor {factor}"] = len(rho_polygon(d, K, M, factor=factor)[1])
    return out


# --------------------------------------------------------------------------- decays
def decay_box(d, rng, key):
    geo = d[f"px_04{key}"]
    n = d["e04_n"].astype(float)
    y = d[f"e04_{key}"]
    keep = (n > 0) & (n % 5 == 0) & (y > geo[2])
    p = read(y[keep], geo, rng)
    # the pixel of beta**n is geo[6] + (n log10(beta) - lo10) * scale, so every point within
    # one pixel bounds log10(beta) to an interval; the feasible set is their intersection
    lo10, hi10 = math.log10(geo[2]), math.log10(geo[3])
    scale = (geo[7] - geo[6]) / (hi10 - lo10)
    a = ((p - 1.0 - geo[6]) / scale + lo10) / n[keep]
    b = ((p + 1.0 - geo[6]) / scale + lo10) / n[keep]
    lo, hi = float(np.max(np.minimum(a, b))), float(np.min(np.maximum(a, b)))
    return (10**lo, 10**hi) if lo <= hi else (math.nan, math.nan)


# --------------------------------------------------------------------------- utility
def utility_family(spread, norm, normed, bu, bf, seq, net):
    w_in, w_next = net.W[0], net.W[1]
    if norm == "L1":
        out, inc = np.abs(w_next).sum(0), np.abs(w_in).sum(1)
    else:
        out, inc = np.sqrt((w_next**2).sum(0)), np.sqrt((w_in**2).sum(1))
    ratio = out / inc if normed else out
    u = np.zeros(w_in.shape[0])
    f = np.zeros(w_in.shape[0])
    for t, h in enumerate(seq, 1):
        fn = bf * f + (1 - bf) * h.mean(0)
        ref = {"abs": 0.0, "fprev": f, "fnew": fn, "fhat": fn / (1 - bf**t)}[spread]
        u = bu * u + (1 - bu) * np.abs(h - ref).mean(0) * ratio
        f = fn
    return u


def fixture_sequence(net_seed, data_seed, calls):
    net = Net(16, 2, seed=net_seed)
    rng = np.random.default_rng(data_seed)
    return net, [net.forward(rng.standard_normal((32, 64)))[1][0] for _ in range(calls)]


def families(bu, bf):
    for spread, norm, normed in itertools.product(
        ["abs", "fprev", "fnew", "fhat"], ["L1", "L2"], [True, False]
    ):
        for dec, b in {
            "split": (bu, bf),
            "shared_u": (bu, bu),
            "shared_f": (bf, bf),
        }.items():
            yield (spread, norm, normed, dec), b


def utility(d, rng, bu, bf):
    net_seed, data_seed, calls = (int(v) for v in d["fixture"])
    net, seq = fixture_sequence(net_seed, data_seed, calls)
    geo = d["px_05"]
    p_obs = read(d["e05_u"], geo, rng)
    rows = []
    for key, (a, b) in families(bu, bf):
        u = utility_family(*key[:3], a, b, seq, net)
        if np.any(u <= 0):
            rows.append((key, math.inf))
            continue
        rows.append((key, float(np.max(np.abs(to_px(u, geo) - p_obs)))))
    rows.sort(key=lambda r: r[1])
    return rows


def separation(d, bu, bf, truth=("fprev", "L1", True, "split")):
    """Third-largest relative miss of each alternative family on the fixture's 16 units."""
    net_seed, data_seed, calls = (int(v) for v in d["fixture"])
    net, seq = fixture_sequence(net_seed, data_seed, calls)
    ref = d["e05_u"]
    out = {}
    for key, (a, b) in families(bu, bf):
        if key == truth or key[0] == "fnew" and key[1:] == truth[1:]:
            continue
        u = utility_family(*key[:3], a, b, seq, net)
        out[key] = float(np.sort(np.abs(u / ref - 1))[-3])
    return out


# --------------------------------------------------------------------------- cap shape
N_SPECTRUM_PANELS = 5


def cap_points(d, rng):
    """Capped ranks of every 06 panel, read at +-CAP_NOISE_PX on both axes."""
    pts = []
    for k in range(N_SPECTRUM_PANELS):
        geo = d[f"px_06_{k}"]
        ratio, capped, x = d[f"e06_{k}_ratio"], d[f"e06_{k}_capped"], d[f"e06_{k}_x"]
        mult = float(d[f"e06_{k}_meta"][4])
        keep = (
            capped & (ratio > geo[2]) & (ratio < geo[3]) & (x > geo[0]) & (x < geo[1])
        )
        py = read(ratio[keep], geo, rng, "y", CAP_NOISE_PX)
        px = read(x[keep], geo, rng, "x", CAP_NOISE_PX)
        pts.append((px, py, mult, geo))
    return pts


def cap_box(d, rng):
    """Feasible (CAPG, CAPP): the curve 1 + mult G x^P passes through each point's box of
    +-(CAP_NOISE_PX + 0.5) px. The curve rises with x, so for a fixed P each box bounds G
    to an interval; scan P finely and intersect. Returns the G range, the P range and the
    (P, G lo, G hi) rows."""
    tol = CAP_NOISE_PX + 0.5
    bounds = []
    for px, py, mult, geo in cap_points(d, rng):
        xa, xb = from_px(px - tol, geo, "x"), from_px(px + tol, geo, "x")
        ya, yb = from_px(py - tol, geo, "y"), from_px(py + tol, geo, "y")
        x_lo, x_hi = np.clip(np.minimum(xa, xb), 1e-9, None), np.maximum(xa, xb)
        y_lo, y_hi = np.minimum(ya, yb), np.maximum(ya, yb)
        bounds.append((x_lo, x_hi, y_lo, y_hi, mult))
    rows = []
    for P in np.arange(10000, 40001, 2) / 1e4:
        lo, hi = -math.inf, math.inf
        for x_lo, x_hi, y_lo, y_hi, mult in bounds:
            lo = max(lo, float(np.max((y_lo - 1.0) / (mult * x_hi**P))))
            hi = min(hi, float(np.min((y_hi - 1.0) / (mult * x_lo**P))))
        if lo <= hi:
            rows.append((float(P), lo, hi))
    if not rows:
        return (math.nan, math.nan), (math.nan, math.nan), rows
    G = (min(r[1] for r in rows), max(r[2] for r in rows))
    P = (min(r[0] for r in rows), max(r[0] for r in rows))
    return G, P, rows


def corner_miss(rows, g0, p0) -> float:
    """Worst relative miss of a capped singular value over every corner of the 06 box, both
    gains (full and half) and every x in [0, 1]."""
    x = np.linspace(0.0, 1.0, 2001)
    worst = 0.0
    for P, lo, hi in rows:
        for G in (lo, hi):
            for mult in (1.0, 0.5):
                truth = 1.0 + mult * g0 * x**p0
                fit = 1.0 + mult * G * x**P
                worst = max(worst, float(np.max(np.abs(fit / truth - 1))))
    return worst


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("plotdata", type=Path)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    d = dict(np.load(a.plotdata))
    rng = np.random.default_rng(a.seed)

    K, rules, _ = schedule(d, rng)
    M = maturity_window(d, K)
    _, verts = rho_polygon(d, K, M[0])
    _, verts_hi = rho_polygon(d, K, M[1])
    assert verts == verts_hi, "the counts depend on M inside its window"
    rivals = settle_rivals(d, K, M[0])
    bu = decay_box(d, rng, "A")
    bf = decay_box(d, rng, "B")
    bu_mid, bf_mid = sum(bu) / 2, sum(bf) / 2
    fam = utility(d, rng, bu_mid, bf_mid)
    sep = separation(d, bu_mid, bf_mid)
    G, P, cap_rows = cap_box(d, rng)
    try:
        from hidden_op import Operator as O
    except ImportError:
        O = None
    g0, p0 = (O.CAPG, O.CAPP) if O is not None else (sum(G) / 2, sum(P) / 2)
    miss = corner_miss(cap_rows, g0, p0)

    r0 = [v[0] for v in verts]
    r1 = [v[1] for v in verts]
    box = {
        "K": K,
        "offset_rules": rules,
        "M": list(M),
        "BETA_U": list(bu),
        "BETA_F": list(bf),
        "families_within_1px": [list(map(str, k)) for k, w in fam if w <= 1.0],
        "best_family_miss_px": fam[0][1],
        "next_family_miss_px": next(w for k, w in fam if w > 1.0),
        "min_separation": min(sep.values()),
        "min_separation_family": list(map(str, min(sep, key=sep.get))),
        "rho_vertices": verts,
        "RHO0": [min(r0), max(r0)],
        "RHO1": [min(r1), max(r1)],
        "settle_rivals": rivals,
        "CAPG": list(G),
        "CAPP": list(P),
        "cap_corner_miss": miss,
        "TOL_CAPPED_min": 1.5 * miss,
    }
    for k, v in box.items():
        print(f"{k:22s} {v}")
    if O is not None:
        print(
            "\ntruth: K", O.K, "M", O.MATURITY, "BETA_U", O.BETA_U, "BETA_F", O.BETA_F
        )
        print("       RHO0", O.RHO0, "RHO1", O.RHO1, "CAPG", O.CAPG, "CAPP", O.CAPP)
    if a.json:
        a.json.write_text(json.dumps(box, indent=1, default=float))
    return 0


if __name__ == "__main__":
    sys.exit(main())
