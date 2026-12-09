"""Re-count a finished local session (checks/session.py's work folder) with the current counting code.

Usage: python3 -I checks/rescore.py WORK_DIR DRAW_KEY_DIR [--anchors FILE] [--write-anchors FILE]
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import sys

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(TASK, "tests"))
import score


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("work")
    ap.add_argument("key")
    ap.add_argument("--anchors")
    ap.add_argument("--write-anchors")
    a = ap.parse_args()
    gold = score.read_jsonl(os.path.join(a.key, "gold.jsonl"), max_bytes=1 << 30)
    with open(os.path.join(a.key, "graph.json")) as f:
        graph = json.load(f)
    with open(os.path.join(a.key, "survival.json")) as f:
        checks = json.load(f)
    answers = score.answers_by_id(
        sorted(glob.glob(os.path.join(a.work, "ask*", "answers.jsonl"))),
        {g["id"] for g in gold},
    )
    raw = score.raw_metrics(gold, answers, graph, checks, os.path.join(a.work, "graph"))
    out = {"raw": raw}
    if a.anchors:
        with open(a.anchors) as f:
            out["reward"] = score.reward(raw, json.load(f))[0]
    if a.write_anchors:
        with open(a.write_anchors, "w") as f:
            json.dump({m: raw[m] for m in score.WEIGHTS}, f, indent=1, sort_keys=True)
    print(json.dumps(out, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
