"""Unit scores per family, against the recorded expected results. Pure functions, no I/O."""

import collections
import json

from harness import canon, gold

WEIGHTS = {"p1a": 30, "p1b": 7, "p1c": 18, "p2": 12, "p3": 16, "p4": 12, "p5": 5}


def _key(e, parse):
    return (e[0], e[1]) if parse else (e[0], e[1], e[2])


def p1a_unit(g, c, parse):
    """0.25 for the verdict with its anchor, 1.0 when every diagnostic and the table listing match."""
    if not isinstance(c, dict) or "errors" not in c:
        return 0.0
    g_fatal = [e for e in g["errors"] if e[0] == "fatal"]
    c_fatal = [e for e in c["errors"] if e[0] == "fatal"]
    if bool(g_fatal) != bool(c_fatal):
        return 0.0
    tables_ok = g["tables"] == c["tables"]
    if not g_fatal:
        anchored = tables_ok
    else:
        spans = {_key(e, parse) for e in g_fatal}
        anchored = any(_key(e, parse) in spans for e in c_fatal)
    if not anchored:
        return 0.0
    exact = tables_ok and collections.Counter(
        _key(e, parse) for e in g["errors"]
    ) == collections.Counter(_key(e, parse) for e in c["errors"])
    return 1.0 if exact else 0.25


def p1b_matches(g, c):
    """How many of the expected diagnostics have a candidate diagnostic with the same level, span
    and normalised message (each candidate diagnostic used once)."""
    if not isinstance(c, dict) or "errors" not in c:
        return 0
    have = collections.Counter(tuple(e) for e in c["errors"])
    want = collections.Counter(tuple(e) for e in g["errors"])
    return sum(min(n, have[k]) for k, n in want.items())


def score_p1(gold_p1, cand_p1):
    a_total = 0.0
    b_total = 0
    b_den = 0
    failures = []
    for doc_id, entry in sorted(gold_p1.items()):
        variants = entry["variants"]
        parse = entry["parse"]
        cand = cand_p1.get(doc_id)
        a = max(p1a_unit(v, cand, parse) for v in variants)
        a_total += a
        if not parse:
            den = len(variants[0]["errors"])
            b_den += den
            b_total += min(den, max(p1b_matches(v, cand) for v in variants))
        if a < 1.0 and len(failures) < 200:
            failures.append({"unit": doc_id, "score": a})
    return {"p1a": (a_total, len(gold_p1)), "p1b": (float(b_total), b_den)}, failures


def score_labelled(fam, gold_fam, cand_recs, partial=None):
    """P1c and P3: units mapped through the session's bucket bijection."""
    total = 0.0
    den = 0
    failures = []
    for case_id, entry in sorted(gold_fam.items()):
        units = entry["units"]
        den += len(units)
        rec = cand_recs.get(case_id)
        if not isinstance(rec, dict) or "conns" not in rec:
            failures.append(
                {
                    "unit": case_id,
                    "error": (rec or {}).get("error")
                    if isinstance(rec, dict)
                    else None,
                }
            )
            continue
        tprof = gold.load_profile(entry["profile"])
        lab = canon.labels(tprof, canon.profile(rec))[1]
        got = gold.session_units(fam, None, rec, lab)
        for u, variants in sorted(units.items()):
            t = got.get(u)
            s = 0.0
            if t is not None and t in variants:
                s = 1.0
            elif t is not None and partial is not None and partial(t, variants):
                s = 0.3
            total += s
            if s < 1.0 and len(failures) < 200:
                failures.append(
                    {
                        "unit": f"{case_id}/{u}",
                        "score": s,
                        "session_error": rec.get("error"),
                    }
                )
    return (total, den), failures


def p1c_partial(t, variants):
    try:
        u = gold.p1c_union(t)
        return any(gold.p1c_union(v) == u for v in variants)
    except (ValueError, KeyError):
        return False


