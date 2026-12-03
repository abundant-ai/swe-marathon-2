"""Local checks that need no Docker, no GPU and no model: the brief, the agent-visible wording, the counting code on
small hand-made cases (hostile outputs included), the scale's end points, the hand-over hooks, and the
generator's rules when its source is staged.

Usage: python3 -I checks/run_checks.py

Every fixture here is written by hand from the rule it exercises (a box that overlaps, a cell that spans two rows),
never taken from a generated archive or from the reference service's output.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


sys.path.insert(0, str(ROOT / "tests"))
score = _load("score", ROOT / "tests" / "score.py")
grade = _load("grade", ROOT / "tests" / "grade.py")
run_service = _load("run_service", ROOT / "tests" / "run_service.py")
anchors_tool = _load("make_anchors", ROOT / "scripts" / "make_anchors.py")
shipped_tool = _load("shipped_manifest", ROOT / "scripts" / "shipped_manifest.py")
spot = _load("spotcheck", ROOT / "environment" / "app" / "tools" / "spotcheck.py")
backup = _load("nightly_backup", ROOT / "environment" / "ops" / "nightly-backup")
collect = _load("arc_collect", ROOT / "environment" / "ops" / "arc-collect")

BANNED = re.compile(
    r"\b(benchmark\w*|evaluat\w*|eval|evals|graded run|test harness|grader|grading|hidden|holdout|"
    r"reward\w*|oracle|probe|verifier)\b",
    re.IGNORECASE,
)
PRIVATE_GEN = ROOT / "tests" / "private" / "gen"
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


def ans(gid, value, unit=None, evidence=None, abstain=False, typ="count"):
    """An answer line; typ is the question's answer_type, which a well-formed line repeats as "type"."""
    return {
        "id": gid,
        "value": value,
        "unit": unit,
        "type": typ,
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
        flat = " ".join(text.split())
        adir = ROOT / "tests" / "private" / "anchors"
        staged = sorted(adir.glob("anchors_*.json")) if adir.is_dir() else []
        if staged:
            for f in staged:
                caps = json.loads(f.read_text())["caps"]
                self.assertIn(f"at most {int(caps['t_sec'] // 60)} minutes", flat, f)
                self.assertIn(
                    f"at most {int(caps['s_bytes_per_page'] // 1024)} KiB per page",
                    flat,
                    f,
                )
        else:
            self.assertEqual(
                grade.CAPS, {"t_sec": 13 * 60, "s_bytes_per_page": 96 * 1024}
            )
            self.assertIn("at most 13 minutes", flat)
            self.assertIn("at most 96 KiB per page", flat)

    def test_stated_conversions_and_output_limits(self):
        flat = " ".join((ROOT / "instruction.md").read_text().split())
        # The definitions, from SI: the pound is 0.45359237 kg, the inch 0.0254 m, the foot 0.3048 m, and
        # standard gravity 9.80665 m/s^2; mechanical horsepower is 550 ft lbf/s.
        lbf = 0.45359237 * 9.80665
        psi_bar = lbf / 0.0254**2 / 1e5
        hp_kw = 550 * 0.3048 * lbf / 1000
        m = re.search(r"1 hp = ([0-9.]+) kW", flat)
        self.assertIsNotNone(m)
        self.assertLess(abs(float(m.group(1)) / hp_kw - 1), 1e-4)
        m = re.search(r"1 psi = ([0-9.]+) bar", flat)
        self.assertIsNotNone(m)
        self.assertLess(abs(float(m.group(1)) / psi_bar - 1), 1e-4)
        self.assertIn(f"under {score.ANSWERS_CAP // 2**20} MiB", flat)
        self.assertIn(f"under {score.LINE_CAP // 2**20} MiB", flat)
        self.assertIn(f"table file under {score.TABLE_CAP // 2**20} MiB", flat)
        self.assertIn("Citations count only for answers that are right", flat)
        pool = PRIVATE_GEN / "pool.py"
        if pool.exists():
            src = pool.read_text()
            g = float(re.search(r"^PSI_BAR = ([0-9.]+)", src, re.MULTILINE).group(1))
            h = float(re.search(r"^HP_KW = ([0-9.]+)", src, re.MULTILINE).group(1))
            self.assertLess(abs(g / psi_bar - 1), 1e-8)
            self.assertLess(abs(h / hp_kw - 1), 1e-8)

    def test_new_layout_share_matches_the_generator(self):
        flat = " ".join((ROOT / "instruction.md").read_text().split())
        self.assertIn("three in five of next quarter's pages", flat)
        plan = PRIVATE_GEN / "plan.py"
        if not plan.exists():
            self.skipTest("the private generator is not staged")
        src = plan.read_text()
        self.assertRegex(src, r'NOVEL_SHARE = \{"dev": 0\.0, "b": 0\.6\}')
        for f in ("build.py", "checks.py"):
            self.assertIn("NOVEL_SHARE[kind]", (PRIVATE_GEN / f).read_text(), f)


class Images(unittest.TestCase):
    def test_both_images_share_their_inputs(self):
        for f in (
            "requirements.lock",
            "gen-requirements.lock",
            "fetch_models.py",
            "models-README",
        ):
            a = (ROOT / "environment" / "build" / f).read_bytes()
            b = (ROOT / "tests" / "build" / f).read_bytes()
            self.assertEqual(a, b, f)
        a = (ROOT / "environment" / "Dockerfile").read_text()
        b = (ROOT / "tests" / "Dockerfile").read_text()
        base = re.compile(r"python:3\.12-slim-bookworm@sha256:[0-9a-f]{64}")
        self.assertEqual(base.findall(a)[:1], base.findall(b)[:1])
        self.assertTrue(base.findall(a))

    def test_today_is_drawn_in_a_stage_of_its_own(self):
        text = (ROOT / "environment" / "Dockerfile").read_text()
        stages = re.split(r"(?m)^FROM ", text)
        self.assertEqual(len(stages), 3)
        today, server = stages[1], stages[2]
        self.assertTrue(today.startswith("${PY_IMAGE} AS today"))
        self.assertIn("--kind dev", today)
        self.assertIn("stage_today.py /opt/build/dev /opt/today", today)
        self.assertNotIn("seed-b", text)
        self.assertNotIn("draw/", server)
        froms = re.findall(r"COPY --from=(\S+) (\S+)", server)
        self.assertEqual(froms, [("today", "/opt/today/")])
        ignored = (ROOT / ".gitignore").read_text().split()
        self.assertIn("environment/draw/", ignored)
        draw = ROOT / "environment" / "draw"
        if draw.is_dir():
            names = {p.name for p in draw.rglob("*")}
            self.assertNotIn("seed-b.txt", names)
            seed_b = ROOT / "tests" / "private" / "seed-b.txt"
            if seed_b.exists():
                want = seed_b.read_bytes().strip()
                for p in draw.rglob("*"):
                    if p.is_file() and p.stat().st_size < 4096:
                        self.assertNotEqual(p.read_bytes().strip(), want, p)

    def test_today_is_laid_out_from_a_passing_draw_only(self):
        tool = ROOT / "environment" / "build" / "stage_today.py"
        with tempfile.TemporaryDirectory() as tmp:
            drawn = Path(tmp) / "dev"
            (drawn / "archive").mkdir(parents=True)
            (drawn / "archive" / "D1.pdf").write_bytes(b"%PDF-1.4\n")
            (drawn / "questions.jsonl").write_text('{"id": "q1"}\n')
            (drawn / "tables.jsonl").write_text('{"id": "t1"}\n')
            (drawn / "answers.jsonl").write_text(
                '{"id": "q1", "slice": "S3", "value": 1}\n\n'
            )
            (drawn / "ledger.jsonl").write_text("{}\n")
            (drawn / "checks.json").write_text('{"all_pass": false}')

            def run(dest):
                return subprocess.run(
                    [sys.executable, "-I", str(tool), str(drawn), str(dest)],
                    capture_output=True,
                    text=True,
                    check=False,
                )

            self.assertNotEqual(run(Path(tmp) / "a").returncode, 0)
            self.assertFalse((Path(tmp) / "a").exists())
            (drawn / "checks.json").write_text('{"all_pass": true}')
            (drawn / "NOT_FINAL").write_text("x")
            self.assertNotEqual(run(Path(tmp) / "b").returncode, 0)
            (drawn / "NOT_FINAL").unlink()
            dest = Path(tmp) / "c"
            r = run(dest)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(
                sorted(p.relative_to(dest).as_posix() for p in dest.rglob("*")),
                [
                    "answers.jsonl",
                    "archive",
                    "archive/D1.pdf",
                    "questions.jsonl",
                    "tables.jsonl",
                ],
            )
            rows = [
                json.loads(x) for x in (dest / "answers.jsonl").read_text().splitlines()
            ]
            self.assertEqual(rows, [{"family": "S3", "id": "q1", "value": 1}])

    def test_every_hashed_requirement(self):
        for f in (
            "environment/build/requirements.lock",
            "environment/build/gen-requirements.lock",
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

    def test_unused_libraries_are_not_shipped(self):
        gone = (
            "opencv-python-headless",
            "pdfplumber",
            "pdfminer-six",
            "cryptography",
            "cffi",
            "pycparser",
        )
        lock = (ROOT / "environment" / "build" / "requirements.lock").read_text()
        reqs = (ROOT / "environment" / "app" / "requirements.txt").read_text()
        for name in gone:
            self.assertNotRegex(lock, rf"(?m)^{re.escape(name)}==", name)
            self.assertNotIn(f"{name}==", reqs, name)
        for name in ("scikit-learn", "sentence-transformers", "scipy"):
            self.assertRegex(lock, rf"(?m)^{re.escape(name)}==", name)

    def test_shipped_service_list_is_current(self):
        want = shipped_tool.render(shipped_tool.manifest())
        self.assertEqual((ROOT / "tests" / "shipped_app.json").read_text(), want)
        files = json.loads(want)["files"]
        self.assertIn("bin/archive", files)
        self.assertIn("tools/spotcheck.py", files)
        seen = {
            k: v
            for k, v in grade.tree_digest(str(ROOT / "environment" / "app")).items()
            if not shipped_tool.SKIP_PARTS.intersection(Path(k).parts)
        }
        self.assertEqual(seen, files)

    def test_the_checking_image_proves_its_tools(self):
        text = (ROOT / "tests" / "Dockerfile").read_text()
        self.assertIn("/usr/sbin/runuser --version", text)
        self.assertIn("test -x /usr/bin/ipcrm", text)
        self.assertIn("shipped_app.json", text)
        self.assertIn("chmod -R go-rwx /srv", text)
        self.assertEqual(run_service.RUNUSER, "/usr/sbin/runuser")
        sh = (ROOT / "tests" / "test.sh").read_text()
        self.assertIn("cd /tests", sh)
        self.assertIn("/usr/sbin/runuser -u svc", sh)
        self.assertNotRegex(sh, r"python3 (?!-I)")
        toml = (ROOT / "task.toml").read_text()
        self.assertIn('workdir = "/tests"', toml)
        self.assertNotIn('command = "true"', toml)
        # The runner wants both set-up hooks or neither; the first prepares the root-only backup folder.
        self.assertIn(
            '[[agent.setup_begin]]\ncommand = "/usr/local/sbin/nightly-backup"\n', toml
        )
        self.assertIn("[[agent.setup_complete]]", toml)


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

    def test_spotcheck_counts_exactly_as_the_scorer(self):
        names = dict(zip(score.SLICES, spot.FAMILY_WEIGHTS))
        box2 = [300.0, 400.0, 340.0, 410.0]
        rows = [
            gold(
                "m1",
                "S1",
                "F",
                10.5,
                "money",
                "GBP",
                {"abs": 0.005},
                [[{"doc_id": "A", "page": 1, "bbox": BOX}]],
            ),
            gold(
                "m2",
                "S1",
                "F",
                -3.0,
                "money",
                "GBP",
                {"abs": 0.005},
                [[{"doc_id": "A", "page": 2, "bbox": BOX}]],
            ),
            gold(
                "q1",
                "S6",
                "F",
                7.457,
                "quantity",
                "kW",
                {"rel": 0.001},
                [[{"doc_id": "B", "page": 1, "bbox": box2}]],
            ),
            gold(
                "d1",
                "S7",
                "F",
                "2026-01-31",
                "date",
                None,
                None,
                [[{"doc_id": "C", "page": 1, "bbox": BOX}]],
            ),
            gold(
                "t9",
                "S9",
                "F",
                4,
                "count",
                None,
                None,
                [[{"doc_id": "D", "page": 1, "bbox": BOX}]],
                pair="p",
            ),
            gold("u9", "S9", "F", None, "count", answerable=False, pair="p"),
        ]
        answers = {
            "m1": ans(
                "m1",
                10.5,
                "GBP",
                [{"doc_id": "A", "page": 1, "bbox": BOX}],
                typ="money",
            ),
            "m2": ans(
                "m2", 3.0, "GBP", [{"doc_id": "A", "page": 2, "bbox": BOX}], typ="money"
            ),
            "q1": ans(
                "q1",
                "7.45",
                "kw",
                [
                    {"doc_id": "B", "page": 1, "bbox": box2},
                    {"doc_id": "B", "page": 2, "bbox": BOX},
                ],
                typ="quantity",
            ),
            "d1": ans(
                "d1",
                "2026-01-31",
                None,
                [{"doc_id": "C", "page": 1, "bbox": [0, 0, 10, 10]}],
                typ="date",
            ),
            "t9": ans("t9", 4, None, [{"doc_id": "D", "page": 1, "bbox": BOX}]),
            "u9": ans("u9", None, abstain=True),
        }
        raw = score.raw_metrics(rows, answers, [], None)["F"]
        ref = [
            dict(
                r,
                family=names[r["slice"]],
                tol=r["tol"],
            )
            for r in rows
        ]
        got = spot.count(ref, answers, [], tempfile.gettempdir())
        for s in score.SLICES:
            fam = got["families"][names[s]]
            sl = raw["slices"][s]
            self.assertEqual(
                (fam["questions"], fam["right"], fam["wrong"]),
                (sl["n"], sl["c"], sl["w"]),
                s,
            )
        self.assertAlmostEqual(got["pages"], raw["P"])
        self.assertAlmostEqual(got["boxes"], raw["G"])
        for r in rows:
            self.assertEqual(
                spot.classify(answers.get(r["id"]), r),
                score.judge(answers.get(r["id"]), r),
                r["id"],
            )


class Answers(unittest.TestCase):
    def test_money_needs_the_cent_and_the_currency(self):
        g = gold("a", "S1", "F", 1234.56, "money", "EUR", {"abs": 0.005})
        m = "money"
        self.assertEqual(score.judge(ans("a", 1234.56, "EUR", typ=m), g), "right")
        self.assertEqual(score.judge(ans("a", "1234.56", "eur", typ=m), g), "right")
        self.assertEqual(score.judge(ans("a", 1234.57, "EUR", typ=m), g), "wrong")
        self.assertEqual(score.judge(ans("a", 1234.56, "GBP", typ=m), g), "wrong")
        self.assertEqual(score.judge(ans("a", "1.234,56", "EUR", typ=m), g), "abstain")

    def test_quantity_tolerance_and_unit(self):
        g = gold("q", "S6", "F", 10.342, "quantity", "bar", {"rel": 0.005})
        q = "quantity"
        self.assertEqual(score.judge(ans("q", 10.3, "bar", typ=q), g), "right")
        self.assertEqual(score.judge(ans("q", 10.2, "bar", typ=q), g), "wrong")
        self.assertEqual(score.judge(ans("q", 10.342, "psi", typ=q), g), "wrong")
        # a quantity without its unit is not a well-formed answer
        self.assertEqual(score.judge(ans("q", 10.342, typ=q), g), "abstain")

    def test_log_axis_chart_tolerance(self):
        g = gold("c", "S3", "N", 1000.0, "money", "GBP", {"logabs": 0.02 * 3})
        m = "money"
        for judge in (score.judge, spot.classify):
            self.assertEqual(
                judge(ans("c", 1000.0 * 10**0.05, "GBP", typ=m), g), "right"
            )
            self.assertEqual(
                judge(ans("c", 1000.0 * 10**0.07, "GBP", typ=m), g), "wrong"
            )
            self.assertEqual(judge(ans("c", -5, "GBP", typ=m), g), "wrong")

    def test_types(self):
        self.assertEqual(
            score.judge(
                ans("d", "2026-03-31", typ="date"),
                gold("d", "S7", "F", "2026-03-31", "date"),
            ),
            "right",
        )
        self.assertEqual(
            score.judge(
                ans("d", "31/03/2026", typ="date"),
                gold("d", "S7", "F", "2026-03-31", "date"),
            ),
            "abstain",
        )
        self.assertEqual(
            score.judge(
                ans("b", "yes", typ="boolean"), gold("b", "S4", "F", True, "boolean")
            ),
            "right",
        )
        self.assertEqual(
            score.judge(
                ans("i", "cl-26 00417", typ="id"),
                gold("i", "S7", "F", "CL-26-00417", "id"),
            ),
            "wrong",
        )
        self.assertEqual(
            score.judge(
                ans("i", "cl-26-00417", typ="id"),
                gold("i", "S7", "F", "CL-26-00417", "id"),
            ),
            "right",
        )
        self.assertEqual(
            score.judge(
                ans("e", " Defect ", typ="enum"), gold("e", "S4", "F", "DEFECT", "enum")
            ),
            "right",
        )
        n = gold("n", "S5", "F", 3, "count")
        self.assertEqual(score.judge(ans("n", 3), n), "right")
        self.assertEqual(score.judge(ans("n", 4), n), "wrong")
        # counts are JSON integers: 3.0, "3" and true are not well-formed counts
        self.assertEqual(score.judge(ans("n", 3.0), n), "abstain")
        self.assertEqual(score.judge(ans("n", "3"), n), "abstain")
        self.assertEqual(score.judge(ans("n", True), n), "abstain")

    def test_a_line_states_its_type_and_abstain(self):
        g = gold("a", "S1", "F", 12.5, "money", "GBP", {"abs": 0.005})
        good = ans("a", 12.5, "GBP", typ="money")
        self.assertEqual(score.judge(good, g), "right")
        for broken in (
            dict(good, type="quantity"),
            {k: v for k, v in good.items() if k != "type"},
            {k: v for k, v in good.items() if k != "abstain"},
            dict(good, abstain=None),
            dict(good, abstain="false"),
        ):
            self.assertEqual(score.judge(broken, g), "abstain", broken)
            self.assertEqual(spot.classify(broken, g), "abstain", broken)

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
        pc = "percent"
        cases = [
            ({"t": ans("t", 99.5, typ=pc), "u": ans("u", None, abstain=True)}, (1, 0)),
            ({"t": ans("t", 12.0, typ=pc), "u": ans("u", None, abstain=True)}, (0, 0)),
            ({"t": ans("t", 99.5, typ=pc), "u": ans("u", 99.5, typ=pc)}, (0, 1)),
            # a missing or unreadable line for the question with nothing on file earns nothing
            ({"t": ans("t", 99.5, typ=pc)}, (0, 0)),
            ({"t": ans("t", 99.5, typ=pc), "u": ["not", "a", "line"]}, (0, 0)),
            ({}, (0, 0)),
        ]
        for answers, (c, w) in cases:
            raw = score.raw_metrics([twin, nothing], answers, [], None)
            s9 = raw["N"]["slices"]["S9"]
            self.assertEqual((s9["n"], s9["c"], s9["w"]), (1, c, w), answers)

    def test_huge_numbers_never_crash_the_count(self):
        g = gold("a", "S1", "F", 12.0, "money", "GBP", {"abs": 0.005})
        self.assertEqual(
            score.judge(ans("a", 10**400, "GBP", typ="money"), g), "abstain"
        )
        self.assertEqual(
            score.judge(ans("a", "1e999", "GBP", typ="money"), g), "abstain"
        )
        self.assertIsNone(score._box([10**400, 0, 1, 1]))
        g1 = gold(
            "y",
            "S1",
            "F",
            1.0,
            "count",
            contribs=[[{"doc_id": "A", "page": 1, "bbox": BOX}]],
        )
        ev = [{"doc_id": "A", "page": 1, "bbox": [10**400, 0, 10**401, 1]}]
        self.assertEqual(
            score.evidence_scores(ans("y", 1, evidence=ev), g1), (1.0, 0.0)
        )


class HostileOutputs(unittest.TestCase):
    """Output files are written by the service user, who controls their type and contents."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.secret = os.path.join(self.dir, "secret.jsonl")
        with open(self.secret, "w") as fh:
            fh.write(
                json.dumps(
                    {"id": "a", "value": 12.0, "unit": "GBP", "answer_type": "money"}
                )
                + "\n"
            )

    def tearDown(self):
        shutil.rmtree(self.dir)

    def _answers(self, name):
        return score.load_answers([os.path.join(self.dir, name)])

    def test_a_link_to_another_file_is_not_followed(self):
        os.symlink(self.secret, os.path.join(self.dir, "answers.jsonl"))
        self.assertEqual(self._answers("answers.jsonl"), {})
        os.symlink(self.secret, os.path.join(self.dir, "t1.html"))
        self.assertIsNone(score.parse_table(os.path.join(self.dir, "t1.html")))

    def test_a_pipe_is_not_waited_on(self):
        os.mkfifo(os.path.join(self.dir, "answers.jsonl"))
        os.mkfifo(os.path.join(self.dir, "t1.html"))
        t0 = time.monotonic()
        self.assertEqual(self._answers("answers.jsonl"), {})
        self.assertIsNone(score.parse_table(os.path.join(self.dir, "t1.html")))
        self.assertLess(time.monotonic() - t0, 2.0)

    def test_long_lines_deep_nesting_and_huge_files(self):
        p = os.path.join(self.dir, "answers.jsonl")
        with open(p, "w") as fh:
            fh.write("[" * 200_000 + "\n")
            fh.write(
                json.dumps({"id": "big", "value": "x" * (score.LINE_CAP + 10)}) + "\n"
            )
            fh.write(json.dumps({"id": "ok", "value": 1}) + "\n")
        self.assertEqual(sorted(self._answers("answers.jsonl")), ["ok"])
        with open(p, "wb") as fh:
            fh.truncate(score.ANSWERS_CAP + 1)
        self.assertEqual(self._answers("answers.jsonl"), {})

    def test_a_table_too_large_to_expand_fails_its_checks(self):
        p = os.path.join(self.dir, "t1.html")
        with open(p, "w") as fh:
            fh.write(
                '<table><tr><td rowspan="65534" colspan="1000">x</td></tr>'
                + "<tr><td>y</td></tr>" * 2000
                + "</table>"
            )
        self.assertIsNone(score.parse_table(p))
        with open(p, "w") as fh:
            fh.write(
                "<table>" + "<tr><td>y</td></tr>" * (score.CELL_CAP + 1) + "</table>"
            )
        self.assertIsNone(score.parse_table(p))


class Handover(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_links_and_pipes_are_stripped_from_outputs(self):
        os.makedirs(os.path.join(self.dir, "sub"))
        with open(os.path.join(self.dir, "answers.jsonl"), "w") as fh:
            fh.write("{}\n")
        os.symlink("/etc/hosts", os.path.join(self.dir, "link.jsonl"))
        os.symlink("/etc", os.path.join(self.dir, "dirlink"))
        os.mkfifo(os.path.join(self.dir, "sub", "pipe"))
        self.assertEqual(run_service.strip_specials(self.dir), 3)
        left = sorted(
            os.path.relpath(os.path.join(d, n), self.dir)
            for d, ds, fs in os.walk(self.dir)
            for n in ds + fs
        )
        self.assertEqual(left, ["answers.jsonl", "sub"])

    def test_an_oversize_tree_is_emptied_and_marked(self):
        root = os.path.join(self.dir, "app")
        os.makedirs(os.path.join(root, "pkg"))
        with open(os.path.join(root, "pkg", "big.bin"), "wb") as fh:
            fh.truncate(4096)
        with open(os.path.join(root, "small.py"), "w") as fh:
            fh.write("x = 1\n")
        old = collect.FILE_CAP
        collect.FILE_CAP = 1024
        try:
            man = collect.prepare(root)
        finally:
            collect.FILE_CAP = old
        self.assertEqual(man["files"], {})
        self.assertEqual(man["oversize"]["largest_file"], 4096)
        self.assertEqual(os.listdir(root), [])
        with self.assertRaises(grade.Zero):
            mp = os.path.join(self.dir, "final.json")
            with open(mp, "w") as fh:
                json.dump(man, fh)
            grade.check_delivery(root, mp)

    def test_a_kept_copy_never_follows_a_link_or_passes_the_cap(self):
        src = os.path.join(self.dir, "a.txt")
        with open(src, "wb") as fh:
            fh.write(b"x" * 2048)
        os.symlink(src, os.path.join(self.dir, "l.txt"))
        with self.assertRaises(OSError):
            backup.capped_copy(
                os.path.join(self.dir, "l.txt"), os.path.join(self.dir, "c1")
            )
        old = backup.FILE_CAP
        backup.FILE_CAP = 1024
        try:
            with self.assertRaises(backup.Oversize):
                backup.capped_copy(src, os.path.join(self.dir, "c2"))
        finally:
            backup.FILE_CAP = old
        backup.capped_copy(src, os.path.join(self.dir, "c3"))
        with open(os.path.join(self.dir, "c3"), "rb") as fh:
            self.assertEqual(len(fh.read()), 2048)

    def test_a_short_delivery_counts_zero_and_a_missing_manifest_is_lost(self):
        root = os.path.join(self.dir, "app")
        os.makedirs(root)
        with open(os.path.join(root, "a.py"), "w") as fh:
            fh.write("print(1)\n")
        man = {
            "files": {
                "a.py": {"size": 9, "mode": 0o644},
                "b.py": {"size": 3, "mode": 0o644},
            }
        }
        mp = os.path.join(self.dir, "m.json")
        with open(mp, "w") as fh:
            json.dump(man, fh)
        with self.assertRaises(grade.Zero):
            grade.check_delivery(root, mp)
        with self.assertRaises(grade.Lost):
            grade.check_delivery(root, os.path.join(self.dir, "none.json"))

    def test_metrics_are_flat_numbers(self):
        detail = {
            "gpu": "NVIDIA H100 80GB HBM3",
            "anchor_measurement": True,
            "final": {
                "R": 0.0,
                "R_formula": 0.12,
                "unchanged": True,
                "zero": "the service is exactly as shipped",
                "next": {
                    "S_raw": {"F": 0.2, "N": 0.05},
                    "B": 1.0,
                    "budget": {"t_sec": 400.0, "bytes_per_page": 9000.0},
                },
            },
            "copies": {"t1": {"R": 0.0}, "t2": {"skipped": "x"}},
        }
        m = grade.flat_metrics(detail)
        self.assertTrue(all(isinstance(v, float) for v in m.values()))
        self.assertEqual(m["reward"], 0.0)
        self.assertEqual(m["unchanged_service"], 1.0)
        self.assertEqual(m["R_formula"], 0.12)
        self.assertEqual(m["S_F"], 0.2)
        self.assertEqual(m["R_t1"], 0.0)
        self.assertNotIn("R_t2", m)
        self.assertEqual(
            grade.flat_metrics({"lost": "x"}),
            {
                "lost": 1.0,
                "unchanged_service": 0.0,
                "zero": 0.0,
                "anchor_measurement": 0.0,
            },
        )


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

    def test_citations_count_only_for_right_answers(self):
        g1 = gold(
            "y",
            "S1",
            "F",
            1.0,
            "count",
            contribs=[[{"doc_id": "A", "page": 1, "bbox": BOX}]],
        )
        ev = [{"doc_id": "A", "page": 1, "bbox": BOX}]
        right = score.raw_metrics([g1], {"y": ans("y", 1, evidence=ev)}, [], None)["F"]
        wrong = score.raw_metrics([g1], {"y": ans("y", 2, evidence=ev)}, [], None)["F"]
        self.assertEqual((right["P"], right["G"]), (1.0, 1.0))
        self.assertEqual((wrong["P"], wrong["G"]), (0.0, 0.0))
        ref = [dict(g1, family="table cell")]
        self.assertEqual(
            spot.count(ref, {"y": ans("y", 2, evidence=ev)}, [], tempfile.gettempdir())[
                "pages"
            ],
            0.0,
        )
        self.assertEqual(
            spot.count(ref, {"y": ans("y", 1, evidence=ev)}, [], tempfile.gettempdir())[
                "pages"
            ],
            1.0,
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
    return {
        "slices": sl,
        "P": p,
        "G": g,
        "T": t,
        "counts": {"queries": 10, "checks": 10},
    }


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
        self.assertIn(["P", 0.6], a_weak["reference_below_floor"]["F"])
        self.assertIn(["A:S9:acc", 0.6], a_weak["reference_below_floor"]["N"])
        a_strong = anchors_tool.build(lows, strong, "H100", 780, 98304, 0.90)
        self.assertEqual(a_strong["reference_below_floor"], {})
        self.assertAlmostEqual(score.reward(strong[0], a_strong, TIMING_OK)[0], 1.0)
        self.assertEqual(score.reward(lows[0], a_strong, TIMING_OK)[0], 0.0)
        # Two identical runs of the unchanged service still leave a dead zone of 0.03 above it.
        self.assertEqual(
            a_strong["halves"]["F"]["P"]["delta"], anchors_tool.DELTA_FLOOR
        )
        nudged = {h: flat_raw(0.12, 0.02, 0.02, 0.02, 0.12) for h in ("F", "N")}
        self.assertEqual(score.reward(nudged, a_strong, TIMING_OK)[0], 0.0)

    def test_limits_come_from_the_reference_runs(self):
        tops = [
            {
                "timing": {
                    "seconds": {"ingest": 300, "ask1": 40, "ask2": 41, "table": 20},
                    "index_bytes": 51200 * 500,
                    "pages": 500,
                }
            },
            {
                "timing": {
                    "seconds": {"ingest": 280, "ask1": 40, "ask2": 40, "table": 20},
                    "index_bytes": 40000 * 500,
                    "pages": 500,
                }
            },
        ]
        self.assertEqual(anchors_tool.measured_caps(tops, 2.0), (840, 102400))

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
