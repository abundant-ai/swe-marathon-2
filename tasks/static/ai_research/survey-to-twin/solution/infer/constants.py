"""Constants stage: one value per construction constant from every measured fact.

run(ctx) -> {"constants": {NAME: row}, "order": [...]}

Inputs are the fact lists of three stages:

    units.json    "facts": NAME -> [{value, sigma, src, folder}]   (wide views)
    closeup.json  "facts": NAME -> [{value, sigma, src, folder, rel}] (close-ups)
    clips.json    "measurements": [{name, value, sigma, n, clip, resolvable}]
                  "values", "values_resolved"                       (clips)

Fusion per constant, over all candidates c_i = (v_i, s_i):

1. densest cluster: for each candidate, the inliers are the candidates within
   3 * max(s_i, s_j) of it; keep the largest set (ties: smallest weighted
   spread). This drops a second mode (a wrong edge, a mis-sized unit).
2. weighted median of the cluster with weights 1 / s^2;
3. MAD cut at 3 sigma (sigma = max(1.4826 * MAD, median s)), then the weighted
   median again.

Each row records value, spread (max - min of the kept values), n kept, n
seen, the rejected values, the photo or clip IDs behind the kept values and a
status:

    measured      fused from at least one fact
    unresolved    the measuring stage marked its value as not resolvable
    missing       no fact for this constant; the row has no value, emit.py
                  reports it and the twin cannot build
    out_of_range  the fused value lies outside the constant's sanity range

install.py exits 1 when any row is not "measured". The constants the twin
needs but no view shows (back, shelf set-backs, bar and chair stock) are not
measured here: emit.py adds them as trade defaults.
"""

from __future__ import annotations

import math

# Every measured constant with its sanity range in mm (degrees for *_DEG,
# a fraction for RUNNER_EXT and SEAM_FRAC). The order is the provenance order.
RANGES = {
    # carcass and fronts
    "T": (12, 40),
    "DOOR_T": (12, 40),
    "REV": (0.5, 8),
    "PLINTH": (40, 200),
    "PLINTH_SET": (20, 200),
    "DRAWER_FRONT": (80, 350),
    "TALL_UPPER": (400, 1200),
    # bar handles
    "BAR_LEN": (100, 600),
    "BAR_TOP_OFFSET": (20, 200),
    "WALL_BAR_BOTTOM": (20, 200),
    "BAR_FIXED_Z": (600, 1400),
    "FLAP_BAR_OFFSET": (20, 200),
    "BAR_EDGE": (20, 150),
    "BAR_STANDOFF": (10, 80),
    # opening limits
    "BASE_DOOR_DEG": (60, 180),
    "WALL_DOOR_DEG": (60, 180),
    "TALL_DOOR_DEG": (60, 180),
    "FLAP_DEG": (60, 180),
    "RUNNER_EXT": (0.4, 1.0),
    # worktop
    "UPSTAND_H": (40, 250),
    "UPSTAND_T": (5, 40),
    "SEAM_FRAC": (0.2, 0.8),
    # table
    "TOP_T": (15, 80),
    "LEG": (30, 120),
    "LEG_INSET": (0, 200),
    "PEDESTAL_COL": (50, 300),
    "PEDESTAL_FOOT": (250, 800),
    "STRETCHER_Z": (50, 500),
    # chair
    "SEAT_D": (350, 650),
    "SLAT_W": (20, 150),
    "CHAIR_LEG": (20, 70),
    "LOW_RAIL_Z": (30, 300),
    "BACK_RAIL_H": (20, 150),
    "CH_STR_Z": (50, 350),
    # bookcase
    "SHELF_PITCH": (150, 500),
}
UNITLESS = {"RUNNER_EXT", "SEAM_FRAC"}


def _scale(name: str) -> float:
    if name.endswith("_DEG") or name in UNITLESS:
        return 1.0
    return 1e-3


def _wmedian(vals: list[float], wts: list[float]) -> float:
    order = sorted(range(len(vals)), key=lambda i: vals[i])
    half = sum(wts) / 2
    acc = 0.0
    for i in order:
        acc += wts[i]
        if acc >= half:
            return vals[i]
    return vals[order[-1]]


def _median(xs: list[float]) -> float:
    s = sorted(xs)
    n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2


