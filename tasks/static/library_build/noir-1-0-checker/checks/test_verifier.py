"""Local checks of the scoring, the result files and the wording, without Docker.

Run: uv run --project <repo root> pytest tasks/static/library_build/noir-1-0-checker/checks
The checks that need the private packages (tests/private/units.jsonl.gz) skip without them.
"""

import gzip
import json
import os
import re
import sys

import pytest

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(TASK, "tests"))

import verify
from verifier import runner, score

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


def test_a_message_with_no_kind_matches_only_exactly():
    g = [d("error", 1, 1, "something nargo never prints")]
    assert (
        score.match_unit(g, [d("error", 1, 1, "something nargo never prints")])[0]
        == 1.0
    )
    assert score.match_unit(g, [d("error", 1, 2, "something nargo never prints")])[
        0
    ] == pytest.approx(0.85)
    assert score.match_unit(g, [d("error", 1, 1, "something else")])[0] == 0.0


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


def test_false_reports_are_capped_per_unit_and_scores_never_go_below_zero():
    fam = score.new_family()
    score.add_unit(
        fam, "F0", [], [d("error", i, 1, "x") for i in range(1, 9)], False, True
    )
    assert fam["false_reports"] == 8 and fam["charged_false_reports"] == 2
    assert score.family_score(fam, 10) == 0.0
    fam_p = score.new_family()
    score.add_unit(
        fam_p, "P", [], [d("error", i, 1, "x") for i in range(1, 9)], False, True
    )
    assert fam_p["charged_false_reports"] == 3


def test_a_failed_run_earns_nothing_and_costs_nothing():
    fam = score.new_family()
    score.add_unit(fam, "F1", [d("error", 1, 1, "x")], None, True, False)
    assert (
        fam["failed_runs"] == 1
        and fam["credit"] == 0
        and fam["charged_false_reports"] == 0
    )


def test_weights_sum_to_one_hundred():
    assert sum(score.WEIGHTS.values()) == 100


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


# ------------------------------------------------------------------ result files
def _families_for(units, answer):
    families = {f: score.new_family() for f in score.WEIGHTS}
    for u in units:
        golds = u["gold"] if u["shape"] == "session" else [u["gold"]]
        for g in golds:
            cand = answer(g)
            score.add_unit(
                families[u["family"]], u["family"], g, cand, cand is None, not g
            )
    return families


def _tiny_units():
    units = []
    for fam in score.WEIGHTS:
        g = [
            d("error", 2, 5, "cannot find `q` in this scope"),
            d("warning", 3, 9, "unused variable w"),
        ]
        if fam == "S":
            units.append({"family": fam, "shape": "session", "gold": [[], g, g[:1]]})
        else:
            units.append({"family": fam, "shape": "clean", "gold": []})
            units.append({"family": fam, "shape": "edit", "gold": g})
    return units


def _expected(units):
    out = {}
    for u in units:
        n = (
            sum(len(x) for x in u["gold"])
            if u["shape"] == "session"
            else len(u["gold"])
        )
        out[u["family"]] = out.get(u["family"], 0) + n
    return out


def _write(tmp_path, monkeypatch, families, expected):
    monkeypatch.setattr(verify, "OUT", str(tmp_path))
    rew = verify.write_results(families, expected, False, [])
    raw = json.loads((tmp_path / "score_raw.json").read_text())
    reward_txt = float((tmp_path / "reward.txt").read_text())
    return rew, raw, reward_txt


def _recompute(raw):
    total = 0.0
    for f in raw["families"].values():
        charged = f["charged_false_reports"] * raw["false_report_charge"]
        total += f["weight"] * (
            max(0.0, f["credit"] - charged) / f["expected"] if f["expected"] else 0.0
        )
    return total / sum(raw["weights"].values())


def test_score_raw_for_reference_answers(tmp_path, monkeypatch):
    units = _tiny_units()
    rew, raw, txt = _write(
        tmp_path, monkeypatch, _families_for(units, list), _expected(units)
    )
    assert rew == pytest.approx(1.0) and txt == pytest.approx(1.0)
    assert raw["score_raw"] == pytest.approx(1.0)
    assert (
        raw["formula"] == score.FORMULA
        and raw["formula_version"] == score.FORMULA_VERSION
    )
    assert _recompute(raw) == pytest.approx(rew)


def test_score_raw_for_no_answers(tmp_path, monkeypatch):
    units = _tiny_units()
    rew, raw, txt = _write(
        tmp_path, monkeypatch, _families_for(units, lambda g: None), _expected(units)
    )
    assert rew == 0.0 and txt == 0.0 and raw["score_raw"] == 0.0
    assert all(f["failed_runs"] == f["units"] for f in raw["families"].values())


