"""Merges harvested datasets into one: records, stored files, tests.jsonl (each row with its
step), the CDN folder of the network tests, and a summary by step and family.

    python3 merge.py OUT DATASET...

Every input's tests.jsonl rows must carry "step" (assign_steps.py adds it to the first harvest;
the second harvest records it). Record ids must not clash.
"""
import collections
import json
import os
import shutil
import sys


def main():
    out, inputs = sys.argv[1], sys.argv[2:]
    if os.path.exists(out):
        raise SystemExit(f"{out} exists")
    for d in ("records", "files"):
        os.makedirs(os.path.join(out, d))
    rows, sources = [], []
    for ds in inputs:
        for line in open(os.path.join(ds, "tests.jsonl")):
            t = json.loads(line)
            if "step" not in t:
                raise SystemExit(f"{ds}: {t['record']} has no step")
            rows.append(t)
        for f in os.listdir(os.path.join(ds, "records")):
            dst = os.path.join(out, "records", f)
            if os.path.exists(dst):
                raise SystemExit(f"record {f} in more than one dataset")
            shutil.copy2(os.path.join(ds, "records", f), dst)
        for sub in os.listdir(os.path.join(ds, "files")):
            os.makedirs(os.path.join(out, "files", sub), exist_ok=True)
            for f in os.listdir(os.path.join(ds, "files", sub)):
                dst = os.path.join(out, "files", sub, f)
                if not os.path.exists(dst):
                    shutil.copy2(os.path.join(ds, "files", sub, f), dst)
        if os.path.isdir(os.path.join(ds, "cdn")):
            if os.path.exists(os.path.join(out, "cdn")):
                raise SystemExit("more than one cdn/ folder")
            shutil.copytree(os.path.join(ds, "cdn"), os.path.join(out, "cdn"))
        sources.append({"dataset": os.path.basename(os.path.normpath(ds)),
                        "summary": json.load(open(os.path.join(ds, "summary.json")))})
    rows.sort(key=lambda t: (t["step"], t["record"]))
    with open(os.path.join(out, "tests.jsonl"), "w") as f:
        for t in rows:
            f.write(json.dumps(t) + "\n")
    by = collections.defaultdict(collections.Counter)
    for t in rows:
        by[str(t["step"])][t["family"]] += len(t["checks"])
    summary = {"kept": len(rows), "checks": sum(len(t["checks"]) for t in rows),
               "checks_by_step": {s: dict(c) for s, c in sorted(by.items())}, "sources": sources}
    json.dump(summary, open(os.path.join(out, "summary.json"), "w"), indent=1)
    print(json.dumps({k: v for k, v in summary.items() if k != "sources"}, indent=1))


if __name__ == "__main__":
    main()
