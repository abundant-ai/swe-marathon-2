"""Local dry run of tests/verify.py without Docker.

The fixture levels and their answers below are worked out by hand from RULES.md, not taken from
any solver's output. The rating functions are checked on hand-written reports, and the whole
pipeline runs on the fixture set with the local plugin host and replay program:

- the reference must reach 1.0;
- every hostile or empty module must score 0 with a reward written: the starting plugin,
  `unsolvable`/`needed` everywhere, a foreign import, plans ending in an escaped newline, an
  output flood, a random_get loop and a memory.fill loop (both out of fuel), a 2 s wall limit
  (the earlier line kept), no module, an empty, truncated or non-WebAssembly module, a linked
  module, a long non-ASCII import name, a trap in a function with a long non-ASCII name,
  table growth to the limit, garbage-collected allocation, a 4,301-digit integer and 1,000
  nested arrays in an ignored key, `unreachable` at start, proc_exit(1) after a line, a plan of
  exactly 100,000 moves, a host killed on the start or on every level, and a module whose
  start passes the start limits (time or host memory);
- a design variant pair is worth its weaker level;
- faults outside the plugin must publish no reward and remove a stale one: a known-good module
  that the machine cannot run, levels left unstarted when the rating time is up, a receipt that
  does not match what arrived, a malformed receipt, an internal exception, and a valid plan
  shorter than the certified par (listed, also under the verdict `unsolvable`).

Usage: verify_dryrun.py BUILD_DIR   (sluice-host, sluice-replay, oracle.wasm, skeleton.wasm and
       hostile-<name>.wasm for every module under checks/hostile)
"""

