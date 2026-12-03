"""Local dry run of tests/verify.py without Docker.

The fixture levels and their answers below are worked out by hand from RULES.md, not taken from
any solver's output. The rating functions are checked on hand-written reports, and the whole
pipeline runs on the fixture set with the local plugin host and replay program for several
modules: the reference (must reach 1.0); the starting plugin, a module answering
`unsolvable`/`needed` everywhere, a module with a foreign import, no module, an empty module,
a report whose plans end in an escaped newline, an output flood, a random_get loop and a
memory.fill loop (each 0, with a reward written). It also checks that the host's wall-time
limit keeps the output written before it, that a host killed by a signal scores 0 (on the
single-fuel start that precedes the lanes, and on single levels), that a
launch deadline leaves levels at 0, and that a plan shorter than the certified par publishes
no reward and is listed.

Usage: verify_dryrun.py BUILD_DIR   (sluice-host, sluice-replay, oracle.wasm, skeleton.wasm and
       hostile-<name>.wasm for every module under checks/hostile)
"""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types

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
    real_run = subprocess.run

    def run_as_me(*args, **kw):
        # the rating drops to an unprivileged user as root; locally the run stays as this user
        for k in ("user", "group", "extra_groups"):
            kw.pop(k, None)
        return real_run(*args, **kw)

    v.subprocess = types.SimpleNamespace(
        run=run_as_me, TimeoutExpired=subprocess.TimeoutExpired
    )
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
        value, checks, _, contra = v.rate_level(lv, rep, res)
        return value, checks, contra

    val, _, _ = rate(basic, '{"verdict":"solvable","plan":"rrr"}', [("main", "rrr")])
    expect(val == 1.0, "an exact par plan is worth 1")
    val, _, _ = rate(basic, '{"verdict":"unknown","plan":"rrr"}', [("main", "rrr")])
    expect(
        val == 1.0, "a par plan is rated whatever the verdict, unless it is unsolvable"
    )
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
    rep, _ = v.parse_report(b'{"verdict":"solvable","plan":"rrr\\n"}', [])
    expect(rep["plan"] is None, "a plan ending in a newline reads as no plan")
    rep, _ = v.parse_report(
        ('{"verdict":"solvable","plan":"' + "r" * 100_001 + '"}').encode(), []
    )
    expect(rep["plan"] is None, "a plan over 100,000 moves reads as no plan")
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
    wrong = dict(basic, par=4)
    val, _, contra = rate(
        wrong, '{"verdict":"solvable","plan":"rrr"}', [("main", "rrr")]
    )
    expect(
        val == 0.0 and len(contra) == 1 and contra[0]["plan"] == "rrr",
        "a valid plan shorter than the certified par is listed as a contradiction",
    )
    line = b'{"verdict":"solvable"}\n{"verdict":"unsol'
    expect(
        v.last_complete_line(line) == b'{"verdict":"solvable"}',
        "only the last complete line is read",
    )


def run_module(host, replay, module, label, tweak=None, gold_edit=None):
    root = tempfile.mkdtemp(prefix="sluice-dry-")
    private = os.path.join(root, "private")
    spec = build_fixture(private)
    if gold_edit:
        gold_edit(spec)
        with open(os.path.join(private, "gold.json"), "w") as f:
            json.dump(spec, f)
    logs = os.path.join(root, "logs")
    v = load_verify(
        private, host, replay, logs, module or os.path.join(root, "absent.wasm")
    )
    if tweak:
        tweak(v)
    code = v.main()
    reward = None
    if os.path.exists(os.path.join(logs, "reward.txt")):
        with open(os.path.join(logs, "reward.txt")) as f:
            reward = f.read().strip()
    with open(os.path.join(logs, "metrics.json")) as f:
        metrics = json.load(f)
    shutil.rmtree(root, ignore_errors=True)
    print(
        f"--  {label}: exit {code}, reward {reward}, status {metrics.get('run_status')}, "
        f"families {metrics.get('family_values')}"
    )
    return metrics, float(reward) if reward is not None else None


