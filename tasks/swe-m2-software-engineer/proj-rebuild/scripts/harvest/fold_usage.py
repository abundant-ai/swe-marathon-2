"""Folds the `usage` family (help, list options, usage errors) into the family of the program each
run starts, so help text weighs like any other run of that program instead of being a family of
its own (all of it is visible to the agent).

    python3 fold_usage.py DATASET     # rewrites DATASET/tests.jsonl and summary.json in place
"""
import collections
import gzip
import json
import os
import sys

FAMILY = {"proj": "proj", "invproj": "proj", "geod": "geod", "invgeod": "geod", "cct": "cct",
          "cs2cs": "cs2cs", "projinfo": "projinfo-crs"}


def main():
    ds = sys.argv[1]
    path = os.path.join(ds, "tests.jsonl")
    rows = [json.loads(l) for l in open(path)]
    moved = collections.Counter()
    for t in rows:
        if t["family"] != "usage":
            continue
        argv0 = json.load(gzip.open(os.path.join(ds, t["record"])))["argv"][0]
        t["family"] = FAMILY[os.path.basename(argv0)]
        moved[t["family"]] += len(t["checks"])
    with open(path, "w") as f:
        for t in rows:
            f.write(json.dumps(t) + "\n")
    s = json.load(open(os.path.join(ds, "summary.json")))
    by = collections.defaultdict(collections.Counter)
    for t in rows:
        by[str(t["step"])][t["family"]] += len(t["checks"])
    s["checks_by_step"] = {k: dict(v) for k, v in sorted(by.items())}
    s["checks_by_family"] = dict(sum((collections.Counter(v) for v in by.values()), collections.Counter()))
    s["usage checks folded into program families"] = dict(moved)
    json.dump(s, open(os.path.join(ds, "summary.json"), "w"), indent=1)
    print(json.dumps({"moved": moved, "checks": sum(len(t["checks"]) for t in rows)}))


if __name__ == "__main__":
    main()
