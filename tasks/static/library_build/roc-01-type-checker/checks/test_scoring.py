"""Checks of the report reader and the credit rules on small hand-written outputs.

usage: python3 -m pytest checks/test_scoring.py   (or: python3 checks/test_scoring.py)

Every fixture is written from the rule it checks, not copied from a run of the release build.
"""

import os
import sys

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tests")
)

from roccheck import report, score

H = "──"


def header(marker, title, loc):
    return f"{H} {marker} {title} {'─' * 7} {loc}"


def test_header_fields_and_summary_line():
    text = "\n".join(
        [
            header("✗", "type mismatch", "main.roc:12:5"),
            "",
            "Some prose.",
            header("●", "unused variable", "main.roc:3:9"),
            header("✗", "missing `main!` function", "main.roc"),
            f"{H} 2 errors and 1 warning {'─' * 9} main.roc",
            "No errors found in 3ms for main.roc",
        ]
    )
    keys = [r["key"] for r in report.reports(text)]
    assert keys == [
        ("✗", "type mismatch", "main.roc", 12, 5),
        ("●", "unused variable", "main.roc", 3, 9),
        ("✗", "missing `main!` function", "main.roc", 0, 0),
    ]


def test_blocks_follow_a_colon_line_with_at_most_one_blank():
    body = [
        "It has the type:",
        "",
        "    I64 => I64",
        "",
        "But the annotation says it should be:",
        "",
        "    I64 -> I64",
        "",
        "Missing patterns:",
        "        Circle(_)",
        "        Dot",
        "",
        "The most similar fields are:",
        "",
        "    - name",
        "    - age",
        "",
        "A line ending in a colon:",
        "",
        "",
        "    too far below",
        "Prose that does not end in a colon",
        "    indented but not a block",
    ]
    assert report.blocks(body) == [["I64 => I64"], ["I64 -> I64"], ["Circle(_)", "Dot"]]


def test_only_a_colon_as_the_last_character_introduces_type_text():
    # a space or tab after the colon: prose, not an introducer (C3)
    body = [
        "It has the type:",
        "",
        "    I64",
        "",
        "Notes: ",
        "    I64",
        "",
        "More notes:\t",
        "    Str",
    ]
    assert report.blocks(body) == [["I64"]]
    assert not report.introduces("Notes: ") and report.introduces("Notes:")
    # a carriage return before the line break is not part of the line
    text = "\r\n".join(
        [
            header("✗", "type mismatch", "main.roc:2:9"),
            "It has the type:",
            "",
            "    U8",
        ]
    )
    assert report.reports(text)[0]["types"] == ["U8"]


def nt(*blocks, patterns=False):
    """normal_types over blocks given as strings, each line of a block on its own line."""
    return report.normal_types([b.split("\n") for b in blocks], patterns)


def test_normal_form_ignores_spacing_trailing_commas_and_variable_names():
    a = nt(
        "{ x: a, y: b }",
        "a where [a.from_numeral : Numeral -> Try(a, [InvalidNumeral(Str)])]",
    )
    b = nt(
        "{x:zed,y:_q}",
        "zed where [\n zed.from_numeral : Numeral -> Try(zed, [InvalidNumeral(Str)]),\n]",
    )
    assert a == b
    # the same variable must keep one name across the report
    assert nt("{ x: a, y: a }") != nt("{ x: a, y: b }")
    # field names, method names and type names are not renamed
    assert nt("{ total: I64 }") != nt("{ count: I64 }")
    assert nt("a where [a.to_str : a -> Str]") != nt("a where [a.show : a -> Str]")
    assert nt("List(Str)") != nt("List(I64)")


def test_white_space_inside_a_name_or_number_matters():
    assert nt("[VividWorker]") != nt("[Vivid Worker]")
    assert nt("[VividWorker]") != nt("[Vivid\nWorker]")
    assert nt("List(U8)") == nt("List( U8 )")
    assert nt("Try(a, [Big(U128)])") != nt("Try(a, [Big(U1 28)])")


