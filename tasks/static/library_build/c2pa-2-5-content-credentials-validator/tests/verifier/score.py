"""Comparison of a validation report with the expected report for one asset, and the family-weighted reward.

Entries are (manifest label, category, code, url), with ingredient-delta entries keyed by their ingredient assertion
URI. They fall into two pools:
- defect entries: every failure entry and every informational entry except the two routine ones below;
- routine entries: success entries and the informational entries `signingCredential.ocsp.skipped` and
  `timeOfSigning.insideValidity`.
A delta entry falls into the pool its category and code would give a status entry: deltas in the success category,
and deltas on the two routine informational codes, are routine; the other informational and failure deltas are
defects.
"""

import heapq
import json
import os

FAMILY_WEIGHTS = {"F1": 0.10, "F2": 0.10, "F3": 0.40, "F4": 0.35}
CRJSON_WEIGHT = 0.05
W_EXACT = 0.50
W_ROUTINE, W_STATES, W_VERDICT = 0.12, 0.08, 0.10
CATEGORIES = ("success", "informational", "failure")
ROUTINE_INFORMATIONAL = {
    "signingCredential.ocsp.skipped",
    "timeOfSigning.insideValidity",
}


def load_codes():
    with open(
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "codes.txt"),
        encoding="utf-8",
    ) as f:
        return {line.strip() for line in f if line.strip()}


CODES = load_codes()


def _list(v):
    return v if isinstance(v, list) else []


def entries(report):
    """(defect, routine) sets of entries from a report; unknown codes are ignored."""
    defect, routine = set(), set()
    crj = report.get("crjson") if isinstance(report, dict) else None
    mans = crj.get("manifests") if isinstance(crj, dict) else None
    for m in _list(mans):
        if not isinstance(m, dict) or not isinstance(m.get("label"), str):
            continue
        label = m["label"]
        vr = m.get("validationResults")
        if isinstance(vr, dict):
            for cat in CATEGORIES:
                for e in _list(vr.get(cat)):
                    code, url = _code_url(e)
                    if code is None:
                        continue
                    key = (label, cat, code, url)
                    if cat == "success" or (
                        cat == "informational" and code in ROUTINE_INFORMATIONAL
                    ):
                        routine.add(key)
                    else:
                        defect.add(key)
        for d in _list(m.get("ingredientDeltas")):
            if not isinstance(d, dict) or not isinstance(
                d.get("ingredientAssertionURI"), str
            ):
                continue
            deltas = d.get("validationDeltas")
            if not isinstance(deltas, dict):
                continue
            for cat in CATEGORIES:
                for e in _list(deltas.get(cat)):
                    code, url = _code_url(e)
                    if code is None:
                        continue
                    key = (label, "delta", d["ingredientAssertionURI"], cat, code, url)
                    routine_entry = cat == "success" or (
                        cat == "informational" and code in ROUTINE_INFORMATIONAL
                    )
                    (routine if routine_entry else defect).add(key)
    return defect, routine


def _code_url(e):
    if (
        not isinstance(e, dict)
        or not isinstance(e.get("code"), str)
        or e["code"] not in CODES
    ):
        return None, None
    return e["code"], e.get("url") if isinstance(e.get("url"), str) else ""


def jaccard(agent, gold):
    union = agent | gold
    if not union:
        return 1.0
    return len(agent & gold) / len(union)


def states_share(agent, gold):
    gs = gold.get("states") or {}
    ast = agent.get("states") if isinstance(agent.get("states"), dict) else {}
    if not gs:
        return 1.0 if not ast else 0.0
    return sum(1 for k, v in gs.items() if ast.get(k) == v) / len(gs)


def verdict_ok(agent, gold):
    a = agent.get("asset") if isinstance(agent.get("asset"), dict) else {}
    g = gold["asset"]
    return (
        1.0
        if a.get("activeManifest") == g["activeManifest"]
        and a.get("verdict") == g["verdict"]
        else 0.0
    )


