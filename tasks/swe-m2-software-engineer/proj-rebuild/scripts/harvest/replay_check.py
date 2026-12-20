"""Replays every kept check of a dataset with the installed PROJ and reports the ones that fail,
to confirm that a rebuilt gold still reproduces a published dataset.

    python3 replay_check.py DATASET OUT.json [--tests DIR] [--cdn DIR]
"""
import argparse
import collections
import json
import os
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import record  # noqa: E402


def one(t, dataset, work):
    rid = os.path.basename(t["record"])[:-len(".json.gz")]
    _, res = record.replay(rid, dataset, work, "/usr/local/bin", None)
    return t["record"], t["family"], {k: res.get(k) for k in t["checks"] if res.get(k) is not None}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dataset")
    ap.add_argument("out")
    here = os.path.dirname(os.path.abspath(__file__))
    ap.add_argument("--tests", default=os.path.join(here, "..", "..", "steps", "01-rebuild-proj", "tests"))
    a = ap.parse_args()
    record.setup(os.path.abspath(a.tests))
    rows = [json.loads(l) for l in open(os.path.join(a.dataset, "tests.jsonl"))]
    work = tempfile.mkdtemp(prefix="chk-")
    fails, total = collections.Counter(), collections.Counter()
    examples = []
    with ProcessPoolExecutor(os.cpu_count(), initializer=record.setup, initargs=(os.path.abspath(a.tests),)) as pool:
        for rec, fam, bad in pool.map(one, rows, [a.dataset] * len(rows), [work] * len(rows), chunksize=16):
            total[fam] += 1
            if bad:
                fails[fam] += len(bad)
                if len(examples) < 50:
                    examples.append({"record": rec, "failed": {k: v[:200] for k, v in bad.items()}})
    report = {"records": len(rows), "failed_checks_by_family": dict(fails), "records_by_family": dict(total),
              "examples": examples}
    json.dump(report, open(a.out, "w"), indent=1)
    print(json.dumps({k: v for k, v in report.items() if k != "examples"}, indent=1))


if __name__ == "__main__":
    main()