def test_each_missing_pattern_keeps_its_own_line():
    subject = "[HollowRebate, VividWorker, WaryMortgage]"
    one = nt(subject, "VividWorker", patterns=True)
    assert one != nt(subject, "Vivid\nWorker", patterns=True)
    two = nt(subject, "Awe\nZest", patterns=True)
    assert two != nt(subject, "Awe Zest", patterns=True)
    assert two == nt(subject, "Awe \n  Zest", patterns=True)
    # the list is a multiset of lines (C4): order is not read, repetition is
    assert two == nt(subject, "Zest\nAwe", patterns=True)
    assert nt(subject, "Awe\nAwe", patterns=True) != nt(subject, "Awe", patterns=True)
    # the subject's type is still one piece of text, whatever its line breaks
    assert nt("{ a: I64,\n b: Str }", "Awe", patterns=True) == nt(
        "{ a: I64, b: Str }", "Awe", patterns=True
    )


def test_only_typed_titles_carry_types():
    text = "\n".join(
        [
            header("✗", "invalid number", "main.roc:2:9"),
            "",
            "The inferred type is:",
            "",
            "    U8",
        ]
    )
    assert report.reports(text)[0]["types"] is None
    text = "\n".join(
        [
            header("✗", "type mismatch", "main.roc:2:9"),
            "",
            "The type was determined to be:",
            "",
            "    U8",
        ]
    )
    assert report.reports(text)[0]["types"] == ["U8"]


def rep(key, types=None):
    return {"key": key, "types": types}


K1 = ("✗", "type mismatch", "main.roc", 4, 7)
K2 = ("●", "unused variable", "main.roc", 9, 5)


def test_report_credit():
    want = rep(K1, ["I64", "Str"])
    assert score.report_credit(want, rep(K1, ["I64", "Str"])) == 1.0
    assert abs(score.report_credit(want, rep(K1, ["I64", "Dec"])) - 0.625) < 1e-9
    assert abs(score.report_credit(want, rep(K1, [])) - 0.25) < 1e-9
    # extra blocks dilute the share
    assert (
        abs(
            score.report_credit(want, rep(K1, ["I64", "Str", "Bool"]))
            - (0.25 + 0.75 * 2 / 3)
        )
        < 1e-9
    )
    assert score.report_credit(rep(K2), rep(K2)) == 1.0


def test_project_credit_matching_false_reports_and_failed_runs():
    expected = [rep(K1, ["I64"]), rep(K2)]
    assert score.project_credit(expected, [rep(K2), rep(K1, ["I64"])]) == (2.0, 0, 2)
    off = ("✗", "type mismatch", "main.roc", 4, 8)
    c, fp, m = score.project_credit(expected, [rep(off, ["I64"]), rep(K2)])
    assert (c, fp, m) == (1.0, 1, 1)
    many = [rep(("✗", "name not in scope", "main.roc", i, 1)) for i in range(1, 6)]
    assert score.project_credit([], many) == (0.0, 2, 0)
    assert score.project_credit(expected, None) == (0.0, 0, 0)
    # a clean twin whose run did not finish counts its full allowance of false reports
    assert score.project_credit([], None) == (0.0, 2, 0)


