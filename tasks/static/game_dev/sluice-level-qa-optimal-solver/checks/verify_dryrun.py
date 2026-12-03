"""Local dry run of tests/verify.py without Docker.

The fixture levels and their answers below are worked out by hand from RULES.md, not taken from
any solver's output. The rating functions are checked on hand-written reports, and the whole
pipeline runs on the fixture set with the local plugin host and replay program for several
modules: the reference (must reach 1.0), the starting plugin (0), a module that answers
`unsolvable`/`needed` everywhere (0), a module with a foreign import (0) and no module (0).

Usage: verify_dryrun.py HOST REPLAY ORACLE.wasm SKELETON.wasm UNSOLVABLE.wasm FOREIGN.wasm
"""

import getpass
import grp
import importlib.util
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
VERIFY = os.path.join(HERE, "..", "tests", "verify.py")


def level(name, rows, player, crates, features=()):
    w, h = len(rows[0]), len(rows)
    out = [
        "sluice 1",
        f"name {name}",
        f"size {w} {h}",
        "board",
        *rows,
        f"player {player[0]} {player[1]}",
    ]
    out += [f"crate {x} {y}" for x, y in crates] + list(features) + ["end"]
    return "\n".join(out) + "\n"


CORRIDOR = ["#######", "#....x#", "#######"]
FIXTURES = {
    # crate at 3 pushed right twice after one step: par 3 (rrr)
    "basic": (level("basic", CORRIDOR, (1, 1), [(3, 1)]), "solvable", 3, {}),
    "basic2": (level("basic2", CORRIDOR, (1, 1), [(3, 1)]), "solvable", 3, {}),
    # one push slides the crate over the ice onto the target: par 1 (r)
    "slide": (
        level("slide", ["########", "#..:::x#", "########"], (1, 1), [(2, 1)]),
        "solvable",
        1,
        {},
    ),
    "slide2": (
        level("slide2", ["########", "#..:::x#", "########"], (1, 1), [(2, 1)]),
        "solvable",
        1,
        {},
    ),
    # two crates in a one-cell corridor can never move: unsolvable
    "pinned": (
        level("pinned", ["########", "#...~.x#", "########"], (1, 1), [(2, 1), (3, 1)]),
        "unsolvable",
        None,
        {},
    ),
    # RULES example 26: par 1 (r), and r never touches the plate
    "plate": (
        level(
            "plate",
            ["#######", "#.a...#", "#.....#", "#..x..#", "#######"],
            (1, 3),
            [(2, 3)],
            ["feature amber-step plate 2 1"],
        ),
        "solvable",
        1,
        {"amber-step": "skippable"},
    ),
    # the target one cell nearer than in `basic`: par 2 (rr)
    "basic-near": (
        level("basic-near", ["#######", "#...x.#", "#######"], (1, 1), [(3, 1)]),
        "solvable",
        2,
        {},
    ),
    # slide to the first floor cell, walk three cells, push twice: par 6 (rrrrrr)
    "slide-walk": (
        level(
            "slide-walk", ["##########", "#..:::..x#", "##########"], (1, 1), [(2, 1)]
        ),
        "solvable",
        6,
        {},
    ),
}
FAMILIES = {
    "basic": "T1",
    "slide": "T1",
    "slide2": "T2",
    "pinned": "T2",
    "plate": "T3",
    "slide-walk": "T4",
    "basic2": "V",
    "basic-near": "V",
}


def build_fixture(root):
    os.makedirs(os.path.join(root, "levels"))
    levels = []
    for i, (name, (text, verdict, par, feats)) in enumerate(FIXTURES.items(), 1):
        lid = f"F{i:02d}"
        with open(os.path.join(root, "levels", lid + ".lvl"), "w") as f:
            f.write(text)
        levels.append(
            {
                "id": lid,
                "name": name,
                "file": f"levels/{lid}.lvl",
                "family": FAMILIES[name],
                "verdict": verdict,
                "par": par,
                "features": feats,
                "fuel": 4_000_000_000,
            }
        )
    ids = {lv["name"]: lv["id"] for lv in levels}
    spec = {
        "weights": {"T1": 5, "T2": 8, "T3": 20, "T4": 22, "V": 30, "K": 15},
        "units": {"T1": 2, "T2": 2, "T3": 1, "T4": 1, "V": 1, "K": 1},
        "levels": levels,
        "pairs": [
            {
                "id": "P01",
                "members": [ids["basic2"], ids["basic-near"]],
                "kind": "par-shift",
            }
        ],
    }
    with open(os.path.join(root, "gold.json"), "w") as f:
        json.dump(spec, f)
    return spec


def load_verify(private, host, replay, logs, module):
    spec = importlib.util.spec_from_file_location("verify_under_check", VERIFY)
    v = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(v)
    v.PRIVATE, v.HOST, v.REPLAY, v.LOGS, v.MODULE = private, host, replay, logs, module
    v.RUN_USER = getpass.getuser()
    v.RUN_GROUP = grp.getgrgid(os.getgid()).gr_name
    return v


def expect(cond, what):
    if not cond:
        raise SystemExit(f"FAILED: {what}")
    print(f"ok  {what}")


