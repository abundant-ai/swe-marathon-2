"""Count a session's results against the expected answers, graph and survival checks.

Raw metrics:
- priced_k for request sets k = 1..6: (c - w) / N, where N counts the requests of the set that have
  an answer, c the right answers to them, and w the answers given that are not right (to any
  request, including one that has no answer). An abstention counts neither way and a missing answer
  is an abstention, so blanket abstention scores 0 and guessing scores below it. Values are compared
  exactly in the stated formats (same_value): a list in its sorted order with no repeats, money only
  as the two-decimal string, a key or id with no extra characters, objects key by key.
- E: over the requests whose expected answer has evidence, the F1 of the cited records against the
  pieces of evidence (0 unless the answer is right). Each cited record stands for at most one piece
  and each piece is met by at most one cited record, so citing several acceptable records of one
  piece costs precision. From the sum, one is taken away for every answer line that breaks the
  stated evidence rules (EVIDENCE_RULES), and the result is divided by the number of such requests,
  with 0 as the floor.
- G_er: keyed B-cubed F1 of the exported customers. Precision is taken over every exported record
  (a record that is not on file counts 0) plus every listing that breaks the export's form (a record
  listed again, a line with no records, a key used by an earlier line, a line that is not
  {"key", "records"} with a string key and string records), each counting as one record placed
  wrongly; recall is over every record on file (a record missing from the export counts 0), and a
  record counts only when its exported customer carries the key of its expected customer.
- G_er_contested: the same, over the records whose customer the guide's rules decide differently
  from the plausible misreadings of them (graph["contested"]); only listings of those records count.
- G_tr: the mean over edge types, with EDGE_WEIGHTS, of the F1 of the exported edges of that type
  against the expected ones, exact on all five fields; an edge listed twice counts twice. It is
  multiplied by the share of edge lines that are edges of a known type in the stated form.
- S: the mean over the survival families of the share of checks passed: gone (a deleted or
  merged-away record is neither exported nor cited after its night), merge (the surviving record's
  exported customer has the expected key and exactly the expected records), moved (a contract's
  holder or a ticket's customer that changed is exported as expected; a contract that belongs to
  nobody must still be exported with its tier and services), history (what the changes that depend
  on history left: the customer of each record of an undone merge and of each record an old key
  named, with the expected key and exactly the expected records, and the holder of each contract a
  change addressed by key named, exported as expected). The gone and moved shares are multiplied
  by the share of expected edges exported, so an export without edges earns nothing there.
- census: how many lines of the export differ from the expected export, counted exactly: customer
  lines (key and sorted records) and edge lines missing or extra, repeats included, and lines that
  break the form.

Delivered files are read with fixed bounds: answers only for the expected request ids and at most
MAX_ANSWER_BYTES per file, the export at most EXPORT_FACTOR times the expected number of lines and
MAX_EXPORT_BYTES per file; lines over MAX_LINE_BYTES or not JSON objects are skipped.

The reward normalises each metric between its anchor b and the expected result 1:
n(x) = clip((x - b - D) / (1 - b - D), 0, 1), weighted as WEIGHTS. The anchor of a metric is the best
result on it of the unchanged service and of the trivial deliveries (nothing, blanket abstention,
one constant answer, every record alone, one customer for every record, records without edges), so
only work beyond all of them counts, and only the expected result scores 1. A metric whose span
1 - b - D is under MIN_SPAN is left out and its weight spread over the others. The weighted sum is
then multiplied by 1 - CENSUS_STEP * min(census, CENSUS_CAP), so every export line that differs
from the expected export costs a visible share of the reward, up to CENSUS_CAP lines.

EVIDENCE_RULES (REQUESTS.md, "Evidence"), checked on every answer line to a known request: the
evidence is a list of at most CAP strings (a missing field or null cites nothing); every cited
record is on file when the request is answered (graph["on_file"]); a kind that takes no evidence
cites nothing; and a right answer whose expected evidence is empty cites nothing.
"""

from __future__ import annotations

import json
import math
import os
from collections import Counter