def test_family_scores_floor_and_fixed_denominator():
    projects = [
        {"id": "a/broken", "family": "F1", "expected": [rep(K1, ["I64"])]},
        {"id": "a/clean", "family": "F1", "expected": []},
        {"id": "b/broken", "family": "F6", "expected": [rep(K2)]},
        {"id": "b/clean", "family": "F6", "expected": []},
    ]
    junk = [rep(("✗", "name not in scope", "main.roc", 1, 1))]
    results = {
        "a/broken": [rep(K1, ["I64"])],
        "a/clean": junk,
        "b/broken": None,
        "b/clean": [],
    }
    fam = score.family_scores(projects, score.credits_of(projects, results))
    # per-report score 0.5; the pair is not exact (its clean twin reports), so 0.6 * 0.5
    assert abs(fam["F1"]["report_score"] - 0.5) < 1e-9
    assert fam["F1"]["pair_share"] == 0.0
    assert abs(fam["F1"]["score"] - 0.3) < 1e-9
    assert fam["F6"]["score"] == 0.0
    assert fam["F6"]["failed"] == 1
    results = {"a/broken": [], "a/clean": junk * 3, "b/broken": [], "b/clean": []}
    assert (
        score.family_scores(projects, score.credits_of(projects, results))["F1"][
            "score"
        ]
        == 0.0
    )
    assert abs(score.reward(fam) - 0.27 * 0.3) < 1e-9
    # the denominator is the planned count, not the recorded one
    perfect = {
        "a/broken": [rep(K1, ["I64"])],
        "a/clean": [],
        "b/broken": [rep(K2)],
        "b/clean": [],
    }
    fam = score.family_scores(
        projects, score.credits_of(projects, perfect), {"F1": 2, "F6": 1}
    )
    assert abs(fam["F1"]["score"] - 0.5) < 1e-9 and fam["F6"]["score"] == 1.0
    # a project missing from the credits counts as not run
    fam = score.family_scores(projects, {})
    assert fam["F1"]["false"] == 2 and fam["F1"]["failed"] == 2


def test_pair_share_needs_an_exact_broken_program_and_a_quiet_twin():
    projects = []
    for i in range(3):
        projects.append(
            {
                "id": f"{i}/broken",
                "family": "F2",
                "expected": [rep(K1, ["I64"]), rep(K2)],
            }
        )
        projects.append({"id": f"{i}/clean", "family": "F2", "expected": []})
    results = {
        # exact, quiet twin: the pair counts its 2 reports
        "0/broken": [rep(K1, ["I64"]), rep(K2)],
        "0/clean": [],
        # one type block wrong: per-report credit only
        "1/broken": [rep(K1, ["Str"]), rep(K2)],
        "1/clean": [],
        # exact, but one report too many
        "2/broken": [rep(K1, ["I64"]), rep(K2), rep(K2)],
        "2/clean": [],
    }
    fam = score.family_scores(projects, score.credits_of(projects, results))["F2"]
    assert fam["pairs_exact"] == 1 and fam["pair_reports"] == 2
    credit = 2 + (1 + 0.25) + 2 - 0.5 * 1
    assert abs(fam["report_score"] - credit / 6) < 1e-9
    assert abs(fam["score"] - (0.6 * credit / 6 + 0.4 * 2 / 6)) < 1e-9


def test_failing_every_clean_twin_costs_what_a_flood_would():
    projects = []
    for i in range(4):
        projects.append(
            {"id": f"{i}/broken", "family": "F1", "expected": [rep(K1, ["I64"])]}
        )
        projects.append({"id": f"{i}/clean", "family": "F1", "expected": []})
    results = {p["id"]: (p["expected"] if p["expected"] else None) for p in projects}
    fam = score.family_scores(projects, score.credits_of(projects, results))
    assert fam["F1"]["score"] == 0.0


def test_bare_underscore_is_a_pattern_not_a_variable():
    # `Err(_)` and `Err(x)` are different missing patterns; `_ret` is a variable like `a`
    assert nt("Err(_)") != nt("Err(x)")
    assert nt("Err(_)") == ["Err ( _ )"]
    assert nt("[_, _, ..]") == ["[ _ , _ , . . ]"]
    assert nt("_ret -> _arg") == nt("a -> b")


def test_false_reports_per_project_are_capped_at_twice_the_expected_plus_two():
    many = [rep(("✗", "name not in scope", "main.roc", i, 1)) for i in range(1, 40)]
    assert score.project_credit([rep(K2)], many)[1] == 4
    assert score.project_credit([rep(K1), rep(K2)], many)[1] == 6
    assert score.project_credit([], many)[1] == 2


