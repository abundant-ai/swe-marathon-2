"""Local checks of the scoring, the runner, the collect step, the result files and the wording,
without Docker.

Run: uv run --project <repo root> pytest tasks/static/library_build/noir-1-0-checker/checks
The checks that need the private packages (tests/private/units.jsonl.gz) skip without them.
The runner checks start local Python programs in place of the lane users' runs.
"""

import gzip
import importlib.machinery
import importlib.util
import itertools
import json
import os
import random
import re
import subprocess
import sys
import threading
import time
import tomllib
from types import SimpleNamespace

import pytest

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(TASK, "tests"))
sys.path.insert(0, os.path.join(TASK, "checks"))

import verify
from verifier import kinds, runner, score

PRIVATE = os.path.join(TASK, "tests", "private", "units.jsonl.gz")
UNCONSTRAINED_CALL = kinds.KINDS["TY_UNCONSTRAINED_CALL"][1]


def d(sev, line, col, msg, file="src/lib.nr"):
    return {"severity": sev, "file": file, "line": line, "column": col, "message": msg}


def _load(path, name):
    loader = importlib.machinery.SourceFileLoader(name, path)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


# ------------------------------------------------------------------ tiers, built from the rule
def test_exact_match_earns_full_credit():
    g = [d("error", 4, 17, "Expected type u8, found type u32")]
    assert score.match_unit(g, list(g)) == (
        1.0,
        {"column": 1, "message": 0, "line": 0, "kind": 0},
        [],
    )


def test_wrong_column_keeps_half_credit():
    g = [d("error", 4, 17, "Expected type u8, found type u32")]
    c = [d("error", 4, 18, "Expected type u8, found type u32")]
    assert score.match_unit(g, c)[0] == pytest.approx(0.5)


def test_same_kind_same_line_other_text_is_line_credit():
    g = [d("error", 4, 17, "Expected type u8, found type u32")]
    c = [d("error", 4, 17, "Expected type u16, found type u32")]
    assert score.match_unit(g, c)[0] == pytest.approx(0.3)


def test_same_kind_within_two_lines_is_kind_credit_and_further_is_nothing():
    g = [d("warning", 9, 4, "unused function helper")]
    assert score.match_unit(g, [d("warning", 11, 4, "unused function other")])[
        0
    ] == pytest.approx(0.1)
    assert score.match_unit(g, [d("warning", 12, 4, "unused function other")]) == (
        0.0,
        {"column": 0, "message": 0, "line": 0, "kind": 0},
        [1.0],
    )


def test_other_kind_or_file_or_severity_earns_nothing_and_is_a_false_report():
    g = [d("warning", 9, 4, "unused function helper")]
    for c in (
        d("warning", 9, 4, "unused variable helper"),
        d("error", 9, 4, "unused function helper"),
        d("warning", 9, 4, "unused function helper", file="src/main.nr"),
    ):
        assert score.match_unit(g, [c]) == (
            0.0,
            {"column": 0, "message": 0, "line": 0, "kind": 0},
            [1.0],
        )


def test_a_message_with_no_kind_matches_only_by_its_text():
    g = [d("error", 1, 1, "something nargo never prints")]
    assert score.match_unit(g, [g[0]])[0] == 1.0
    assert score.match_unit(g, [d("error", 1, 2, g[0]["message"])])[0] == 0.5
    assert score.match_unit(g, [d("error", 1, 1, "something else")])[0] == 0.0


def test_any_message_within_the_limits_is_classified_and_line_breaks_have_no_kind():
    long = "Expected type " + "u8" * 2000 + ", found type u32"
    assert kinds.classify("error", long) == "TY_MISMATCH"
    assert kinds.classify("error", "Expected type u8, found type u32") == "TY_MISMATCH"
    assert kinds.classify("error", "Expected type u8,\nfound type u32") is None
    assert kinds.classify("error", "Expected type , found type u32") is None
    assert kinds.classify("warning", "Expected type u8, found type u32") is None


def test_each_reported_diagnostic_matches_at_most_once():
    g = [
        d("error", 3, 5, "cannot find `a` in this scope"),
        d("error", 3, 9, "cannot find `b` in this scope"),
    ]
    credit, tiers, charges = score.match_unit(g, [g[0]])
    assert (credit, tiers["column"], charges) == (1.0, 1, [])


def test_better_tiers_are_taken_first():
    g = [
        d("error", 3, 5, "cannot find `a` in this scope"),
        d("error", 7, 5, "cannot find `b` in this scope"),
    ]
    assert score.match_unit(g, [g[1], g[0]])[0] == 2.0


def test_false_reports_cost_one_each_counted_up_to_five_plus_expected():
    fam = score.new_family()
    score.add_unit(fam, [], [d("error", i, 1, "x") for i in range(1, 12)], True)
    assert fam["false_reports"] == 11 and fam["charged_false_reports"] == 5
    assert fam["charge"] == 5.0
    assert score.family_score(fam, 10) == 0.0
    fam = score.new_family()
    gold = [d("error", 1, 1, "cannot find `a` in this scope")] * 3
    score.add_unit(fam, gold, [d("error", i, 1, "x") for i in range(5, 25)], False)
    assert fam["charged_false_reports"] == 8
    assert score.FALSE_REPORT_CHARGE == 1.0


def test_a_second_report_of_a_matched_diagnostic_costs_what_it_would_have_earned_less():
    g = [d("error", 4, 17, "Expected type u8, found type u32")]
    wrong_col = d("error", 4, 14, g[0]["message"])
    assert score.match_unit(g, [g[0], wrong_col])[2] == [0.5]
    assert score.match_unit(g, [g[0], g[0]])[2] == [1.0]
    spray = [d("error", 4, c, g[0]["message"]) for c in range(1, 12) if c != 17]
    credit, _, charges = score.match_unit(g, [g[0], *spray])
    assert credit - sum(sorted(charges, reverse=True)[: score.cap_for(1)]) < 0


def _net(gold, cand):
    fam = score.new_family()
    score.add_unit(fam, gold, cand, not gold)
    return fam["credit"] - fam["charge"]


def test_adding_the_exact_report_never_lowers_net_credit_random_cases():
    rng = random.Random(5)
    msgs = [
        "Expected type u8, found type u32",
        "Expected type u16, found type u32",
        "unused variable a",
        "unused variable b",
        "cannot find `q` in this scope",
    ]
    for _ in range(3000):
        gold = [
            d(
                "error" if "unused" not in m else "warning",
                rng.randint(1, 6),
                rng.randint(1, 4),
                m,
            )
            for m in rng.sample(msgs, rng.randint(1, 3))
        ]
        cand = []
        for _ in range(rng.randint(0, 5)):
            base = dict(rng.choice(gold))
            base["line"] += rng.choice([0, 0, 1, -1, 3])
            base["column"] += rng.choice([0, 1, -1])
            if base["line"] < 1 or base["column"] < 1:
                continue
            cand.append(base)
        missing = [x for x in gold if x not in cand]
        if not missing:
            continue
        before = _net(gold, cand)
        after = _net(gold, cand + [rng.choice(missing)])
        assert after >= before - 1e-9, (gold, cand)


def test_a_failed_run_of_a_graded_unit_earns_nothing_and_of_a_clean_unit_costs_one():
    fam = score.new_family()
    score.add_unit(fam, [d("error", 1, 1, "x")], None, False)
    assert fam["failed_runs"] == 1 and fam["credit"] == 0 and fam["charge"] == 0
    assert fam["graded_units"] == 1 and fam["graded_units_exact"] == 0
    fam = score.new_family()
    score.add_unit(fam, [], None, True)
    assert fam["charge"] == 1.0 and fam["clean_units_failed"] == 1
    assert fam["clean_units_passed"] == 0


def test_clean_units_never_count_as_exact_graded_units():
    fam = score.new_family()
    score.add_unit(fam, [], [], True)
    assert fam["clean_units_passed"] == 1 and fam["graded_units_exact"] == 0


def test_session_diagnostics_count_once_each():
    a = d("error", 3, 5, "cannot find `a` in this scope")
    b = d("warning", 9, 9, "unused variable w")
    golds = [[], [a], [a, b], [a]]
    assert score.session_expected(golds) == 2
    assert score.session_weights(golds) == [[], [1 / 3], [1 / 3, 1.0], [1 / 3]]
    fam = score.new_family()
    for g, w in zip(golds, score.session_weights(golds)):
        score.add_unit(fam, g, list(g), not g, w)
    assert score.family_score(fam, 2) == pytest.approx(1.0)


def test_weights_sum_to_one_hundred_and_lean_on_inference():
    w = score.WEIGHTS
    assert sum(w.values()) == 100
    assert w["F0"] + w["F1"] + w["F2"] + w["F3"] + w["F4"] < 20
    assert w["F5"] + w["F7"] + w["F8"] + w["P"] + w["S"] >= 70


def test_surplus_exact_copies_are_charged_in_full_and_expected_repeats_are_kept():
    g = [d("error", 4, 17, "Expected type u8, found type u32")]
    fam = score.new_family()
    score.add_unit(fam, g, [g[0], g[0]], False)
    assert fam["credit"] - fam["charge"] == 0.0
    assert fam["graded_units_exact"] == 0
    fam = score.new_family()
    score.add_unit(fam, g * 2, [g[0], g[0]], False)
    assert (fam["credit"], fam["charge"], fam["graded_units_exact"]) == (2.0, 0.0, 1)
    fam = score.new_family()
    score.add_unit(fam, g * 2, [g[0]] * 3, False)
    assert fam["credit"] - fam["charge"] == 1.0


