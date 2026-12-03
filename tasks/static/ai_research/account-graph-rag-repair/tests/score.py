"""Count a session's results against the expected answers, graph and survival checks.

Raw metrics (each in [0, 1]):
- acc_k, priced_k for request sets k = 1..4: c/N and max(0, (c - w)/N), where N counts the requests
  of the set that have an answer, c the right answers to them, and w the answers given that are not
  right (to any request, including one that has no answer). An abstention counts neither way, and a
  missing answer is an abstention.
- E: evidence F1 over requests whose expected answer has evidence; 0 unless the answer is right.
- G_er: B-cubed F1 of the exported customers over the CRM records on file.
- G_tr: F1 of the exported edges against the expected edges, exact on all five fields.
- S: the mean, over the families present, of the share of checks passed: gone (a deleted or
  merged-away record is neither exported nor cited after its night; this share is multiplied by
  the share of expected edges exported, so an empty export earns nothing here), merge (the
  surviving record's customer has the expected key) and moved (a contract's holder or a ticket's
  customer that changed, to another customer or to nobody, is exported as expected).

Delivered files are read with fixed bounds: answers only for the expected request ids and at most
MAX_ANSWER_BYTES per file, the export at most EXPORT_FACTOR times the expected number of lines and
MAX_EXPORT_BYTES per file; lines over MAX_LINE_BYTES or not JSON objects are skipped.

The reward normalises each metric between the unchanged service (b) and the expected results (1):
n(x) = clip((x - b - D) / (1 - b - D), 0, 1), weighted as WEIGHTS; only a result D above the
unchanged service's counts, and only the expected result scores 1. A metric whose span 1 - b - D is
under MIN_SPAN is left out and its weight spread over the others.
"""

from __future__ import annotations

import json
import os
from decimal import Decimal, InvalidOperation

SETS = (1, 2, 3, 4)
WEIGHTS = {
    "acc_1": 0.05,
    "priced_1": 0.05,
    "acc_2": 0.05,
    "priced_2": 0.05,
    "acc_3": 0.075,
    "priced_3": 0.075,
    "acc_4": 0.075,
    "priced_4": 0.075,
    "E": 0.10,
    "G_er": 0.10,
    "G_tr": 0.10,
    "S": 0.20,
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


def same_value(gold, value):
    if isinstance(gold, bool):
        return value is gold
    if isinstance(gold, int):
        return isinstance(value, int) and not isinstance(value, bool) and value == gold
    if isinstance(gold, list):
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            return False
        return sorted(set(value)) == gold and len(value) == len(set(value))
    if isinstance(gold, str):
        if (
            gold.count(".") == 1
            and gold.replace(".", "").isdigit()
            and len(gold.split(".")[1]) == 2
        ):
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
            if is_abstention(a):
                n += 0 if g["abstain"] else 1
                continue
            if g["abstain"]:
                w += 1
                continue
            n += 1
            if right_answer(g, a):
                c += 1
            else:
                w += 1
        out[f"acc_{k}"] = c / n if n else 1.0
        out[f"priced_{k}"] = max(0.0, (c - w) / n) if n else 1.0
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


def bcubed(gold_customers, customers):
    gold_of = {}
    for i, c in enumerate(gold_customers):
        for r in c["records"]:
            gold_of[r] = i
    pred_of = {}
    for i, c in enumerate(customers):
        recs = c.get("records")
        if not isinstance(recs, list):
            continue
        for r in recs:
            if isinstance(r, str) and r in gold_of and r not in pred_of:
                pred_of[r] = i
    for r in gold_of:
        pred_of.setdefault(r, ("alone", r))
    pred_members, gold_members = {}, {}
    for r, g in gold_of.items():
        pred_members.setdefault(pred_of[r], set()).add(r)
        gold_members.setdefault(g, set()).add(r)
    if not gold_of:
        return 1.0
    p = r_ = 0.0
    for e in gold_of:
        both = len(pred_members[pred_of[e]] & gold_members[gold_of[e]])
        p += both / len(pred_members[pred_of[e]])
        r_ += both / len(gold_members[gold_of[e]])
    p /= len(gold_of)
    r_ /= len(gold_of)
    return 2 * p * r_ / (p + r_) if p + r_ else 0.0


def edge_key(e):
    vals = [e.get(k) for k in ("type", "from", "to", "from_date", "to_date")]
    if not all(v is None or isinstance(v, str) for v in vals):
        return None
    return tuple(vals)


def edge_f1(gold_edges, edges):
    gold = {edge_key(e) for e in gold_edges}
    pred = {k for k in (edge_key(e) for e in edges) if k is not None}
    if not gold and not pred:
        return 1.0
    hit = len(gold & pred)
    if not hit:
        return 0.0
    p, r = hit / len(pred), hit / len(gold)
    return 2 * p * r / (p + r)


def survival(checks, customers, edges, gold, answers, gold_edges):
    listed = set()
    key_of_record = {}
    for c in customers:
        recs = c.get("records") if isinstance(c.get("records"), list) else []
        for r in recs:
            if isinstance(r, str):
                listed.add(r)
                key_of_record.setdefault(r, c.get("key"))
    ends = set()
    holds, raised = {}, {}
    for e in edges:
        k = edge_key(e)
        if k is None:
            continue
        ends.update(x for x in k[1:3] if x)
        if k[0] == "holds":
            holds.setdefault(k[2], set()).add(k[1])
        elif k[0] == "raised":
            raised.setdefault(k[1], set()).add(k[2])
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
                ch["id"] not in listed
                and ch["id"] not in ends
                and ch["id"] not in cited_after[ch["night"]]
            )
        elif f == "merge":
            ok = (
                ch["loser"] not in listed
                and key_of_record.get(ch["winner"]) == ch["key"]
            )
        else:
            seen = (
                holds.get(ch["id"], set())
                if ch["edge"] == "holds"
                else raised.get(ch["id"], set())
            )
            ok = seen == ({ch["key"]} if ch["key"] else set())
        fam.setdefault(f, []).append(ok)
    shares = {f: sum(v) / len(v) for f, v in fam.items()}
    if "gone" in shares:
        shares["gone"] *= recall
    return (sum(shares.values()) / len(shares) if shares else 1.0), shares


def raw_metrics(gold, answers, graph, checks, export_dir):
    out = answer_metrics(gold, answers)
    out["E"] = evidence_metric(gold, answers)
    customers, edges = read_export(export_dir, graph)
    out["G_er"] = bcubed(graph["customers"], customers)
    out["G_tr"] = edge_f1(graph["edges"], edges)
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
