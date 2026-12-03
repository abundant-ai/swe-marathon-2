"""Make the shipped data and the grading draw, check them, check the reference service against them,
and record the unchanged service's results.

Usage: python3 -I scripts/stage.py [--python PYTHON] [--skip-anchors]

Needs the private generator in scripts/private/agen and its seeds in scripts/private/seeds.json
(neither is committed). Writes:
- environment/data/current/  today's export, change feed, requests with checked answers;
- tests/private/served/      the grading export, three nights' feeds and eight request files;
- tests/private/key/         expected answers, graph, survival checks, the draw's digests;
- tests/private/anchors.json the unchanged service's metrics on the grading draw;
- experiment/stage/          the generator's author-only records and every check's output.
Stops when a rendering form of the grading draw is not shown at least twice in today's data, when
the second reading of the identity rules (checks/identity_b.py) disagrees with the generator's
customers after any stage of either draw, or when the reference service misses any expected result.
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
CHECKS = os.path.join(TASK, "checks")
METRICS = (
    "acc_1",
    "priced_1",
    "acc_2",
    "priced_2",
    "acc_3",
    "priced_3",
    "acc_4",
    "priced_4",
    "E",
    "G_er",
    "G_tr",
    "S",
)


def run(cmd, **kw):
    print("+", " ".join(cmd), flush=True)
    return subprocess.run(cmd, check=True, **kw)


def make(python, seed, kind, out, private):
    got = run(
        [
            python,
            "-m",
            "agen.make",
            "--seed",
            str(seed),
            "--kind",
            kind,
            "--out",
            out,
            "--private",
            private,
        ],
        cwd=PRIVATE,
        env={"PYTHONPATH": PRIVATE, "PATH": os.environ["PATH"], "PYTHONHASHSEED": "0"},
        capture_output=True,
        text=True,
    ).stdout
    info = json.loads(got.strip().splitlines()[-1])
    print(json.dumps({k: v for k, v in info.items() if k != "forms"}))
    return info


def check_forms(dev, grade):
    """Every rendering form the grading draw uses is shown at least twice in today's data, and
    every form of today's data appears at least twice there."""
    thin = sorted(k for k, n in dev.items() if n < 2)
    missing = sorted(k for k in grade if dev.get(k, 0) < 2)
    if thin or missing:
        raise SystemExit(
            f"rendering forms not shown twice in today's data: {thin + missing}"
        )
    print(
        f"rendering forms: {len(dev)} in today's data, {len(grade)} in the grading draw, all shown"
    )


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
    dev_private = os.path.join(work, "dev-private")
    grade_private = os.path.join(work, "grade-private")
    draw = os.path.join(work, "draw")
    dev = make(a.python, seeds["dev"], "dev", data, dev_private)
    grade = make(a.python, seeds["grade"], "grade", draw, grade_private)
    check_forms(dev["forms"], grade["forms"])
    with open(os.path.join(work, "forms.json"), "w") as f:
        json.dump({"dev": dev["forms"], "grade": grade["forms"]}, f, indent=1)
    cur = os.path.join(data, "current")
    run(
        [
            a.python,
            "-I",
            os.path.join(CHECKS, "identity_check.py"),
            "replay",
            os.path.join(cur, "snapshot"),
            os.path.join(dev_private, "partitions.json"),
            os.path.join(cur, "changes"),
        ]
    )
    served = os.path.join(draw, "served")
    run(
        [
            a.python,
            "-I",
            os.path.join(CHECKS, "identity_check.py"),
            "replay",
            os.path.join(served, "snapshot"),
            os.path.join(grade_private, "partitions.json"),
        ]
        + [os.path.join(served, f"night-{n}") for n in (1, 2, 3)]
    )
    shutil.copytree(served, os.path.join(private, "served"))
    shutil.copytree(os.path.join(draw, "key"), os.path.join(private, "key"))
    run(
        [
            a.python,
            "-I",
            os.path.join(CHECKS, "dev_check.py"),
            os.path.join(TASK, "solution", "app"),
            cur,
            os.path.join(work, "dev-oracle"),
            "--graph",
            os.path.join(dev_private, "graph"),
            "--python",
            a.python,
        ]
    )
    out = run(
        [
            a.python,
            "-I",
            os.path.join(CHECKS, "session.py"),
            os.path.join(TASK, "solution", "app"),
            draw,
            os.path.join(work, "oracle"),
            "--python",
            a.python,
        ],
        capture_output=True,
        text=True,
    ).stdout
    got = json.loads(out)
    raw = got["raw"]
    with open(os.path.join(work, "oracle.json"), "w") as f:
        json.dump(got, f, indent=1, default=str)
    missed = {m: raw[m] for m in METRICS if raw[m] != 1.0}
    if missed:
        raise SystemExit(f"the reference service misses expected results: {missed}")
    print("reference service: every metric 1.0; seconds per command:")
    print(json.dumps({k: v["seconds"] for k, v in got["timing"].items()}))
    if a.skip_anchors:
        return 0
    out = run(
        [
            a.python,
            "-I",
            os.path.join(CHECKS, "session.py"),
            os.path.join(TASK, "environment", "app"),
            draw,
            os.path.join(work, "unchanged"),
            "--python",
            a.python,
        ],
        capture_output=True,
        text=True,
    ).stdout
    got = json.loads(out)
    with open(os.path.join(work, "unchanged.json"), "w") as f:
        json.dump(got, f, indent=1, default=str)
    anchors = {m: got["raw"][m] for m in METRICS}
    with open(os.path.join(private, "anchors.json"), "w") as f:
        json.dump(anchors, f, indent=1, sort_keys=True)
    print(json.dumps({"anchors": anchors, "timing": got["timing"]}, indent=1))
    run([a.python, "-I", os.path.join(CHECKS, "stubs.py")])
    return 0


if __name__ == "__main__":
    sys.exit(main())
