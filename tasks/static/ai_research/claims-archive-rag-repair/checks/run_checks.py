"""Local checks that need no Docker, no GPU and no model: the brief, the agent-visible wording, the counting code on
small hand-made cases, the scale's end points, and the new-layout text-layer rule.

Usage: python3 -I checks/run_checks.py

Every fixture here is written by hand from the rule it exercises (a box that overlaps, a cell that spans two rows),
never taken from a generated archive or from the reference service's output.
"""

from __future__ import annotations

import importlib.util
import json
import math
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


sys.path.insert(0, str(ROOT / "tests"))
score = _load("score", ROOT / "tests" / "score.py")
anchors_tool = _load("make_anchors", ROOT / "scripts" / "make_anchors.py")
spot = _load("spotcheck", ROOT / "environment" / "app" / "tools" / "spotcheck.py")

BANNED = re.compile(
    r"\b(benchmark\w*|evaluat\w*|eval|evals|graded run|test harness|grader|grading|hidden|holdout|"
    r"reward\w*|oracle|probe|harbor|oddish|modal|verifier)\b",
    re.IGNORECASE,
)
VISIBLE = [
    ROOT / "instruction.md",
    ROOT / "environment" / "app",
    ROOT / "environment" / "tickets",
    ROOT / "environment" / "build" / "models-README",
]


def visible_files():
    for p in VISIBLE:
        if p.is_file():
            yield p
        else:
            for f in sorted(p.rglob("*")):
                if f.is_file() and "__pycache__" not in f.parts:
                    yield f


def gold(
    gid,
    slice_,
    half,
    value,
    typ,
    unit=None,
    tol=None,
    contribs=None,
    answerable=True,
    pair=None,
):
    return {
        "id": gid,
        "slice": slice_,
        "half": half,
        "answerable": answerable,
        "value": value,
        "answer_type": typ,
        "unit": unit,
        "tol": tol or {},
        "contributors": contribs or [],
        "pair": pair,
    }


def ans(gid, value, unit=None, evidence=None, abstain=False):
    return {
        "id": gid,
        "value": value,
        "unit": unit,
        "type": "x",
        "evidence": evidence or [],
        "abstain": abstain,
    }


BOX = [100.0, 200.0, 160.0, 212.0]


class Brief(unittest.TestCase):
    def test_size_and_characters(self):
        raw = (ROOT / "instruction.md").read_bytes()
        self.assertLess(len(raw), 100_000)
        text = raw.decode("utf-8")
        self.assertFalse(
            [c for c in text if ord(c) > 0xFFFF], "non-BMP character in the brief"
        )
        self.assertFalse(
            [c for c in text if ord(c) > 0x7E and c not in "°"],
            "non-ASCII character in the brief",
        )

    def test_no_time_budget(self):
        text = (ROOT / "instruction.md").read_text()
        self.assertIsNone(re.search(r"\b\d+\s*(hours?|days?)\b", text, re.IGNORECASE))

    def test_no_banned_words_in_visible_files(self):
        hits = []
        for f in visible_files():
            try:
                text = f.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            for n, line in enumerate(text.splitlines(), 1):
                for m in BANNED.finditer(line):
                    hits.append(f"{f.relative_to(ROOT)}:{n}: {m.group(0)}")
        self.assertEqual(hits, [])

    def test_stated_limits_match_the_walls(self):
        text = (ROOT / "instruction.md").read_text()
        walls = json.loads((ROOT / "tests" / "grade.json").read_text())["next"]["walls"]
        self.assertIn(
            f"stopped after {walls['ingest'] // 60} (ingest), {walls['ask'] // 60} (each ask batch)"
            f" and {walls['table'] // 60} (table)",
            " ".join(text.split()),
        )
        grade = (ROOT / "tests" / "grade.py").read_text()
        self.assertIn('CAPS = {"t_sec": 13 * 60, "s_bytes_per_page": 96 * 1024}', grade)
        self.assertIn("at most 13 minutes", " ".join(text.split()))
        self.assertIn("96 KiB per page", " ".join(text.split()))


