"""Count a session's results against the expected answers, graph and survival checks.

Raw metrics:
- priced_k for request sets k = 1..6: (c - w) / N, where N counts the requests of the set that have
  an answer, c the right answers to them, and w the answers given that are not right (to any
  request, including one that has no answer). An abstention counts neither way and a missing answer
  is an abstention, so blanket abstention scores 0 and guessing scores below it.
- E: evidence F1 over requests whose expected answer has evidence; 0 unless the answer is right.
- G_er: keyed B-cubed F1 of the exported customers. Precision is taken over every exported record
  (a record that is not on file counts 0), recall over every record on file (a record missing from
  the export counts 0), and a record counts only when its exported customer carries the key of its
  expected customer.
- G_er_contested: the same, over the records whose customer the guide's rules decide differently
  from the plausible misreadings of them (graph["contested"]).
- G_tr: the mean over edge types, with EDGE_WEIGHTS, of the F1 of the exported edges of that type
  against the expected ones, exact on all five fields.
- S: the mean over the survival families of the share of checks passed: gone (a deleted or
  merged-away record is neither exported nor cited after its night), merge (the surviving record's
  exported customer has the expected key and exactly the expected records), moved (a contract's
  holder or a ticket's customer that changed is exported as expected; a contract that belongs to
  nobody must still be exported with its tier and services). The gone and moved shares are
  multiplied by the share of expected edges exported, so an export without edges earns nothing
  there.

Delivered files are read with fixed bounds: answers only for the expected request ids and at most
MAX_ANSWER_BYTES per file, the export at most EXPORT_FACTOR times the expected number of lines and
MAX_EXPORT_BYTES per file; lines over MAX_LINE_BYTES or not JSON objects are skipped.

The reward normalises each metric between its anchor b and the expected result 1:
n(x) = clip((x - b - D) / (1 - b - D), 0, 1), weighted as WEIGHTS. The anchor of a metric is the best
result on it of the unchanged service and of the trivial deliveries (nothing, blanket abstention,
one constant answer, every record alone, one customer for every record, records without edges), so
only work beyond all of them counts, and only the expected result scores 1. A metric whose span
1 - b - D is under MIN_SPAN is left out and its weight spread over the others.
"""

from __future__ import annotations

import json
import os
from decimal import Decimal, InvalidOperation

SETS = (1, 2, 3, 4, 5, 6)
WEIGHTS = {
    "priced_1": 0.04,
    "priced_2": 0.05,
    "priced_3": 0.06,
    "priced_4": 0.06,
    "priced_5": 0.07,
    "priced_6": 0.07,
    "E": 0.08,
    "G_er": 0.05,
    "G_er_contested": 0.25,
    "G_tr": 0.07,
    "S": 0.20,
}
EDGE_WEIGHTS = {
    "holds": 0.20,
    "raised": 0.20,
    "affected": 0.20,
    "tier": 0.15,
    "covers": 0.15,
    "owns": 0.10,
}
D = 0.01
MIN_SPAN = 0.05
CAP = 5
MAX_LINE_BYTES = 64 << 10
MAX_ANSWER_BYTES = 16 << 20
MAX_EXPORT_BYTES = 64 << 20
EXPORT_FACTOR = 4


def read_jsonl(path, most=None, max_bytes=MAX_ANSWER_BYTES):
    """JSON objects from a file, one per line, within the bounds; a line over MAX_LINE_BYTES is
    read past without being kept."""
    out = []
    seen = 0
    try:
        with open(path, "rb") as f:
            while most is None or len(out) < most:
                raw = f.readline(MAX_LINE_BYTES + 1)
                if not raw:
                    break
                seen += len(raw)
                if seen > max_bytes:
                    break
                if len(raw) > MAX_LINE_BYTES:
                    while raw and not raw.endswith(b"\n"):
                        raw = f.readline(MAX_LINE_BYTES + 1)
                        seen += len(raw)
                        if seen > max_bytes:
                            return out
                    continue
                try:
                    obj = json.loads(raw.decode("utf-8"))
                except (ValueError, UnicodeDecodeError, RecursionError):
                    continue
                if isinstance(obj, dict):
                    out.append(obj)
    except OSError:
        pass
    return out


def answers_by_id(paths, wanted=None):
    """The first answer to each request id (only ids in `wanted`, when given)."""
    got = {}
    for p in paths:
        for a in read_jsonl(p):
            rid = a.get("id")
            if (
                isinstance(rid, str)
                and rid not in got
                and (wanted is None or rid in wanted)
            ):
                got[rid] = a
    return got


def is_abstention(a):
    return a is None or a.get("abstain") is True


def is_money(text):
    return (
        text.count(".") == 1
        and text.replace(".", "").isdigit()
        and len(text.split(".")[1]) == 2
    )