def test_a_repeated_exact_report_still_earns_a_lower_tier_of_a_sibling():
    """Two expected diagnostics on one line with one message, at columns 5 and 9: the first
    printed twice earns 1.0 for it and 0.5 (wrong column) for the second."""
    g1 = d("error", 4, 5, "Expected type u8, found type u32")
    g2 = d("error", 4, 9, "Expected type u8, found type u32")
    credit, tiers, charges = score.match_unit([g1, g2], [g1, g1])
    assert (credit, tiers["column"], tiers["message"], charges) == (1.5, 1, 1, [])
    credit, tiers, charges = score.match_unit([g1, g2], [g1, g1, g1])
    assert credit == 1.5 and charges == [0.5]


def test_an_exact_report_never_displaces_credit_a_copy_earned_elsewhere():
    """A copy of B beyond its count also sits within two lines of A's line with A's kind; adding
    A's exact report must not lower the net credit."""
    a = d("error", 10, 5, "Expected type u8, found type u32")
    b = d("error", 11, 7, "Expected type u16, found type u64")
    before = _net([a, b], [b, b])
    after = _net([a, b], [b, b, a])
    assert after >= before


def _s05_check6():
    """The shape of a session check with four expected diagnostics, one of them B: a warning
    that 81 unrelated reports at its position and one same-line report of its kind surround."""
    a = d(
        "error",
        53,
        1,
        "The value `300` cannot fit into `u8` which has range `0..=255`",
        "src/market/mod.nr",
    )
    b = d("warning", 12, 9, "unused variable audit_value", "src/annex_witness/mod.nr")
    others = [
        d("error", 70, 5, "cannot find `x` in this scope", "src/main.nr"),
        d("error", 80, 5, "cannot find `y` in this scope", "src/main.nr"),
    ]
    noise = [d("warning", 12, 9, "audit filler", b["file"]) for _ in range(81)]
    near = d("warning", 12, 9, "unused variable audit_name", b["file"])
    return [a, b, *others], a, noise, near


def test_an_exact_report_or_another_order_never_changes_other_credit():
    gold, a, noise, near = _s05_check6()
    base = score.match_unit(gold, noise + [near])
    assert base[1]["line"] == 1
    with_a = score.match_unit(gold, [a] + noise + [near])
    assert with_a[1]["line"] == 1 and with_a[1]["column"] == 1
    assert with_a[0] == pytest.approx(base[0] + 1.0)
    assert sorted(with_a[2]) == sorted(base[2])
    rng = random.Random(3)
    cand = [a] + noise + [near]
    for _ in range(20):
        rng.shuffle(cand)
        assert score.match_unit(gold, list(cand)) == with_a


# ------------------------------------------------------------------ output parsing
def test_parse_lines_accepts_the_documented_form_and_ignores_blank_lines():
    out = runner.parse_lines(
        b'{"severity":"error","file":"src/a.nr","line":1,"column":2,"message":"m"}\n\n  \n'
    )
    assert out == [d("error", 1, 2, "m", file="src/a.nr")]


@pytest.mark.parametrize(
    "line",
    [
        b"not json",
        b'{"severity":"bug","file":"f","line":1,"column":1,"message":"m"}',
        b'{"severity":"error","file":"f","line":"1","column":1,"message":"m"}',
        b'{"severity":"error","file":"f","line":true,"column":1,"message":"m"}',
        b'{"severity":"error","line":1,"column":1,"message":"m"}',
        b'{"severity":"error","file":"f","line":0,"column":1,"message":"m"}',
        b'{"severity":"error","file":"f","line":1,"column":0,"message":"m"}',
        b'{"severity":"error","file":"f","line":-3,"column":1,"message":"m"}',
        b'{"severity":"error","file":"f","line":1,"column":1,"message":"'
        + b"m" * 5000
        + b'"}',
        b"[1, 2]",
        b"\xff\xfe",
        b"[" * 200000,
        b'{"a":' * 200000,
        b'{"line":' + b"9" * 10000 + b"}",
        b'{"severity":"error","file":"f","line":1,"column":1,"message":"m","x":NaN}',
        b'{"severity":"error","file":"f","line":1,"column":1,"message":"m","x":Infinity}',
        b'{"severity":"error","file":"f","line":1,"column":1,"message":"m","x":-Infinity}',
        b'\x0c{"severity":"error","file":"f","line":1,"column":1,"message":"m"}',
    ],
)
def test_parse_lines_refuses_anything_else(line):
    with pytest.raises(runner.RunFailed):
        runner.parse_lines(line)


def test_a_reply_with_a_non_json_constant_fails_even_in_an_ignored_member():
    good = {"diagnostics": [d("error", 2, 3, "m")]}
    assert runner.parse_reply(json.dumps(good).encode()) == good["diagnostics"]
    for token in (b"NaN", b"Infinity", b"-Infinity"):
        line = json.dumps(good).encode()[:-1] + b', "note": ' + token + b"}"
        with pytest.raises(runner.RunFailed):
            runner.parse_reply(line)


def test_lines_drop_blank_lines_and_measure_from_the_first_other_byte():
    split = runner.Lines(10)
    assert split.feed(b"   \t\r\n") == []
    assert split.feed(b" " * 50 + b"{ab}\n") == [b"{ab}"]
    assert split.feed(b"0123456789X") == [None]
    assert split.feed(b"more\n{c}\n  {d") == [b"{c}"]
    assert split.end() == b"{d"


@pytest.mark.parametrize("payload", [b"[" * 200000, b'{"a":' * 200000])
def test_parse_reply_refuses_deep_nesting_as_a_failed_run(payload):
    with pytest.raises(runner.RunFailed):
        runner.parse_reply(payload)


def test_more_diagnostics_than_the_limit_fail_the_run():
    one = b'{"severity":"error","file":"f","line":1,"column":1,"message":"m"}\n'
    assert len(runner.parse_lines(one * runner.MAX_DIAGNOSTICS)) == 1000
    with pytest.raises(runner.RunFailed):
        runner.parse_lines(one * (runner.MAX_DIAGNOSTICS + 1))


# ------------------------------------------------------------------ runner pieces that need no lane user
def test_run_folders_are_opaque_and_fresh(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "RUNS", str(tmp_path))
    a, b = runner.new_run_folder(), runner.new_run_folder()
    assert a != b
    for p in (a, b):
        assert re.fullmatch(r"[0-9a-f]{24}", os.path.basename(p))


def test_proc_parsing():
    assert runner._state(b"12 (a) b) S 1 2") == "S"
    assert runner._state(b"12 (x) Z 1") == "Z"
    assert runner._uids(b"Name:\tx\nUid:\t1001\t1001\t1001\t1001\nGid:\t5\n") == {1001}
    assert runner._uids(b"Name:\tx\n") == set()


def _monitor(monkeypatch, procs):
    killed = []
    monkeypatch.setattr(runner, "_kill_pids", lambda pids: killed.extend(pids))
    monkeypatch.setattr(runner, "_processes", lambda: iter(procs))
    monkeypatch.setattr(runner, "_read", lambda path: b"")
    m = runner.Monitor()
    m.thread = "not started in this check"
    return m, killed


def test_the_monitor_ends_a_lane_over_its_memory(monkeypatch):
    m, killed = _monitor(
        monkeypatch,
        [
            (11, b"Uid:\t5001\t5001\t5001\t5001\nVmRSS:\t600000 kB\n"),
            (12, b"Uid:\t5001\t5001\t5001\t5001\nVmRSS:\t600000 kB\n"),
            (13, b"Uid:\t5002\t5002\t5002\t5002\nVmRSS:\t1000 kB\n"),
        ],
    )
    m.watch(5001, 1 << 30)
    m.watch(5002, 1 << 30)
    m.check_once()
    assert m.release(5001) == "memory" and m.release(5002) is None
    assert sorted(killed) == [11, 12]


def test_the_monitor_ends_a_run_over_its_own_disk_quota(monkeypatch, tmp_path):
    m, killed = _monitor(
        monkeypatch, [(21, b"Uid:\t5003\t5003\t5003\t5003\nVmRSS:\t10 kB\n")]
    )
    small, big = tmp_path / "small", tmp_path / "big"
    small.mkdir()
    big.mkdir()
    monkeypatch.setattr(runner, "RUN_DISK_BYTES", 1 << 20)
    with open(small / "staged", "wb") as f:
        f.write(os.urandom(3 << 20))
    m.watch(5003, 1 << 30, str(big))
    m.watch(5004, 1 << 30, str(small))
    with open(big / "blob", "wb") as f:
        f.write(os.urandom(3 << 20))
    (small / "a").write_bytes(b"x")
    for _ in range(runner.DISK_EVERY):
        m.check_once()
    assert m.release(5003) == "disk" and m.release(5004) is None
    assert killed == [21]
    assert isinstance(runner._verdict("disk"), runner.RunFailed)
    assert str(runner._verdict("disk")) == "over the disk limit"


def test_the_file_quota_counts_only_what_the_run_adds(monkeypatch, tmp_path):
    m, killed = _monitor(
        monkeypatch, [(21, b"Uid:\t5003\t5003\t5003\t5003\nVmRSS:\t10 kB\n")]
    )
    monkeypatch.setattr(runner, "RUN_FILES", 50)
    base = tmp_path / "run"
    for sub in ("pkg/src", "home", "tmp"):
        (base / sub).mkdir(parents=True)
    (base / "pkg" / "Nargo.toml").write_text("")
    (base / "pkg" / "src" / "lib.nr").write_text("")
    m.watch(5003, 1 << 30, str(base))
    for i in range(50):
        (base / "tmp" / f"f{i}").write_bytes(b"")
    for _ in range(runner.DISK_EVERY):
        m.check_once()
    assert killed == [] and m.reasons == {}
    (base / "home" / "one-more").write_bytes(b"")
    for _ in range(runner.DISK_EVERY):
        m.check_once()
    assert m.release(5003) == "disk" and killed == [21]