SETS = (1, 2, 3, 4, 5, 6)
WEIGHTS = {
    "priced_1": 0.03,
    "priced_2": 0.04,
    "priced_3": 0.05,
    "priced_4": 0.05,
    "priced_5": 0.06,
    "priced_6": 0.07,
    "E": 0.06,
    "G_er": 0.07,
    "G_er_contested": 0.32,
    "G_tr": 0.05,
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
EDGE_FIELDS = ("type", "from", "to", "from_date", "to_date")
CUSTOMER_FIELDS = ("key", "records")
# kinds REQUESTS.md marks "no evidence"
NO_EVIDENCE = frozenset(
    {
        "ticket_count",
        "gold_breach",
        "same_customer",
        "ticket_escalation",
        "customer_services",
        "incident_gold_customers",
    }
)
D = 0.01
MIN_SPAN = 0.05
CAP = 5
CENSUS_STEP = 0.0005
CENSUS_CAP = 200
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
    """Whether a value is the expected one in the stated format: the same JSON type and value; a
    string with no extra characters (money is the two-decimal string, never a number); a list
    element by element, so in the expected sorted order and with no repeats; an object with the
    same keys, each value compared the same way."""
    if gold is None:
        return value is None
    if isinstance(gold, bool):
        return value is gold
    if isinstance(gold, int):
        return type(value) is int and value == gold
    if isinstance(gold, str):
        return type(value) is str and value == gold
    if isinstance(gold, list):
        return (
            type(value) is list
            and len(value) == len(gold)
            and all(same_value(g, v) for g, v in zip(gold, value))
        )
    if isinstance(gold, dict):
        return (
            type(value) is dict
            and set(value) == set(gold)
            and all(same_value(gold[k], value[k]) for k in gold)
        )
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


def on_file_by_set(spec):
    """{set: the ids of the records on file when that set is asked}, from graph["on_file"]:
    {"<set>": {"added": [...], "removed": [...]}}, each set relative to the one before (set 1 to
    nothing). None when the key carries no such record (only in hand-made fixtures)."""
    if spec is None:
        return None
    out, cur = {}, set()
    for k in SETS:
        d = spec[str(k)]
        cur = (cur - set(d["removed"])) | set(d["added"])
        out[k] = cur
    return out


def cited_list(a):
    """The records an answer line cites, or None when its evidence is not a list of at most CAP
    strings. A missing answer, a missing field and null cite nothing."""
    if a is None:
        return []
    ev = a.get("evidence")
    if ev is None:
        return []
    if not isinstance(ev, list) or len(ev) > CAP:
        return None
    if not all(isinstance(x, str) for x in ev):
        return None
    return ev


def matched(cited, pieces):
    """The largest number of cited records that each stand for a different piece of evidence
    (a piece is met by any one of its acceptable records)."""
    owner = {}

    def place(i, seen):
        for j, alts in enumerate(pieces):
            if cited[i] in alts and j not in seen:
                seen.add(j)
                if j not in owner or place(owner[j], seen):
                    owner[j] = i
                    return True
        return False

    return sum(1 for i in range(len(cited)) if place(i, set()))


def evidence_breaks(g, a, on_file):
    """The stated evidence rule an answer line breaks first, or None (EVIDENCE_RULES)."""
    if a is None:
        return None
    cited = cited_list(a)
    if cited is None:
        return "form"
    if on_file is not None and any(x not in on_file[g["set"]] for x in cited):
        return "not on file"
    if cited and not is_abstention(a):
        if g["kind"] in NO_EVIDENCE:
            return "kind takes none"
        if not g["abstain"] and not g.get("evidence") and right_answer(g, a):
            return "expected none"
    return None


def evidence_metric(gold, answers, on_file=None, counts=None):
    """E (see the module notes); `on_file` is on_file_by_set's result or None (no check)."""
    total, n = 0.0, 0
    broken = Counter()
    for g in gold:
        a = answers.get(g["id"])
        why = evidence_breaks(g, a, on_file)
        if why:
            broken[why] += 1
        if g["abstain"] or not g.get("evidence"):
            continue
        n += 1
        if not right_answer(g, a):
            continue
        cited = cited_list(a)
        if not cited:
            continue
        pieces = [set(alts) for alts in g["evidence"]]
        hit = matched(cited, pieces)
        if hit:
            precision, recall = hit / len(cited), hit / len(pieces)
            total += 2 * precision * recall / (precision + recall)
    if counts is not None:
        counts.update(
            requests=n, f1_sum=total, broken=sum(broken.values()), why=dict(broken)
        )
    if not n:
        return 1.0 if not broken else 0.0
    return max(0.0, total - sum(broken.values())) / n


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


def customer_line_ok(c):
    recs = c.get("records")
    return (
        set(c) == set(CUSTOMER_FIELDS)
        and isinstance(c.get("key"), str)
        and isinstance(recs, list)
        and all(isinstance(r, str) for r in recs)
    )


def exported_customers(customers):
    """record -> index of the line that first lists it; the members and key of each line; and the
    listings that break the export's form, as a Counter over the records they concern (None for a
    whole line): a record listed again, a line with no records, a key an earlier line used, a line
    not in the stated form (whose records are not taken)."""
    where, members, keys = {}, {}, {}
    extra = Counter()
    used = set()
    for i, c in enumerate(customers):
        if not customer_line_ok(c):
            extra[None] += 1
            continue
        keys[i] = c["key"]
        members[i] = set()
        if not c["records"]:
            extra[None] += 1
        if c["key"] in used:
            extra[None] += 1
        used.add(c["key"])
        for r in c["records"]:
            if r in where:
                extra[r] += 1
                continue
            where[r] = i
            members[i].add(r)
    return where, members, keys, extra


def bcubed(gold_customers, customers, only=None, counts=None):
    """Keyed B-cubed F1 (see the module notes); `only` limits both sides to those records."""
    gold_of, gold_key, gold_members = {}, {}, {}
    for i, c in enumerate(gold_customers):
        gold_key[i] = c["key"]
        for r in c["records"]:
            gold_of[r] = i
            gold_members.setdefault(i, set()).add(r)
    where, members, keys, extra = exported_customers(customers)
    scope_g = [r for r in gold_of if only is None or r in only]
    scope_p = [r for r in where if only is None or r in only]
    if only is None:
        wrong = sum(extra.values())
    else:
        wrong = sum(n for r, n in extra.items() if r is not None and r in only)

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
    if counts is not None:
        counts.update(
            expected=len(scope_g),
            exported=len(scope_p),
            misplaced_listings=wrong,
            not_on_file=sum(1 for r in scope_p if r not in gold_of),
            missing=sum(1 for r in scope_g if r not in where),
            precision_sum=prec,
            recall_sum=rec,
        )
    if not scope_g:
        return 0.0 if scope_p or wrong else 1.0
    denom = len(scope_p) + wrong
    prec = prec / denom if denom else 0.0
    rec /= len(scope_g)
    return 2 * prec * rec / (prec + rec) if prec + rec else 0.0


def edge_key(e):
    vals = [e.get(k) for k in EDGE_FIELDS]
    if not all(v is None or isinstance(v, str) for v in vals):
        return None
    return tuple(vals)


def edge_lines(edges):
    """The keys of the edge lines in the stated form (exactly the five fields, a known type, string
    ends, string or null dates), repeats kept, and how many lines are not."""
    good, junk = [], 0
    for e in edges:
        k = edge_key(e) if set(e) == set(EDGE_FIELDS) else None
        if (
            k is None
            or k[0] not in EDGE_WEIGHTS
            or not isinstance(k[1], str)
            or not isinstance(k[2], str)
        ):
            junk += 1
            continue
        good.append(k)
    return good, junk


def f1(gold, pred):
    """F1 of a Counter of predicted keys (repeats count) against a set of expected keys."""
    npred = sum(pred.values())
    if not gold and not npred:
        return 1.0
    hit = len(gold & set(pred))
    if not hit:
        return 0.0
    p, r = hit / npred, hit / len(gold)
    return 2 * p * r / (p + r)


def edge_metric(gold_edges, edges, counts=None):
    """The weighted mean over edge types of the per-type F1, times the share of edge lines in the
    stated form; {type: F1}."""
    gold, pred = {}, {}
    for e in gold_edges:
        gold.setdefault(e["type"], set()).add(edge_key(e))
    good, junk = edge_lines(edges)
    for k in good:
        pred.setdefault(k[0], Counter())[k] += 1
    per = {t: f1(gold.get(t, set()), pred.get(t, Counter())) for t in EDGE_WEIGHTS}
    share = len(good) / (len(good) + junk) if good or junk else 1.0
    if counts is not None:
        counts.update(
            lines=len(good) + junk,
            off_form=junk,
            per_type={
                t: {
                    "expected": len(gold.get(t, ())),
                    "exported": sum(pred.get(t, Counter()).values()),
                    "hit": len(gold.get(t, set()) & set(pred.get(t, ()))),
                }
                for t in EDGE_WEIGHTS
            },
        )
    return math.fsum(EDGE_WEIGHTS[t] * per[t] for t in EDGE_WEIGHTS) * share, per


def census(graph, customers, edges):
    """Export lines that differ from the expected export: {"customers", "edges", "total"}."""
    want = Counter((c["key"], tuple(c["records"])) for c in graph["customers"])
    got, bad = Counter(), 0
    for c in customers:
        if customer_line_ok(c):
            got[(c["key"], tuple(c["records"]))] += 1
        else:
            bad += 1
    cust = sum(((want - got) + (got - want)).values()) + bad
    want_e = Counter(edge_key(e) for e in graph["edges"])
    good, junk = edge_lines(edges)
    got_e = Counter(good)
    edge = sum(((want_e - got_e) + (got_e - want_e)).values()) + junk
    return {"customers": cust, "edges": edge, "total": cust + edge}


def survival(checks, customers, edges, gold, answers, gold_edges):
    where, members, keys, _extra = exported_customers(customers)
    ends = set()
    holds, raised, described = {}, {}, set()
    good, _junk = edge_lines(edges)
    for k in good:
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
    recall = len(expected & set(good)) / len(expected) if expected else 1.0

    def exact(rec, key, records):
        i = where.get(rec)
        return i is not None and keys[i] == key and members[i] == set(records)

    def held(edge, ident, key):
        seen = holds.get(ident, set()) if edge == "holds" else raised.get(ident, set())
        if key:
            return seen == {key}
        return not seen and (edge != "holds" or ident in described)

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
            ok = ch["loser"] not in where and exact(
                ch["winner"], ch["key"], ch["records"]
            )
        elif f == "history":
            if ch["check"] == "customer":
                ok = exact(ch["id"], ch["key"], ch["records"])
            else:
                ok = held("holds", ch["id"], ch["key"])
        else:
            ok = held(ch["edge"], ch["id"], ch["key"])
        fam.setdefault(f, []).append(ok)
    shares = {f: sum(v) / len(v) for f, v in fam.items()}
    for f in ("gone", "moved"):
        if f in shares:
            shares[f] *= recall
    return (sum(shares.values()) / len(shares) if shares else 1.0), shares


def survival_counts(checks, shares):
    total = Counter(ch["family"] for ch in checks)
    return {f: {"checks": total[f], "share": shares.get(f)} for f in sorted(total)}


def raw_metrics(gold, answers, graph, checks, export_dir):
    customers, edges = read_export(export_dir, graph)
    return raw_metrics_from(gold, answers, graph, checks, customers, edges)


def raw_metrics_from(gold, answers, graph, checks, customers, edges):
    """The raw metrics of answers and an export already read."""
    out = answer_metrics(gold, answers)
    counts = {"E": {}, "G_er": {}, "G_er_contested": {}, "G_tr": {}}
    on_file = on_file_by_set(graph.get("on_file"))
    out["E"] = evidence_metric(gold, answers, on_file, counts["E"])
    out["G_er"] = bcubed(graph["customers"], customers, counts=counts["G_er"])
    out["G_er_contested"] = bcubed(
        graph["customers"],
        customers,
        only=set(graph["contested"]),
        counts=counts["G_er_contested"],
    )
    out["G_tr"], out["G_tr_types"] = edge_metric(graph["edges"], edges, counts["G_tr"])
    out["S"], out["S_families"] = survival(
        checks, customers, edges, gold, answers, graph["edges"]
    )
    counts["S"] = survival_counts(checks, out["S_families"])
    out["census"] = census(graph, customers, edges)
    out["counts"] = counts
    out["export"] = {"customers": len(customers), "edges": len(edges)}
    return out


def census_factor(raw):
    total = (raw.get("census") or {}).get("total", 0)
    return 1.0 - CENSUS_STEP * min(total, CENSUS_CAP)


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
    base = (
        math.fsum(parts[m]["n"] * w for m, w in used.items()) / total_w
        if total_w
        else 0.0
    )
    for m, w in used.items():
        parts[m]["weight_used"] = w / total_w
    factor = census_factor(raw)
    parts["census"] = {
        "lines": (raw.get("census") or {}).get("total", 0),
        "factor": factor,
    }
    return base * factor, parts
