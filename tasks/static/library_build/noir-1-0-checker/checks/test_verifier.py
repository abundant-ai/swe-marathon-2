"""Local checks of the scoring, the runner, the result files and the wording, without Docker.

Run: uv run --project <repo root> pytest tasks/static/library_build/noir-1-0-checker/checks
The checks that need the private packages (tests/private/units.jsonl.gz) skip without them.
The runner checks start local Python programs in place of the lane users' runs.
"""

import gzip
import itertools
import json
import os
import re
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(TASK, "tests"))
sys.path.insert(0, os.path.join(TASK, "checks"))

import verify
from verifier import kinds, runner, score

PRIVATE = os.path.join(TASK, "tests", "private", "units.jsonl.gz")


def d(sev, line, col, msg, file="src/lib.nr"):
    return {"severity": sev, "file": file, "line": line, "column": col, "message": msg}


# ------------------------------------------------------------------ tiers, built from the rule
def test_exact_match_earns_full_credit():
    g = [d("error", 4, 17, "Expected type u8, found type u32")]
    assert score.match_unit(g, list(g)) == (
        1.0,
        {"column": 1, "message": 0, "line": 0, "kind": 0},
        0,
    )


def test_wrong_column_keeps_message_credit():
    g = [d("error", 4, 17, "Expected type u8, found type u32")]
    c = [d("error", 4, 18, "Expected type u8, found type u32")]
    assert score.match_unit(g, c)[0] == pytest.approx(0.85)


def test_same_kind_same_line_other_text_is_line_credit():
    g = [d("error", 4, 17, "Expected type u8, found type u32")]
    c = [d("error", 4, 17, "Expected type u16, found type u32")]
    assert score.match_unit(g, c)[0] == pytest.approx(0.60)


def test_same_kind_other_line_is_kind_credit():
    g = [d("warning", 9, 4, "unused function helper")]
    c = [d("warning", 2, 4, "unused function other")]
    assert score.match_unit(g, c)[0] == pytest.approx(0.30)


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
            1,
        )


def test_a_message_with_no_kind_matches_only_by_its_text():
    g = [d("error", 1, 1, "something nargo never prints")]
    assert (
        score.match_unit(g, [d("error", 1, 1, "something nargo never prints")])[0]
        == 1.0
    )
    assert score.match_unit(g, [d("error", 1, 2, "something nargo never prints")])[
        0
    ] == pytest.approx(0.85)
    assert score.match_unit(g, [d("error", 1, 1, "something else")])[0] == 0.0


def test_an_overlong_message_has_no_kind():
    long = "Expected type " + "u8" * 300 + ", found type u32"
    assert kinds.classify("error", long) is None
    assert kinds.classify("error", "Expected type u8, found type u32") == "TY_MISMATCH"


def test_each_reported_diagnostic_matches_at_most_once():
    g = [
        d("error", 3, 5, "cannot find `a` in this scope"),
        d("error", 3, 9, "cannot find `b` in this scope"),
    ]
    c = [d("error", 3, 5, "cannot find `a` in this scope")]
    credit, tiers, fps = score.match_unit(g, c)
    assert (credit, tiers["column"], fps) == (1.0, 1, 0)


def test_better_tiers_are_taken_first():
    g = [
        d("error", 3, 5, "cannot find `a` in this scope"),
        d("error", 7, 5, "cannot find `b` in this scope"),
    ]
    c = [
        d("error", 7, 5, "cannot find `b` in this scope"),
        d("error", 3, 5, "cannot find `a` in this scope"),
    ]
    assert score.match_unit(g, c)[0] == 2.0


def test_false_reports_cost_one_each_capped_at_five_plus_expected():
    fam = score.new_family()
    score.add_unit(fam, [], [d("error", i, 1, "x") for i in range(1, 12)], True)
    assert fam["false_reports"] == 11 and fam["charged_false_reports"] == 5
    assert score.family_score(fam, 10) == 0.0
    fam = score.new_family()
    gold = [d("error", 1, 1, "cannot find `a` in this scope")] * 3
    score.add_unit(fam, gold, [d("error", i, 1, "x") for i in range(1, 20)], False)
    assert fam["charged_false_reports"] == 8
    fam = score.new_family()
    score.add_unit(fam, gold[:1], gold[:1] + [d("error", 9, 1, "x")], False)
    assert score.family_score(fam, 1) == 0.0
    assert score.FALSE_REPORT_CHARGE == 1.0