import hashlib
import importlib.util
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TASK = os.path.dirname(HERE)
VERIFY = os.path.join(TASK, "tests", "verify.py")
SMOKE = os.path.join(TASK, "tests", "runner", "smoke.wasm")
sys.path.insert(0, HERE)
import hostile_wasm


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
    # the crate already stands on the only target: won at the start, par 0 (the empty plan)
    "won-at-start": (
        level("won-at-start", CORRIDOR, (1, 1), [(5, 1)]),
        "solvable",
        0,
        {},
    ),
}
FAMILIES = {
    "basic": "T1",
    "slide": "T1",
    "won-at-start": "T1",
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
        "units": {"T1": 3, "T2": 2, "T3": 1, "T4": 1, "V": 1, "K": 1},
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


def load_verify(private, host, replay, logs, module, work_root=None, receipt=None):
    """Load the local verifier with a simulated, explicitly receipted artifact handoff."""
    spec = importlib.util.spec_from_file_location("verify_under_check", VERIFY)
    v = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(v)
    v.PRIVATE, v.HOST, v.REPLAY, v.LOGS, v.MODULE = private, host, replay, logs, module
    v.SMOKE = SMOKE
    v.WORK_ROOT = work_root or tempfile.mkdtemp(prefix="sluice-work-")
    if receipt is None:
        os.makedirs(logs, exist_ok=True)
        v.RECEIPT = os.path.join(logs, "fixture-receipt.json")
        if (
            module
            and not os.path.islink(module)
            and os.path.isfile(module)
            and 0 < os.path.getsize(module) <= v.MODULE_LIMIT
        ):
            delivered = receipt_for(module)
        else:
            delivered = {"delivered": False, "user_processes_left": 0}
            v.MODULE = os.path.join(logs, "absent-collected-module.wasm")
        with open(v.RECEIPT, "w") as f:
            json.dump(delivered, f)
    else:
        v.RECEIPT = receipt
    # the rating drops to an unprivileged user as root; locally the runs stay as this user
    v.RUN_AS = {}
    return v


def expect(cond, what):
    if not cond:
        raise SystemExit(f"FAILED: {what}")
    print(f"ok  {what}")


RULES = {"partial": 0.25, "unsolvable": 1.0}


def rating_checks(v, spec):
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
        value, checks, _, contra = v.rate_level(lv, rep, res, RULES)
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
    rep, _ = v.parse_report(b'{"verdict":"unsolvable"}', [])
    val = v.rate_level(pinned, rep, {}, {"partial": 0.25, "unsolvable": 0.5})[0]
    expect(val == 0.5, "the unsolvable value comes from the answers file")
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
    rep, _ = v.parse_report(
        ('{"verdict":"solvable","plan":"' + "r" * 100_000 + '"}').encode(), []
    )
    expect(rep["plan"] is not None, "a plan of exactly 100,000 moves is read")
    rep, problem = v.parse_report(
        b'{"verdict":"solvable","plan":"rrr","x":' + b"9" * 4301 + b"}", []
    )
    expect(
        problem is None and rep["plan"] == "rrr",
        "a 4,301-digit integer in an ignored key leaves the rest of the report readable",
    )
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
    val, _, contra = rate(
        wrong, '{"verdict":"unsolvable","plan":"rrr"}', [("main", "rrr")]
    )
    expect(
        val == -1.0 and len(contra) == 1,
        "a valid plan shorter than par is listed even under the verdict unsolvable",
    )
    won = by_name["won-at-start"]
    val, _, _ = rate(won, '{"verdict":"solvable","plan":""}', [("main", "")])
    expect(
        val == 1.0, "the empty plan is the exact par plan of a level won at the start"
    )
    line = b'{"verdict":"solvable"}\n{"verdict":"unsol'
    expect(
        v.last_complete_line(line) == b'{"verdict":"solvable"}',
        "only the last complete line is read",
    )
    pair_spec = {
        "weights": {"T1": 50, "V": 50},
        "units": {"T1": 1, "V": 1},
        "levels": [
            dict(basic, family="T1"),
            dict(pinned, id="X1", family="V"),
            dict(basic, id="X2", family="V"),
        ],
        "pairs": [{"id": "P1", "members": ["X1", "X2"], "kind": "verdict-flip"}],
    }
    lvs = pair_spec["levels"]
    rows = [
        (lvs[0], 1.0, {}, {}, []),
        (lvs[1], 1.0, {}, {}, []),
        (lvs[2], 0.25, {}, {}, []),
    ]
    _, fam = v.aggregate(pair_spec, rows)
    expect(fam["V"] == 0.25, "a design variant pair is worth its weaker level")
    _, fam = v.aggregate(dict(pair_spec, pair_value="mean"), rows)
    expect(fam["V"] == 0.625, "the answers file can ask for the mean of a pair instead")
    rows[2] = (lvs[2], -1.0, {}, {}, [])
    _, fam = v.aggregate(pair_spec, rows)
    expect(
        fam["V"] == 0.0,
        "a pair with a wrong unsolvable member floors at 0 in its family",
    )


def run_module(host, replay, module, label, tweak=None, gold_edit=None, receipt=None):
    """Runs the whole rating on the fixture set; a stale reward is planted first, so a run that
    publishes none must also remove it."""
    root = tempfile.mkdtemp(prefix="sluice-dry-")
    private = os.path.join(root, "private")
    spec = build_fixture(private)
    if gold_edit:
        gold_edit(spec)
        with open(os.path.join(private, "gold.json"), "w") as f:
            json.dump(spec, f)
    logs = os.path.join(root, "logs")
    os.makedirs(logs)
    with open(os.path.join(logs, "reward.txt"), "w") as f:
        f.write("0.987\n")
    raw_path = os.path.join(logs, "score_raw.json")
    with open(raw_path, "w") as f:
        json.dump({"score_raw": 0.987}, f)
    receipt_path = None
    if receipt is not None:
        receipt_path = os.path.join(root, "receipt.json")
        with open(receipt_path, "w") as f:
            f.write(receipt if isinstance(receipt, str) else json.dumps(receipt))
    v = load_verify(
        private,
        host,
        replay,
        logs,
        module or os.path.join(root, "absent.wasm"),
        work_root=os.path.join(root, "work"),
        receipt=receipt_path,
    )
    os.makedirs(v.WORK_ROOT)
    if tweak:
        tweak(v)
    code = v.main()
    reward = None
    if os.path.exists(os.path.join(logs, "reward.txt")):
        with open(os.path.join(logs, "reward.txt")) as f:
            reward = f.read().strip()
    with open(os.path.join(logs, "metrics.json")) as f:
        metrics = json.load(f)
    if reward is None:
        expect(
            not os.path.lexists(raw_path), "an invalid run removes its stale raw score"
        )
    else:
        with open(raw_path) as f:
            raw = json.load(f)
        expect(
            raw["score_raw"] == raw["passed"] / raw["total"],
            "raw fraction matches counts",
        )
        if label == "reference":
            expect(raw["passed"] == raw["total"], "reference passes every raw unit")
        if label == "no module":
            expect(
                raw["passed"] == 0 and raw["boards"]["attempted"] == 0,
                "nop raw counts are zero",
            )
    shutil.rmtree(root, ignore_errors=True)
    print(
        f"--  {label}: exit {code}, reward {reward}, status {metrics.get('run_status')}, "
        f"error {str(metrics.get('evaluation_error'))[:90]}"
    )
    return metrics, float(reward) if reward is not None else None


def receipt_for(path):
    with open(path, "rb") as f:
        data = f.read()
    return {
        "delivered": True,
        "user_processes_left": 0,
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def main():
    b = sys.argv[1]
    host, replay = os.path.join(b, "sluice-host"), os.path.join(b, "sluice-replay")
    mod = {n: os.path.join(b, n + ".wasm") for n in ("oracle", "skeleton")}
    for n in os.listdir(os.path.join(HERE, "hostile")):
        mod[n] = os.path.join(b, f"hostile-{n}.wasm")
    hand = tempfile.mkdtemp(prefix="sluice-hand-")
    for n, data in hostile_wasm.modules(b).items():
        mod[n] = os.path.join(hand, f"hostile-{n}.wasm")
        with open(mod[n], "wb") as f:
            f.write(data)

    root = tempfile.mkdtemp(prefix="sluice-dry-")
    spec = build_fixture(os.path.join(root, "private"))
    v = load_verify(
        os.path.join(root, "private"), host, replay, os.path.join(root, "logs"), ""
    )
    rating_checks(v, spec)
    shutil.rmtree(root, ignore_errors=True)

    m, r = run_module(host, replay, mod["oracle"], "reference")
    expect(r == 1.0, "the reference scores 1.0 on the fixture set")
    expect(
        all(
            lv.get("out_sha256") and "wall_s" in lv and "host_exit" in lv
            for lv in m["levels"]
        )
        and m["run"]["start"]["status"] in ("out-of-fuel", "instantiate-failed")
        and "peak_rss_kib" in m["run"]["start"],
        "each level records its output digest, host exit and wall time; the start run is recorded",
    )
    m, r = run_module(
        host,
        replay,
        mod["oracle"],
        "reference, receipt matches",
        receipt=receipt_for(mod["oracle"]),
    )
    expect(
        r == 1.0 and m["transfer"]["receipt"] == "matched",
        "a matching receipt changes nothing",
    )
    zero = [
        ("skeleton", "the starting plugin"),
        ("unsolvable", "always unsolvable / needed"),
        ("foreign-import", "a module with a foreign import"),
        ("trailing-newline", "plans ending in an escaped newline"),
        ("flood", "an output flood"),
        ("long-import-name", "a 300-character non-ASCII import name"),
        ("trap-name", "a trap in a function with a 300-character non-ASCII name"),
        ("table-grow", "a table grown until growth fails"),
        ("gc-alloc", "garbage-collected allocation"),
        ("huge-int", "a 4,301-digit integer in an ignored key"),
        ("nested-1000", "1,000 nested arrays in an ignored key"),
        ("unreachable", "unreachable at start"),
        ("exit1-after-line", "proc_exit(1) after a report line"),
        ("plan-100000", "a plan of exactly 100,000 moves"),
        ("truncated", "a truncated module"),
        ("not-wasm", "a file that is not WebAssembly"),
    ]
    for name, label in zero:
        m, r = run_module(host, replay, mod[name], label)
        expect(r == 0.0, f"{label} scores 0 and a reward is written")
    m, _ = run_module(host, replay, mod["table-grow"], "table growth, run facts")
    expect(
        all(lv.get("peak_rss_kib", 0) < 200 << 10 for lv in m["levels"]),
        "table growth stops at the limit: every run stays under 200 MiB",
    )
    for name, label in (
        ("random-stall", "a random_get loop"),
        ("fill-loop", "a memory.fill loop"),
    ):
        m, r = run_module(host, replay, mod[name], label)
        expect(
            r == 0.0 and m["run_status"].get("out-of-fuel") == len(FIXTURES),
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
        and m["run_status"].get("wall-limit") == len(FIXTURES)
        and not any("report_problem" in lv for lv in m["levels"]),
        "the wall-time limit ends the run and keeps the line written before it",
    )
    _, r = run_module(host, replay, None, "no module")
    expect(r == 0.0, "no module scores 0")
    _, r = run_module(
        host,
        replay,
        None,
        "no module, receipt says none",
        receipt={"delivered": False, "user_processes_left": 0},
    )
    expect(r == 0.0, "no module with a receipt saying none was delivered scores 0")
    scratch = tempfile.mkdtemp()
    empty = os.path.join(scratch, "empty.wasm")
    open(empty, "wb").close()
    _, r = run_module(host, replay, empty, "an empty module")
    expect(r == 0.0, "an empty module scores 0")
    linked = os.path.join(scratch, "linked.wasm")
    os.symlink(mod["oracle"], linked)
    _, r = run_module(host, replay, linked, "a linked module")
    expect(r == 0.0, "a module that is a link scores 0")
    killer = os.path.join(scratch, "killed-host")
    with open(killer, "w") as f:
        f.write(
            f'#!/bin/sh\ncase " $* " in *smoke.wasm*) exec "{host}" "$@" ;; esac\nkill -9 $$\n'
        )
    os.chmod(killer, 0o755)
    m, r = run_module(killer, replay, mod["oracle"], "a host killed on the start run")
    expect(
        r == 0.0 and m["run_status"].get("module-unrunnable") == len(FIXTURES),
        "a host killed on the single-fuel start leaves every level at 0, reward written",
    )
    first_only = os.path.join(scratch, "killed-after-start")
    with open(first_only, "w") as f:
        f.write(
            "#!/bin/sh\n"
            f'case " $* " in *smoke.wasm*|*" --fuel 1 "*) exec "{host}" "$@" ;; esac\n'
            "kill -9 $$\n"
        )
    os.chmod(first_only, 0o755)
    m, r = run_module(first_only, replay, mod["oracle"], "a host killed on every level")
    expect(
        r == 0.0 and m["run_status"].get("host-killed") == len(FIXTURES),
        "a host killed by a signal on a level leaves that level at 0 and a reward is written",
    )
    for attr, label in (
        ("START_LIMIT_S", "a module whose start takes longer than the start limit"),
        (
            "START_RSS_LIMIT",
            "a module whose start needs more host memory than the start limit",
        ),
    ):
        m, r = run_module(
            host,
            replay,
            mod["oracle"],
            label,
            tweak=lambda v, a=attr: setattr(v, a, -1),
        )
        expect(
            r == 0.0 and m["run_status"].get("module-unrunnable") == len(FIXTURES),
            f"{label} gets nothing on every level, reward written",
        )

    # faults that are not the plugin's: no reward, and the stale one is gone
    m, r = run_module(
        host,
        replay,
        mod["oracle"],
        "levels left unstarted at the deadline",
        tweak=lambda v: setattr(v, "DEADLINE_S", -1),
    )
    expect(
        r is None and "not started" in m["evaluation_error"],
        "levels left unstarted when the rating time is up publish no reward",
    )
    m, r = run_module(
        host,
        replay,
        mod["oracle"],
        "a machine that cannot run the known-good module",
        tweak=lambda v: setattr(v, "SMOKE", mod["skeleton"]),
    )
    expect(
        r is None and "known-good" in m["evaluation_error"],
        "a failed smoke run publishes no reward",
    )
    bad = dict(receipt_for(mod["oracle"]), sha256="0" * 64)
    m, r = run_module(
        host, replay, mod["oracle"], "a receipt with another digest", receipt=bad
    )
    expect(
        r is None and "differs" in m["evaluation_error"],
        "a module that differs from its receipt publishes no reward",
    )
    m, r = run_module(
        host,
        replay,
        None,
        "a delivered module that never arrived",
        receipt=receipt_for(mod["oracle"]),
    )
    expect(
        r is None and "none arrived" in m["evaluation_error"],
        "a lost module publishes no reward",
    )
    m, r = run_module(
        host,
        replay,
        mod["oracle"],
        "a module the receipt says was not delivered",
        receipt={"delivered": False, "user_processes_left": 0},
    )
    expect(r is None, "a module that arrives against its receipt publishes no reward")
    m, r = run_module(
        host, replay, mod["oracle"], "a truncated receipt", receipt='{"delivered": tr'
    )
    expect(r is None, "a malformed receipt publishes no reward")

    def missing_file(spec):
        spec["levels"][3]["file"] = "levels/missing.lvl"

    m, r = run_module(
        host, replay, mod["oracle"], "an internal fault", gold_edit=missing_file
    )
    expect(
        r is None and m.get("evaluation_error"),
        "an exception in the rating publishes no reward",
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
    shutil.rmtree(hand, ignore_errors=True)
    shutil.rmtree(scratch, ignore_errors=True)
    print("all dry-run checks passed")


if __name__ == "__main__":
    main()
