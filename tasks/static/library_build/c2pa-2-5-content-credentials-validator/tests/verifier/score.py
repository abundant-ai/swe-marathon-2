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
    """Share of the labels in either `states` map whose state the report gives as the gold does; 1 when both maps are
    empty. A state for a label the gold has no state for (a manifest that was not validated, or a label that is not in
    the store) enlarges the denominator and matches nothing."""
    gs = gold.get("states") or {}
    ast = agent.get("states") if isinstance(agent.get("states"), dict) else {}
    keys = set(gs) | set(ast)
    if not keys:
        return 1.0
    return sum(1 for k, v in gs.items() if k in ast and ast[k] == v) / len(keys)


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


def _manifest_list(report):
    crj = report.get("crjson") if isinstance(report.get("crjson"), dict) else {}
    ms = crj.get("manifests")
    return ms if isinstance(ms, list) else []


def manifest_labels(report):
    """The labels of `crjson.manifests` in order (None for an object without a text label)."""
    return [
        m["label"] if isinstance(m, dict) and isinstance(m.get("label"), str) else None
        for m in _manifest_list(report)
    ]


def crjson_share(agent, gold):
    """Positional comparison of every manifest object in `crjson.manifests` (without `validationResults` and
    `ingredientDeltas`): the share of positions, over the longer of the two lists, where the report's object equals the
    gold's. Every manifest of the store counts, validated or not, Rejected or not; order counts (active manifest first),
    and a missing, extra or repeated manifest object lowers the share. 1 when both lists are empty."""
    g = gold["crjson"]["manifests"]
    a = _manifest_list(agent)
    n = max(len(g), len(a))
    if n == 0:
        return 1.0
    return sum(1 for x, y in zip(a, g) if _canon_manifest(x) == _canon_manifest(y)) / n


def score_case(agent, gold):
    """Returns (s_a, C_a, detail). `agent` is the parsed report or None."""
    if not isinstance(agent, dict):
        return 0.0, 0.0, {"parsed": False, "exact": 0.0}
    a_d, a_r = entries(agent)
    g_d, g_r = entries(gold)
    j_r = jaccard(a_r, g_r)
    if g_d:
        j_d = jaccard(a_d, g_d)
    else:
        j_d = 1.0 if not a_d and j_r >= 0.5 else 0.0
    st = states_share(agent, gold)
    av = verdict_ok(agent, gold)
    same_list = manifest_labels(agent) == manifest_labels(gold)
    exact = (
        1.0
        if a_d == g_d and a_r == g_r and st == 1.0 and av == 1.0 and same_list
        else 0.0
    )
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
        "manifest_list": same_list,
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
    """per_case: id -> (s_a, C_a); families: id -> family. Fixed denominators from `families`: a case without a result
    counts 0 in its family and in the crJSON mean."""
    fam_sum = {f: 0.0 for f in FAMILY_WEIGHTS}
    fam_n = {f: 0 for f in FAMILY_WEIGHTS}
    c_sum, c_n = 0.0, 0
    for cid, fam in families.items():
        s, c = per_case.get(cid, (0.0, 0.0))
        fam_sum[fam] += s
        fam_n[fam] += 1
        c_sum += c or 0.0
        c_n += 1
    fam_mean = {f: (fam_sum[f] / fam_n[f] if fam_n[f] else 0.0) for f in FAMILY_WEIGHTS}
    c_mean = c_sum / c_n if c_n else 0.0
    total = CRJSON_WEIGHT * c_mean + sum(
        FAMILY_WEIGHTS[f] * fam_mean[f] for f in FAMILY_WEIGHTS
    )
    return total, fam_mean, c_mean