def test_a_flood_of_reports_scores_zero():
    # every title at every line and column 1..30 of a 12-line file, expected reports included
    titles = [
        ("✗", "type mismatch"),
        ("✗", "name not in scope"),
        ("●", "unused variable"),
        ("●", "duplicate definition"),
        ("●", "redundant pattern"),
    ]
    flood = [
        rep((m, t, "main.roc", ln, col))
        for m, t in titles
        for ln in range(1, 13)
        for col in range(1, 31)
    ]
    projects = []
    for i, e in enumerate([1, 2, 3, 5]):
        exp = [rep(("●", "unused variable", "main.roc", 1 + k, 5)) for k in range(e)]
        projects.append({"id": f"{i}/broken", "family": "F6", "expected": exp})
        projects.append({"id": f"{i}/clean", "family": "F6", "expected": []})
    results = {p["id"]: flood for p in projects}
    fam = score.family_scores(projects, score.credits_of(projects, results))
    assert fam["F6"]["matched"] == 11
    assert fam["F6"]["score"] == 0.0


def test_a_dash_line_in_prose_does_not_end_a_report():
    text = "\n".join(
        [
            header("✗", "type mismatch", "main.roc:3:5"),
            "",
            "── a rule the release build draws in its prose",
            "It has the type:",
            "",
            "    I64",
            f"{H} 1 error and 0 warnings {'─' * 9} main.roc",
            "It has the type:",
            "",
            "    Str",
        ]
    )
    reps = report.reports(text)
    assert len(reps) == 1 and reps[0]["types"] == ["I64"]
    assert report.unread_rules(text) == [
        "── a rule the release build draws in its prose"
    ]


def test_the_summary_line_forms():
    for line in (
        f"{H} 1 error and 0 warnings {'─' * 5} main.roc",
        f"{H} 2 errors and 1 warning {'─' * 5} main.roc",
        f"{H} 3 warnings {'─' * 5} main.roc",
        f"{H} 1 error {'─' * 5} main.roc",
    ):
        assert report.SUMMARY.match(line), line
    for line in (
        f"{H} errors {'─' * 5} main.roc",
        f"{H} 2 errors {'─'}",
        f"{H} 2 errors {'─'} this is prose",
        f"{H} 2 errors and 1 warning {'─' * 5} main.roc and more",
    ):
        assert not report.SUMMARY.match(line), line


def test_a_line_is_a_boundary_only_when_the_whole_line_has_the_form():
    """Lines that start like a summary or a header but do not have the whole form (no path after
    the dashes; no location) are body lines: they neither end the report nor start one."""
    plain = [
        header("✗", "type mismatch", "main.roc:7:9"),
        "",
        "This record does not match its annotation:",
        "",
        "It has the type:",
        "",
        "    { a : Str }",
        "",
        "But the annotation says it should be:",
        "",
        "    { a : I64 }",
    ]
    want = report.reports("\n".join(plain))
    for odd in (
        f"{H} 2 errors {'─'}",
        f"{H} ✗ type mismatch {'─'} this is not a location",
    ):
        text = "\n".join(plain[:1] + [odd] + plain[1:])
        got = report.reports(text)
        assert got == want, odd
        assert report.unread_rules(text) == [odd]
        assert [r["key"] for r in report.reports(text)] == [
            ("✗", "type mismatch", "main.roc", 7, 9)
        ]


def test_a_location_is_read_as_numbers():
    a = report.reports(header("✗", "type mismatch", "main.roc:9:26"))
    b = report.reports(header("✗", "type mismatch", "main.roc:09:26"))
    assert a == b and a[0]["key"][3:] == (9, 26)


def test_an_oversized_location_is_not_read_as_a_number():
    text = header("✗", "type mismatch", "main.roc:" + "9" * 5000 + ":1")
    key = report.reports(text)[0]["key"]
    assert key[3] == 0 and key[4] == 0