def same_value(gold, value):
    if gold is None:
        return value is None
    if isinstance(gold, bool):
        return value is gold
    if isinstance(gold, int):
        return isinstance(value, int) and not isinstance(value, bool) and value == gold
    if isinstance(gold, dict):
        return (
            isinstance(value, dict)
            and set(value) == set(gold)
            and all(same_value(gold[k], value[k]) for k in gold)
        )
    if isinstance(gold, list):
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            return False
        return sorted(set(value)) == gold and len(value) == len(set(value))
    if isinstance(gold, str):
        if is_money(gold):
            if isinstance(value, bool) or not isinstance(value, (str, int, float)):
                return False
            try:
                return Decimal(str(value).strip()) == Decimal(gold)
            except InvalidOperation:
                return False
        return isinstance(value, str) and value.strip() == gold
    return False


def right_answer(g, a):
    """Whether an answer given (not an abstention) to an answerable request is right."""
    return (
        a is not None
        and a.get("abstain") is False
        and same_value(g["value"], a.get("value"))
    )


def answer_metrics(gold, answers):
    out = {}
    for k in SETS:
        rows = [g for g in gold if g["set"] == k]
        if not rows:
            continue
        n = c = w = 0
        for g in rows:
            a = answers.get(g["id"])
            if not g["abstain"]:
                n += 1
            if is_abstention(a):
                continue
            if not g["abstain"] and right_answer(g, a):
                c += 1
            else:
                w += 1
        out[f"priced_{k}"] = (c - w) / n if n else 1.0
        out[f"counts_{k}"] = {
            "answerable": n,
            "right": c,
            "wrong": w,
            "requests": len(rows),
        }
    return out


def evidence_metric(gold, answers):
    total, n = 0.0, 0
    for g in gold:
        if g["abstain"] or not g.get("evidence"):
            continue
        n += 1
        a = answers.get(g["id"])
        if not right_answer(g, a):
            continue
        cited = a.get("evidence")
        if (
            not isinstance(cited, list)
            or not cited
            or len(cited) > CAP
            or not all(isinstance(x, str) for x in cited)
        ):
            continue
        cited = set(cited)
        support = set()
        for alts in g["evidence"]:
            support.update(alts)
        recall = sum(1 for alts in g["evidence"] if cited & set(alts)) / len(
            g["evidence"]
        )
        precision = len(cited & support) / len(cited)
        if recall + precision:
            total += 2 * recall * precision / (recall + precision)
    return total / n if n else 1.0


def read_export(export_dir, graph):
    if not export_dir:
        return [], []
    customers = read_jsonl(
        os.path.join(export_dir, "customers.jsonl"),
        most=EXPORT_FACTOR * len(graph["customers"]) + 100,
        max_bytes=MAX_EXPORT_BYTES,
    )
    edges = read_jsonl(
        os.path.join(export_dir, "edges.jsonl"),
        most=EXPORT_FACTOR * len(graph["edges"]) + 100,
        max_bytes=MAX_EXPORT_BYTES,
    )
    return customers, edges


def exported_customers(customers):
    """record -> (index of its exported customer, that customer's key); members of each.
    A record listed twice counts where it is first listed."""
    where, members, keys = {}, {}, {}
    for i, c in enumerate(customers):
        recs = c.get("records")
        if not isinstance(recs, list):
            continue
        keys[i] = c.get("key") if isinstance(c.get("key"), str) else None
        for r in recs:
            if isinstance(r, str) and r not in where:
                where[r] = i
                members.setdefault(i, set()).add(r)
    return where, members, keys


def bcubed(gold_customers, customers, only=None):
    """Keyed B-cubed F1 (see the module notes); `only` limits both sides to those records."""
    gold_of, gold_key, gold_members = {}, {}, {}
    for i, c in enumerate(gold_customers):
        gold_key[i] = c["key"]
        for r in c["records"]:
            gold_of[r] = i
            gold_members.setdefault(i, set()).add(r)
    where, members, keys = exported_customers(customers)
    scope_g = [r for r in gold_of if only is None or r in only]
    scope_p = [r for r in where if only is None or r in only]
    if not scope_g:
        return 0.0 if scope_p else 1.0

    def overlap(r):
        if r not in gold_of or r not in where:
            return None
        g, p = gold_of[r], where[r]
        if keys[p] != gold_key[g]:
            return None
        return len(members[p] & gold_members[g]), len(members[p]), len(gold_members[g])

    prec = rec = 0.0
    for r in scope_p:
        o = overlap(r)
        if o:
            prec += o[0] / o[1]
    for r in scope_g:
        o = overlap(r)
        if o:
            rec += o[0] / o[2]
    prec = prec / len(scope_p) if scope_p else 0.0
    rec /= len(scope_g)
    return 2 * prec * rec / (prec + rec) if prec + rec else 0.0