def test_a_failed_run_earns_nothing_and_costs_nothing():
    fam = score.new_family()
    score.add_unit(fam, [d("error", 1, 1, "x")], None, False)
    assert (
        fam["failed_runs"] == 1
        and fam["credit"] == 0
        and fam["charged_false_reports"] == 0
        and fam["graded_units"] == 1
        and fam["graded_units_exact"] == 0
    )


def test_clean_units_never_count_as_exact_graded_units():
    fam = score.new_family()
    score.add_unit(fam, [], [], True)
    assert fam["clean_units_passed"] == 1 and fam["graded_units_exact"] == 0


def test_weights_sum_to_one_hundred_and_lean_on_inference():
    w = score.WEIGHTS
    assert sum(w.values()) == 100
    assert w["F0"] + w["F1"] + w["F2"] + w["F3"] + w["F4"] < 20
    assert w["F5"] + w["F7"] + w["F8"] + w["P"] + w["S"] >= 70


# ------------------------------------------------------------------ output parsing
def test_parse_lines_accepts_the_documented_form_and_ignores_blank_lines():
    out = runner.parse_lines(
        b'{"severity":"error","file":"src/a.nr","line":1,"column":2,"message":"m"}\n\n'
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
        b"[1, 2]",
        b"\xff\xfe",
    ],
)
def test_parse_lines_refuses_anything_else(line):
    with pytest.raises(runner.RunFailed):
        runner.parse_lines(line)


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
        name = os.path.basename(p)
        assert re.fullmatch(r"[0-9a-f]{24}", name)


def test_proc_parsing():
    assert runner._state(b"12 (a) b) S 1 2") == "S"
    assert runner._state(b"12 (x) Z 1") == "Z"
    assert runner._uids(b"Name:\tx\nUid:\t1001\t1001\t1001\t1001\nGid:\t5\n") == {1001}
    assert runner._uids(b"Name:\tx\n") == set()


def test_the_monitor_ends_a_lane_over_its_memory_or_the_disk_floor(monkeypatch):
    killed = []
    monkeypatch.setattr(runner, "_kill_pids", lambda pids: killed.extend(pids))
    monkeypatch.setattr(
        runner,
        "_processes",
        lambda: iter(
            [
                (11, b"Uid:\t5001\t5001\t5001\t5001\nVmRSS:\t600000 kB\n"),
                (12, b"Uid:\t5001\t5001\t5001\t5001\nVmRSS:\t600000 kB\n"),
                (13, b"Uid:\t5002\t5002\t5002\t5002\nVmRSS:\t1000 kB\n"),
            ]
        ),
    )
    monkeypatch.setattr(runner, "_read", lambda path: b"")
    m = runner.Monitor()
    m.thread = "not started in this check"
    m.watch(5001, 1 << 30)
    m.watch(5002, 1 << 30)
    m.check_once()
    assert m.release(5001) == "memory" and m.release(5002) is None
    assert sorted(killed) == [11, 12]
    m.watch(5002, 1 << 30)
    m.set_disk_floor(1 << 30)
    m._free = lambda: 1 << 20
    m.check_once()
    assert m.release(5002) == "disk"


