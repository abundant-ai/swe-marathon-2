"""Make the shipped data and the grading draw, check the reference service against them, and record
the unchanged service's results.

Usage: python3 -I scripts/stage.py [--python PYTHON]

Needs the private generator in scripts/private/agen and its seeds in scripts/private/seeds.json
(neither is committed). Writes:
- environment/data/current/  today's export, change feed, requests with checked answers, graph;
- tests/private/served/      the grading export, two nights' feeds and six request files;
- tests/private/key/         expected answers, graph, survival checks, the draw's digests;
- tests/private/anchors.json the unchanged service's metrics on the grading draw.
Stops if the reference service misses any expected result on either draw.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PRIVATE = os.path.join(TASK, "scripts", "private")
METRICS = (
    "acc_1",
    "priced_1",
    "acc_2",
    "priced_2",
    "acc_3",
    "priced_3",
    "E",
    "G_er",
    "G_tr",
    "S",
)


def run(cmd, **kw):
    print("+", " ".join(cmd), flush=True)
    return subprocess.run(cmd, check=True, **kw)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--python", default=sys.executable)
    ap.add_argument("--skip-anchors", action="store_true")
    a = ap.parse_args()
    with open(os.path.join(PRIVATE, "seeds.json")) as f:
        seeds = json.load(f)
    data = os.path.join(TASK, "environment", "data")
    private = os.path.join(TASK, "tests", "private")
    work = os.path.join(TASK, "experiment", "stage")
    for d in (
        data,
        os.path.join(private, "served"),
        os.path.join(private, "key"),
        work,
    ):
        if os.path.exists(d):
            shutil.rmtree(d)
    os.makedirs(work)
    run(
        [
            a.python,
            "-m",
            "agen.make",
            "--seed",
            str(seeds["dev"]),
            "--kind",
            "dev",
            "--out",
            data,
        ],
        cwd=PRIVATE,
        env={"PYTHONPATH": PRIVATE, "PATH": os.environ["PATH"]},
    )
    draw = os.path.join(work, "draw")
    run(
        [
            a.python,
            "-m",
            "agen.make",
            "--seed",
            str(seeds["grade"]),
            "--kind",
            "grade",
            "--out",
            draw,
        ],
        cwd=PRIVATE,
        env={"PYTHONPATH": PRIVATE, "PATH": os.environ["PATH"]},
    )
    shutil.copytree(os.path.join(draw, "served"), os.path.join(private, "served"))
    shutil.copytree(os.path.join(draw, "key"), os.path.join(private, "key"))
    run(
        [
            a.python,
            "-I",
            os.path.join(TASK, "checks", "dev_check.py"),
            os.path.join(TASK, "solution", "app"),
            os.path.join(data, "current"),
            os.path.join(work, "dev-oracle"),
            "--python",
            a.python,
        ]
    )
    out = run(
        [
            a.python,
            "-I",
            os.path.join(TASK, "checks", "session.py"),
            os.path.join(TASK, "solution", "app"),
            draw,
            os.path.join(work, "oracle"),
            "--python",
            a.python,
        ],
        capture_output=True,
        text=True,
    ).stdout
    raw = json.loads(out)["raw"]
    missed = {m: raw[m] for m in METRICS if raw[m] != 1.0}
    if missed:
        raise SystemExit(f"the reference service misses expected results: {missed}")
    print("reference service: every metric 1.0")
    if a.skip_anchors:
        return 0
    out = run(
        [
            a.python,
            "-I",
            os.path.join(TASK, "checks", "session.py"),
            os.path.join(TASK, "environment", "app"),
            draw,
            os.path.join(work, "unchanged"),
            "--python",
            a.python,
            "--walls",
            "300,120,120,60",
        ],
        capture_output=True,
        text=True,
    ).stdout
    got = json.loads(out)
    anchors = {m: got["raw"][m] for m in METRICS}
    with open(os.path.join(private, "anchors.json"), "w") as f:
        json.dump(anchors, f, indent=1, sort_keys=True)
    print(json.dumps({"anchors": anchors, "timing": got["timing"]}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
