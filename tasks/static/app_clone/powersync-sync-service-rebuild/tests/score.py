"""Unit scores per family, against the recorded expected results. Pure functions, no I/O.

Every unit is scored on its own: a unit whose comparison fails for any reason scores 0 and is
listed, and the rest of its family is still scored.
"""

import collections
import json

from harness import canon, gold

WEIGHTS = {"p1a": 34, "p1b": 7, "p1c": 21, "p2": 8, "p3": 16, "p4": 9, "p5": 5}
KEEP_FAILURES = 200


def _note(failures, item):
    if len(failures) < KEEP_FAILURES:
        failures.append(item)


def _match(g, c):
    """Pair candidate diagnostics with expected ones: (number matched, candidates left over).
    A free expected diagnostic (text that does not parse) is matched on level and start offset,
    any other on level, start and end offset. Each candidate diagnostic is used once."""
    free = g.get("free") or [False] * len(g["errors"])
    pool = collections.Counter(tuple(e[:3]) for e in c["errors"])
    matched = 0
    loose = []
    for e, f in zip(g["errors"], free):
        if f:
            loose.append(e)
            continue
        k = tuple(e[:3])
        if pool[k] > 0:
            pool[k] -= 1
            matched += 1
    for e in loose:
        for k in list(pool):
            if pool[k] > 0 and k[0] == e[0] and k[1] == e[1]:
                pool[k] -= 1
                matched += 1
                break
    return matched, sum(pool.values())


def p1a_unit(g, c):
    """0.25 for the verdict with its anchor, 1.0 when every diagnostic and the table listing match."""
    if not isinstance(c, dict) or not isinstance(c.get("errors"), list):
        return 0.0
    free = g.get("free") or [False] * len(g["errors"])
    g_fatal = [(e, f) for e, f in zip(g["errors"], free) if e[0] == "fatal"]
    c_fatal = [e for e in c["errors"] if e[0] == "fatal"]
    if bool(g_fatal) != bool(c_fatal):
        return 0.0
    tables_ok = g["tables"] == c["tables"]
    if not g_fatal:
        anchored = tables_ok
    else:
        anchored = any(
            ce[1] == ge[1] and (f or ce[2] == ge[2])
            for ge, f in g_fatal
            for ce in c_fatal
        )
    if not anchored:
        return 0.0
    matched, extra = _match(g, c)
    exact = tables_ok and matched == len(g["errors"]) and extra == 0
    return 1.0 if exact else 0.25


def p1b_matches(g, c):
    """How many of the expected diagnostics outside the free ones have a candidate diagnostic with
    the same level, span and normalised message (each candidate diagnostic used once)."""
    if not isinstance(c, dict) or not isinstance(c.get("errors"), list):
        return 0
    free = g.get("free") or [False] * len(g["errors"])
    have = collections.Counter(tuple(e) for e in c["errors"])
    n = 0
    for e, f in zip(g["errors"], free):
        if f:
            continue
        k = tuple(e)
        if have[k] > 0:
            have[k] -= 1
            n += 1
    return n


def p1b_denominator(g):
    free = g.get("free") or [False] * len(g["errors"])
    return sum(1 for f in free if not f)


def score_p1(gold_p1, cand_p1):
    a_total = 0.0
    b_total = 0
    b_den = 0
    failures = []
    for doc_id, g in sorted(gold_p1.items()):
        b_den += p1b_denominator(g)
        cand = cand_p1.get(doc_id)
        try:
            a = p1a_unit(g, cand)
            b = p1b_matches(g, cand)
        except Exception as e:  # noqa: BLE001 - an answer that cannot be compared scores 0
            a, b = 0.0, 0
            _note(failures, {"unit": doc_id, "score": 0.0, "fault": type(e).__name__})
        a_total += a
        b_total += b
        if a < 1.0:
            why = cand.get("error") if isinstance(cand, dict) else None
            _note(failures, {"unit": doc_id, "score": a, "error": why})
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
            _note(
                failures,
                {
                    "unit": case_id,
                    "error": rec.get("error") if isinstance(rec, dict) else None,
                },
            )
            continue
        try:
            tprof = gold.load_profile(entry["profile"])
            lab = canon.labels(tprof, canon.profile(rec))[1]
            got = gold.session_units(fam, None, rec, lab)
        except Exception as e:  # noqa: BLE001 - a session that cannot be read scores 0
            _note(failures, {"unit": case_id, "fault": type(e).__name__})
            continue
        for u, want in sorted(units.items()):
            s = 0.0
            try:
                t = got.get(u)
                if t is not None and t == want:
                    s = 1.0
                elif t is not None and partial is not None and partial(t, want):
                    s = 0.3
            except Exception:  # noqa: BLE001 - a unit that cannot be compared scores 0
                s = 0.0
            total += s
            if s < 1.0:
                _note(
                    failures,
                    {
                        "unit": f"{case_id}/{u}",
                        "score": s,
                        "session_error": rec.get("error"),
                    },
                )
    return (total, den), failures


def p1c_partial(t, want):
    try:
        return gold.p1c_union(t) == gold.p1c_union(want)
    except (ValueError, KeyError, TypeError):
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
            _note(
                failures,
                {
                    "unit": case_id,
                    "error": rec.get("error") if isinstance(rec, dict) else None,
                },
            )
            continue
        try:
            case = cases[case_id]
            got = gold.p4_units(rec, case["table"], case["columns"])
        except Exception as e:  # noqa: BLE001 - a session that cannot be read scores 0
            _note(failures, {"unit": case_id, "fault": type(e).__name__})
            continue
        for u, want in sorted(units.items()):
            s = 1.0 if got.get(u) == want else 0.0
            total += s
            if s < 1.0:
                _note(failures, {"unit": f"{case_id}/{u}"})
    return (total, den), failures


def p2_unit(truth, conn_rec, uploads):
    """1 when every complete checkpoint the client saw is a state the reference reached at or after
    every earlier one, no later than the session had got to, never before the client's latest
    (re)connection nor before an acknowledged upload, with no checksum or protocol fault, and the
    final state is right; 0.4 when only the final state is right."""
    T = {}
    for p, key in truth.items():
        T.setdefault(int(p), set()).add(key)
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
                    rec.get("error") if isinstance(rec, dict) else "no session",
                )
            else:
                try:
                    crec = dict(rec["conns"].get(conn) or {})
                    crec["barrier_states"] = (rec.get("truth") or {}).get(conn) or []
                    ups = [u for u in rec.get("uploads") or [] if u.get("conn") == conn]
                    s, why = p2_unit(truth, crec, ups)
                except Exception as e:  # noqa: BLE001 - a client that cannot be read scores 0
                    s, why = 0.0, "unreadable: " + type(e).__name__
            total += s
            if s < 1.0:
                _note(
                    failures,
                    {
                        "unit": f"{case_id}/{conn}",
                        "score": s,
                        "why": why,
                        "session_error": rec.get("error")
                        if isinstance(rec, dict)
                        else None,
                    },
                )
    return (total, den), failures


def score_p5(res, limits):
    """Two targets: every user's whole share held within the initial limit; and the commit lag's
    95th percentile within its limit with the service's memory within its limit throughout."""
    res = res if isinstance(res, dict) else {}
    initial_ok = (
        res.get("initial_s") is not None and res["initial_s"] <= limits["initial_s"]
    )
    lag = res.get("lag_p95_s")
    rss = res.get("rss_max") or 0
    lag_ok = (
        initial_ok
        and lag is not None
        and lag <= limits["lag_p95_s"]
        and 0 < rss <= limits["rss_bytes"]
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
