#!/usr/bin/env python3
"""package.py REC_DIR NOP_RESULTS.jsonl OUT_REC_DIR: the graded dataset.

Copies the recording and marks a step `graded: false` when a do-nothing program passes it
(ProgramBench keeps only tests the reference passes and a dummy fails) or when nothing about it
was stable on the gold. Prints counts per family."""
import collections, json, os, shutil, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from replay import family  # noqa: E402

rec, nop, out = sys.argv[1:4]
nop_ok = {}
for l in open(nop):
    r = json.loads(l)
    nop_ok[r["group"]] = [s["ok"] for s in r["steps"]]
shutil.rmtree(out, ignore_errors=True)
shutil.copytree(f"{rec}/files", f"{out}/files")
kept = collections.Counter(); dropped = collections.Counter()
with open(f"{out}/records.jsonl", "w", encoding="utf-8") as fo:
    for l in open(f"{rec}/records.jsonl", encoding="utf-8"):
        c = json.loads(l)
        f = family(c)
        for i, st in enumerate(c["record"]):
            s = st["stable"]
            stable_any = s["rc"] or s.get("messages") or any(s["files"].values())
            st["graded"] = bool(stable_any) and not (nop_ok.get(c["group"], [False] * 99)[i])
            (kept if st["graded"] else dropped)[f] += 1
        fo.write(json.dumps(c, ensure_ascii=False) + "\n")
print("graded steps:", dict(kept), "total", sum(kept.values()))
print("dropped:", dict(dropped), "total", sum(dropped.values()))