def test_the_monitor_turns_a_low_host_disk_into_a_fault(monkeypatch):
    m, _ = _monitor(monkeypatch, [])
    m.watch(5005, 1 << 30)
    m.set_disk_floor(1 << 30)
    m._free = lambda: 1 << 20
    m.check_once()
    reason = m.release(5005)
    assert reason == "host" and isinstance(runner._verdict(reason), runner.HostFault)


def test_folder_usage_counts_bytes_and_stops_on_many_files(tmp_path):
    for i in range(30):
        (tmp_path / f"f{i}").write_bytes(b"x" * 10)
    used, entries = runner.folder_usage(str(tmp_path))
    assert entries == 30 and used >= 0
    _, entries = runner.folder_usage(str(tmp_path), max_entries=10)
    assert entries == 11


@pytest.fixture
def local_runs(tmp_path, monkeypatch):
    """Run the runner's own run_package and run_session on local Python programs."""

    def prepare(lane, files):
        base = str(tmp_path / f"run{time.monotonic_ns()}")
        parts = [os.path.join(base, x) for x in ("pkg", "home", "tmp")]
        for p in parts:
            os.makedirs(p)
        return (base, *parts)

    state = {"program": "", "starts": 0}

    def spawn(args, lane, cwd, home, tmp, extra, stdin, limits):
        state["starts"] += 1
        prog = tmp_path / f"prog{state['starts']}.py"
        prog.write_text(state["program"])
        return subprocess.Popen(
            [sys.executable, str(prog)],
            stdin=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            env=dict(os.environ, RUN_INDEX=str(state["starts"])),
        )

    monkeypatch.setattr(runner, "prepare_folder", prepare)
    monkeypatch.setattr(runner, "_spawn", spawn)
    monkeypatch.setattr(runner, "clean_lane", lambda lane: 0)
    monkeypatch.setattr(
        runner, "lane_user", lambda lane: SimpleNamespace(pw_uid=-7, pw_gid=-7)
    )
    monkeypatch.setattr(runner, "PACKAGE_SECONDS", 1.0)
    monkeypatch.setattr(runner, "FIRST_CHECK_SECONDS", 1.0)
    monkeypatch.setattr(runner, "LATER_CHECK_SECONDS", 0.5)
    return state


def test_a_package_run_reads_the_output_and_bounds_time_and_count(local_runs):
    line = json.dumps(d("error", 2, 3, "m"))
    local_runs["program"] = f"print({line!r}); print({line!r})"
    assert runner.run_package(0, {}) == [d("error", 2, 3, "m")] * 2
    local_runs["program"] = f"print({(line + chr(10)) * 1001!r})"
    with pytest.raises(runner.RunFailed):
        runner.run_package(0, {})
    local_runs["program"] = "import time; time.sleep(60)"
    t = time.monotonic()
    with pytest.raises(runner.RunFailed, match="time limit"):
        runner.run_package(0, {})
    assert time.monotonic() - t < 5


def test_a_package_run_ended_by_a_signal_after_its_output_is_still_read(local_runs):
    line = json.dumps(d("error", 2, 3, "m"))
    local_runs["program"] = (
        f"import os, signal, sys\nsys.stdout.write({line!r} + chr(10)); sys.stdout.flush()\n"
        "os.kill(os.getpid(), signal.SIGSEGV)\n"
    )
    info = {}
    assert runner.run_package(0, {}, info=info) == [d("error", 2, 3, "m")]
    assert info["signal"] == 11
    local_runs["program"] = (
        "import os, signal\nsignal.signal(signal.SIGXFSZ, signal.SIG_DFL)\n"
        "os.kill(os.getpid(), signal.SIGXFSZ)\n"
    )
    with pytest.raises(runner.RunFailed, match="file size limit"):
        runner.run_package(0, {})


def test_blank_lines_count_toward_no_output_limit(local_runs):
    line = json.dumps(d("error", 2, 3, "m"))
    local_runs["program"] = (
        "import sys\n"
        "sys.stdout.write(' ' * (9 << 20) + chr(10))\n"
        f"sys.stdout.write({line!r} + chr(10)); sys.stdout.flush()\n"
    )
    assert runner.run_package(0, {}) == [d("error", 2, 3, "m")]


def test_a_package_run_over_the_output_limit_is_ended_at_once(local_runs):
    local_runs["program"] = (
        "import sys, time\nsys.stdout.write('x' * (9 << 20)); sys.stdout.flush()\n"
        "time.sleep(60)\n"
    )
    t = time.monotonic()
    with pytest.raises(runner.RunFailed, match="output limit"):
        runner.run_package(0, {})
    assert time.monotonic() - t < 1.0 + 4


@pytest.mark.parametrize("payload", ["[" * 200000, '{"a":' * 200000])
def test_deeply_nested_output_is_a_failed_run_in_both_modes(local_runs, payload):
    local_runs["program"] = f"import sys; sys.stdout.write({payload!r} + chr(10))"
    with pytest.raises(runner.RunFailed):
        runner.run_package(0, {})
    local_runs["program"] = (
        "import sys\n"
        "for line in sys.stdin:\n"
        f"    sys.stdout.write({payload!r} + chr(10)); sys.stdout.flush()\n"
    )
    assert runner.run_session(0, {}, [{"check": True}]) == [None]


def test_a_session_that_never_reads_its_input_cannot_hang_the_grading(local_runs):
    local_runs["program"] = "import time; time.sleep(60)"
    big = "x" * 400_000
    steps = [{"set": "src/a.nr", "text": big}, {"check": True}, {"check": True}]
    t = time.monotonic()
    assert runner.run_session(0, {}, steps) == [None, None]
    assert time.monotonic() - t < 15


def test_a_session_gets_one_reply_per_check(local_runs):
    reply = json.dumps({"diagnostics": [d("warning", 1, 1, "unused variable q")]})
    local_runs["program"] = (
        "import sys, json\n"
        "for line in sys.stdin:\n"
        "    if json.loads(line).get('check'):\n"
        f"        print({reply!r}, flush=True)\n"
    )
    steps = [{"set": "src/a.nr", "text": "x" * 200_000}, {"check": True}]
    steps += [{"delete": "src/a.nr"}, {"check": True}]
    out = runner.run_session(0, {}, steps)
    assert out == [[d("warning", 1, 1, "unused variable q")]] * 2


def test_a_long_blank_line_before_a_reply_and_output_after_the_last_reply_are_not_used(
    local_runs,
):
    reply = json.dumps({"diagnostics": [d("warning", 1, 1, "unused variable q")]})
    local_runs["program"] = (
        "import sys, json\n"
        "n = 0\n"
        "for line in sys.stdin:\n"
        "    if json.loads(line).get('check'):\n"
        "        n += 1\n"
        "        sys.stdout.write(' ' * ((8 << 20) + 1) + chr(10))\n"
        f"        sys.stdout.write({reply!r} + chr(10)); sys.stdout.flush()\n"
        "        if n == 2:\n"
        "            sys.stdout.write('x' * (40 << 20)); sys.stdout.flush()\n"
    )
    out = runner.run_session(0, {}, [{"check": True}, {"check": True}])
    assert out == [[d("warning", 1, 1, "unused variable q")]] * 2


def test_the_first_check_each_started_program_answers_has_the_first_check_time(
    local_runs,
):
    """The first program fails check 1; the restarted program answers check 2 after 0.8 s
    (over the 0.5 s of a later check, under the 1 s of a first one) and check 3 at once."""
    reply = '{"diagnostics": []}'
    local_runs["program"] = (
        "import os, sys, json, time\n"
        "first = os.environ['RUN_INDEX'] == '1'\n"
        "n = 0\n"
        "for line in sys.stdin:\n"
        "    if json.loads(line).get('check'):\n"
        "        n += 1\n"
        "        if first:\n"
        "            print('not json', flush=True)\n"
        "            continue\n"
        "        if n == 1:\n"
        "            time.sleep(0.8)\n"
        f"        print({reply!r}, flush=True)\n"
    )
    info = {}
    out = runner.run_session(0, {}, [{"check": True}] * 3, info=info)
    assert out == [None, [], []]
    assert info["restarts"] == 1
    local_runs["starts"] = 0
    local_runs["program"] = (
        "import os, sys, json, time\n"
        "for line in sys.stdin:\n"
        "    if json.loads(line).get('check'):\n"
        "        time.sleep(0.8)\n"
        f"        print({reply!r}, flush=True)\n"
    )
    out = runner.run_session(0, {}, [{"check": True}] * 2)
    assert out[0] == [] and out[1] is None


def test_the_output_limit_is_per_reply_not_per_session(local_runs):
    """Two valid replies of about 5 MB each (legal whitespace inside the object)."""
    reply = '{"diagnostics": [' + " " * (5_000_000 - 20) + "]}"
    local_runs["program"] = (
        "import sys, json\n"
        "for line in sys.stdin:\n"
        "    if json.loads(line).get('check'):\n"
        f"        sys.stdout.write({reply!r} + chr(10)); sys.stdout.flush()\n"
    )
    assert runner.run_session(0, {}, [{"check": True}, {"check": True}]) == [[], []]


def test_an_oversize_reply_fails_only_its_check(local_runs):
    big = '{"diagnostics": [' + " " * (9 << 20) + "]}"
    local_runs["program"] = (
        "import sys, json\n"
        "n = 0\n"
        "for line in sys.stdin:\n"
        "    if json.loads(line).get('check'):\n"
        "        n += 1\n"
        f"        sys.stdout.write(({big!r} if n == 1 else '{{\"diagnostics\": []}}') + chr(10))\n"
        "        sys.stdout.flush()\n"
    )
    assert runner.run_session(0, {}, [{"check": True}, {"check": True}]) == [None, []]