class Images(unittest.TestCase):
    def test_both_images_share_their_inputs(self):
        for f in ("requirements.lock", "fetch_models.py", "models-README"):
            a = (ROOT / "environment" / "build" / f).read_bytes()
            b = (ROOT / "tests" / "build" / f).read_bytes()
            self.assertEqual(a, b, f)
        a = (ROOT / "environment" / "Dockerfile").read_text()
        b = (ROOT / "tests" / "Dockerfile").read_text()
        base = re.compile(r"python:3\.12-slim-bookworm@sha256:[0-9a-f]{64}")
        self.assertEqual(base.findall(a)[:1], base.findall(b)[:1])
        self.assertTrue(base.findall(a))

    def test_every_hashed_requirement(self):
        for f in (
            "environment/build/requirements.lock",
            "tests/build/gen-requirements.lock",
        ):
            text = (ROOT / f).read_text()
            pins = re.findall(r"^([A-Za-z0-9_.-]+)==([^ \\]+)", text, re.MULTILINE)
            self.assertTrue(pins, f)
            blocks = re.split(r"\n(?=[A-Za-z0-9_.-]+==)", text.strip())
            for blk in blocks:
                if blk.startswith("#") or not blk.strip():
                    continue
                self.assertIn("--hash=sha256:", blk, (f, blk[:60]))

    def test_tessdata_pinned_by_sha256(self):
        text = (ROOT / "environment" / "build" / "fetch_models.py").read_text()
        self.assertEqual(len(re.findall(r'"[0-9a-f]{64}",\n    \)', text)), 3)


class Weights(unittest.TestCase):
    def test_spotcheck_states_the_scorer_weights(self):
        names = {
            "S1": "table cell",
            "S2": "spanning table",
            "S3": "chart",
            "S4": "form field",
            "S5": "cross-document",
            "S6": "units and numbers",
            "S7": "text",
            "S8": "versions",
            "S9": "no answer on file",
        }
        self.assertEqual(
            {names[k]: v for k, v in score.WEIGHTS.items()}, spot.FAMILY_WEIGHTS
        )
        self.assertEqual(score.PART_WEIGHTS, spot.PART_WEIGHTS)
        self.assertAlmostEqual(sum(score.WEIGHTS.values()), 1.0)
        self.assertAlmostEqual(sum(score.PART_WEIGHTS.values()), 1.0)

    def test_decision_families_carry_the_largest_share(self):
        decisions = score.WEIGHTS["S5"] + score.WEIGHTS["S8"] + score.WEIGHTS["S9"]
        self.assertGreaterEqual(decisions, 0.40)
        self.assertEqual(max(score.WEIGHTS, key=score.WEIGHTS.get), "S9")


