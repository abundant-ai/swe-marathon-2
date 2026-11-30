"""Rules stage: the size switch behind each layout choice, from the showroom labels.

run(ctx) -> {"rules": {"family.switch": rule}, "hinge": {...}, "bookcase": {...}}

Every showroom unit in units.json carries its measured sizes ("dims") and its
layout labels ("labels": doors across, drawer, flap, stacked, upstand, seam,
base, stretchers, slat count, divider, shelf count). For each switch:

* candidate drivers: each family parameter. The brief says every layout
  choice switches on one dimension of the unit, so products and ratios of the
  parameters are not candidates;
* a driver separates the labels when one threshold puts every unit of one
  label below it and every unit of the other above; its margin is half the
  gap between the bracketing pair, divided by the driver's own measurement
  spread (SIZE_SIGMA propagated);
* the rule is the separating driver with the largest normalised margin, with
  the threshold at the midpoint of the bracketing pair. Two drivers within
  1 sigma of each other are reported as a tie (status "tie");
* when no driver separates, the threshold with the fewest misclassified units
  on the family's first parameter is kept and the rule is marked "failed";
  when every unit has the same label the rule is marked "one_label".

The rule grammar (which switch picks between which outcomes) is the family
construction from INTERFACE.md; only the driver, the threshold and which
outcome lies above it come from the data. Rules restricted to a sub-family
(wall doors across: units without a flap; table stretchers: tables on legs)
use only those units.

Kitchen evidence: kitchen.json "evidence" lists kitchen units whose layout
was read off their fronts (handle bars: a lone horizontal bar is a flap, one
vertical bar per door) with their measured sizes; they join the showroom
units as extra labelled rows ("kitchen:<id>").

Single doors: clips.json "single_hinge" holds the side (as the viewer sees
the front) read off each single-door clip. It is stored as the sign of the
unit-frame x of the hinge edge: the viewer's right is the unit's -x. The side
is the clips' majority; with no clip reading or a split vote there is no
side, and emit stops rather than guess one.

Bookcase shelves: the shelf count is floor((h - 2T - plinth) / pitch) - k;
k is the integer that reproduces every labelled bookcase, with T, plinth and
pitch from constants.json.
"""

from __future__ import annotations

import math

FAMILIES = {
    "base_cabinet": ("width", "height", "depth"),
    "wall_cabinet": ("width", "height", "depth"),
    "tall_cabinet": ("width", "height", "depth"),
    "worktop": ("length", "depth", "thickness"),
    "table": ("length", "width", "height"),
    "chair": ("seat_width", "seat_height", "back_height"),
    "shelf_bookcase": ("width", "height", "depth"),
}

# family, label key, the two outcomes, filter (label key, required value) or None
SWITCHES = [
    ("base_cabinet", "doors_across", (1, 2), None),
    ("base_cabinet", "drawer", (False, True), None),
    ("wall_cabinet", "flap", (False, True), None),
    ("wall_cabinet", "doors_across", (1, 2), ("flap", False)),
    ("tall_cabinet", "stacked", (False, True), None),
    ("tall_cabinet", "doors_across", (1, 2), None),
    ("worktop", "upstand", (False, True), None),
    ("worktop", "seam", (False, True), None),
    ("table", "base", ("pedestal", "legs"), None),
    ("table", "stretchers", (False, True), ("base", "legs")),
    ("chair", "slat_count", (3, 4), None),
    ("chair", "stretcher", (False, True), None),
    ("shelf_bookcase", "divider", (False, True), None),
]

SIZE_SIGMA = 4e-3  # one-sigma size error of a fused showroom envelope, m


def _drivers(fam: str, dims: dict) -> dict:
    keys = FAMILIES[fam]
    return {k: float(dims[k]) for k in keys if dims.get(k) is not None}


def _sigma(fam: str, driver: str, dims: dict) -> float:
    return SIZE_SIGMA


def _separate(xs: list[tuple[float, object]], outcomes: tuple):
    """(threshold, below, above, gap) when one threshold splits the labels."""
    xs = sorted(xs)
    labels = [lab for _, lab in xs]
    for k in range(1, len(xs)):
        lo, hi = labels[:k], labels[k:]
        if len(set(lo)) == 1 and len(set(hi)) == 1 and lo[0] != hi[0]:
            return (xs[k - 1][0] + xs[k][0]) / 2, lo[0], hi[0], xs[k][0] - xs[k - 1][0]
    return None


def _least_wrong(xs: list[tuple[float, object]], outcomes: tuple):
    xs = sorted(xs)
    best = None
    for k in range(1, len(xs)):
        thr = (xs[k - 1][0] + xs[k][0]) / 2
        for below, above in (outcomes, outcomes[::-1]):
            wrong = sum(
                1 for v, lab in xs if (lab != below if v < thr else lab != above)
            )
            if best is None or wrong < best[0]:
                best = (wrong, thr, below, above)
    return best