def fuse(cands: list[dict]) -> dict:
    """Robust value of one constant from candidates {value, sigma, source}."""
    vals = [float(c["value"]) for c in cands]
    sig = [max(float(c["sigma"]), 1e-9) for c in cands]
    n = len(vals)
    best, best_key = None, None
    for i in range(n):
        inl = [j for j in range(n) if abs(vals[j] - vals[i]) <= 3 * max(sig[i], sig[j])]
        w = [1 / sig[j] ** 2 for j in inl]
        m = sum(wj * vals[j] for wj, j in zip(w, inl)) / sum(w)
        spread = sum(wj * (vals[j] - m) ** 2 for wj, j in zip(w, inl)) / sum(w)
        key = (-len(inl), spread)
        if best_key is None or key < best_key:
            best, best_key = inl, key
    keep = list(best)
    med = _wmedian([vals[j] for j in keep], [1 / sig[j] ** 2 for j in keep])
    if len(keep) >= 3:
        dev = [abs(vals[j] - med) for j in keep]
        s = max(1.4826 * _median(dev), _median([sig[j] for j in keep]))
        keep = [j for j in keep if abs(vals[j] - med) <= 3 * s]
        med = _wmedian([vals[j] for j in keep], [1 / sig[j] ** 2 for j in keep])
    kv = [vals[j] for j in keep]
    sw = math.sqrt(1 / sum(1 / sig[j] ** 2 for j in keep))
    return {
        "value": med,
        "spread": max(kv) - min(kv),
        "sigma": 1.2533 * sw,
        "n": len(keep),
        "n_seen": n,
        "rejected": [vals[j] for j in range(n) if j not in keep],
        "sources": sorted({s for j in keep for s in cands[j]["sources"]}),
        "methods": sorted({cands[j]["src"] for j in keep}),
    }


def _candidates(units: dict, closeup: dict, clips: dict, index: dict) -> dict:
    photos = {k: v.get("photos", []) for k, v in (index or {}).get("units", {}).items()}
    out: dict[str, list] = {}
    for name, facts in (units or {}).get("facts", {}).items():
        for f in facts:
            folder = f.get("folder")
            src = photos.get(folder) or [f"units/{folder}"]
            out.setdefault(name, []).append(
                {
                    "value": f["value"],
                    "sigma": f["sigma"],
                    "src": f.get("src", ""),
                    "sources": src,
                }
            )
    for name, facts in (closeup or {}).get("facts", {}).items():
        for f in facts:
            rel = f.get("rel") or f"units/{f.get('folder')}"
            out.setdefault(name, []).append(
                {
                    "value": f["value"],
                    "sigma": f["sigma"],
                    "src": f.get("src", ""),
                    "sources": [rel],
                }
            )
    for m in (clips or {}).get("measurements", []):
        out.setdefault(m["name"], []).append(
            {
                "value": m["value"],
                "sigma": m.get("sigma", 0.05),
                "src": f"clip ({m.get('n', 0)} frames on the hold)",
                "sources": [m.get("clip", "clips")],
                "resolvable": m.get("resolvable", True),
            }
        )
    return out


def run(ctx) -> dict:
    units = ctx.get("units") or {}
    closeup = ctx.get("closeup") or {}
    clips = ctx.get("clips") or {}
    cands = _candidates(units, closeup, clips, ctx.index)
    chosen = clips.get("values", {})
    resolved = clips.get("values_resolved", {})
    rows = {}
    for name, (lo, hi) in RANGES.items():
        sc = _scale(name)
        cs = cands.get(name, [])
        if not cs:
            rows[name] = {
                "value": None,
                "status": "missing",
                "kind": "MISSING (not measured)",
                "n": 0,
                "spread": None,
                "sources": [],
                "range": [lo * sc, hi * sc],
            }
            continue
        if name in chosen and not resolved.get(name, True):
            # the clip stage could not resolve the travel: keep its value, flag it
            row = fuse([c for c in cs if abs(c["value"] - chosen[name]) < 1e-9] or cs)
            row.update(status="unresolved", kind="measured (unresolved)")
            row["rejected"] = [
                c["value"] for c in cs if abs(c["value"] - chosen[name]) >= 1e-9
            ]
        else:
            row = fuse(cs)
            row.update(status="measured", kind="measured")
        row["range"] = [lo * sc, hi * sc]
        if not lo * sc <= row["value"] <= hi * sc:
            row.update(status="out_of_range")
        rows[name] = row
        ctx.log(
            f"constants: {name} = {row['value']:.5g} (n {row['n']}/{row['n_seen']}, "
            f"spread {row['spread']:.3g}, {row['status']})"
        )
    for name in sorted(set(cands) - set(RANGES)):
        ctx.log(f"constants: fact {name} has no constant slot; ignored")
    missing = [k for k, r in rows.items() if r["status"] != "measured"]
    ctx.log(f"constants: {len(rows) - len(missing)} measured, not measured: {missing}")
    return {"constants": rows, "order": list(RANGES)}