class Answers(unittest.TestCase):
    def test_money_needs_the_cent_and_the_currency(self):
        g = gold("a", "S1", "F", 1234.56, "money", "EUR", {"abs": 0.005})
        self.assertEqual(score.judge(ans("a", 1234.56, "EUR"), g), "right")
        self.assertEqual(score.judge(ans("a", "1234.56", "eur"), g), "right")
        self.assertEqual(score.judge(ans("a", 1234.57, "EUR"), g), "wrong")
        self.assertEqual(score.judge(ans("a", 1234.56, "GBP"), g), "wrong")
        self.assertEqual(score.judge(ans("a", "1.234,56", "EUR"), g), "abstain")

    def test_quantity_tolerance_and_unit(self):
        g = gold("q", "S6", "F", 10.342, "quantity", "bar", {"rel": 0.005})
        self.assertEqual(score.judge(ans("q", 10.3, "bar"), g), "right")
        self.assertEqual(score.judge(ans("q", 10.2, "bar"), g), "wrong")
        self.assertEqual(score.judge(ans("q", 10.342, "psi"), g), "wrong")
        self.assertEqual(score.judge(ans("q", 10.342), g), "right")

    def test_log_axis_chart_tolerance(self):
        g = gold("c", "S3", "N", 1000.0, "money", "GBP", {"logabs": 0.02 * 3})
        self.assertEqual(score.judge(ans("c", 1000.0 * 10**0.05, "GBP"), g), "right")
        self.assertEqual(score.judge(ans("c", 1000.0 * 10**0.07, "GBP"), g), "wrong")
        self.assertEqual(score.judge(ans("c", -5, "GBP"), g), "wrong")

    def test_types(self):
        self.assertEqual(
            score.judge(
                ans("d", "2026-03-31"), gold("d", "S7", "F", "2026-03-31", "date")
            ),
            "right",
        )
        self.assertEqual(
            score.judge(
                ans("d", "31/03/2026"), gold("d", "S7", "F", "2026-03-31", "date")
            ),
            "abstain",
        )
        self.assertEqual(
            score.judge(ans("b", "yes"), gold("b", "S4", "F", True, "boolean")), "right"
        )
        self.assertEqual(
            score.judge(
                ans("i", "cl-26 00417"), gold("i", "S7", "F", "CL-26-00417", "id")
            ),
            "wrong",
        )
        self.assertEqual(
            score.judge(
                ans("i", "cl-26-00417"), gold("i", "S7", "F", "CL-26-00417", "id")
            ),
            "right",
        )
        self.assertEqual(
            score.judge(ans("e", " Defect "), gold("e", "S4", "F", "DEFECT", "enum")),
            "right",
        )
        self.assertEqual(
            score.judge(ans("n", 3.0), gold("n", "S5", "F", 3, "count")), "right"
        )
        self.assertEqual(
            score.judge(ans("n", 3.5), gold("n", "S5", "F", 3, "count")), "wrong"
        )

    def test_unanswerable_pairs(self):
        twin = gold(
            "t",
            "S9",
            "N",
            99.5,
            "percent",
            "%",
            {"abs": 0.05},
            [[{"doc_id": "D", "page": 1, "bbox": BOX}]],
            pair="p1",
        )
        nothing = gold("u", "S9", "N", None, "percent", answerable=False, pair="p1")
        cases = [
            ({"t": ans("t", 99.5), "u": ans("u", None, abstain=True)}, (1, 0)),
            ({"t": ans("t", 12.0), "u": ans("u", None, abstain=True)}, (0, 0)),
            ({"t": ans("t", 99.5), "u": ans("u", 99.5)}, (0, 1)),
            ({}, (0, 0)),
        ]
        for answers, (c, w) in cases:
            raw = score.raw_metrics([twin, nothing], answers, [], None)
            s9 = raw["N"]["slices"]["S9"]
            self.assertEqual((s9["n"], s9["c"], s9["w"]), (1, c, w), answers)