def edge_key(e):
    vals = [e.get(k) for k in ("type", "from", "to", "from_date", "to_date")]
    if not all(v is None or isinstance(v, str) for v in vals):
        return None
    return tuple(vals)


def f1(gold, pred):
    if not gold and not pred:
        return 1.0
    hit = len(gold & pred)
    if not hit:
        return 0.0
    p, r = hit / len(pred), hit / len(gold)
    return 2 * p * r / (p + r)


def edge_metric(gold_edges, edges):
    """The weighted mean over edge types of the per-type F1; {type: F1}."""
    gold, pred = {}, {}
    for e in gold_edges:
        gold.setdefault(e["type"], set()).add(edge_key(e))
    for e in edges:
        k = edge_key(e)
        if k is not None and k[0] in EDGE_WEIGHTS:
            pred.setdefault(k[0], set()).add(k)
    per = {t: f1(gold.get(t, set()), pred.get(t, set())) for t in EDGE_WEIGHTS}
    return sum(EDGE_WEIGHTS[t] * per[t] for t in EDGE_WEIGHTS), per


def survival(checks, customers, edges, gold, answers, gold_edges):
    where, members, keys = exported_customers(customers)
    ends = set()
    holds, raised, described = {}, {}, set()
    for e in edges:
        k = edge_key(e)
        if k is None:
            continue
        ends.update(x for x in k[1:3] if x)
        if k[0] == "holds":
            holds.setdefault(k[2], set()).add(k[1])
        elif k[0] == "raised":
            raised.setdefault(k[1], set()).add(k[2])
        elif k[0] in ("tier", "covers"):
            described.add(k[1])
    cited_after = {night: set() for night in SETS[:-1]}
    for g in gold:
        a = answers.get(g["id"])
        ev = (
            a.get("evidence")
            if isinstance(a, dict) and isinstance(a.get("evidence"), list)
            else []
        )
        ev = {x for x in ev if isinstance(x, str)}
        for night in cited_after:
            if g["set"] > night:
                cited_after[night] |= ev
    expected = {edge_key(e) for e in gold_edges}
    recall = (
        len(expected & {edge_key(e) for e in edges}) / len(expected)
        if expected
        else 1.0
    )
    fam = {}
    for ch in checks:
        f = ch["family"]
        if f == "gone":
            ok = (
                ch["id"] not in where
                and ch["id"] not in ends
                and ch["id"] not in cited_after[ch["night"]]
            )
        elif f == "merge":
            i = where.get(ch["winner"])
            ok = (
                ch["loser"] not in where
                and i is not None
                and keys[i] == ch["key"]
                and members[i] == set(ch["records"])
            )
        else:
            seen = (
                holds.get(ch["id"], set())
                if ch["edge"] == "holds"
                else raised.get(ch["id"], set())
            )
            if ch["key"]:
                ok = seen == {ch["key"]}
            else:
                ok = not seen and (ch["edge"] != "holds" or ch["id"] in described)
        fam.setdefault(f, []).append(ok)
    shares = {f: sum(v) / len(v) for f, v in fam.items()}
    for f in ("gone", "moved"):
        if f in shares:
            shares[f] *= recall
    return (sum(shares.values()) / len(shares) if shares else 1.0), shares


def raw_metrics(gold, answers, graph, checks, export_dir):
    out = answer_metrics(gold, answers)
    out["E"] = evidence_metric(gold, answers)
    customers, edges = read_export(export_dir, graph)
    out["G_er"] = bcubed(graph["customers"], customers)
    out["G_er_contested"] = bcubed(
        graph["customers"], customers, only=set(graph["contested"])
    )
    out["G_tr"], out["G_tr_types"] = edge_metric(graph["edges"], edges)
    out["S"], out["S_families"] = survival(
        checks, customers, edges, gold, answers, graph["edges"]
    )
    out["export"] = {"customers": len(customers), "edges": len(edges)}
    return out


def reward(raw, anchors):
    used, parts = {}, {}
    for m, w in WEIGHTS.items():
        b = anchors.get(m, 0.0)
        span = 1.0 - b - D
        if span < MIN_SPAN:
            parts[m] = {"raw": raw[m], "base": b, "left_out": True}
            continue
        n = min(1.0, max(0.0, (raw[m] - b - D) / span))
        used[m] = w
        parts[m] = {"raw": raw[m], "base": b, "n": n, "weight": w}
    total_w = sum(used.values())
    r = sum(parts[m]["n"] * w for m, w in used.items()) / total_w if total_w else 0.0
    for m, w in used.items():
        parts[m]["weight_used"] = w / total_w
    return r, parts