def _canon(v):
    """Integral floating-point numbers compare equal to integers; booleans stay distinct from numbers."""
    if isinstance(v, bool) or v is None or isinstance(v, (str, int)):
        return v
    if isinstance(v, float):
        return int(v) if v.is_integer() else v
    if isinstance(v, list):
        return [_canon(x) for x in v]
    if isinstance(v, dict):
        return {k: _canon(x) for k, x in v.items()}
    return v


def _canon_manifest(m):
    if not isinstance(m, dict):
        return None
    c = {
        k: _canon(v)
        for k, v in m.items()
        if k not in ("validationResults", "ingredientDeltas")
    }
    return json.dumps(c, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def crjson_share(agent, gold):
    """Share of the gold manifests that are validated and not Rejected whose crJSON object matches; None if none."""
    eligible = [
        m
        for m in gold["crjson"]["manifests"]
        if gold["states"].get(m["label"]) not in (None, "Rejected")
    ]
    if not eligible:
        return None
    crj = agent.get("crjson") if isinstance(agent.get("crjson"), dict) else {}
    by = {}
    for m in _list(crj.get("manifests")):
        if isinstance(m, dict) and isinstance(m.get("label"), str):
            by.setdefault(m["label"], m)
    ok = sum(
        1 for m in eligible if _canon_manifest(by.get(m["label"])) == _canon_manifest(m)
    )
    return ok / len(eligible)


def score_case(agent, gold):
    """Returns (s_a, C_a or None, detail). `agent` is the parsed report or None."""
    if not isinstance(agent, dict):
        c = 0.0 if crjson_share(gold, gold) is not None else None
        return 0.0, c, {"parsed": False, "exact": 0.0}
    a_d, a_r = entries(agent)
    g_d, g_r = entries(gold)
    j_r = jaccard(a_r, g_r)
    if g_d:
        j_d = jaccard(a_d, g_d)
    else:
        j_d = 1.0 if not a_d and j_r >= 0.5 else 0.0
    st = states_share(agent, gold)
    av = verdict_ok(agent, gold)
    exact = 1.0 if a_d == g_d and a_r == g_r and st == 1.0 and av == 1.0 else 0.0
    partial = j_d * (
        (1 - W_ROUTINE - W_STATES - W_VERDICT)
        + W_ROUTINE * j_r
        + W_STATES * st
        + W_VERDICT * av
    )
    s = W_EXACT * exact + (1 - W_EXACT) * partial
    c = crjson_share(agent, gold)
    detail = {
        "parsed": True,
        "exact": exact,
        "j_defect": round(j_d, 6),
        "j_routine": round(j_r, 6),
        "states": round(st, 6),
        "verdict": av,
        "missing_n": len(g_d - a_d),
        "extra_n": len(a_d - g_d),
        "missing": heapq.nsmallest(20, (_short(e) for e in g_d - a_d)),
        "extra": heapq.nsmallest(20, (_short(e) for e in a_d - g_d)),
    }
    return s, c, detail


def _short(e):
    """A bounded text form of an entry: each part (label, URI, code, url) cut to 256 characters."""
    return "|".join(str(x)[:256] for x in e)


def reward(per_case, families):
    """per_case: id -> (s_a, C_a); families: id -> family. Fixed denominators from `families`."""
    fam_sum = {f: 0.0 for f in FAMILY_WEIGHTS}
    fam_n = {f: 0 for f in FAMILY_WEIGHTS}
    c_sum, c_n = 0.0, 0
    for cid, fam in families.items():
        s, c = per_case.get(cid, (0.0, None))
        fam_sum[fam] += s
        fam_n[fam] += 1
        if c is not None:
            c_sum += c
            c_n += 1
    fam_mean = {f: (fam_sum[f] / fam_n[f] if fam_n[f] else 0.0) for f in FAMILY_WEIGHTS}
    c_mean = c_sum / c_n if c_n else 0.0
    total = CRJSON_WEIGHT * c_mean + sum(
        FAMILY_WEIGHTS[f] * fam_mean[f] for f in FAMILY_WEIGHTS
    )
    return total, fam_mean, c_mean
