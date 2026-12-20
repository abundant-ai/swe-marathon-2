"""Corruptions of the reference's own session results, each counted by the grader's code on the
grading draw: every one must cost reward, and a single wrong export line must cost at least
MIN_LINE_LOSS (visible in the six decimals of reward.txt).

Usage: python3 -I checks/corruptions.py WORK_DIR DRAW_KEY_DIR ANCHORS

WORK_DIR is a finished checks/session.py run of the reference service on that draw (scripts/stage.py
keeps one under experiment/stage/oracle). Prints {corruption: {"reward", "loss"}} and fails unless
the uncorrupted results score 1 and every corruption loses at least what it must.
"""

from __future__ import annotations

import copy
import glob
import json
import os
import sys

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(TASK, "tests"))
import score

MIN_LINE_LOSS = 0.0004


def money_kinds(gold):
    return {g["id"] for g in gold if g["kind"] == "monthly_fees" and not g["abstain"]}


def edit_answers(answers, ids, fn):
    out = copy.deepcopy(answers)
    for i in ids:
        if i in out:
            out[i] = fn(out[i])
    return out


def main():
    work, key, anchors_path = sys.argv[1:4]
    gold = score.read_jsonl(os.path.join(key, "gold.jsonl"), max_bytes=1 << 30)
    with open(os.path.join(key, "graph.json")) as f:
        graph = json.load(f)
    with open(os.path.join(key, "survival.json")) as f:
        checks = json.load(f)
    with open(anchors_path) as f:
        anchors = json.load(f)
    answers = score.answers_by_id(
        sorted(glob.glob(os.path.join(work, "ask*", "answers.jsonl"))),
        {g["id"] for g in gold},
    )
    customers, edges = score.read_export(os.path.join(work, "graph"), graph)
    by_id = {g["id"]: g for g in gold}

    def reward(ans=None, cust=None, edg=None):
        raw = score.raw_metrics_from(
            gold,
            answers if ans is None else ans,
            graph,
            checks,
            customers if cust is None else cust,
            edges if edg is None else edg,
        )
        return score.reward(raw, anchors)[0]

    base = reward()
    given = [i for i, a in answers.items() if a.get("abstain") is False]
    lists = [i for i in given if isinstance(answers[i].get("value"), list)]
    long_lists = [i for i in lists if len(answers[i]["value"]) >= 2]
    money = [i for i in given if i in money_kinds(gold)]
    keys = [
        i
        for i in given
        if by_id[i]["kind"] in ("customer", "ticket_customer")
        and isinstance(answers[i].get("value"), str)
    ]
    objects = [i for i in given if isinstance(answers[i].get("value"), dict)]
    none_kinds = [i for i in given if by_id[i]["kind"] in score.NO_EVIDENCE]
    with_ev = [i for i in given if by_id[i].get("evidence")]
    abstained = [i for i, a in answers.items() if a.get("abstain") is True]
    singles = [c for c in customers if len(c["records"]) == 1]
    pairs = [c for c in customers if len(c["records"]) >= 2]

    def all_alts(a):
        alts = sorted({x for p in by_id[a["id"]]["evidence"] for x in p})
        return dict(a, evidence=alts[: score.CAP])

    def first_obj_value(a):
        v = dict(a["value"])
        for k, x in v.items():
            if isinstance(x, str):
                v[k] = " " + x
                break
        return dict(a, value=v)

    cases = {
        "every money answer as a number": (
            edit_answers(answers, money, lambda a: dict(a, value=float(a["value"]))),
            None,
            None,
            None,
        ),
        "every money answer with three decimals": (
            edit_answers(answers, money, lambda a: dict(a, value=a["value"] + "0")),
            None,
            None,
            None,
        ),
        "every money answer padded and signed": (
            edit_answers(
                answers, money, lambda a: dict(a, value=" +" + a["value"] + " ")
            ),
            None,
            None,
            None,
        ),
        "every list answer of two or more reversed": (
            edit_answers(
                answers, long_lists, lambda a: dict(a, value=a["value"][::-1])
            ),
            None,
            None,
            None,
        ),
        "every customer key answer padded with a space": (
            edit_answers(answers, keys, lambda a: dict(a, value=" " + a["value"])),
            None,
            None,
            None,
        ),
        "one string inside every object answer padded": (
            edit_answers(answers, objects, first_obj_value),
            None,
            None,
            None,
        ),
        "every no-evidence answer cites three records that never existed": (
            edit_answers(
                answers,
                none_kinds,
                lambda a: dict(a, evidence=["CRM-000001", "CRM-000002", "CRM-000003"]),
            ),
            None,
            None,
            None,
        ),
        "every answer cites 500 records": (
            edit_answers(
                answers,
                given,
                lambda a: dict(
                    a, evidence=sorted(graph["on_file"]["1"]["added"])[:500]
                ),
            ),
            None,
            None,
            None,
        ),
        "every abstention cites a record that never existed": (
            edit_answers(
                answers, abstained, lambda a: dict(a, evidence=["CRM-000000"])
            ),
            None,
            None,
            None,
        ),
        "every answer with evidence cites every acceptable record": (
            edit_answers(answers, with_ev, all_alts),
            None,
            None,
            None,
        ),
        "one singleton customer dropped": (
            None,
            [c for c in customers if c is not singles[0]],
            None,
            "line",
        ),
        "one fabricated singleton": (
            None,
            customers + [{"key": "CRM-000000", "records": ["CRM-000000"]}],
            None,
            "line",
        ),
        "one singleton key corrupted": (
            None,
            [dict(c, key=c["key"] + "X") if c is singles[0] else c for c in customers],
            None,
            "line",
        ),
        "one record moved to another customer": (
            None,
            [
                dict(c, records=c["records"][1:])
                if c is pairs[0]
                else dict(c, records=sorted(c["records"] + [pairs[0]["records"][0]]))
                if c is singles[0]
                else c
                for c in customers
            ],
            None,
            "line",
        ),
        "one record listed twice": (
            None,
            customers + [dict(singles[0])],
            None,
            "line",
        ),
        "one empty customer line": (
            None,
            customers + [{"key": singles[0]["key"], "records": []}],
            None,
            "line",
        ),
        "thirty singletons dropped": (
            None,
            [c for c in customers if not any(c is s for s in singles[:30])],
            None,
            "line",
        ),
        "one edge dropped": (None, None, edges[1:], "line"),
        "one edge's end corrupted": (
            None,
            None,
            [dict(edges[0], to=edges[0]["to"] + "X")] + edges[1:],
            "line",
        ),
        "one edge repeated": (None, None, edges + [edges[0]], "line"),
        "every edge four times": (None, None, edges * 4, None),
        "1,000 edges of an unknown type": (
            None,
            None,
            edges
            + [
                {
                    "type": "junk",
                    "from": f"J{i}",
                    "to": "X",
                    "from_date": None,
                    "to_date": None,
                }
                for i in range(1000)
            ],
            None,
        ),
        "an extra field on every edge": (
            None,
            None,
            [dict(e, weight=1) for e in edges],
            None,
        ),
    }
    out, ok = {"uncorrupted": {"reward": base}}, base == 1.0
    for name, (ans, cust, edg, kind) in cases.items():
        r = reward(ans, cust, edg)
        loss = base - r
        need = MIN_LINE_LOSS if kind == "line" else 1e-9
        out[name] = {"reward": round(r, 6), "loss": round(loss, 6)}
        if loss < need:
            out[name]["FAIL"] = f"loses under {need}"
            ok = False
    print(json.dumps(out, indent=1))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