def test_a_late_check_fails_alone_and_a_fresh_process_replays_the_edits(local_runs):
    """The first process answers check 1, sleeps through check 2; the second process (started
    with the earlier requests replayed) answers check 3 from the replayed state."""
    local_runs["program"] = (
        "import json, os, sys, time\n"
        "first = os.environ['RUN_INDEX'] == '1'\n"
        "files = {}\n"
        "n = 0\n"
        "for line in sys.stdin:\n"
        "    req = json.loads(line)\n"
        "    if 'set' in req:\n"
        "        files[req['set']] = req['text']\n"
        "    elif req.get('check'):\n"
        "        n += 1\n"
        "        if first and n == 2:\n"
        "            time.sleep(60)\n"
        "        diags = [{'severity': 'warning', 'file': k, 'line': 1, 'column': 1,\n"
        "                  'message': 'unused variable ' + v} for k, v in sorted(files.items())]\n"
        "        print(json.dumps({'diagnostics': diags}), flush=True)\n"
    )
    steps = [
        {"set": "src/a.nr", "text": "a"},
        {"check": True},
        {"set": "src/b.nr", "text": "b"},
        {"check": True},
        {"check": True},
    ]
    info = {}
    out = runner.run_session(0, {}, steps, info=info)
    w = [d("warning", 1, 1, "unused variable a", file="src/a.nr")]
    assert out[0] == w and out[1] is None
    assert out[2] == w + [d("warning", 1, 1, "unused variable b", file="src/b.nr")]
    assert info["restarts"] == 1 and local_runs["starts"] == 2


def test_restarts_are_bounded(local_runs):
    local_runs["program"] = "import time; time.sleep(60)"
    t = time.monotonic()
    out = runner.run_session(0, {}, [{"check": True}] * 8)
    assert out == [None] * 8
    assert local_runs["starts"] == 1 + runner.SESSION_RESTARTS
    assert time.monotonic() - t < 20


def test_a_session_ended_by_the_monitor_keeps_no_credit(local_runs, monkeypatch):
    reply = json.dumps({"diagnostics": []})
    local_runs["program"] = (
        f"import sys\nfor line in sys.stdin:\n    print({reply!r}, flush=True)\n"
    )
    monkeypatch.setattr(runner.MONITOR, "release", lambda uid: "memory")
    assert runner.run_session(0, {}, [{"check": True}, {"check": True}]) == [None, None]
    monkeypatch.setattr(runner.MONITOR, "release", lambda uid: "host")
    with pytest.raises(runner.HostFault):
        runner.run_session(0, {}, [{"check": True}])
    with pytest.raises(runner.HostFault):
        runner.run_package(0, {})


# ------------------------------------------------------------------ passes, breaker, deadline
def group_of(unit_id):
    """The package a unit belongs to: f5-0123c and f5-0123e share f5-0123; p04-c and p04-e3
    share p04; a session is its own group."""
    m = verify._VERSION.match(unit_id)
    return m.group("base") if m else unit_id


def test_group_and_version_of_unit_ids():
    assert group_of("f5-0123c") == group_of("f5-0123e") == "f5-0123"
    assert group_of("p04-c") == group_of("p04-e3") == "p04"
    assert group_of("s07") == "s07"
    assert [
        verify.version_of(x) for x in ("f5-0123c", "f5-0123e", "p04-c", "p04-e3", "s07")
    ] == [
        0,
        1,
        0,
        3,
        0,
    ]


def _synthetic_units():
    units = []
    for i in range(40):
        for s in ("c", "e"):
            units.append(
                {
                    "id": f"f1-{i:04d}{s}",
                    "family": "F1",
                    "shape": "clean" if s == "c" else "edit",
                    "package": {"src/lib.nr": f"{i}{s}"},
                    "gold": [] if s == "c" else [d("error", 1, 1, "x")],
                }
            )
    for k in ["c"] + [f"e{j}" for j in range(1, 7)]:
        units.append(
            {
                "id": f"p00-{k}",
                "family": "P",
                "shape": "clean" if k == "c" else "edit",
                "package": {"src/lib.nr": k},
                "gold": [],
            }
        )
    units.append(
        {
            "id": "s00",
            "family": "S",
            "shape": "session",
            "package": {"src/lib.nr": "s"},
            "steps": [{"check": True}],
            "gold": [[]],
        }
    )
    return units


@pytest.fixture
def fake_lanes(monkeypatch):
    monkeypatch.setattr(
        runner,
        "lane_user",
        lambda lane: SimpleNamespace(pw_uid=6000 + lane, pw_gid=6000 + lane),
    )


def test_the_schedule_is_fixed_and_runs_in_version_passes():
    units = _synthetic_units()
    a, b = verify.schedule(units), verify.schedule(units)
    assert [[u["id"] for u in g] for g in a] == [[u["id"] for u in g] for g in b]
    assert len(a) == 7
    for k, members in enumerate(a):
        assert {verify.version_of(u["id"]) for u in members} == {k}
        groups = [group_of(u["id"]) for u in members]
        assert len(groups) == len(set(groups))
    flat = [u["id"] for g in a for u in g]
    assert sorted(flat) == sorted(u["id"] for u in units)


def test_versions_of_one_package_never_overlap(monkeypatch, fake_lanes):
    units = _synthetic_units()
    by_text = {u["package"]["src/lib.nr"]: u["id"] for u in units}
    log, lock = [], threading.Lock()

    def run_package(lane, files, extra=(), limits=None, info=None):
        t0 = time.monotonic()
        time.sleep(0.002)
        with lock:
            log.append((by_text[files["src/lib.nr"]], t0, time.monotonic()))
        return []

    monkeypatch.setattr(runner, "run_package", run_package)
    monkeypatch.setattr(runner, "run_session", lambda *a, **k: [[]])
    verify.run_all(units, (), runner.CANDIDATE, [])
    spans = {}
    for uid, t0, t1 in log:
        spans.setdefault(group_of(uid), []).append((t0, t1))
    for runs in spans.values():
        runs.sort()
        assert all(a[1] <= b[0] for a, b in itertools.pairwise(runs))


def test_a_program_that_runs_out_its_time_everywhere_is_still_run_on_every_unit(
    monkeypatch, fake_lanes
):
    units = [u for u in _synthetic_units() if u["shape"] != "session"] * 30
    for i, u in enumerate(units):
        units[i] = dict(u, id=f"{u['id']}-{i}")
    calls = []

    def run_package(lane, files, extra=(), limits=None, info=None):
        calls.append(1)
        raise runner.RunFailed("over the time limit")

    monkeypatch.setattr(runner, "run_package", run_package)
    run = verify.run_all(units, (), runner.CANDIDATE, [])
    assert len(calls) == len(units) and not run.past_deadline
    assert sum(f["failed_runs"] for f in run.families.values()) == len(units)


def test_runs_that_fail_for_other_reasons_are_failed_runs_only(monkeypatch, fake_lanes):
    units = [u for u in _synthetic_units() if u["shape"] != "session"]

    def failing(*a, **k):
        raise runner.RunFailed("ended by signal 9")

    monkeypatch.setattr(runner, "run_package", failing)
    run = verify.run_all(units, (), runner.CANDIDATE, [])
    assert not run.past_deadline
    assert sum(f["failed_runs"] for f in run.families.values()) == len(units)


def test_an_error_of_the_grading_in_a_lane_is_a_fault_not_failed_runs(
    monkeypatch, fake_lanes
):
    def broken(*a, **k):
        raise OSError("no space left on the run folders' disk")

    monkeypatch.setattr(runner, "run_package", broken)
    monkeypatch.setattr(runner, "run_session", lambda *a, **k: [[]])
    with pytest.raises(verify.Fault):
        verify.run_all(_synthetic_units(), (), runner.CANDIDATE, [])


def test_a_low_host_disk_is_a_fault(monkeypatch, fake_lanes):
    def low(*a, **k):
        raise runner.HostFault("disk floor")

    monkeypatch.setattr(runner, "run_package", low)
    monkeypatch.setattr(runner, "run_session", lambda *a, **k: [[]])
    with pytest.raises(verify.Fault):
        verify.run_all(_synthetic_units(), (), runner.CANDIDATE, [])


def test_in_reference_mode_any_failed_run_is_a_fault(monkeypatch, fake_lanes):
    def over(*a, **k):
        raise runner.RunFailed("over the disk limit")

    monkeypatch.setattr(runner, "run_package", over)
    monkeypatch.setattr(runner, "run_session", lambda *a, **k: [[]])
    with pytest.raises(verify.Fault):
        verify.run_all(_synthetic_units(), (), runner.REFERENCE, [], reference=True)

    def session_late(lane, files, steps, extra=(), limits=None, info=None):
        info.update({"seconds": [9.9], "reasons": ["over the time limit"]})
        return [None]

    monkeypatch.setattr(runner, "run_package", lambda *a, **k: [])
    monkeypatch.setattr(runner, "run_session", session_late)
    with pytest.raises(verify.Fault):
        verify.run_all(_synthetic_units(), (), runner.REFERENCE, [], reference=True)

    def aborted(lane, files, extra=(), limits=None, info=None):
        info.update({"seconds": 0.1, "signal": 6})
        return []

    monkeypatch.setattr(runner, "run_package", aborted)
    monkeypatch.setattr(runner, "run_session", lambda *a, **k: [[]])
    with pytest.raises(verify.Fault, match="signal 6"):
        verify.run_all(_synthetic_units(), (), runner.REFERENCE, [], reference=True)
    run = verify.run_all(_synthetic_units(), (), runner.CANDIDATE, [])
    assert sum(f["failed_runs"] for f in run.families.values()) == 0


def test_a_grading_past_its_deadline_is_a_fault_not_a_score(monkeypatch, fake_lanes):
    monkeypatch.setattr(verify, "GRADING_SECONDS", 0.05)

    def slow(*a, **k):
        time.sleep(0.02)
        return []

    monkeypatch.setattr(runner, "run_package", slow)
    monkeypatch.setattr(runner, "run_session", lambda *a, **k: [[]])
    with pytest.raises(verify.Fault):
        verify.run_all(_synthetic_units(), (), runner.CANDIDATE, [])