def score_p4(gold_p4, cand_recs, cases):
    total = 0.0
    den = 0
    failures = []
    for case_id, entry in sorted(gold_p4.items()):
        units = entry["units"]
        den += len(units)
        rec = cand_recs.get(case_id)
        if not isinstance(rec, dict) or "conns" not in rec:
            failures.append(
                {
                    "unit": case_id,
                    "error": (rec or {}).get("error")
                    if isinstance(rec, dict)
                    else None,
                }
            )
            continue
        case = cases[case_id]
        got = gold.p4_units(rec, case["table"], case["columns"])
        for u, variants in sorted(units.items()):
            s = 1.0 if got.get(u) in variants else 0.0
            total += s
            if s < 1.0 and len(failures) < 200:
                failures.append({"unit": f"{case_id}/{u}"})
    return (total, den), failures


def p2_unit(truth, conn_rec, uploads):
    """1 when every complete checkpoint the client saw is a state the reference reached at or after
    every earlier one, no later than the session had got to, never before the client's latest
    (re)connection nor before an acknowledged upload, with no checksum or protocol fault, and the
    final state is right; 0.4 when only the final state is right."""
    T = {int(p): set(keys) for p, keys in truth.items()}
    if not T or not isinstance(conn_rec, dict):
        return 0.0, "no states"
    final_pos = max(T)
    finals = [
        key for pos, key in (conn_rec.get("barrier_states") or []) if pos == final_pos
    ]
    final_ok = bool(finals) and finals[-1] in T[final_pos]
    if not final_ok:
        return 0.0, "final state differs"
    if conn_rec.get("failures"):
        return 0.4, "client fault: " + str(conn_rec["failures"][0])
    connects = sorted((c[1], c[0]) for c in (conn_rec.get("connects") or []))
    acks = [(u["pos"], u["wc"]) for u in uploads]
    k_prev = -1
    for snap in conn_rec.get("snapshots") or []:
        pos, wc, key = snap[0], snap[1], snap[2]
        idx = snap[3] if len(snap) > 3 else None
        floor = -1
        for line_idx, cpos in connects:
            if idx is None or line_idx < idx:
                floor = max(floor, cpos)
        for upos, w in acks:
            if wc is not None and w is not None and wc >= w:
                floor = max(floor, upos)
        lo = max(k_prev, floor)
        ks = sorted(k for k, keys in T.items() if key in keys and lo <= k <= pos)
        if not ks:
            return 0.4, f"state at op {pos} matches no reachable state"
        k_prev = ks[0]
    return 1.0, ""


def score_p2(gold_p2, cand_recs):
    total = 0.0
    den = 0
    failures = []
    for case_id, entry in sorted(gold_p2.items()):
        rec = cand_recs.get(case_id)
        for conn, truth in sorted(entry["truth"].items()):
            den += 1
            if not isinstance(rec, dict) or "conns" not in rec:
                s, why = (
                    0.0,
                    (rec or {}).get("error") if isinstance(rec, dict) else "no session",
                )
            else:
                crec = dict(rec["conns"].get(conn) or {})
                crec["barrier_states"] = (rec.get("truth") or {}).get(conn) or []
                ups = [u for u in rec.get("uploads") or [] if u.get("conn") == conn]
                s, why = p2_unit(truth, crec, ups)
            total += s
            if s < 1.0 and len(failures) < 200:
                failures.append(
                    {
                        "unit": f"{case_id}/{conn}",
                        "score": s,
                        "why": why,
                        "session_error": rec.get("error")
                        if isinstance(rec, dict)
                        else None,
                    }
                )
    return (total, den), failures


def score_p5(res, limits):
    initial_ok = (
        res.get("initial_s") is not None and res["initial_s"] <= limits["initial_s"]
    )
    lag = res.get("lag_p95_s")
    lag_ok = (
        lag is not None
        and lag <= limits["lag_p95_s"]
        and 0 < res.get("rss_max", 0) <= limits["rss_bytes"]
    )
    return (float(initial_ok) + float(lag_ok), 2), [
        {"initial_ok": initial_ok, "lag_ok": lag_ok, **res}
    ]


def reward(parts):
    """parts: {family: (sum of unit scores, denominator)} -> (reward, per-family fractions)."""
    fractions = {}
    total = 0.0
    for fam, w in WEIGHTS.items():
        s, n = parts.get(fam, (0.0, 0))
        frac = (s / n) if n else 0.0
        fractions[fam] = round(frac, 6)
        total += w * frac
    return round(total / 100.0, 6), fractions


def dumps(obj):
    return json.dumps(obj, ensure_ascii=False, indent=1, default=str)
