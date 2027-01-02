"""Trivial deliveries on the grading draw, counted by the grader's own code.

Usage: python3 -I checks/stubs.py [DRAW_KEY_DIR] [--anchors FILE]

`raws(gold, graph, checks)` gives each trivial delivery's raw metrics (scripts/stage.py takes the
anchors from them and the unchanged service); run as a script it prints each one's reward under
the anchors (tests/private/anchors.json by default) and its survival metric S, and fails unless
every reward is 0 and every S is at most S_MAX.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(TASK, "tests"))
import score

S_MAX = 0.05


def write_export(d, customers, edges=()):
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "customers.jsonl"), "w") as f:
        f.writelines(json.dumps(c) + "\n" for c in customers)
    with open(os.path.join(d, "edges.jsonl"), "w") as f:
        f.writelines(json.dumps(e) + "\n" for e in edges)


def raws(gold, graph, checks):
    records = sorted(r for c in graph["customers"] for r in c["records"])
    abstain = {
        g["id"]: {"id": g["id"], "value": None, "evidence": [], "abstain": True}
        for g in gold
    }
    constant = {
        g["id"]: {"id": g["id"], "value": records[0], "evidence": [], "abstain": False}
        for g in gold
    }
    alone = [{"key": r, "records": [r]} for r in records]
    out = {}
    with tempfile.TemporaryDirectory() as d:
        empty = os.path.join(d, "empty")
        write_export(empty, [])
        each = os.path.join(d, "each")
        write_export(each, alone)
        one = os.path.join(d, "one")
        write_export(one, [{"key": records[0], "records": records}])
        cases = {
            "nothing delivered": ({}, empty),
            "abstain on everything": (abstain, empty),
            "one constant answer to everything": (constant, empty),
            "every record alone, nothing else": ({}, each),
            "every record alone, abstain on everything": (abstain, each),
            "one customer holding every record": ({}, one),
        }
        for name, (answers, gdir) in cases.items():
            out[name] = score.raw_metrics(gold, answers, graph, checks, gdir)
    return out


def load(key):
    gold = score.read_jsonl(os.path.join(key, "gold.jsonl"), max_bytes=1 << 30)
    with open(os.path.join(key, "graph.json")) as f:
        graph = json.load(f)
    with open(os.path.join(key, "survival.json")) as f:
        checks = json.load(f)
    return gold, graph, checks


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "key", nargs="?", default=os.path.join(TASK, "tests", "private", "key")
    )
    ap.add_argument(
        "--anchors", default=os.path.join(TASK, "tests", "private", "anchors.json")
    )
    a = ap.parse_args()
    with open(a.anchors) as f:
        anchors = json.load(f)
    out = {}
    for name, raw in raws(*load(a.key)).items():
        out[name] = {
            "reward": round(score.reward(raw, anchors)[0], 6),
            "S": round(raw["S"], 4),
        }
    print(json.dumps(out, indent=1))
    return 0 if all(v["reward"] == 0 and v["S"] <= S_MAX for v in out.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