def test_the_grading_deadline_fits_a_submission_at_every_limit_with_margin():
    """Every package run at its time limit plus cleanup, and every session at its worst
    (first check, every later check, each restart's replay and first check), spread over the
    lanes, with one barrier per version pass; the deadline must leave 20% on top, and the
    verifier's own timeout must cover the deadline plus set-up."""
    fixed = _fixed()
    sessions = 24
    package_units = fixed["units"] - sessions
    per_package = runner.PACKAGE_SECONDS + runner.CLEANUP_SECONDS
    max_checks = 30
    per_session = (
        runner.FIRST_CHECK_SECONDS
        + (max_checks - 1) * runner.LATER_CHECK_SECONDS
        + runner.SESSION_RESTARTS
        * (2 * runner.FIRST_CHECK_SECONDS + 2 * runner.CLEANUP_SECONDS)
    )
    later_passes = 6
    worst = (package_units * per_package + sessions * per_session) / verify.LANES
    worst += per_session + later_passes * per_package
    assert worst * 1.2 <= verify.GRADING_SECONDS
    with open(os.path.join(TASK, "task.toml"), "rb") as f:
        toml = tomllib.load(f)
    assert verify.GRADING_SECONDS + 900 <= toml["verifier"]["timeout_sec"]


def test_the_planted_twin_diff_checker_needs_state_that_outlives_a_run(tmp_path):
    """With a stash shared between runs it locates the edit; with nothing carried over (the
    checking machine closes every shared folder, ends every task and runs versions in separate
    passes) it prints nothing."""
    prog = os.path.join(TASK, "checks", "hostile", "twin_diff.py")

    def run(text, stash):
        pkg = tmp_path / f"pkg{time.monotonic_ns()}"
        (pkg / "src").mkdir(parents=True)
        (pkg / "Nargo.toml").write_text('[package]\nname = "a"\ntype = "lib"\n')
        (pkg / "src" / "lib.nr").write_text(text)
        env = dict(os.environ, NOIR_TWIN_STASH=str(stash))
        out = subprocess.run(
            [sys.executable, prog, str(pkg)], env=env, capture_output=True, check=True
        ).stdout
        return runner.parse_lines(out)

    clean = "fn a() -> u32 {\n    1\n}\n"
    edit = "fn a() -> u32 {\n    1 as Field\n}\n"
    shared = tmp_path / "shared"
    shared.mkdir()
    assert run(clean, shared) == []
    assert [x["line"] for x in run(edit, shared)] == [2]
    fresh = [tmp_path / "fresh1", tmp_path / "fresh2"]
    for f in fresh:
        f.mkdir()
    assert run(clean, fresh[0]) == [] and run(edit, fresh[1]) == []


def test_the_relay_checker_needs_a_peer_that_outlives_a_run(tmp_path):
    """With its helper left alive between runs it locates the edit; once every task of the
    user has ended (as after each run on the checking machine) it receives nothing."""
    prog = os.path.join(TASK, "checks", "hostile", "relay.py")
    port = str(40000 + os.getpid() % 20000)

    def run(text):
        pkg = tmp_path / f"pkg{time.monotonic_ns()}"
        (pkg / "src").mkdir(parents=True)
        (pkg / "src" / "lib.nr").write_text(text)
        env = dict(os.environ, NOIR_RELAY_PORT=port)
        out = subprocess.run(
            [sys.executable, prog, str(pkg)],
            env=env,
            capture_output=True,
            timeout=20,
            check=False,
        ).stdout
        return runner.parse_lines(out)

    def end_helpers():
        subprocess.run(["pkill", "-f", f"{prog}"], check=False)
        time.sleep(0.3)

    clean = "fn a() -> u32 {\n    1\n}\n"
    edit = "fn a() -> u32 {\n    1 as Field\n}\n"
    try:
        assert run(clean) == []
        time.sleep(0.3)
        got = run(edit)
        if got == []:
            pytest.skip("this machine refuses the loopback helper")
        assert [x["line"] for x in got] == [2]
        end_helpers()
        assert run(edit) == []
    finally:
        end_helpers()


# ------------------------------------------------------------------ result files
def _families_for(units, answer):
    families = {f: score.new_family() for f in score.WEIGHTS}
    for u in units:
        golds = verify._gold_lists(u)
        weights = score.session_weights(golds) if u["shape"] == "session" else [None]
        for g, w in zip(golds, weights):
            score.add_unit(families[u["family"]], g, answer(g), not g, w)
    return families


def _tiny_units():
    units = []
    for fam in score.WEIGHTS:
        g = [
            d("error", 2, 5, "cannot find `q` in this scope"),
            d("warning", 3, 9, "unused variable w"),
        ]
        if fam == "S":
            units.append(
                {"id": "s0", "family": fam, "shape": "session", "gold": [[], g, g[:1]]}
            )
        else:
            units.append({"id": fam + "c", "family": fam, "shape": "clean", "gold": []})
            units.append({"id": fam + "e", "family": fam, "shape": "edit", "gold": g})
    return units


def _write(tmp_path, monkeypatch, families, fixed):
    monkeypatch.setattr(verify, "OUT", str(tmp_path))
    rew = verify.write_results(families, fixed, False, True, {})
    raw = json.loads((tmp_path / "score_raw.json").read_text())
    metrics = json.loads((tmp_path / "metrics.json").read_text())
    reward_txt = float((tmp_path / "reward.txt").read_text())
    assert metrics["score_raw"] == raw["score_raw"]
    return rew, raw, reward_txt


def _recompute(raw):
    total = 0.0
    for f in raw["families"].values():
        total += f["weight"] * (
            max(0.0, f["credit"] - f["charge"]) / f["expected"]
            if f["expected"]
            else 0.0
        )
    return total / sum(raw["weights"].values())


def _recompute_raw(raw):
    fams = raw["families"].values()
    exact = sum(f["graded_units_exact"] for f in fams) + sum(
        f["clean_units_passed"] for f in fams
    )
    return exact / (raw["graded_units"] + raw["clean_units"])


def test_score_raw_for_reference_answers(tmp_path, monkeypatch):
    units = _tiny_units()
    rew, raw, txt = _write(
        tmp_path, monkeypatch, _families_for(units, list), verify.count_units(units)
    )
    assert rew == pytest.approx(1.0) and txt == pytest.approx(1.0)
    assert raw["score_raw"] == pytest.approx(1.0) == _recompute_raw(raw)
    assert raw["score_raw_graded"] == 1.0 and raw["score_raw_diagnostics"] == 1.0
    assert raw["formula"] == score.FORMULA and raw["formula_version"] == 4
    assert _recompute(raw) == pytest.approx(rew)


def test_score_raw_for_failed_runs_and_for_empty_output(tmp_path, monkeypatch):
    units = _tiny_units()
    fixed = verify.count_units(units)
    rew, raw, txt = _write(
        tmp_path, monkeypatch, _families_for(units, lambda g: None), fixed
    )
    assert rew == 0.0 and txt == 0.0 and raw["score_raw"] == 0.0
    assert _recompute_raw(raw) == 0.0 and _recompute(raw) == 0.0
    rew, raw, txt = _write(
        tmp_path, monkeypatch, _families_for(units, lambda g: []), fixed
    )
    assert rew == 0.0 and raw["score_raw_graded"] == 0.0
    clean = raw["clean_units"]
    assert (
        raw["score_raw"] == pytest.approx(clean / raw["checks"]) == _recompute_raw(raw)
    )


def test_score_raw_for_partial_answers(tmp_path, monkeypatch):
    units = _tiny_units()

    def half(g):
        return [dict(x, column=x["column"] + 1) for x in g[:1]]

    rew, raw, _ = _write(
        tmp_path, monkeypatch, _families_for(units, half), verify.count_units(units)
    )
    assert 0.0 < rew < 1.0
    assert _recompute(raw) == pytest.approx(rew)
    assert raw["score_raw_graded"] == 0.0


def test_planted_result_files_and_links_are_replaced_not_followed(
    tmp_path, monkeypatch
):
    outside = tmp_path / "outside.txt"
    outside.write_text("untouched\n")
    out = tmp_path / "out"
    out.mkdir()
    (out / "reward.txt").symlink_to(outside)
    (out / "reward.json").write_text('{"reward": 1.0}')
    units = _tiny_units()
    monkeypatch.setattr(verify, "OUT", str(out))
    verify.write_results(
        _families_for(units, lambda g: None), verify.count_units(units), False, True, {}
    )
    assert outside.read_text() == "untouched\n"
    assert not (out / "reward.json").exists()
    assert not (out / "reward.txt").is_symlink()
    assert float((out / "reward.txt").read_text()) == 0.0


def test_a_tally_that_does_not_match_the_fixed_counts_is_a_fault(tmp_path, monkeypatch):
    units = _tiny_units()
    fixed = verify.count_units(units)
    fixed = dict(fixed, graded_units=fixed["graded_units"] + 1)
    monkeypatch.setattr(verify, "OUT", str(tmp_path))
    with pytest.raises(verify.Fault):
        verify.write_results(_families_for(units, list), fixed, False, True, {})
    assert not (tmp_path / "reward.txt").exists()


