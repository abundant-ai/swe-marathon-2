"""Comparison of a validation report with the expected report for one asset, and the family-weighted reward."""

import json
import os

FAMILY_WEIGHTS = {"F1": 0.15, "F2": 0.25, "F3": 0.25, "F4": 0.30}
CRJSON_WEIGHT = 0.05
W_SUCCESS, W_STATES, W_VERDICT = 0.15, 0.10, 0.10
CATEGORIES = ("success", "informational", "failure")
STATES = {"Trusted", "Valid", "WellFormed", "Rejected"}
VERDICTS = {"Trusted", "Valid", "Invalid", "NoCredentials"}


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
    """(fi, success) sets of status and delta entries from a report; unknown codes are ignored."""
    fi, su = set(), set()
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
                    _add(e, (label, cat), cat, fi, su)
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
                    _add(
                        e,
                        (label, "delta", d["ingredientAssertionURI"], cat),
                        cat,
                        fi,
                        su,
                    )
    return fi, su


def _add(e, key, cat, fi, su):
    if (
        not isinstance(e, dict)
        or not isinstance(e.get("code"), str)
        or e["code"] not in CODES
    ):
        return
    url = e.get("url") if isinstance(e.get("url"), str) else ""
    (su if cat == "success" else fi).add(key + (e["code"], url))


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


def _canon_manifest(m):
    if not isinstance(m, dict):
        return None
    c = {
        k: v for k, v in m.items() if k not in ("validationResults", "ingredientDeltas")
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
        return 0.0, c, {"parsed": False}
    a_fi, a_su = entries(agent)
    g_fi, g_su = entries(gold)
    j_s = jaccard(a_su, g_su)
    if g_fi:
        j_fi = jaccard(a_fi, g_fi)
    else:
        j_fi = 1.0 if not a_fi and j_s >= 0.5 else 0.0
    st = states_share(agent, gold)
    av = verdict_ok(agent, gold)
    s = j_fi * (
        (1 - W_SUCCESS - W_STATES - W_VERDICT)
        + W_SUCCESS * j_s
        + W_STATES * st
        + W_VERDICT * av
    )
    c = crjson_share(agent, gold)
    detail = {
        "parsed": True,
        "j_fi": round(j_fi, 6),
        "j_s": round(j_s, 6),
        "states": round(st, 6),
        "verdict": av,
        "missing": sorted(_short(e) for e in g_fi - a_fi)[:20],
        "extra": sorted(_short(e) for e in a_fi - g_fi)[:20],
    }
    return s, c, detail


def _short(e):
    return "|".join(str(x) for x in e)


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