class Evidence(unittest.TestCase):
    G = gold(
        "x",
        "S5",
        "F",
        5.0,
        "count",
        contribs=[
            [
                {"doc_id": "INV", "page": 2, "bbox": BOX},
                {"doc_id": "MAIL", "page": 1, "bbox": [50, 60, 300, 72]},
            ],
            [{"doc_id": "CN", "page": 1, "bbox": [400, 500, 460, 512]}],
        ],
    )

    def test_every_contributor_on_its_own_page_and_box(self):
        ev = [
            {"doc_id": "INV", "page": 2, "bbox": [101, 201, 159, 211]},
            {"doc_id": "CN", "page": 1, "bbox": [400, 500, 460, 512]},
        ]
        p, g = score.evidence_scores(ans("x", 5, evidence=ev), self.G)
        self.assertEqual((p, g), (1.0, 1.0))

    def test_one_contributor_missing_halves_recall(self):
        p, g = score.evidence_scores(
            ans(
                "x",
                5,
                evidence=[{"doc_id": "MAIL", "page": 1, "bbox": [50, 60, 300, 72]}],
            ),
            self.G,
        )
        self.assertAlmostEqual(p, 2 * 1.0 * 0.5 / 1.5)
        self.assertAlmostEqual(g, 0.5)

    def test_a_spray_of_five_boxes_scores_its_hit_rate(self):
        g1 = gold(
            "y",
            "S1",
            "F",
            1.0,
            "count",
            contribs=[[{"doc_id": "A", "page": 1, "bbox": BOX}]],
        )
        ev = [{"doc_id": "A", "page": 1, "bbox": BOX}] + [
            {"doc_id": "A", "page": 1, "bbox": [10 + 40 * k, 700, 40 + 40 * k, 712]}
            for k in range(4)
        ]
        p, g = score.evidence_scores(ans("y", 1, evidence=ev), g1)
        self.assertEqual(p, 1.0)
        self.assertAlmostEqual(g, 0.2)

    def test_six_items_count_as_none_and_a_page_box_misses(self):
        g1 = gold(
            "y",
            "S1",
            "F",
            1.0,
            "count",
            contribs=[[{"doc_id": "A", "page": 1, "bbox": BOX}]],
        )
        six = [{"doc_id": "A", "page": 1, "bbox": BOX}] * 6
        self.assertEqual(
            score.evidence_scores(ans("y", 1, evidence=six), g1), (0.0, 0.0)
        )
        whole = [{"doc_id": "A", "page": 1, "bbox": [0, 0, 595.276, 841.89]}]
        self.assertEqual(
            score.evidence_scores(ans("y", 1, evidence=whole), g1), (1.0, 0.0)
        )
        near = [{"doc_id": "A", "page": 1, "bbox": [95, 190, 175, 222]}]
        self.assertEqual(
            score.evidence_scores(ans("y", 1, evidence=near), g1), (1.0, 1.0)
        )
        self.assertEqual(
            score.evidence_scores(ans("y", None, abstain=True, evidence=near), g1),
            (0.0, 0.0),
        )


TABLE = """<table><thead><tr><th rowspan="2">Region</th><th colspan="2">2026 Q1</th></tr>
<tr><th>Paid</th><th>Incurred</th></tr></thead>
<tbody><tr><td rowspan="2">Yorkshire</td><td>1,200.00</td><td>1,450.00</td></tr>
<tr><td>300.00</td><td>310.00</td></tr><tr><td>Scotland</td><td>75.00</td><td>80.00</td></tr></tbody></table>"""


