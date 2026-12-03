"""Rewards of trivial deliveries on the grading draw, from the counting code alone.

Usage: python3 -I checks/stubs.py   (needs tests/private/ from scripts/stage.py)
"""

from __future__ import annotations

import json
import os
import sys
import tempfile

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(TASK, "tests"))
import score

KEY = os.path.join(TASK, "tests", "private", "key")


def main():
    gold = score.read_jsonl(os.path.join(KEY, "gold.jsonl"), max_bytes=1 << 30)
    with open(os.path.join(KEY, "graph.json")) as f:
        graph = json.load(f)
    with open(os.path.join(KEY, "survival.json")) as f:
        checks = json.load(f)
    with open(os.path.join(TASK, "tests", "private", "anchors.json")) as f:
        anchors = json.load(f)
    out = {}
    with tempfile.TemporaryDirectory() as d:
        empty = os.path.join(d, "graph")
        os.makedirs(empty)
        cases = {
            "nothing delivered": ({}, empty),
            "abstain on everything": (
                {
                    g["id"]: {
                        "id": g["id"],
                        "value": None,
                        "evidence": [],
                        "abstain": True,
                    }
                    for g in gold
                },
                empty,
            ),
            "answer every request with its first record id": (
                {
                    g["id"]: {
                        "id": g["id"],
                        "value": "CRM-100000",
                        "evidence": [],
                        "abstain": False,
                    }
                    for g in gold
                },
                empty,
            ),
        }
        every = os.path.join(d, "every")
        os.makedirs(every)
        with open(os.path.join(every, "customers.jsonl"), "w") as f:
            recs = sorted(r for c in graph["customers"] for r in c["records"])
            f.write(json.dumps({"key": recs[0], "records": recs}) + "\n")
        open(os.path.join(every, "edges.jsonl"), "w").close()
        cases["one customer holding every record"] = ({}, every)
        for name, (answers, gdir) in cases.items():
            raw = score.raw_metrics(gold, answers, graph, checks, gdir)
            out[name] = round(score.reward(raw, anchors)[0], 6)
    print(json.dumps(out, indent=1))
    return 0 if all(v == 0 for v in out.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