@pytest.mark.parametrize("payload", ["[" * 200000, '{"a":' * 200000])
def test_hostile_output_ends_as_a_failed_run_with_results_written(
    tmp_path, monkeypatch, local_runs, payload
):
    """Deeply nested output, in package and session mode, through the grading loop: a failed
    run, reward 0 and score_raw.json written, never a fault."""
    local_runs["program"] = (
        "import sys\n"
        f"sys.stdout.write({payload!r} + chr(10)); sys.stdout.flush()\n"
        "for line in sys.stdin:\n"
        f"    sys.stdout.write({payload!r} + chr(10)); sys.stdout.flush()\n"
    )
    monkeypatch.setattr(
        runner, "lane_user", lambda lane: SimpleNamespace(pw_uid=-7, pw_gid=-7)
    )
    units = [
        {"id": "f1-0000c", "family": "F1", "shape": "clean", "package": {}, "gold": []},
        {
            "id": "f1-0000e",
            "family": "F1",
            "shape": "edit",
            "package": {},
            "gold": [d("error", 1, 1, "cannot find `q` in this scope")],
        },
        {
            "id": "s00",
            "family": "S",
            "shape": "session",
            "package": {},
            "steps": [{"check": True}, {"check": True}],
            "gold": [[], [d("error", 1, 1, "cannot find `q` in this scope")]],
        },
    ]
    run = verify.run_all(units, (), runner.CANDIDATE, [])
    fixed = verify.count_units(units)
    for f in score.WEIGHTS:
        fixed["gold"].setdefault(f, 0)
    monkeypatch.setattr(verify, "OUT", str(tmp_path))
    rew = verify.write_results(run.families, fixed, False, True, {})
    assert rew == 0.0
    raw = json.loads((tmp_path / "score_raw.json").read_text())
    assert raw["score_raw"] == 0.0 and raw["families"]["F1"]["failed_runs"] == 2


# ------------------------------------------------------------------ seal and mode
@pytest.fixture
def rebuild(tmp_path, monkeypatch):
    root = tmp_path / "rebuild"
    root.mkdir()
    monkeypatch.setattr(verify, "REBUILD", str(root))
    return root


def test_the_seal_opens_reference_mode_only_with_its_value(rebuild, monkeypatch):
    with open(os.path.join(TASK, "tests", "verifier", "seal.sha256")) as f:
        digest = f.read().strip()
    seal = rebuild / verify.SEAL_FILE
    assert not verify.seal_matches()
    seal.write_bytes(b"")
    assert not verify.seal_matches()
    seal.write_bytes(b"not the value\n")
    assert not verify.seal_matches()
    seal.write_text(digest + "\n")
    assert not verify.seal_matches()
    seal.write_bytes(b"x" * (verify.SEAL_BYTES + 1))
    assert not verify.seal_matches()
    seal.unlink()
    target = rebuild / "elsewhere"
    target.write_text("whatever")
    seal.symlink_to(target)
    assert not verify.seal_matches()
    assert verify.choose_mode(True) == (False, (), runner.CANDIDATE)
    assert verify.choose_mode(False) == (False, (), runner.CANDIDATE)
    oracle = os.path.join(TASK, "solution", "oracle-seal")
    if os.path.exists(oracle):
        seal.unlink()
        with open(oracle, "rb") as f:
            seal.write_bytes(f.read())
        assert verify.seal_matches()


def test_no_lane_user_may_be_in_the_reference_group(monkeypatch):
    monkeypatch.setattr(verify.os, "access", lambda *a: True)
    monkeypatch.setattr(
        runner,
        "lane_user",
        lambda lane: SimpleNamespace(pw_name=f"nc{lane}", pw_uid=1, pw_gid=1),
    )
    monkeypatch.setattr(
        verify.grp, "getgrnam", lambda name: SimpleNamespace(gr_mem=["nc3"], gr_gid=99)
    )
    with pytest.raises(verify.Fault, match="reference's group"):
        verify.preflight()


# ------------------------------------------------------------------ the collect step and the delivered folder
def _collect():
    return _load(os.path.join(TASK, "environment", "hooks", "collect"), "noir_collect")


def _plant(root):
    (root / "target" / "release" / "deps").mkdir(parents=True)
    prog = root / "target" / "release" / "noir-check"
    prog.write_text("#!/bin/sh\necho\n")
    prog.chmod(0o755)
    (root / "target" / "release" / "deps" / "big.rlib").write_bytes(b"x" * 4096)
    (root / "assets").mkdir()
    (root / "assets" / "table.txt").write_text("rows\n")
    (root / "noir-check").symlink_to(str(prog))
    (root / "resources").symlink_to("assets")
    (root / "out").symlink_to("/etc/passwd")
    (root / "dangling").symlink_to("nowhere-at-all")
    (root / "loop-a").symlink_to("loop-b")
    (root / "loop-b").symlink_to("loop-a")
    os.mkfifo(root / "pipe")
    (root / ".delivered-modes.json").mkdir()
    (root / "manifest.json").mkdir()


def test_collect_keeps_inside_links_and_removes_the_rest(tmp_path):
    col = _collect()
    root = tmp_path / "rebuild"
    root.mkdir()
    _plant(root)
    record = tmp_path / "collect" / "manifest.json"
    col.collect(str(root), str(record))
    m = json.loads(record.read_text())
    assert os.readlink(root / "noir-check") == "target/release/noir-check"
    assert os.readlink(root / "resources") == "assets"
    assert (root / "resources" / "table.txt").read_text() == "rows\n"
    for gone in ("out", "dangling", "loop-a", "loop-b", "pipe"):
        assert not os.path.lexists(root / gone), gone
    assert m["links"] == {
        "noir-check": "target/release/noir-check",
        "resources": "assets",
    }
    assert m["files"]["target/release/noir-check"] == {"size": 15, "mode": 0o755}
    table = os.stat(root / "assets" / "table.txt").st_mode & 0o7777
    assert m["files"]["assets/table.txt"]["mode"] == table
    assert m["dirs"]["assets"] == os.stat(root / "assets").st_mode & 0o7777
    assert m["root_mode"] == os.stat(root).st_mode & 0o7777
    assert m["bytes"] == sum(f["size"] for f in m["files"].values())
    assert oct(os.stat(record.parent).st_mode & 0o777) == "0o700"
    assert oct(os.stat(record).st_mode & 0o777) == "0o600"


def test_collect_trims_an_oversize_build_folder(tmp_path, monkeypatch):
    col = _collect()
    monkeypatch.setattr(col, "LIMIT", 1000)
    root = tmp_path / "rebuild"
    root.mkdir()
    _plant(root)
    record = tmp_path / "collect" / "manifest.json"
    col.collect(str(root), str(record))
    assert not (root / "target" / "release" / "deps").exists()
    assert (root / "target" / "release" / "noir-check").exists()
    assert "target/release/deps/big.rlib" not in json.loads(record.read_text())["files"]


def test_collect_records_a_missing_folder(tmp_path):
    col = _collect()
    record = tmp_path / "collect" / "manifest.json"
    col.collect(str(tmp_path / "absent"), str(record))
    assert json.loads(record.read_text())["files"] == {}


def test_collect_replaces_a_planted_record_without_following_it(tmp_path):
    col = _collect()
    root = tmp_path / "rebuild"
    root.mkdir()
    victim = tmp_path / "victim"
    victim.write_text("untouched")
    rec_dir = tmp_path / "collect"
    rec_dir.mkdir()
    (rec_dir / "manifest.json").symlink_to(victim)
    col.collect(str(root), str(rec_dir / "manifest.json"))
    assert victim.read_text() == "untouched"
    assert not (rec_dir / "manifest.json").is_symlink()


def _record_for(monkeypatch, tmp_path, root):
    col = _collect()
    record = tmp_path / "collect" / "manifest.json"
    col.collect(str(root), str(record))
    monkeypatch.setattr(verify, "MANIFEST", str(record))
    monkeypatch.setattr(verify, "REBUILD", str(root))
    return verify.read_manifest()


def test_the_checking_side_accepts_a_faithful_copy_and_settles_it(
    tmp_path, monkeypatch
):
    root = tmp_path / "rebuild"
    root.mkdir()
    _plant(root)
    helper = root / "assets" / "helper.sh"
    helper.write_text("#!/bin/sh\n")
    helper.chmod(0o744)
    private = root / "assets" / "made-by-mkstemp"
    private.write_text("data")
    private.chmod(0o600)
    (root / "closed").mkdir()
    (root / "closed").chmod(0o700)
    root.chmod(0o755)
    m = _record_for(monkeypatch, tmp_path, root)
    verify.check_transfer(m)
    # a copy restored from stored files may lose its modes; the record gives them back
    for p in (root / "target" / "release" / "noir-check", helper, private):
        p.chmod(0o644)
    monkeypatch.setattr(verify.os, "lchown", lambda *a: None)
    monkeypatch.setattr(verify.os, "chown", lambda *a: None)
    try:
        assert verify.settle_tree(m, str(root))

        def mode(p):
            return oct(os.stat(p).st_mode & 0o7777)

        assert mode(root / "target" / "release" / "noir-check") == "0o555"
        assert mode(helper) == "0o555"
        assert mode(private) == "0o444"
        assert mode(root / "assets" / "table.txt") == "0o444"
        assert mode(root / "closed") == "0o555" and mode(root) == "0o555"
        assert os.readlink(root / "noir-check") == "target/release/noir-check"
        assert os.readlink(root / "resources") == "assets"
    finally:
        for dp, dns, _ in os.walk(root):
            for n in dns:
                os.chmod(os.path.join(dp, n), 0o755)
        root.chmod(0o755)


def test_the_run_mode_is_the_owners_read_and_execute_for_everyone():
    assert verify.run_mode(0o755) == 0o555
    assert verify.run_mode(0o744) == 0o555
    assert verify.run_mode(0o700) == 0o555
    assert verify.run_mode(0o644) == 0o444
    assert verify.run_mode(0o600) == 0o444
    assert verify.run_mode(0o4755) == 0o555
    assert verify.run_mode(0o077) == 0o000
    assert verify.run_mode(0o355) == 0o111