def switch_rule(
    units: dict, fam: str, key: str, outcomes: tuple, flt, extra=()
) -> dict:
    rows = []
    for folder, u in [*sorted(units.items()), *extra]:
        if u.get("family") != fam:
            continue
        lab = (u.get("labels") or {}).get(key)
        if lab is None:
            continue
        if flt and (u.get("labels") or {}).get(flt[0]) != flt[1]:
            continue
        rows.append((folder, lab, u.get("dims") or {}))
    rule = {
        "family": fam,
        "switch": key,
        "outcomes": list(outcomes),
        "units": [{"folder": f, "label": lab} for f, lab, _ in rows],
    }
    if not rows:
        rule.update(
            status="failed",
            why="no labelled unit",
            driver=FAMILIES[fam][0],
            threshold=None,
            below=outcomes[0],
            above=outcomes[1],
        )
        return rule
    labels = {lab for _, lab, _ in rows}
    if len(labels) == 1:
        # one outcome seen: it holds up to the largest unit, the other beyond
        only = labels.pop()
        other = outcomes[1] if only == outcomes[0] else outcomes[0]
        d0 = FAMILIES[fam][0]
        top = max(float(dims[d0]) for _, _, dims in rows)
        below, above = (only, other) if only == outcomes[0] else (other, only)
        rule.update(
            status="one_label",
            driver=d0,
            threshold=top + SIZE_SIGMA
            if below == only
            else min(float(dims[d0]) for _, _, dims in rows) - SIZE_SIGMA,
            below=below,
            above=above,
            margin=0.0,
        )
        return rule
    cands = []
    for drv in _drivers(fam, rows[0][2]):
        xs = [(_drivers(fam, dims)[drv], lab) for _, lab, dims in rows]
        sep = _separate(xs, outcomes)
        if sep is None:
            continue
        thr, below, above, gap = sep
        sig = max(_sigma(fam, drv, dims) for _, _, dims in rows)
        cands.append(
            {
                "driver": drv,
                "threshold": thr,
                "below": below,
                "above": above,
                "gap": gap,
                "score": gap / 2 / sig,
            }
        )
    cands.sort(key=lambda c: -c["score"])
    if not cands:
        d0 = FAMILIES[fam][0]
        xs = [(float(dims[d0]), lab) for _, lab, dims in rows]
        wrong, thr, below, above = _least_wrong(xs, outcomes)
        rule.update(
            status="failed",
            why=f"no driver separates the labels ({wrong} off on {d0})",
            driver=d0,
            threshold=thr,
            below=below,
            above=above,
            margin=0.0,
        )
        return rule
    best = cands[0]
    rule.update(
        driver=best["driver"],
        threshold=best["threshold"],
        below=best["below"],
        above=best["above"],
        margin=best["gap"] / 2,
        score=best["score"],
        alternatives=[
            {k: c[k] for k in ("driver", "threshold", "score")} for c in cands[1:]
        ],
    )
    rule["status"] = (
        "tie" if len(cands) > 1 and cands[1]["score"] > cands[0]["score"] - 1 else "ok"
    )
    if rule["status"] == "tie":
        rule["why"] = f"{cands[1]['driver']} separates almost as well"
    return rule


def hinge_sign(clips: dict) -> dict:
    sh = (clips or {}).get("single_hinge") or {}
    singles = [v for v in sh.get("votes", []) if not v.get("pair")]
    votes = [v.get("side") for v in singles if v.get("side")]
    n_r, n_l = votes.count("right"), votes.count("left")
    side = None
    if n_r != n_l:
        side = "right" if n_r > n_l else "left"
    sign = {"right": -1, "left": 1}.get(side)
    agree = bool(votes) and (n_r == 0 or n_l == 0)
    ok = sign is not None and agree and len(votes) >= 2
    return {
        "sign": sign,
        "side": side,
        "n": len(votes),
        "agree": agree,
        "status": "ok" if ok else "failed",
        "sources": [v.get("clip") for v in singles],
    }


def shelf_offset(units: dict, consts: dict) -> dict:
    def val(name):
        return (consts.get(name) or {}).get("value")

    t, plinth, pitch = val("T"), val("PLINTH"), val("SHELF_PITCH")
    obs = [
        (f, float(u["dims"]["height"]), int(u["labels"]["shelf_count"]))
        for f, u in sorted(units.items())
        if u.get("family") == "shelf_bookcase"
        and (u.get("labels") or {}).get("shelf_count")
    ]
    if None in (t, plinth, pitch) or not obs:
        return {"k": None, "status": "failed", "why": "missing inputs", "units": obs}
    fits = {}
    for k in range(-1, 4):
        fits[k] = sum(
            1
            for _, h, n in obs
            if max(1, math.floor((h - 2 * t - plinth) / pitch) - k) == n
        )
    k = max(fits, key=lambda j: (fits[j], -abs(j)))
    return {
        "k": k,
        "status": "ok" if fits[k] == len(obs) else "failed",
        "matched": fits[k],
        "n": len(obs),
        "units": [f for f, _, _ in obs],
    }


def run(ctx) -> dict:
    units = (ctx.get("units") or {}).get("units", {})
    clips = ctx.get("clips") or {}
    consts = (ctx.get("constants") or {}).get("constants", {})
    try:
        ev = (ctx.get("kitchen") or {}).get("evidence") or []
    except KeyError:
        ev = []
    extra = [(f"kitchen:{e['id']}", e) for e in ev]
    out = {}
    for fam, key, outcomes, flt in SWITCHES:
        r = switch_rule(units, fam, key, outcomes, flt, extra)
        out[f"{fam}.{key}"] = r
        ctx.log(
            f"rules: {fam}.{key}: {r.get('driver')} {r.get('threshold')} "
            f"below {r.get('below')} above {r.get('above')} [{r['status']}]"
        )
    hinge = hinge_sign(clips)
    shelves = shelf_offset(units, consts)
    ctx.log(
        f"rules: single-door hinge sign {hinge['sign']} ({hinge['status']}); "
        f"bookcase shelf offset {shelves['k']} ({shelves['status']})"
    )
    return {"rules": out, "hinge": hinge, "bookcase": shelves}