def test_where_is_not_a_type_variable():
    block = "a where [a.from_numeral : Numeral -> Try(a, [InvalidNumeral(Str)])]"
    other = block.replace("where", "nonsense", 1)
    assert nt(block) != nt(other)
    assert "where" in nt(block)[0]


def test_each_stream_is_read_on_its_own():
    err = "\n".join(
        [header("✗", "type mismatch", "main.roc:2:9"), "", "It has the type:"]
    )
    out = "\n    I64\nNo errors found"
    joined = report.reports(err + "\n" + out)
    split = report.reports_of(err, out)
    assert joined[0]["types"] == ["I64"]
    assert split[0]["types"] == []


def test_the_example_runner_reads_types_as_the_checker_does():
    sys.path.insert(
        0,
        os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "..",
            "environment",
            "examples-src",
        ),
    )
    import run_examples

    fixtures = [
        [
            ["{ x: a, y: b }"],
            ["a where [a.from_numeral : Numeral -> Try(a, [X(Str)])]"],
        ],
        [["Try(I64, [A, B(Str)])"], ["Ok(_)", "Err(B(_))"]],
        [["_ret -> { total: _arg, .. }"], ["[_, _, ..]"]],
        [["Str, I64 => Str"], ["(I64 -> I64), List(c)", "-> c"]],
        [["[VividWorker]"], ["Vivid", "Worker"]],
    ]
    for f in fixtures:
        for patterns in (False, True):
            assert run_examples.normal(f, patterns) == report.normal_types(f, patterns)
    body = [
        "It has the type:",
        "",
        "    I64 => I64",
        "",
        "Missing patterns:",
        "        Circle(_)",
        "",
        "Notes: ",
        "    I64",
        "",
        "Did you mean:",
        "",
        "    - name",
    ]
    assert run_examples.blocks(body) == report.blocks(body)
    block = [["a where [a.from_numeral : Numeral -> Try(a, [InvalidNumeral(Str)])]"]]
    assert run_examples.normal(block) == report.normal_types(block)
    text = "\n".join(
        [
            header("✗", "type mismatch", "main.roc:3:5"),
            "── prose",
            "It has the type:",
            "",
            "    I64",
        ]
    )
    assert [t for _, t in run_examples.stream_reports(text)] == [
        r["types"] for r in report.reports(text)
    ]
    # the same boundaries and the same keys, padded locations and look-alike lines included
    text = "\n".join(
        [
            header("✗", "type mismatch", "main.roc:09:26"),
            f"{H} 2 errors {'─'}",
            f"{H} ✗ type mismatch {'─'} this is not a location",
            "It has the type:",
            "",
            "    I64",
            header("✗", "missing `main!` function", "main.roc"),
            f"{H} 2 errors and 0 warnings {'─' * 5} main.roc",
        ]
    )
    assert [(k, t) for k, t in run_examples.stream_reports(text)] == [
        (r["key"], r["types"]) for r in report.reports(text)
    ]


def test_the_example_runner_agrees_with_the_checker_on_recorded_outputs():
    """Over a recorded outputs.json (set ROC_EXAMPLE_OUTPUTS to its path), the runner's reader and
    the checker's reader give the same keys and type text for every example."""
    path = os.environ.get("ROC_EXAMPLE_OUTPUTS")
    if not path or not os.path.exists(path):
        print("  (skipped: ROC_EXAMPLE_OUTPUTS not set)")
        return
    sys.path.insert(
        0,
        os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "..",
            "environment",
            "examples-src",
        ),
    )
    import json

    import run_examples

    with open(path, encoding="utf-8") as h:
        outputs = json.load(h)
    for name, rec in outputs.items():
        mine = [
            (r["key"], r["types"])
            for r in report.reports_of(rec["stderr"], rec["stdout"])
        ]
        theirs = list(run_examples.reports(rec["stderr"], rec["stdout"]))
        assert mine == theirs, name


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