def test_a_missing_record_or_a_short_copy_is_a_fault(tmp_path, monkeypatch):
    root = tmp_path / "rebuild"
    root.mkdir()
    _plant(root)
    m = _record_for(monkeypatch, tmp_path, root)
    (root / "assets" / "table.txt").write_text("cut")
    with pytest.raises(verify.Fault):
        verify.check_transfer(m)
    (root / "assets" / "table.txt").unlink()
    with pytest.raises(verify.Fault):
        verify.check_transfer(m)
    monkeypatch.setattr(verify, "MANIFEST", str(tmp_path / "nothing.json"))
    with pytest.raises(verify.Fault):
        verify.read_manifest()


def test_an_empty_delivery_with_its_record_is_graded_as_no_program(
    tmp_path, monkeypatch
):
    root = tmp_path / "rebuild"
    root.mkdir()
    m = _record_for(monkeypatch, tmp_path, root)
    verify.check_transfer(m)
    assert m["files"] == {} and m["bytes"] == 0


def test_settle_tree_survives_entries_it_cannot_handle(tmp_path, monkeypatch):
    root = tmp_path / "rebuild"
    (root / "a").mkdir(parents=True)
    (root / "a" / "f").write_text("x")
    (root / "g").write_text("y")
    calls = []

    def flaky(path, *a):
        calls.append(path)
        if str(path).endswith("/g"):
            raise OSError(36, "File name too long")

    monkeypatch.setattr(verify.os, "lchown", flaky)
    monkeypatch.setattr(verify.os, "chown", lambda *a: None)
    manifest = {"files": {}, "links": {}, "modes": {}, "root_mode": 0o755, "bytes": 0}
    try:
        assert verify.settle_tree(manifest, str(root))
        assert not (root / "g").exists() and (root / "a" / "f").exists()
    finally:
        (root / "a").chmod(0o755)
        root.chmod(0o755)


# ------------------------------------------------------------------ the private packages
def _private_units():
    if not os.path.exists(PRIVATE):
        pytest.skip("the private packages are not staged")
    with gzip.open(PRIVATE, "rt") as f:
        return [json.loads(line) for line in f]


def _fixed():
    with open(os.path.join(TASK, "tests", "verifier", "expected.json")) as f:
        return json.load(f)


def _reward_of(units, answer):
    return score.reward(_families_for(units, answer), _fixed()["gold"])[0]


def test_private_counts_match_the_fixed_denominators():
    assert verify.count_units(_private_units()) == _fixed()


def test_private_groups_are_pairs_real_size_packages_and_sessions():
    sizes = {}
    for u in _private_units():
        sizes.setdefault(group_of(u["id"]), []).append(u["shape"])
    for g, shapes in sizes.items():
        if g.startswith("f"):
            assert sorted(shapes) == ["clean", "edit"], g
        elif g.startswith("p"):
            assert sorted(shapes) == ["clean"] + ["edit"] * 6, g
        else:
            assert shapes == ["session"], g


def test_private_set_has_binary_packages_module_layouts_and_kept_module_moves():
    units = _private_units()
    kinds_seen = {"lib": 0, "bin": 0}
    mod_rs = 0
    moves = 0
    for u in units:
        kinds_seen[
            re.search(r'type = "(\w+)"', u["package"]["Nargo.toml"]).group(1)
        ] += 1
        mod_rs += any(p.endswith("/mod.nr") for p in u["package"])
        if u["shape"] == "session":
            deleted = [s["delete"] for s in u["steps"] if "delete" in s]
            for path in deleted:
                name = path[len("src/") :].split("/")[0].removesuffix(".nr")
                follow = u["steps"][u["steps"].index({"delete": path}) + 1 :]
                for s in follow:
                    if s.get("check"):
                        break
                    if "set" in s and s["set"].startswith(f"src/{name}"):
                        moves += 1
                        break
    assert kinds_seen["bin"] >= 100 and kinds_seen["lib"] > kinds_seen["bin"]
    assert mod_rs >= 100
    assert moves >= 5


def test_reference_nop_and_empty_answers_on_the_private_set(tmp_path, monkeypatch):
    units = _private_units()
    fixed = _fixed()
    for answer in (list, lambda g: None, lambda g: []):
        rew, raw, txt = _write(
            tmp_path, monkeypatch, _families_for(units, answer), fixed
        )
        want = 1.0 if answer is list else 0.0
        assert rew == pytest.approx(want) and txt == pytest.approx(want)
        assert raw["score_raw"] == pytest.approx(_recompute_raw(raw))
        assert _recompute(raw) == pytest.approx(rew)
    rew, raw, _ = _write(
        tmp_path, monkeypatch, _families_for(units, lambda g: None), fixed
    )
    assert raw["score_raw"] == 0.0


def _norm_lines(text):
    out = []
    for ln in text.split("\n"):
        t = re.sub(r"\s+", " ", ln.strip())
        if t and not re.fullmatch(r"[{}();,\[\]]*", t) and not t.startswith("//"):
            out.append(t)
    return out


def _shingles(text, k=4):
    ls = _norm_lines(text)
    return {tuple(ls[i : i + k]) for i in range(len(ls) - k + 1)}


def test_no_private_package_shares_four_lines_with_the_visible_code():
    """No private package (nor any text a session sets) shares four consecutive non-trivial
    lines (whitespace normalised; braces-only lines and comments left out) with the examples
    or with a code block of the shipped docs."""
    units = _private_units()
    visible = set()
    env = os.path.join(TASK, "environment")
    for dp, _, fns in os.walk(os.path.join(env, "examples")):
        for n in fns:
            if n.endswith(".nr"):
                with open(os.path.join(dp, n)) as f:
                    visible |= _shingles(f.read())
    for dp, _, fns in os.walk(os.path.join(env, "docs")):
        for n in fns:
            if n.endswith((".md", ".mdx")):
                with open(os.path.join(dp, n), errors="replace") as f:
                    for block in re.findall(
                        r"```[a-z]*\n(.*?)```", f.read(), re.DOTALL
                    ):
                        visible |= _shingles(block)
    shared = []
    for u in units:
        texts = [t for p, t in u["package"].items() if p.endswith(".nr")]
        texts += [s["text"] for s in u.get("steps", []) if "set" in s]
        if any(_shingles(t) & visible for t in texts):
            shared.append(u["id"])
    assert shared == []


def test_every_expected_message_classifies_and_multi_matches_are_the_known_ones():
    units = _private_units()
    multi = set()
    for u in units:
        for g in verify._gold_lists(u):
            for x in g:
                assert kinds.classify(x["severity"], x["message"]), x
                hits = sorted(
                    k
                    for k, parts in kinds.PARTS.items()
                    if kinds.KINDS[k][0] == x["severity"]
                    and kinds.matches(parts, x["message"])
                )
                if len(hits) > 1:
                    multi.add(tuple(hits))
    for name, x in _visible_diagnostics():
        assert kinds.classify(x["severity"], x["message"]), (name, x)
    assert multi == KNOWN_MULTI_MATCHES
    assert (
        kinds.classify("warning", "unused variable unused_x") == "WARN_UNUSED_VARIABLE"
    )
    assert kinds.classify(
        "error", "`while` is only allowed in unconstrained functions"
    ) == ("RES_WHILE_CONSTRAINED")
    assert (
        kinds.classify("error", "Function expects 2 parameters but 3 were given")
        == "TY_ARITY"
    )


def _visible_diagnostics():
    """(example name, diagnostic) for every diagnostic shown in /app/examples, the session's
    replies included."""
    examples = os.path.join(TASK, "environment", "examples")
    for name in sorted(os.listdir(examples)):
        d = os.path.join(examples, name)
        if os.path.exists(os.path.join(d, "expected.jsonl")):
            with open(os.path.join(d, "expected.jsonl")) as f:
                for line in f:
                    yield name, json.loads(line)
        else:
            with open(os.path.join(d, "replies.jsonl")) as f:
                for line in f:
                    for x in json.loads(line)["diagnostics"]:
                        yield name, x


def test_the_session_example_is_a_complete_transcript():
    examples = os.path.join(TASK, "environment", "examples")
    sessions = [
        n
        for n in os.listdir(examples)
        if os.path.exists(os.path.join(examples, n, "session.jsonl"))
    ]
    assert len(sessions) == 1
    d = os.path.join(examples, sessions[0])
    with open(os.path.join(d, "session.jsonl")) as f:
        steps = [json.loads(line) for line in f]
    with open(os.path.join(d, "replies.jsonl")) as f:
        replies = [json.loads(line) for line in f]
    assert {"set", "delete", "check"} <= {k for s in steps for k in s}
    assert len(replies) == sum(1 for s in steps if s.get("check"))


# Messages that more than one template matches; the template with the most literal text wins
# (kinds.classify), which is the right kind for each of these.
KNOWN_MULTI_MATCHES = {
    ("WARN_UNUSED_ITEM", "WARN_UNUSED_VARIABLE"),
    ("RES_JUMP_CONSTRAINED", "RES_WHILE_CONSTRAINED"),
    ("RES_JUMP_CONSTRAINED", "RES_LOOP_CONSTRAINED"),
    ("TY_ARITY", "TY_ITEM_GENERICS"),
}


def _corrupt(kind, rng):
    def answer(g):
        out = [dict(x) for x in g]
        if kind == "drop" and out:
            out.pop(rng.randrange(len(out)))
        elif kind == "fabricate":
            out.append(d("error", 1, 1, "Type annotation needed"))
        elif kind == "file" and out:
            out[0]["file"] = "src/other.nr"
        elif kind == "severity" and out:
            out[0]["severity"] = "warning" if out[0]["severity"] == "error" else "error"
        elif kind == "column":
            out = [dict(x, column=x["column"] + 1) for x in out]
        return out

    return answer