class Tables(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        with open(os.path.join(self.dir, "t1.html"), "w") as fh:
            fh.write("<p>Page 1 of 2</p>" + TABLE)
        self.grid = score.parse_table(os.path.join(self.dir, "t1.html"))

    def tearDown(self):
        os.remove(os.path.join(self.dir, "t1.html"))
        os.rmdir(self.dir)

    def test_grid_model(self):
        self.assertEqual(self.grid["nrows"], 5)
        self.assertEqual(self.grid["body_rows"], 3)

    def test_checks(self):
        ok = [
            {"type": "cell", "text": "1,450.00"},
            {"type": "colspan", "text": "2026 Q1", "n": 2},
            {"type": "rowspan", "text": "Yorkshire", "n": 2},
            {"type": "rowspan", "text": "Region", "n": 2},
            {"type": "below", "top": "Paid", "bottom": "1,200.00"},
            {"type": "right", "left": "Yorkshire", "right": "300.00"},
            {"type": "below", "top": "2026 Q1", "bottom": "Incurred"},
            {"type": "order", "first": "Yorkshire", "then": "Scotland"},
            {"type": "once", "text": "Paid"},
            {"type": "absent", "text": "page 1 of"},
            {"type": "body_rows", "n": 3},
        ]
        for c in ok:
            self.assertTrue(score.run_check(self.grid, c), c)
        bad = [
            {"type": "right", "left": "Yorkshire", "right": "1,450.00"},
            {"type": "rowspan", "text": "Scotland", "n": 2},
            {"type": "order", "first": "Scotland", "then": "Yorkshire"},
            {"type": "body_rows", "n": 4},
            {"type": "cell", "text": "999"},
            {"type": "absent", "text": "york"},
        ]
        for c in bad:
            self.assertFalse(score.run_check(self.grid, c), c)
        self.assertFalse(score.run_check(None, {"type": "cell", "text": "x"}))

    def test_missing_export_fails_every_check(self):
        checks = [
            {"table": "t2", "half": "F", "type": "cell", "text": "x"},
            {"table": "t1", "half": "F", "type": "cell", "text": "75.00"},
        ]
        raw = score.raw_metrics([], {}, checks, self.dir)
        self.assertAlmostEqual(raw["F"]["T"], 0.5)


def flat_raw(acc, price, p, g, t):
    sl = {
        s: {"n": 10, "c": 0, "w": 0, "acc": acc, "price": price} for s in score.SLICES
    }
    return {"slices": sl, "P": p, "G": g, "T": t, "counts": {}}


def anchors_for(low, top):
    halves = {}
    for h in ("F", "N"):
        halves[h] = {
            k: {"low": low, "oracle": top, "delta": 0.01}
            for k in score.metric_values(flat_raw(0, 0, 0, 0, 0))
        }
    return {"halves": halves, "caps": {"t_sec": 780, "s_bytes_per_page": 98304}}


TIMING_OK = {
    "seconds": {"ingest": 300, "ask1": 60, "ask2": 60, "table": 30},
    "walled": {},
    "index_bytes": 1000,
    "pages": 10,
}


class Scale(unittest.TestCase):
    def test_end_points(self):
        a = anchors_for(0.2, 0.9)
        low = {
            "F": flat_raw(0.2, 0.2, 0.2, 0.2, 0.2),
            "N": flat_raw(0.2, 0.2, 0.2, 0.2, 0.2),
        }
        top = {
            "F": flat_raw(0.9, 0.9, 0.9, 0.9, 0.9),
            "N": flat_raw(0.9, 0.9, 0.9, 0.9, 0.9),
        }
        self.assertEqual(score.reward(low, a, TIMING_OK)[0], 0.0)
        self.assertAlmostEqual(score.reward(top, a, TIMING_OK)[0], 1.0)

    def test_one_half_cannot_make_up_for_the_other(self):
        a = anchors_for(0.0, 1.0)
        one = {"F": flat_raw(1, 1, 1, 1, 1), "N": flat_raw(0, 0, 0, 0, 0)}
        r = score.reward(one, a, TIMING_OK)[0]
        self.assertAlmostEqual(r, math.sqrt(1.05 * 0.05) - 0.05, places=6)
        self.assertLess(r, 0.2)

    def test_time_and_size_scale_but_never_below_half_inside_the_walls(self):
        a = anchors_for(0.0, 1.0)
        top = {"F": flat_raw(1, 1, 1, 1, 1), "N": flat_raw(1, 1, 1, 1, 1)}
        slow = dict(TIMING_OK, seconds={"ingest": 1560})
        self.assertAlmostEqual(score.reward(top, a, slow)[0], 0.5)
        very_slow = dict(TIMING_OK, seconds={"ingest": 7800})
        self.assertAlmostEqual(score.reward(top, a, very_slow)[0], 0.5)
        walled = dict(very_slow, walled={"ingest": True})
        self.assertAlmostEqual(score.reward(top, a, walled)[0], 0.1)
        big = dict(TIMING_OK, index_bytes=2 * 98304 * 10)
        self.assertAlmostEqual(score.reward(top, a, big)[0], 0.5)

    def test_top_floor_ties_the_scale_to_the_expected_answers(self):
        weak = [
            {
                "F": flat_raw(0.6, 0.6, 0.6, 0.6, 0.6),
                "N": flat_raw(0.6, 0.6, 0.6, 0.6, 0.6),
            }
        ]
        strong = [
            {
                "F": flat_raw(0.97, 0.97, 0.97, 0.97, 0.97),
                "N": flat_raw(0.97, 0.97, 0.97, 0.97, 0.97),
            }
        ]
        lows = [
            {
                "F": flat_raw(0.1, 0.0, 0.0, 0.0, 0.1),
                "N": flat_raw(0.1, 0.0, 0.0, 0.0, 0.1),
            }
        ]
        a_weak = anchors_tool.build(lows, weak, "H100", 780, 98304, 0.90)
        self.assertEqual(a_weak["halves"]["F"]["P"]["oracle"], 0.90)
        self.assertTrue(a_weak["reference_below_floor"])
        self.assertLess(score.reward(weak[0], a_weak, TIMING_OK)[0], 0.75)
        a_strong = anchors_tool.build(lows, strong, "H100", 780, 98304, 0.90)
        self.assertEqual(a_strong["reference_below_floor"], {})
        self.assertAlmostEqual(score.reward(strong[0], a_strong, TIMING_OK)[0], 1.0)
        self.assertEqual(score.reward(lows[0], a_strong, TIMING_OK)[0], 0.0)

    def test_blanket_abstention_and_blanket_guessing_score_nothing(self):
        gold_rows, abstain, guess = [], {}, {}
        for k, s in enumerate(score.SLICES):
            for h in ("F", "N"):
                gid = f"{s}{h}{k}"
                if s == "S9":
                    gold_rows.append(
                        gold(
                            gid + "t",
                            s,
                            h,
                            7,
                            "count",
                            contribs=[[{"doc_id": "A", "page": 1, "bbox": BOX}]],
                            pair=gid,
                        )
                    )
                    gold_rows.append(
                        gold(gid + "u", s, h, None, "count", answerable=False, pair=gid)
                    )
                    abstain[gid + "t"] = ans(gid + "t", None, abstain=True)
                    abstain[gid + "u"] = ans(gid + "u", None, abstain=True)
                    guess[gid + "t"] = ans(gid + "t", 8)
                    guess[gid + "u"] = ans(gid + "u", 8)
                else:
                    gold_rows.append(
                        gold(
                            gid,
                            s,
                            h,
                            7,
                            "count",
                            contribs=[[{"doc_id": "A", "page": 1, "bbox": BOX}]],
                        )
                    )
                    abstain[gid] = ans(gid, None, abstain=True)
                    guess[gid] = ans(
                        gid, 8, evidence=[{"doc_id": "A", "page": 1, "bbox": BOX}]
                    )
        for answers in (abstain, guess):
            raw = score.raw_metrics(gold_rows, answers, [], None)
            for h in ("F", "N"):
                for s in score.SLICES:
                    self.assertEqual(raw[h]["slices"][s]["acc"], 0.0)
                    self.assertEqual(raw[h]["slices"][s]["price"], 0.0)


class TextLayerRule(unittest.TestCase):
    def test_new_layouts_never_born_digital(self):
        gen = ROOT / "tests" / "private" / "gen" / "build.py"
        if not gen.exists():
            self.skipTest("the private generator is not staged")
        src = gen.read_text()
        start = src.index("def text_layer_rule(")
        body = src[start : src.index("\ndef ", start + 1)]
        ns: dict = {}
        exec(body, ns)  # noqa: S102
        specs = [
            {"doc_id": "a", "novel": True},
            {"doc_id": "b", "novel": True},
            {"doc_id": "c", "novel": False},
            {"doc_id": "d", "novel": True},
        ]
        modes = {"a": "digital", "b": "scan", "c": "digital", "d": "broken"}
        planned = ns["text_layer_rule"](specs, modes)
        self.assertEqual(
            modes, {"a": "outline", "b": "scan", "c": "digital", "d": "broken"}
        )
        self.assertEqual(planned, {"a": "digital"})


if __name__ == "__main__":
    unittest.main(verbosity=1)
