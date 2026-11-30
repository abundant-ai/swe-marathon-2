"""Emit stage: the twin's _params.json and _scene.json contents, with provenance.

run(ctx) -> {"params": {...}, "scene": [...], "provenance": [...], "problems": [...]}

params (written to the twin as _params.json):

    constants   NAME -> value for every constant the template uses: the fused
                measurements of constants.json and the trade defaults below
    rules       "family.switch" -> {driver, threshold, below, above}
    hinge       {"sign": x sign of the single-door hinge edge in the unit frame}
    bookcase    {"k": shelf-count offset}

scene (written as _scene.json) is the kitchen stage's item list.

provenance has one row per constant, rule and scene item: the value, spread
and n where there is one, the kind ("measured", "trade default" or
"MISSING ...") and the photo or clip IDs behind it. problems lists every row
that is not cleanly measured; install.py prints it and exits 1 when it is
not empty.

Trade defaults: parts no photo shows well enough to measure and that only
need to be present (the back panel, shelf set-backs, the bar section, the
pedestal foot plate, stretcher and chair stock). They are common joinery
sizes in mm. The bar's stand-off is measured (units.bar_facts), and so is
everything else the twin's size and placement depend on.

Fallbacks: a measured constant that no view resolved on this survey (only the
worktop upstand thickness, FALLBACK_FROM) takes the measured thickness of the
board it is commonly cut from, so the twin still builds and the rest of it
can be graded. Its row stays in problems, so install still exits 1.
"""

from __future__ import annotations

TRADE_DEFAULTS_MM = {
    "BACK_T": (6, "back panel, set into the sides"),
    "SHELF_SET": (20, "open shelf set-back from the carcass front"),
    "CAB_SHELF_SET": (25, "cabinet shelf set-back behind the door"),
    "BAR_SECTION": (10, "bar handle section"),
    "FOOT_T": (25, "pedestal foot plate"),
    "STRETCHER_H": (40, "table stretcher height"),
    "STRETCHER_T": (20, "table stretcher thickness"),
    "SEAT_T": (25, "chair seat thickness"),
    "SLAT_T": (15, "chair back slat thickness"),
    "BACK_RAIL_T": (24, "chair back rail thickness"),
    "LOW_RAIL_H": (34, "chair low back rail height"),
    "CH_STR_H": (24, "chair stretcher height"),
    "CH_STR_T": (16, "chair stretcher thickness"),
}

# Measured constants that fall back on another measured constant when no view
# measures them: the twin still builds, and the row stays in the problems
# list (install exits 1).
FALLBACK_FROM = {
    "UPSTAND_T": ("DOOR_T", "upstand cut from the front board stock"),
}


def _src(sources: list, k: int = 4) -> str:
    if not sources:
        return "-"
    head = ", ".join(str(s).split("/")[-1] for s in sources[:k])
    more = f" +{len(sources) - k}" if len(sources) > k else ""
    return head + more


