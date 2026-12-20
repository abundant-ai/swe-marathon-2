"""Drops the checks that the gold itself fails on another architecture.

The dataset is recorded on amd64. Replaying it with the reference solution on arm64 (whose
compiler fuses multiply-adds) shows which outputs depend on the order of floating-point
operations rather than on the algorithm: digits past what a double carries on out-of-domain
inputs, NaN converted to an integer (undefined in C), ill-conditioned scale factors. An honest
reimplementation can't be expected to reproduce those, so they are removed.

    python3 cross_check.py DATASET REPORT.json   # REPORT: the verifier's report.json for the
                                                 # reference solution on the other architecture
"""
import collections
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from record import prune  # noqa: E402


def main():
    dataset, report = sys.argv[1], sys.argv[2]
    tests = json.load(open(report))["tests"]
    path = os.path.join(dataset, "tests.jsonl")
    rows = [json.loads(l) for l in open(path)]
    dropped, gone, fam = collections.Counter(), 0, collections.Counter()
    out = []
    for t in rows:
        failed = {c for c, v in tests.get(t["record"], {}).items() if not v["passed"]}
        if failed:
            dropped[t["family"]] += len(failed)
            t["checks"] = [c for c in t["checks"] if c not in failed]
            t["unstable"] = sorted(set(t["unstable"]) | {f"{c} (architecture)" for c in failed})
        if t["checks"]:
            out.append(t)
            fam[t["family"]] += len(t["checks"])
        else:
            gone += 1
    with open(path, "w") as f:
        for t in out:
            f.write(json.dumps(t) + "\n")
    s = json.load(open(os.path.join(dataset, "summary.json")))
    s["kept"] = len(out)
    s["checks dropped: architecture-dependent"] = sum(dropped.values())
    s["dropped: no check kept"] = s.get("dropped: no check kept", 0) + gone
    s["checks_by_family"] = dict(fam)
    json.dump(s, open(os.path.join(dataset, "summary.json"), "w"), indent=1)
    prune(dataset)
    print(json.dumps(s, indent=1))


if __name__ == "__main__":
    main()