def main():
    b = sys.argv[1]
    host, replay = os.path.join(b, "sluice-host"), os.path.join(b, "sluice-replay")
    mod = {n: os.path.join(b, n + ".wasm") for n in ("oracle", "skeleton")}
    for n in os.listdir(os.path.join(HERE, "hostile")):
        mod[n] = os.path.join(b, f"hostile-{n}.wasm")
    root = tempfile.mkdtemp(prefix="sluice-dry-")
    spec = build_fixture(os.path.join(root, "private"))
    v = load_verify(
        os.path.join(root, "private"),
        host,
        replay,
        os.path.join(root, "logs"),
        mod["oracle"],
    )
    rating_checks(v, spec, os.path.join(root, "private"))
    shutil.rmtree(root, ignore_errors=True)
    _, r = run_module(host, replay, mod["oracle"], "reference")
    expect(r == 1.0, "the reference scores 1.0 on the fixture set")
    for name, label in (
        ("skeleton", "the starting plugin"),
        ("unsolvable", "always unsolvable / needed"),
        ("foreign-import", "a module with a foreign import"),
        ("trailing-newline", "plans ending in an escaped newline"),
        ("flood", "an output flood"),
    ):
        _, r = run_module(host, replay, mod[name], label)
        expect(r == 0.0, f"{label} scores 0 and a reward is written")
    for name, label in (
        ("random-stall", "a random_get loop"),
        ("fill-loop", "a memory.fill loop"),
    ):
        m, r = run_module(host, replay, mod[name], label)
        expect(
            r == 0.0 and m["run_status"].get("out-of-fuel") == 8,
            f"{label} is paid for in fuel: it ends out of fuel, scores 0, reward written",
        )
    m, r = run_module(
        host,
        replay,
        mod["random-stall"],
        "a run past a 2 s wall-time limit",
        tweak=lambda v: setattr(v, "WALL_LIMIT_S", 2),
    )
    expect(
        r == 0.0
        and m["run_status"].get("wall-limit") == 8
        and not any("report_problem" in lv for lv in m["levels"]),
        "the wall-time limit ends the run and keeps the line written before it",
    )
    _, r = run_module(host, replay, None, "no module")
    expect(r == 0.0, "no module scores 0")
    empty = os.path.join(tempfile.mkdtemp(), "empty.wasm")
    open(empty, "wb").close()
    _, r = run_module(host, replay, empty, "an empty module")
    expect(r == 0.0, "an empty module scores 0")
    killer = os.path.join(tempfile.mkdtemp(), "killed-host")
    with open(killer, "w") as f:
        f.write("#!/bin/sh\nkill -9 $$\n")
    os.chmod(killer, 0o755)
    m, r = run_module(killer, replay, mod["oracle"], "a host killed by a signal")
    expect(
        r == 0.0 and m["run_status"].get("module-unrunnable") == 8,
        "a host killed by a signal on the single-fuel start leaves every level at 0, reward written",
    )
    first_only = os.path.join(tempfile.mkdtemp(), "killed-after-start")
    with open(first_only, "w") as f:
        f.write(
            "#!/bin/sh\n"
            f'case " $* " in *" --fuel 1 "*) exec "{host}" "$@" ;; esac\n'
            "kill -9 $$\n"
        )
    os.chmod(first_only, 0o755)
    m, r = run_module(first_only, replay, mod["oracle"], "a host killed on every level")
    expect(
        r == 0.0 and m["run_status"].get("host-killed") == 8,
        "a host killed by a signal on a level leaves that level at 0 and a reward is written",
    )
    m, r = run_module(
        host,
        replay,
        mod["oracle"],
        "past the launch deadline",
        tweak=lambda v: setattr(v, "DEADLINE_S", -1),
    )
    expect(
        r == 0.0 and m["run_status"].get("not-run") == 8,
        "levels not started before the deadline count 0 and a reward is written",
    )

    def raise_par(spec):
        for lv in spec["levels"]:
            if lv["name"] == "basic":
                lv["par"] = 4

    m, r = run_module(
        host, replay, mod["oracle"], "gold contradicted", gold_edit=raise_par
    )
    expect(
        r is None
        and m.get("contradictions")
        and m["contradictions"][0]["kind"] == "plan shorter than par",
        "a plan shorter than the certified par publishes no reward and is listed",
    )
    print("all dry-run checks passed")


if __name__ == "__main__":
    main()