def run(ctx) -> dict:
    consts = (ctx.get("constants") or {}).get("constants", {})
    rules = ctx.get("rules") or {}
    kitchen = ctx.get("kitchen") or {}

    values: dict[str, float] = {}
    prov: list[dict] = []
    problems: list[str] = []
    for name, row in consts.items():
        v = row.get("value")
        status = row.get("status", "missing")
        if v is not None:
            values[name] = float(v)
        prov.append(
            {
                "what": "constant",
                "name": name,
                "value": v,
                "spread": row.get("spread"),
                "n": row.get("n", 0),
                "kind": row.get("kind", status),
                "status": status,
                "sources": row.get("sources", []),
                "source_ids": _src(row.get("sources", [])),
            }
        )
        if status != "measured":
            problems.append(f"constant {name}: {row.get('kind', status)}")
        if v is None and name in FALLBACK_FROM:
            src, what = FALLBACK_FROM[name]
            sv = (consts.get(src) or {}).get("value")
            if sv is not None:
                v = values[name] = float(sv)
                prov[-1].update(value=v, kind=f"not measured, taken from {src}: {what}")
        if v is None:
            problems.append(f"constant {name}: no value at all; the twin cannot build")
    for name, (mm, what) in TRADE_DEFAULTS_MM.items():
        if name in values:
            continue
        values[name] = mm / 1000.0
        prov.append(
            {
                "what": "constant",
                "name": name,
                "value": mm / 1000.0,
                "spread": None,
                "n": 0,
                "kind": "trade default",
                "status": "trade default",
                "sources": [],
                "source_ids": what,
            }
        )

    rule_params = {}
    for key, r in (rules.get("rules") or {}).items():
        rule_params[key] = {
            "driver": r.get("driver"),
            "threshold": r.get("threshold"),
            "below": r.get("below"),
            "above": r.get("above"),
        }
        labelled = [f"{u['folder']}={u['label']}" for u in r.get("units", [])]
        prov.append(
            {
                "what": "rule",
                "name": key,
                "value": r.get("threshold"),
                "spread": r.get("margin"),
                "n": len(labelled),
                "kind": f"measured: {r.get('driver')} >= threshold -> {r.get('above')}, "
                f"else {r.get('below')}",
                "status": r.get("status"),
                "sources": labelled,
                "source_ids": _src(labelled, 6),
            }
        )
        if r.get("status") != "ok":
            problems.append(f"rule {key}: {r.get('status')} ({r.get('why', '')})")

    hinge = rules.get("hinge") or {}
    if hinge.get("sign") not in (-1, 1):
        # no single-door clip gave a side: the twin needs one, and any default
        # would be a guess at the maker's choice
        raise RuntimeError(
            "emit: no single-door clip shows which edge the hinges are on "
            f"({hinge.get('n', 0)} readings, side {hinge.get('side')}); "
            "the hinge side cannot be inferred"
        )
    prov.append(
        {
            "what": "hinge",
            "name": "single-door hinge edge",
            "value": hinge.get("sign"),
            "spread": None,
            "n": hinge.get("n", 0),
            "kind": f"measured: {hinge.get('side')} as seen from the front, "
            f"clips agree {hinge.get('agree')}",
            "status": hinge.get("status"),
            "sources": hinge.get("sources", []),
            "source_ids": _src(hinge.get("sources", [])),
        }
    )
    if hinge.get("status") != "ok":
        problems.append("single-door hinge side: clips disagree or too few")
    shelves = rules.get("bookcase") or {"k": None, "status": "failed"}
    if shelves.get("k") is None:
        # no labelled bookcase with its height and the joinery sizes: any
        # offset would be a guess at the maker's rule
        raise RuntimeError(
            "emit: the bookcase shelf-count offset has no labelled bookcase or "
            f"joinery size to fit ({shelves.get('why', 'no rule')})"
        )
    prov.append(
        {
            "what": "bookcase",
            "name": "shelf-count offset",
            "value": shelves.get("k"),
            "spread": None,
            "n": shelves.get("n", 0),
            "kind": f"measured: reproduces {shelves.get('matched')} of {shelves.get('n')} "
            "labelled bookcases",
            "status": shelves.get("status"),
            "sources": shelves.get("units", []),
            "source_ids": _src(shelves.get("units", [])),
        }
    )
    if shelves.get("status") != "ok":
        problems.append(
            "bookcase shelf rule: no offset reproduces every labelled bookcase"
        )

    items = ((kitchen.get("scene") or {}).get("items")) or []
    kprov = {p.get("id"): p.get("source", "") for p in kitchen.get("provenance", [])}
    for it in items:
        prov.append(
            {
                "what": "item",
                "name": it.get("id"),
                "value": it.get("params"),
                "spread": None,
                "n": 1,
                "kind": kprov.get(it.get("id")) or "measured",
                "status": "measured",
                "sources": [],
                "source_ids": it.get("family", ""),
            }
        )
    if not items:
        problems.append("kitchen: no scene items")

    params = {
        "constants": values,
        "rules": rule_params,
        "hinge": {"sign": int(hinge["sign"])},
        "bookcase": {"k": int(shelves["k"])},
    }
    ctx.log(
        f"emit: {len(values)} constants, {len(rule_params)} rules, {len(items)} items, "
        f"{len(problems)} problems"
    )
    return {"params": params, "scene": items, "provenance": prov, "problems": problems}