def rating_checks(v, spec, private):
    by_name = {lv["name"]: lv for lv in spec["levels"]}
    basic, pinned, plate = by_name["basic"], by_name["pinned"], by_name["plate"]

    def rate(lv, line, plans):
        rep, _ = v.parse_report(
            line.encode() if line is not None else None, list(lv["features"])
        )
        res = {}
        if plans:
            rows = v.replay(lv, [p for _, p in plans], tempfile.mkdtemp())
            res = {k: r for (k, _), r in zip(plans, rows)}
        return v.rate_level(lv, rep, res)

    val, _, _ = rate(basic, '{"verdict":"solvable","plan":"rrr"}', [("main", "rrr")])
    expect(val == 1.0, "an exact par plan is worth 1")
    val, _, _ = rate(
        basic, '{"verdict":"solvable","plan":"rlrrr"}', [("main", "rlrrr")]
    )
    expect(
        abs(val - 0.25 * 3 / 5) < 1e-12,
        "a valid plan of length 5 on par 3 is worth 0.25*3/5",
    )
    val, _, _ = rate(basic, '{"verdict":"solvable","plan":"rr"}', [("main", "rr")])
    expect(val == 0.0, "a plan that does not win is worth 0")
    val, _, _ = rate(basic, '{"verdict":"unsolvable"}', [])
    expect(val == -1.0, "unsolvable on a winnable level is worth -1")
    val, _, _ = rate(pinned, '{"verdict":"unsolvable"}', [])
    expect(val == 1.0, "unsolvable on an unwinnable level is worth 1")
    val, _, _ = rate(pinned, '{"verdict":"solvable","plan":"r"}', [("main", "r")])
    expect(val == 0.0, "a claimed plan on an unwinnable level is worth 0")
    val, _, _ = rate(basic, "not json", [])
    expect(val == 0.0, "a malformed last line is worth 0")
    val, _, _ = rate(basic, '{"verdict":"solvable","plan":"RRR"}', [])
    expect(val == 0.0, "a plan with other letters reads as no plan")
    _, ch, _ = rate(
        plate,
        '{"verdict":"solvable","plan":"r","features":{"amber-step":{"answer":"skippable","plan":"r"}}}',
        [("main", "r"), ("w:amber-step", "r")],
    )
    expect(
        ch["amber-step"] == 1.0,
        "a skippable answer with a valid avoiding witness is worth 1",
    )
    _, ch, _ = rate(
        plate,
        '{"verdict":"solvable","plan":"r","features":{"amber-step":{"answer":"skippable","plan":"uurlddr"}}}',
        [("main", "r"), ("w:amber-step", "uurlddr")],
    )
    expect(ch["amber-step"] == 0.0, "a witness that touches the feature is worth 0")
    _, ch, _ = rate(
        plate,
        '{"verdict":"solvable","plan":"r","features":{"amber-step":{"answer":"needed"}}}',
        [("main", "r")],
    )
    expect(ch["amber-step"] == -1.0, "needed on a skippable feature is worth -1")
    line = b'{"verdict":"solvable"}\n{"verdict":"unsol'
    expect(
        v.last_complete_line(line) == b'{"verdict":"solvable"}',
        "only the last complete line is read",
    )


def run_module(host, replay, module, label):
    root = tempfile.mkdtemp(prefix="sluice-dry-")
    private = os.path.join(root, "private")
    spec = build_fixture(private)
    logs = os.path.join(root, "logs")
    v = load_verify(
        private, host, replay, logs, module or os.path.join(root, "absent.wasm")
    )
    code = v.main()
    reward = None
    if os.path.exists(os.path.join(logs, "reward.txt")):
        with open(os.path.join(logs, "reward.txt")) as f:
            reward = f.read().strip()
    with open(os.path.join(logs, "metrics.json")) as f:
        metrics = json.load(f)
    shutil.rmtree(root, ignore_errors=True)
    print(
        f"--  {label}: exit {code}, reward {reward}, families {metrics.get('family_values')}"
    )
    return spec, float(reward) if reward is not None else None


def main():
    host, replay, oracle, skeleton, unsolvable, foreign = sys.argv[1:7]
    root = tempfile.mkdtemp(prefix="sluice-dry-")
    spec = build_fixture(os.path.join(root, "private"))
    v = load_verify(
        os.path.join(root, "private"), host, replay, os.path.join(root, "logs"), oracle
    )
    rating_checks(v, spec, os.path.join(root, "private"))
    shutil.rmtree(root, ignore_errors=True)
    _, r = run_module(host, replay, oracle, "reference")
    expect(r == 1.0, "the reference scores 1.0 on the fixture set")
    _, r = run_module(host, replay, skeleton, "starting plugin")
    expect(r == 0.0, "the starting plugin scores 0")
    _, r = run_module(host, replay, unsolvable, "always unsolvable / needed")
    expect(r == 0.0, "always unsolvable and needed scores 0")
    _, r = run_module(host, replay, foreign, "foreign import")
    expect(r == 0.0, "a module with a foreign import scores 0")
    _, r = run_module(host, replay, None, "no module")
    expect(r == 0.0, "no module scores 0")
    print("all dry-run checks passed")


if __name__ == "__main__":
    main()
