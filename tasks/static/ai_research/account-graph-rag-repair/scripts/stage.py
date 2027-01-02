"""Make the shipped data, the rulings and the grading draw, check them, check the reference service
against them, record the anchors, and run the gates.

Usage: python3 -I scripts/stage.py [--python PYTHON] [--skip-anchors] [--skip-gates]

Needs the private generator in scripts/private/agen and its seeds in scripts/private/seeds.json
(neither is committed). Writes:
- environment/data/current/      today's export, change feed, requests with checked answers;
- environment/app/docs/RULINGS.md the data team's past rulings, drawn from today's company;
- tests/private/served/          the grading export, five nights' feeds and twelve request files;
- tests/private/key/             expected answers, graph, survival checks, the draw's digests;
- tests/private/anchors.json     per metric, the best result of the unchanged service and of the
                                 trivial deliveries (checks/stubs.py) on the grading draw;
- experiment/stage/              the generator's author-only records and every check's output.

Stops when a rendering form or feed operation of the grading draw is not shown at least twice in
today's data, a family of rulings has fewer than two cases, a reading of the identity rules
(checks/identity_check.py) disagrees with the generator's customers after any stage of either draw,
the reference service misses any expected result (every metric 1.0 and an export that differs from
the expected one in no line), fewer than half of a request set is aimed at the
records and names the misreadings place differently, single-source kinds pass SINGLE_SOURCE_MAX of
the requests, a metric would be left out of the reward, a trivial delivery scores above 0 or earns S
above checks/stubs.py's S_MAX, a corruption of the reference's results (checks/corruptions.py) costs
less than it must, or a gate of checks/mutants.py fails. Reports, and exits 1 after the
other checks, when a misreading of the identity rules places fewer than MISREAD_MIN records
differently at a stage where it applies (the two that concern merges apply from the first night).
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
sys.path.insert(0, os.path.join(TASK, "tests"))
sys.path.insert(0, CHECKS)
import score
import stubs

METRICS = tuple(score.WEIGHTS)
AIMED_MIN = 0.5
SINGLE_SOURCE = ("tier", "owner", "on_call")
SINGLE_SOURCE_MAX = 0.20
MISREAD_MIN = 100
FROM_FIRST_NIGHT = ("merges last", "merges forgotten with their winner")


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


def check_shown(what, dev, grade):
    """Everything of a kind the grading draw uses is shown at least twice in today's data."""
    missing = sorted(k for k in grade if dev.get(k, 0) < 2)
    if missing:
        raise SystemExit(f"{what} not shown twice in today's data: {missing}")
    print(
        f"{what}: {len(dev)} in today's data, {len(grade)} in the grading draw, all shown"
    )


def session(python, app, draw, work):
    out = run(
        [
            python,
            "-I",
            os.path.join(CHECKS, "session.py"),
            app,
            draw,
            work,
            "--python",
            python,
        ],
        capture_output=True,
        text=True,
    ).stdout
    return json.loads(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--python", default=sys.executable)
    ap.add_argument("--skip-anchors", action="store_true")
    ap.add_argument("--skip-gates", action="store_true")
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
    check_shown("rendering forms", dev["forms"], grade["forms"])
    check_shown("feed operations", dev["ops"], grade["ops"])
    thin = sorted(k for k, n in dev["rulings"].items() if n < 2)
    if thin:
        raise SystemExit(f"rulings with fewer than two cases: {thin}")
    shutil.move(
        os.path.join(data, "rulings.md"),
        os.path.join(TASK, "environment", "app", "docs", "RULINGS.md"),
    )
    with open(os.path.join(work, "draws.json"), "w") as f:
        json.dump({"dev": dev, "grade": grade}, f, indent=1)

    low = {k: v for k, v in grade["aimed"].items() if v < AIMED_MIN}
    if low:
        raise SystemExit(
            f"request sets aimed under {AIMED_MIN} at contested records: {low}"
        )
    single = sum(grade["kinds"].get(k, 0) for k in SINGLE_SOURCE) / sum(
        grade["kinds"].values()
    )
    if single > SINGLE_SOURCE_MAX:
        raise SystemExit(f"single-source kinds are {single:.2f} of the requests")
    print(f"aimed share per set {grade['aimed']}; single-source kinds {single:.3f}")
    print("records each misreading places differently, per stage:")
    thin_stages = []
    for i, m in enumerate(grade["misreadings"]):
        print(f"  stage {i}: {m}")
        thin_stages += [
            (i, k, v)
            for k, v in m.items()
            if v < MISREAD_MIN and (i > 0 or k not in FROM_FIRST_NIGHT)
        ]
    if thin_stages:
        print(f"misreadings under {MISREAD_MIN} records: {thin_stages}")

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
        + [os.path.join(served, f"night-{n}") for n in range(1, 6)]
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
    got = session(
        a.python,
        os.path.join(TASK, "solution", "app"),
        draw,
        os.path.join(work, "oracle"),
    )
    with open(os.path.join(work, "oracle.json"), "w") as f:
        json.dump(got, f, indent=1, default=str)
    missed = {m: got["raw"][m] for m in METRICS if got["raw"][m] != 1.0}
    if got["raw"]["census"]["total"]:
        missed["census"] = got["raw"]["census"]
    if missed:
        raise SystemExit(f"the reference service misses expected results: {missed}")
    print("reference service: every metric 1.0; seconds per command:")
    print(json.dumps({k: v["seconds"] for k, v in got["timing"].items()}))
    if a.skip_anchors:
        return 1 if thin_stages else 0

    unchanged = session(
        a.python,
        os.path.join(TASK, "environment", "app"),
        draw,
        os.path.join(work, "unchanged"),
    )
    with open(os.path.join(work, "unchanged.json"), "w") as f:
        json.dump(unchanged, f, indent=1, default=str)
    trivial = stubs.raws(*stubs.load(os.path.join(private, "key")))
    sources = {"the unchanged service": unchanged["raw"], **trivial}
    anchors, best = {}, {}
    for m in METRICS:
        who = max(sources, key=lambda s: sources[s][m])
        anchors[m], best[m] = max(0.0, sources[who][m]), who
    left_out = sorted(m for m in METRICS if 1.0 - anchors[m] - score.D < score.MIN_SPAN)
    if left_out:
        raise SystemExit(
            f"metrics the anchors would leave out of the reward: {left_out}"
        )
    with open(os.path.join(private, "anchors.json"), "w") as f:
        json.dump(anchors, f, indent=1, sort_keys=True)
    print(
        json.dumps(
            {"anchors": anchors, "from": best, "unchanged timing": unchanged["timing"]},
            indent=1,
        )
    )
    run([a.python, "-I", os.path.join(CHECKS, "stubs.py")])
    run(
        [
            a.python,
            "-I",
            os.path.join(CHECKS, "corruptions.py"),
            os.path.join(work, "oracle"),
            os.path.join(private, "key"),
            os.path.join(private, "anchors.json"),
        ]
    )
    if a.skip_gates:
        return 1 if thin_stages else 0
    run(
        [
            a.python,
            "-I",
            os.path.join(CHECKS, "mutants.py"),
            draw,
            os.path.join(private, "anchors.json"),
            os.path.join(work, "mutants"),
            "--python",
            a.python,
        ]
    )
    return 1 if thin_stages else 0


if __name__ == "__main__":
    sys.exit(main())