@pytest.fixture
def local_runs(tmp_path, monkeypatch):
    """Run the runner's own run_package and run_session on local Python programs."""

    def prepare(lane, files):
        base = str(tmp_path / f"run{time.monotonic_ns()}")
        parts = [os.path.join(base, x) for x in ("pkg", "home", "tmp")]
        for p in parts:
            os.makedirs(p)
        return (base, *parts)

    state = {"program": ""}

    def spawn(args, lane, cwd, home, tmp, extra, stdin, limits):
        return subprocess.Popen(
            [sys.executable, "-c", state["program"]],
            stdin=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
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


def test_a_session_that_never_reads_its_input_cannot_hang_the_grading(local_runs):
    local_runs["program"] = "import time; time.sleep(60)"
    big = "x" * 400_000
    steps = [{"set": "src/a.nr", "text": big}, {"check": True}, {"check": True}]
    t = time.monotonic()
    assert runner.run_session(0, {}, steps) == [None, None]
    assert time.monotonic() - t < 8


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


def test_a_session_that_stops_replying_fails_its_remaining_checks(local_runs):
    reply = json.dumps({"diagnostics": []})
    local_runs["program"] = (
        "import sys\n"
        "n = 0\n"
        "for line in sys.stdin:\n"
        "    if 'check' in line:\n"
        "        n += 1\n"
        f"        print({reply!r} if n == 1 else 'garbage', flush=True)\n"
    )
    steps = [{"check": True}, {"check": True}, {"check": True}]
    assert runner.run_session(0, {}, steps) == [[], None, None]


# ------------------------------------------------------------------ groups, schedule, breaker, deadline
def test_group_of_keeps_versions_of_one_package_together():
    assert verify.group_of("f5-0123c") == verify.group_of("f5-0123e") == "f5-0123"
    assert verify.group_of("p04-c") == verify.group_of("p04-e3") == "p04"
    assert verify.group_of("s07") == "s07"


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


def test_the_schedule_is_fixed_and_keeps_groups_whole():
    units = _synthetic_units()
    a, b = verify.schedule(units), verify.schedule(units)
    assert [[u["id"] for u in g] for g in a] == [[u["id"] for u in g] for g in b]
    assert all(len({verify.group_of(u["id"]) for u in g}) == 1 for g in a)
    flat = [u["id"] for g in a for u in g]
    assert sorted(flat) == sorted(u["id"] for u in units)
    assert flat != [u["id"] for u in units]


def test_versions_of_one_package_run_in_one_lane_never_at_once(monkeypatch, fake_lanes):
    units = _synthetic_units()
    by_text = {u["package"]["src/lib.nr"]: u["id"] for u in units}
    log, lock = [], threading.Lock()

    def run_package(lane, files, extra=(), limits=None):
        t0 = time.monotonic()
        time.sleep(0.002)
        with lock:
            log.append((by_text[files["src/lib.nr"]], lane, t0, time.monotonic()))
        return []

    monkeypatch.setattr(runner, "run_package", run_package)
    monkeypatch.setattr(runner, "run_session", lambda *a, **k: [[]])
    verify.run_all(units, (), runner.CANDIDATE, [])
    groups = {}
    for uid, lane, t0, t1 in log:
        groups.setdefault(verify.group_of(uid), []).append((lane, t0, t1))
    for runs in groups.values():
        assert len({lane for lane, _, _ in runs}) == 1
        runs.sort(key=lambda r: r[1])
        assert all(a[2] <= b[1] for a, b in itertools.pairwise(runs))


def test_a_program_that_runs_out_its_time_on_its_first_runs_is_not_run_further(
    monkeypatch, fake_lanes
):
    units = [u for u in _synthetic_units() if u["shape"] != "session"] * 3
    for i, u in enumerate(units):
        units[i] = dict(u, id=f"{u['id']}-{i}")
    calls = []

    def run_package(lane, files, extra=(), limits=None):
        calls.append(1)
        raise runner.RunFailed("over the time limit")

    monkeypatch.setattr(runner, "run_package", run_package)
    run = verify.run_all(units, (), runner.CANDIDATE, [])
    assert verify.BREAKER_RUNS <= len(calls) <= verify.BREAKER_RUNS + verify.LANES * 7
    assert len(run.not_run) == len(units) - len(calls)
    assert set(run.not_run.values()) == {"breaker"}


def test_runs_that_fail_for_other_reasons_do_not_trip_the_breaker(
    monkeypatch, fake_lanes
):
    units = [u for u in _synthetic_units() if u["shape"] != "session"]
    monkeypatch.setattr(
        runner,
        "run_package",
        lambda *a, **k: (_ for _ in ()).throw(runner.RunFailed("ended by signal 9")),
    )
    run = verify.run_all(units, (), runner.CANDIDATE, [])
    assert not run.not_run and len(run.outputs) == len(units)


def test_an_error_of_the_grading_in_a_lane_is_a_fault_not_failed_runs(
    monkeypatch, fake_lanes
):
    def broken(lane, files, extra=(), limits=None):
        raise OSError("no space left on the run folders' disk")

    monkeypatch.setattr(runner, "run_package", broken)
    monkeypatch.setattr(runner, "run_session", lambda *a, **k: [[]])
    with pytest.raises(verify.Fault):
        verify.run_all(_synthetic_units(), (), runner.CANDIDATE, [])


def test_a_grading_past_its_deadline_is_a_fault_not_a_score(monkeypatch, fake_lanes):
    monkeypatch.setattr(verify, "GRADING_SECONDS", 0.05)

    def slow(lane, files, extra=(), limits=None):
        time.sleep(0.02)
        return []

    monkeypatch.setattr(runner, "run_package", slow)
    monkeypatch.setattr(runner, "run_session", lambda *a, **k: [[]])
    with pytest.raises(verify.Fault):
        verify.run_all(_synthetic_units(), (), runner.CANDIDATE, [])


def test_the_planted_twin_diff_checker_needs_state_that_outlives_a_run(tmp_path):
    """With a stash shared between runs it locates the edit; with nothing carried over (the
    checking machine closes every shared folder and ends every task) it prints nothing."""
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


# ------------------------------------------------------------------ result files
def _families_for(units, answer):
    families = {f: score.new_family() for f in score.WEIGHTS}
    for u in units:
        for g in verify._gold_lists(u):
            score.add_unit(families[u["family"]], g, answer(g), not g)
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
        charged = f["charged_false_reports"] * raw["false_report_charge"]
        total += f["weight"] * (
            max(0.0, f["credit"] - charged) / f["expected"] if f["expected"] else 0.0
        )
    return total / sum(raw["weights"].values())


def _recompute_raw(raw):
    return (
        sum(f["graded_units_exact"] for f in raw["families"].values())
        / raw["graded_units"]
    )


def test_score_raw_for_reference_answers(tmp_path, monkeypatch):
    units = _tiny_units()
    rew, raw, txt = _write(
        tmp_path, monkeypatch, _families_for(units, list), verify.count_units(units)
    )
    assert rew == pytest.approx(1.0) and txt == pytest.approx(1.0)
    assert raw["score_raw"] == pytest.approx(1.0) == _recompute_raw(raw)
    assert (
        raw["formula"] == score.FORMULA
        and raw["formula_version"] == score.FORMULA_VERSION
    )
    assert _recompute(raw) == pytest.approx(rew)


def test_score_raw_for_failed_runs_and_for_empty_output_is_zero(tmp_path, monkeypatch):
    units = _tiny_units()
    fixed = verify.count_units(units)
    for answer in (lambda g: None, lambda g: []):
        rew, raw, txt = _write(
            tmp_path, monkeypatch, _families_for(units, answer), fixed
        )
        assert rew == 0.0 and txt == 0.0 and raw["score_raw"] == 0.0
        assert _recompute_raw(raw) == 0.0 and _recompute(raw) == 0.0


def test_score_raw_for_partial_answers(tmp_path, monkeypatch):
    units = _tiny_units()

    def half(g):
        return [dict(x, column=x["column"] + 1) for x in g[:1]]

    rew, raw, _ = _write(
        tmp_path, monkeypatch, _families_for(units, half), verify.count_units(units)
    )
    assert 0.0 < rew < 1.0
    assert _recompute(raw) == pytest.approx(rew)
    assert raw["score_raw"] == 0.0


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
        sizes.setdefault(verify.group_of(u["id"]), []).append(u["shape"])
    for g, shapes in sizes.items():
        if g.startswith("f"):
            assert sorted(shapes) == ["clean", "edit"], g
        elif g.startswith("p"):
            assert sorted(shapes) == ["clean"] + ["edit"] * 6, g
        else:
            assert shapes == ["session"], g


def test_reference_nop_and_empty_answers_on_the_private_set(tmp_path, monkeypatch):
    units = _private_units()
    fixed = _fixed()
    for answer, want in ((list, 1.0), (lambda g: None, 0.0), (lambda g: [], 0.0)):
        rew, raw, txt = _write(
            tmp_path, monkeypatch, _families_for(units, answer), fixed
        )
        assert rew == pytest.approx(want) and txt == pytest.approx(want)
        assert raw["score_raw"] == pytest.approx(want) == _recompute_raw(raw)
        assert _recompute(raw) == pytest.approx(rew)


def test_planted_defects_lose_their_share():
    units = _private_units()
    col = _reward_of(units, lambda g: [dict(x, column=x["column"] + 1) for x in g])
    assert col == pytest.approx(0.85, abs=0.005)
    no_warn = _reward_of(units, lambda g: [x for x in g if x["severity"] == "error"])
    assert 0.0 < no_warn < 1.0
    flipped = _reward_of(
        units,
        lambda g: [
            dict(x, severity="warning" if x["severity"] == "error" else "error")
            for x in g
        ],
    )
    assert flipped == 0.0
    extra = _reward_of(
        units,
        lambda g: [*g, d("error", 1, 1, "Type annotation needed", file="src/lib.nr")],
    )
    assert 0.0 < extra < 1.0


def test_stand_ins_stay_at_or_under_their_lines():
    _private_units()
    import stubs

    rep = stubs.report()
    s = rep["stubs"]
    for name in (
        "empty",
        "every let",
        "first line of every fn",
        "shotgun: 3 kinds on every line",
        "shotgun: every kind x5 per file",
    ):
        assert s[name]["reward"] == 0.0 and s[name]["score_raw"] == 0.0, name
    for name in ("syntax-only runtime rules", "B1: syntax, scopes, no inference"):
        assert s[name]["reward"] <= 0.08, name
        fam = s[name]["families"]
        w = score.WEIGHTS
        f57 = (w["F5"] * fam.get("F5", 0) + w["F7"] * fam.get("F7", 0)) / (
            w["F5"] + w["F7"]
        )
        assert f57 <= 0.05, name
    assert rep["copy_share"]["copy_share"] <= 0.25
    generic = _reward_of(
        units=_private_units(),
        answer=lambda g: [d("error", 1, 1, "Type annotation needed")],
    )
    assert generic == 0.0


def test_the_grading_loop_with_a_stand_in_runner(monkeypatch, fake_lanes):
    units = _private_units()
    by_text = {}
    for u in units:
        by_text[json.dumps(u["package"], sort_keys=True)] = u
    monkeypatch.setattr(
        runner,
        "run_package",
        lambda lane, files, extra=(), limits=None: list(
            by_text[json.dumps(files, sort_keys=True)]["gold"]
        ),
    )
    monkeypatch.setattr(
        runner,
        "run_session",
        lambda lane, files, steps, extra=(), limits=None: [
            list(g) for g in by_text[json.dumps(files, sort_keys=True)]["gold"]
        ],
    )
    run = verify.run_all(units, (), runner.CANDIDATE, [])
    assert score.reward(verify.tally(units, run.outputs), _fixed()["gold"])[0] == (
        pytest.approx(1.0)
    )
    assert verify.mismatches(units, run.outputs) == []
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
        assert not re.search(
            r"hidden|\btests?\b|score|seed|twin|mutation|famil|\beval\w*|benchmark",
            text,
            re.IGNORECASE,
        ), p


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


# ------------------------------------------------------------------ the reference shim against a local release build
def _shim():
    import importlib.machinery
    import importlib.util

    path = os.path.join(TASK, "solution", "noir-check")
    loader = importlib.machinery.SourceFileLoader("noir_check_reference", path)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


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
