#!/usr/bin/env python3
"""cross_check.py DATASET_REC_DIR ORACLE_REPLAY_RESULTS.jsonl: stop grading the steps the reference
solution fails when replayed on another architecture (the dataset is recorded on amd64; this is
the arm64 replay). These are degenerate geometry and floating-point corner cases where the gold
itself differs between machines. Rewrites records.jsonl in place and prints what it dropped."""
import json, sys
rec, results = sys.argv[1], sys.argv[2]
fail = {}
for l in open(results):
    r = json.loads(l)
    bad = [i for i, s in enumerate(r["steps"]) if s["graded"] and not s["ok"]]
    if bad:
        fail[r["group"]] = (bad, r["suite"], r["name"])
lines = []
for l in open(f"{rec}/records.jsonl", encoding="utf-8"):
    c = json.loads(l)
    for i in fail.get(c["group"], ([], 0, 0))[0]:
        c["record"][i]["graded"] = False
        c["record"][i]["dropped_cross_arch"] = True
    lines.append(json.dumps(c, ensure_ascii=False))
open(f"{rec}/records.jsonl", "w", encoding="utf-8").write("\n".join(lines) + "\n")
for g, (b, s, n) in fail.items():
    print("dropped", s, n, b)
print(len(fail), "cases")
