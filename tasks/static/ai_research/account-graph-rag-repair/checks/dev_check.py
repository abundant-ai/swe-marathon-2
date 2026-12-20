"""Run a service tree over today's data the way /data/current describes it and compare with the
checked answers and, when given, the graph the generator recorded for today's data (not shipped).

Usage: python3 -I checks/dev_check.py APP_DIR CURRENT_DIR WORK_DIR [--graph DIR] [--python PYTHON]
Exits 1 when any answer's value or abstention, or the graph, differs.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys


def jsonl(path):
    with open(path) as f:
        return [json.loads(line) for line in f if line.strip()]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("app")
    ap.add_argument("current")
    ap.add_argument("work")
    ap.add_argument("--python", default=sys.executable)
    ap.add_argument("--graph")
    a = ap.parse_args()
    if os.path.exists(a.work):
        shutil.rmtree(a.work)
    os.makedirs(a.work)
    tool = [a.python, os.path.join(a.app, "bin", "acctgraph")]
    env = {
        "PATH": "/usr/bin:/bin",
        "PYTHONHASHSEED": "0",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    index = os.path.join(a.work, "index")
    cur = a.current

    def go(*args):
        subprocess.run(
            tool + list(args),
            check=True,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    go("ingest", os.path.join(cur, "snapshot"), "--index", index)
    go(
        "ask",
        "--index",
        index,
        "--requests",
        os.path.join(cur, "requests-1.jsonl"),
        "--out",
        os.path.join(a.work, "a1.jsonl"),
    )
    go("update", os.path.join(cur, "changes"), "--index", index)
    go(
        "ask",
        "--index",
        index,
        "--requests",
        os.path.join(cur, "requests-2.jsonl"),
        "--out",
        os.path.join(a.work, "a2.jsonl"),
    )
    go("export", "--index", index, "--out", os.path.join(a.work, "graph"))
    bad = 0
    for k in ("1", "2"):
        want = {r["id"]: r for r in jsonl(os.path.join(cur, f"answers-{k}.jsonl"))}
        got = {r["id"]: r for r in jsonl(os.path.join(a.work, f"a{k}.jsonl"))}
        for rid, w in want.items():
            g = got.get(rid, {})
            if bool(g.get("abstain")) != w["abstain"] or (
                not w["abstain"] and g.get("value") != w["value"]
            ):
                bad += 1
                if bad <= 10:
                    print(
                        "differs",
                        k,
                        rid,
                        "want",
                        w["value"],
                        w["abstain"],
                        "got",
                        g.get("value"),
                        g.get("abstain"),
                    )
    for name in ("customers.jsonl", "edges.jsonl") if a.graph else ():
        want = sorted(
            json.dumps(r, sort_keys=True) for r in jsonl(os.path.join(a.graph, name))
        )
        got = sorted(
            json.dumps(r, sort_keys=True)
            for r in jsonl(os.path.join(a.work, "graph", name))
        )
        if want != got:
            bad += 1
            print(
                "graph differs:",
                name,
                len(set(want) - set(got)),
                "missing,",
                len(set(got) - set(want)),
                "extra",
            )
    print(json.dumps({"differences": bad}))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