def test_score_raw_for_partial_answers(tmp_path, monkeypatch):
    units = _tiny_units()

    def half(g):
        return [dict(x, column=x["column"] + 1) for x in g[:1]]

    rew, raw, _ = _write(
        tmp_path, monkeypatch, _families_for(units, half), _expected(units)
    )
    assert 0.0 < rew < 1.0
    assert _recompute(raw) == pytest.approx(rew)
    assert 0.0 <= raw["score_raw"] < 1.0


# ------------------------------------------------------------------ the private packages
def _private_units():
    if not os.path.exists(PRIVATE):
        pytest.skip("the private packages are not staged")
    with gzip.open(PRIVATE, "rt") as f:
        return [json.loads(line) for line in f]


def _reward_of(units, answer):
    families = _families_for(units, answer)
    with open(os.path.join(TASK, "tests", "verifier", "expected.json")) as f:
        expected = json.load(f)["gold"]
    return score.reward(families, expected)[0]


def test_private_counts_match_the_fixed_denominators():
    units = _private_units()
    with open(os.path.join(TASK, "tests", "verifier", "expected.json")) as f:
        fixed = json.load(f)
    assert _expected(units) == fixed["gold"] and len(units) == fixed["units"]


def test_reference_answers_score_one_and_no_answers_zero():
    units = _private_units()
    assert _reward_of(units, list) == pytest.approx(1.0)
    assert _reward_of(units, lambda g: None) == 0.0
    assert _reward_of(units, lambda g: []) == 0.0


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


def _stub_generic(g):
    return [d("error", 1, 1, "Type annotation needed")]


def test_stubs_stay_at_zero():
    units = _private_units()
    assert _reward_of(units, _stub_generic) == 0.0
    common = d("error", 1, 1, "Expected type u32, found type u64")
    assert _reward_of(units, lambda g: [common]) <= 0.02


# ------------------------------------------------------------------ wording and size
WORDS = re.compile(
    r"\b(benchmark|evaluation|eval|graded run|test harness|hidden|grader|score)\b",
    re.IGNORECASE,
)


def test_instruction_is_plain_small_and_clean():
    with open(os.path.join(TASK, "instruction.md"), "rb") as f:
        data = f.read()
    assert len(data) < 100_000
    text = data.decode("ascii")
    assert not WORDS.search(text)
    assert not re.search(r"\b\d+\s*(hours?|days?|minutes?)\b", text, re.IGNORECASE)


def test_agent_visible_text_has_no_review_words():
    env = os.path.join(TASK, "environment")
    for rel in ("CHECKING.md",):
        with open(os.path.join(env, rel), encoding="utf-8") as f:
            text = f.read()
        assert not WORDS.search(text), rel
    ex = os.path.join(env, "examples")
    if os.path.isdir(ex):
        for dp, _, fns in os.walk(ex):
            for n in fns:
                with open(os.path.join(dp, n), encoding="utf-8") as f:
                    text = f.read()
                assert not re.search(
                    r"hidden|\btests?\b|score|seed|twin|mutation|famil",
                    text,
                    re.IGNORECASE,
                ), (dp, n)


# ------------------------------------------------------------------ the grading loop, with a stand-in runner
def _run_grade(monkeypatch, units, package_answer, session_answer):
    monkeypatch.setattr(
        verify.runner,
        "run_package",
        lambda uid, lane, files, extra=(): package_answer(uid),
    )
    monkeypatch.setattr(
        verify.runner,
        "run_session",
        lambda uid, lane, files, steps, extra=(): session_answer(uid),
    )
    return verify.grade(units, None)


def test_grade_loop_reference_and_failures(monkeypatch):
    units = _private_units()
    by_id = {u["id"]: u for u in units}
    families, _ = _run_grade(
        monkeypatch,
        units,
        lambda uid: list(by_id[uid]["gold"]),
        lambda uid: [list(g) for g in by_id[uid]["gold"]],
    )
    with open(os.path.join(TASK, "tests", "verifier", "expected.json")) as f:
        expected = json.load(f)["gold"]
    assert score.reward(families, expected)[0] == pytest.approx(1.0)

    def fail(uid):
        raise runner.RunFailed("no program")

    families, _detail = _run_grade(
        monkeypatch, units, fail, lambda uid: [None] * len(by_id[uid]["gold"])
    )
    assert score.reward(families, expected)[0] == 0.0
    assert sum(f["failed_runs"] for f in families.values()) == sum(
        f["units"] for f in families.values()
    )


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