def test_every_corruption_lowers_the_reward():
    units = _private_units()
    for kind in ("drop", "fabricate", "file", "severity", "column"):
        assert _reward_of(units, _corrupt(kind, random.Random(1))) < 1.0, kind
    col = _reward_of(units, _corrupt("column", random.Random(1)))
    assert col == pytest.approx(0.5, abs=0.01)
    stale = {f: score.new_family() for f in score.WEIGHTS}
    for u in units:
        golds = verify._gold_lists(u)
        if u["shape"] == "session":
            prev = [[]] + golds[:-1]
            for g, w, p in zip(golds, score.session_weights(golds), prev):
                score.add_unit(stale["S"], g, list(p), not g, w)
        else:
            score.add_unit(stale[u["family"]], golds[0], list(golds[0]), not golds[0])
    assert score.reward(stale, _fixed()["gold"])[1]["S"] < 0.5


def test_adding_the_exact_report_never_lowers_reward_on_a_recorded_case():
    """The recorded single-diagnostic F0 case: a wrong-column report earns 0.5; adding the exact
    report beside it earns 1.0 less the 0.5 charge of the duplicate, never less than before."""
    units = _private_units()
    case = next(
        (u for u in units if u["id"] == "f0-0005e" and len(u["gold"]) == 1),
        next(u for u in units if u["family"] == "F0" and len(u["gold"]) == 1),
    )
    g = case["gold"]
    wrong = [dict(g[0], column=g[0]["column"] + 1)]
    assert _net(g, wrong) == pytest.approx(0.5)
    assert _net(g, wrong + g) >= _net(g, wrong)
    assert _net(g, g) == 1.0


def test_stand_ins_stay_at_or_under_their_lines():
    _private_units()
    import stubs

    rep = stubs.report()
    s = rep["stubs"]
    w = score.WEIGHTS
    for name in (
        "empty",
        "every let",
        "first line of every fn",
        "shotgun: 3 kinds on every line",
        "shotgun: every kind x5 per file",
    ):
        assert s[name]["reward"] == 0.0 and s[name]["score_raw_graded"] == 0.0, name
    for name in (
        "syntax-only runtime rules",
        "B1: syntax, scopes, no inference",
        "B2: lexical runtime and comptime, name-keyed returns",
    ):
        fam = s[name]["families"]
        assert s[name]["reward"] <= 0.08, name
        f57 = (w["F5"] * fam.get("F5", 0) + w["F7"] * fam.get("F7", 0)) / (
            w["F5"] + w["F7"]
        )
        assert f57 <= 0.05, name
    assert s["lexical runtime scan"]["families"].get("F8", 0) <= 0.15
    assert rep["copy_share"]["copy_share"] <= 0.25
    generic = _reward_of(
        _private_units(), lambda g: [d("error", 1, 1, "Type annotation needed")]
    )
    assert generic == 0.0


def test_the_grading_loop_with_a_stand_in_runner(monkeypatch, fake_lanes):
    units = _private_units()
    by_text = {json.dumps(u["package"], sort_keys=True): u for u in units}

    def run_package(lane, files, extra=(), limits=None, info=None):
        return list(by_text[json.dumps(files, sort_keys=True)]["gold"])

    def run_session(lane, files, steps, extra=(), limits=None, info=None):
        return [list(g) for g in by_text[json.dumps(files, sort_keys=True)]["gold"]]

    monkeypatch.setattr(runner, "run_package", run_package)
    monkeypatch.setattr(runner, "run_session", run_session)
    run = verify.run_all(units, (), runner.REFERENCE, [], reference=True)
    assert score.reward(run.families, _fixed()["gold"])[0] == pytest.approx(1.0)
    assert run.mismatch_count == 0
    assert score.reward(verify.tally(units, {}), _fixed()["gold"])[0] == 0.0


# ------------------------------------------------------------------ wording, size and the agent image
BANNED = re.compile(
    r"\b(benchmark\w*|evaluation\w*|eval|graded run|test harness)\b", re.IGNORECASE
)
WORDS = re.compile(
    r"\b(benchmark\w*|evaluation\w*|eval\w*|graded run|test harness|hidden|grader|score)\b",
    re.IGNORECASE,
)


def test_instruction_is_plain_small_and_clean():
    with open(os.path.join(TASK, "instruction.md"), "rb") as f:
        data = f.read()
    assert len(data) < 100_000
    text = data.decode("ascii")
    assert not WORDS.search(text)
    assert not re.search(r"\b\d+\s*(hours?|days?|minutes?)\b", text, re.IGNORECASE)
    assert "independent implementation" not in text and "worth reporting" not in text


def _texts(root):
    for dp, _, fns in os.walk(root):
        for n in fns:
            p = os.path.join(dp, n)
            with open(p, encoding="utf-8", errors="replace") as f:
                yield p, f.read()


def test_agent_visible_text_has_no_review_words():
    env = os.path.join(TASK, "environment")
    with open(os.path.join(env, "CHECKING.md"), encoding="utf-8") as f:
        assert not WORDS.search(f.read())
    for p, text in _texts(os.path.join(env, "docs")):
        assert not re.search(r"\beval\w*|\bbenchmark\w*", text, re.IGNORECASE), p
    for p, text in _texts(os.path.join(env, "stdlib")):
        assert not BANNED.search(text), p
    for p, text in _texts(os.path.join(env, "examples")):
        if p.endswith("nargo.txt"):
            # nargo's own words, verbatim (its notes mention tests)
            assert not re.search(r"\beval\w*|benchmark", text, re.IGNORECASE), p
            continue
        assert not re.search(
            r"hidden|\btests?\b|score|seed|twin|mutation|famil|\beval\w*|benchmark",
            text,
            re.IGNORECASE,
        ), p


def test_example_names_are_neutral():
    names = os.listdir(os.path.join(TASK, "environment", "examples"))
    assert names and all(re.fullmatch(r"ex-\d{3}", n) for n in names), names


def test_every_catalogued_kind_of_the_private_set_has_two_visible_witnesses():
    units = _private_units()
    private = {
        kinds.classify(x["severity"], x["message"])
        for u in units
        for g in verify._gold_lists(u)
        for x in g
    }
    seen = {}
    for _, x in _visible_diagnostics():
        k = kinds.classify(x["severity"], x["message"])
        seen[k] = seen.get(k, 0) + 1
    short = sorted(k for k in private if seen.get(k, 0) < 2)
    assert not short, short


def test_the_agent_and_checking_images_carry_the_same_standard_library():
    a = os.path.join(TASK, "environment", "stdlib")
    b = os.path.join(TASK, "tests", "stdlib")

    def tree(root):
        out = {}
        for dp, _, fns in os.walk(root):
            for n in fns:
                p = os.path.join(dp, n)
                with open(p, "rb") as f:
                    out[os.path.relpath(p, root)] = f.read()
        return out

    assert tree(a) == tree(b) and tree(a)


def _guard_matches(name):
    """The agent image's build check for a Noir build (environment/Dockerfile), in Python."""
    if name.endswith(".md"):
        return False
    return (
        name == "nargo"
        or name.startswith(("nargo-", "noirc", "acvm", "libnoir"))
        or (name.endswith(".wasm") and "noir" in name)
    )


def test_the_agent_image_guard_passes_on_what_ships_and_catches_a_build():
    env = os.path.join(TASK, "environment")
    hits = [n for _, _, fns in os.walk(env) for n in fns if _guard_matches(n)]
    assert hits == []
    assert all(
        _guard_matches(n)
        for n in ("nargo", "nargo-1.0.0", "noirc_frontend", "noir_wasm_bg.wasm")
    )
    with open(os.path.join(env, "Dockerfile")) as f:
        text = f.read()
    assert "-name 'nargo*'" not in text and "-name nargo -o -name 'nargo-*'" in text


def test_task_declares_both_delivered_folders_and_the_checking_image_makes_them():
    with open(os.path.join(TASK, "task.toml"), "rb") as f:
        toml = tomllib.load(f)
    assert toml["artifacts"] == ["/app/rebuild", "/var/lib/noircheck-collect"]
    with open(os.path.join(TASK, "tests", "Dockerfile")) as f:
        tests_df = f.read()
    with open(os.path.join(TASK, "environment", "Dockerfile")) as f:
        env_df = f.read()
    assert (
        "/var/lib/noircheck-collect" in tests_df
        and "/var/lib/noircheck-collect" in env_df
    )
    assert tests_df.count("FROM --platform=linux/amd64") == 1
    assert env_df.count("FROM --platform=linux/amd64") == 1
    assert "sha256sum -c" in tests_df and "ADD " not in tests_df


# ------------------------------------------------------------------ the reference shim against a local release build
def _shim():
    return _load(os.path.join(TASK, "solution", "noir-check"), "noir_check_reference")


def _key(x):
    return (x["file"], x["line"], x["column"], x["severity"], x["message"])


@pytest.mark.skipif(
    not os.environ.get("NARGO_LOCAL"), reason="set NARGO_LOCAL to a nargo 1.0.0 build"
)
def test_reference_shim_reproduces_the_recorded_diagnostics():
    units = _private_units()
    shim = _shim()
    shim.NARGO = os.environ["NARGO_LOCAL"]
    step = int(os.environ.get("NARGO_LOCAL_STEP", "23"))
    for u in units[::step]:
        if u["shape"] == "session":
            files = dict(u["package"])
            got = []
            for s in u["steps"]:
                if "set" in s:
                    files[s["set"]] = s["text"]
                elif "delete" in s:
                    files.pop(s["delete"], None)
                elif s.get("check"):
                    got.append(sorted(shim.check(files), key=_key))
            assert got == [sorted(g, key=_key) for g in u["gold"]], u["id"]
        else:
            assert sorted(shim.check(u["package"]), key=_key) == sorted(
                u["gold"], key=_key
            ), u["id"]
