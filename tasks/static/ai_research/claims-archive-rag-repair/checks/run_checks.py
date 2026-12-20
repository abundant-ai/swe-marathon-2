"""Local checks that need no Docker, no GPU and no model: the brief, the agent-visible wording, the counting code on
small hand-made cases (hostile outputs included), the scale's end points, the hand-over hooks, and the
generator's rules when its source is staged.

Usage: python3 -I checks/run_checks.py

Every fixture here is written by hand from the rule it exercises (a box that overlaps, a cell that spans two rows),
never taken from a generated archive or from the reference service's output.
"""

from __future__ import annotations

import contextlib
import importlib.machinery
import importlib.util
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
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
package_tool = _load("package", ROOT / "scripts" / "package.py")
prepare = _load("prepare_next", ROOT / "tests" / "prepare_next.py")
today_tool = _load("stage_today", ROOT / "environment" / "build" / "stage_today.py")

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
        # The limits are the brief's own, in measurement builds and in the end points alike.
        self.assertEqual(grade.CAPS, anchors_tool.STATED_CAPS)
        self.assertIn(f"at most {grade.CAPS['t_sec'] // 60} minutes", flat)
        self.assertIn(
            f"at most {grade.CAPS['s_bytes_per_page'] // 1024} KiB per page", flat
        )
        adir = ROOT / "tests" / "private" / "anchors"
        for f in sorted(adir.glob("anchors_*.json")) if adir.is_dir() else []:
            self.assertEqual(json.loads(f.read_text())["caps"], grade.CAPS, f)
        self.assertIn(
            "The index, the outputs and whatever the service writes in /tmp together"
            f" must stay under {run_service.DISK_CAP // 2**30} GiB",
            flat,
        )

    def test_stated_counts_match_the_draw(self):
        flat = " ".join((ROOT / "instruction.md").read_text().split())
        self.assertIn("60 questions with the answers our auditors", flat)
        self.assertIn("12 table export requests", flat)
        self.assertIn("340 questions in two batches and 40 table requests", flat)
        self.assertEqual(today_tool.SHARE, 0.5)
        draw = PRIVATE_GEN / "draw.py"
        if not draw.exists():
            self.skipTest("the private generator is not staged")
        src = draw.read_text()
        counts = {}
        for kind in ("dev", "b"):
            m = re.search(r'"' + kind + r'": (\{"S1": [^}]*\})', src)
            counts[kind] = json.loads(m.group(1))
        self.assertEqual(sum(counts["b"].values()) + counts["b"]["S9"], 340)
        dev = {k: v * (2 if k == "S9" else 1) for k, v in counts["dev"].items()}
        self.assertEqual(sum(round(v * today_tool.SHARE) for v in dev.values()), 60)
        plan = (PRIVATE_GEN / "plan.py").read_text()
        self.assertRegex(plan, r'"dev": \{"pages": 600, [^}]*"tables": 24\}')
        self.assertRegex(plan, r'"b": \{"pages": 500, [^}]*"tables": 40\}')
        # every family has at least ten questions (ten pairs) in each half, so one miss stays above the floor
        for k, v in counts["b"].items():
            self.assertGreaterEqual(v // 2, 10, k)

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
            # the expected answers convert with exactly the factors the brief states
            self.assertEqual(f"1 psi = {g} bar" in flat, True)
            self.assertEqual(f"1 hp = {h} kW" in flat, True)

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
        self.assertEqual(len(stages), 4)
        ocr, today, server = stages[1], stages[2], stages[3]
        self.assertTrue(ocr.startswith("${PY_IMAGE} AS tessdata"))
        self.assertIn("fetch_models.py /opt/ocr --tessdata-only", ocr)
        self.assertTrue(today.startswith("${PY_IMAGE} AS today"))
        self.assertIn("--kind dev", today)
        self.assertIn("--ocr-gate /opt/tessdata", today)
        self.assertIn("stage_today.py /opt/build/dev /opt/today", today)
        self.assertNotIn("score", today)
        self.assertNotIn("seed-b", text)
        self.assertNotIn("draw/", server)
        self.assertNotIn("procps", text)
        self.assertEqual(
            re.findall(r"COPY --from=(\S+) (\S+)", today),
            [("tessdata", "/opt/ocr/tessdata/")],
        )
        self.assertEqual(
            re.findall(r"COPY --from=(\S+) (\S+)", server), [("today", "/opt/today/")]
        )
        for d in backup.DRAW_STAGE:
            self.assertIn(d, server)
        ignored = (ROOT / ".gitignore").read_text().split()
        self.assertIn("environment/draw/", ignored)
        draw = ROOT / "environment" / "draw"
        if draw.is_dir():
            names = {p.name for p in draw.rglob("*")}
            for leak in ("seed-b.txt", "novel", "score.py", "scorer"):
                self.assertNotIn(leak, names)
            seed_b = ROOT / "tests" / "private" / "seed-b.txt"
            if seed_b.exists():
                want = seed_b.read_bytes().strip()
                for p in draw.rglob("*"):
                    if p.is_file() and p.stat().st_size < 4096:
                        self.assertNotEqual(p.read_bytes().strip(), want, p)
        checking = (ROOT / "tests" / "Dockerfile").read_text()
        nxt = re.split(r"(?m)^FROM ", checking)[2]
        self.assertTrue(nxt.startswith("${PY_IMAGE} AS next"))
        self.assertIn("--ocr-gate /opt/tessdata", nxt)
        self.assertIn("chmod 0700 /srv/next/requests", checking)

    def test_today_is_laid_out_from_a_passing_draw_only(self):
        tool = ROOT / "environment" / "build" / "stage_today.py"
        with tempfile.TemporaryDirectory() as tmp:
            drawn = Path(tmp) / "dev"
            (drawn / "archive").mkdir(parents=True)
            (drawn / "archive" / "D1.pdf").write_bytes(b"%PDF-1.4\n")
            qs = [f"q{k}" for k in range(4)] + ["p1t", "p1u", "p2t", "p2u"]
            (drawn / "questions.jsonl").write_text(
                "".join(json.dumps({"id": q}) + "\n" for q in qs)
            )
            (drawn / "tables.jsonl").write_text(
                '{"id": "t1", "checks": []}\n{"id": "t2", "checks": []}\n'
            )
            rows = [{"id": f"q{k}", "slice": "chart", "value": k} for k in range(4)]
            for p in ("p1", "p2"):
                rows.append({"id": p + "t", "slice": "no answer on file", "pair": p})
                rows.append({"id": p + "u", "slice": "no answer on file", "pair": p})
            (drawn / "answers.jsonl").write_text(
                "".join(json.dumps(r) + "\n" for r in rows) + "\n"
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
            kept = [
                json.loads(x) for x in (dest / "answers.jsonl").read_text().splitlines()
            ]
            fams = {}
            for k in kept:
                fams.setdefault(k["family"], []).append(k["id"])
                self.assertNotIn("slice", k)
            # half of each family, a pair whole or not at all
            self.assertEqual(len(fams["chart"]), 2)
            self.assertEqual(len(fams["no answer on file"]), 2)
            self.assertEqual(len({i[:2] for i in fams["no answer on file"]}), 1)
            ids = {k["id"] for k in kept}
            got_q = [
                json.loads(x)["id"]
                for x in (dest / "questions.jsonl").read_text().splitlines()
            ]
            self.assertEqual(set(got_q), ids)
            self.assertEqual(len((dest / "tables.jsonl").read_text().splitlines()), 1)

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
        self.assertIn("test -x /usr/bin/unshare", text)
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

    def test_the_explanations_claim_the_reference_reading_only_with_end_points(self):
        """How well the reference reads is a fact of the installed end points; without them the text says nothing
        about it."""
        anchored = bool(
            sorted((ROOT / "tests" / "private" / "anchors").glob("anchors_*.json"))
        )
        toml = (ROOT / "task.toml").read_text()
        if not anchored:
            self.assertNotRegex(toml, r"nine-tenths|\b0\.90?\b|\b90 ?%|ninety")


FAMILY = {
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


class Weights(unittest.TestCase):
    def test_the_spotcheck_shows_no_weights(self):
        self.assertFalse(hasattr(spot, "FAMILY_WEIGHTS"))
        self.assertFalse(hasattr(spot, "PART_WEIGHTS"))
        text = (ROOT / "environment" / "app" / "tools" / "spotcheck.py").read_text()
        self.assertNotRegex(text, r"\b0\.(1[012]|18|0[68]|50|15|25)\b")
        self.assertAlmostEqual(sum(score.WEIGHTS.values()), 1.0)
        self.assertAlmostEqual(sum(score.PART_WEIGHTS.values()), 1.0)
        self.assertEqual(spot.NO_ANSWER, FAMILY["S9"])

    def test_decision_families_carry_the_largest_share(self):
        decisions = score.WEIGHTS["S5"] + score.WEIGHTS["S8"] + score.WEIGHTS["S9"]
        self.assertGreaterEqual(decisions, 0.40)
        self.assertEqual(max(score.WEIGHTS, key=score.WEIGHTS.get), "S9")

    def test_halves_weigh_as_the_brief_says(self):
        self.assertEqual(score.HALF_WEIGHTS, {"F": 0.4, "N": 0.6})
        flat = " ".join((ROOT / "instruction.md").read_text().split())
        self.assertIn("the new layouts matter more to us", flat)
        # the brief states requirements, not the weights
        self.assertNotIn("three to two", flat)
        self.assertNotIn("Half of the credit", flat)
        plan = PRIVATE_GEN / "plan.py"
        if plan.exists():
            self.assertIn('"b": 0.6}', plan.read_text())

    def test_spotcheck_accepts_exactly_as_the_scorer(self):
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
        ref = [dict(r, family=FAMILY[r["slice"]]) for r in rows]
        got = spot.report(ref, answers, [], tempfile.gettempdir())
        by_id = {q["id"]: q for q in got["questions"]}
        for r in rows:
            want = score.judge(answers.get(r["id"]), r)
            self.assertEqual(spot.judge(answers.get(r["id"]), r), want, r["id"])
            self.assertEqual(
                by_id[r["id"]]["outcome"], "abstain" if want == "abstain" else want
            )
        for s in score.SLICES:
            if s == "S9":
                continue
            fam = got["families"].get(FAMILY[s])
            sl = raw["slices"][s]
            if not sl["n"]:
                self.assertIsNone(fam)
                continue
            self.assertEqual(
                (fam["questions"], fam["right"], fam["wrong"]),
                (sl["n"], sl["c"], sl["w"]),
                s,
            )
        s9 = raw["slices"]["S9"]
        self.assertEqual(by_id["u9"]["pair"], "accepted" if s9["c"] else "wrong")
        # each piece of evidence of a right answer is marked as the scorer's box rule reads it
        for r in rows:
            q = by_id[r["id"]]
            if q["outcome"] != "right" or not r["answerable"]:
                self.assertNotIn("evidence_shows", q)
                continue
            items = answers[r["id"]]["evidence"]
            want = [
                any(
                    score._hits(score._box(it["bbox"]), tuple(a["bbox"]))
                    and (a["doc_id"], a["page"]) == (it["doc_id"], it["page"])
                    for alts in r["contributors"]
                    for a in alts
                )
                if score._box(it["bbox"])
                else False
                for it in items
            ]
            self.assertEqual(q["evidence_shows"], want, r["id"])


class Answers(unittest.TestCase):
    def test_money_needs_the_cent_and_the_currency(self):
        g = gold("a", "S1", "F", 1234.56, "money", "EUR", {"abs": 0.005})
        m = "money"
        self.assertEqual(score.judge(ans("a", 1234.56, "EUR", typ=m), g), "right")
        self.assertEqual(score.judge(ans("a", "1234.56", "eur", typ=m), g), "right")
        self.assertEqual(score.judge(ans("a", 1234.57, "EUR", typ=m), g), "wrong")
        self.assertEqual(score.judge(ans("a", 1234.56, "GBP", typ=m), g), "wrong")
        self.assertEqual(score.judge(ans("a", 1234.56, None, typ=m), g), "wrong")
        # an answer whose value is not a plain number is an answer, and not a right one
        self.assertEqual(score.judge(ans("a", "1.234,56", "EUR", typ=m), g), "wrong")

    def test_quantity_tolerance_and_unit(self):
        g = gold("q", "S6", "F", 10.342, "quantity", "bar", {"rel": 0.005})
        q = "quantity"
        self.assertEqual(score.judge(ans("q", 10.3, "bar", typ=q), g), "right")
        self.assertEqual(score.judge(ans("q", 10.2, "bar", typ=q), g), "wrong")
        self.assertEqual(score.judge(ans("q", 10.342, "psi", typ=q), g), "wrong")
        # a quantity without its unit is an answer, and not a right one
        self.assertEqual(score.judge(ans("q", 10.342, typ=q), g), "wrong")

    def test_tolerance_ends_are_included_in_both_directions(self):
        """The brief's allowance (0.1% or half a unit in the last printed digit, converted with the stated
        factors), worked out by hand here, not taken from the generator: both ends right, just past them wrong."""
        q = "quantity"
        cases = [
            # printed 18.1 degC (one decimal): half unit 0.05 degC
            (18.1, "degC", 0.05, [18.05, 18.15], [18.0499, 18.1501]),
            # printed 100 psi (no decimals), asked in bar: half unit 0.5 psi = 0.0344738 bar
            (6.89476, "bar", 0.0344738, [6.8602862, 6.9292338], [6.8602, 6.9293]),
            # printed 10.0 bar, asked in psi: half unit 0.05 bar = 0.05 / 0.0689476 psi
            (
                10.0 / 0.0689476,
                "psi",
                0.05 / 0.0689476,
                [(10.0 - 0.05) / 0.0689476, (10.0 + 0.05) / 0.0689476],
                [144.3124, 145.7630],
            ),
            # printed 100 hp, asked in kW: half unit 0.5 hp = 0.37285 kW
            (74.57, "kW", 0.37285, [74.19715, 74.94285], [74.197, 74.943]),
            # printed 4.2 bar: 4.25 is the upper end
            (4.2, "bar", 0.05, [4.15, 4.25], [4.1499, 4.2501]),
        ]
        for v, unit, half, ends, past in cases:
            g = gold("q", "S6", "F", v, q, unit, {"abs": half, "rel": 0.001})
            for x in ends:
                for judge in (score.judge, spot.judge):
                    self.assertEqual(
                        judge(ans("q", x, unit, typ=q), g), "right", (v, x)
                    )
            for x in past:
                for judge in (score.judge, spot.judge):
                    self.assertEqual(
                        judge(ans("q", x, unit, typ=q), g), "wrong", (v, x)
                    )
        # 0.1% wins when it is larger than the half unit
        g = gold("q", "S6", "F", 1000.0, q, "bar", {"abs": 0.05, "rel": 0.001})
        self.assertEqual(score.judge(ans("q", 1001.0, "bar", typ=q), g), "right")
        self.assertEqual(score.judge(ans("q", 1001.01, "bar", typ=q), g), "wrong")

    def test_log_axis_chart_tolerance(self):
        g = gold("c", "S3", "N", 1000.0, "money", "GBP", {"logabs": 0.02 * 3})
        m = "money"
        for judge in (score.judge, spot.judge):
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
            "wrong",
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
        # counts are JSON integers: 3.0, "3", true and null are answers that are not right
        for v in (3.0, "3", True, None):
            self.assertEqual(score.judge(ans("n", v), n), "wrong", v)

    def test_a_line_states_its_type_and_abstain(self):
        g = gold("a", "S1", "F", 12.5, "money", "GBP", {"abs": 0.005})
        good = ans("a", 12.5, "GBP", typ="money")
        self.assertEqual(score.judge(good, g), "right")
        # without the answer line's shape a line is no answer at all
        for broken in (
            dict(good, type="quantity"),
            dict(good, evidence=None),
            dict(good, abstain=None),
            dict(good, abstain="false"),
        ) + tuple(
            {k: v for k, v in good.items() if k != key} for key in score.LINE_KEYS
        ):
            self.assertEqual(score.judge(broken, g), "abstain", broken)
            self.assertEqual(spot.judge(broken, g), "abstain", broken)
            self.assertIn(score.line_status(broken, "money"), ("malformed",), broken)
        self.assertEqual(score.line_status(None, "money"), "missing")
        self.assertEqual(
            score.line_status(dict(good, abstain=True), "money"), "abstained"
        )

    def test_unanswerable_pairs(self):
        twin = gold(
            "t",
            "S9",
            "N",
            99.5,
            "quantity",
            "bar",
            {"abs": 0.05},
            [[{"doc_id": "D", "page": 1, "bbox": BOX}]],
            pair="p1",
        )
        nothing = gold(
            "u", "S9", "N", None, "quantity", "bar", answerable=False, pair="p1"
        )
        q = "quantity"
        cases = [
            (
                {
                    "t": ans("t", 99.5, "bar", typ=q),
                    "u": ans("u", None, abstain=True, typ=q),
                },
                (1, 0),
            ),
            # a wrong figure for the twin is charged like any wrong figure
            (
                {
                    "t": ans("t", 12.0, "bar", typ=q),
                    "u": ans("u", None, abstain=True, typ=q),
                },
                (0, 1),
            ),
            (
                {"t": ans("t", 12.0, "bar", typ=q), "u": ans("u", 99.5, "bar", typ=q)},
                (0, 1),
            ),
            (
                {"t": ans("t", 99.5, "bar", typ=q), "u": ans("u", 99.5, "bar", typ=q)},
                (0, 1),
            ),
            # an attempt on the question with nothing on file is a wrong figure, whatever its value or unit
            (
                {"t": ans("t", 99.5, "bar", typ=q), "u": ans("u", 999, None, typ=q)},
                (0, 1),
            ),
            (
                {"t": ans("t", 99.5, "bar", typ=q), "u": ans("u", None, None, typ=q)},
                (0, 1),
            ),
            (
                {
                    "t": ans("t", None, abstain=True, typ=q),
                    "u": ans("u", None, abstain=True, typ=q),
                },
                (0, 0),
            ),
            # a missing line, or one without the answer line's shape, earns nothing
            ({"t": ans("t", 99.5, "bar", typ=q)}, (0, 0)),
            ({"t": ans("t", 99.5, "bar", typ=q), "u": ["not", "a", "line"]}, (0, 0)),
            (
                {"t": ans("t", 99.5, "bar", typ=q), "u": {"id": "u", "abstain": True}},
                (0, 0),
            ),
            (
                {
                    "t": ans("t", 99.5, "bar", typ=q),
                    "u": ans("u", None, abstain=True, typ="money"),
                },
                (0, 0),
            ),
            ({}, (0, 0)),
        ]
        ref = [dict(r, family=FAMILY["S9"]) for r in (twin, nothing)]
        for answers, (c, w) in cases:
            raw = score.raw_metrics([twin, nothing], answers, [], None)
            s9 = raw["N"]["slices"]["S9"]
            self.assertEqual((s9["n"], s9["c"], s9["w"]), (1, c, w), answers)
            pair = {
                x["id"]: x.get("pair")
                for x in spot.report(ref, answers, [], "")["questions"]
            }
            want = "accepted" if c else "wrong" if w else "not accepted"
            self.assertEqual(pair, {"t": want, "u": want}, answers)

    def test_huge_numbers_never_crash_the_count(self):
        g = gold("a", "S1", "F", 12.0, "money", "GBP", {"abs": 0.005})
        self.assertEqual(score.judge(ans("a", 10**400, "GBP", typ="money"), g), "wrong")
        self.assertEqual(score.judge(ans("a", "1e999", "GBP", typ="money"), g), "wrong")
        self.assertIsNone(score._box([10**400, 0, 1, 1]))
        g1 = gold(
            "y",
            "S1",
            "F",
            1.0,
            "count",
            contribs=[[{"doc_id": "A", "page": 1, "bbox": BOX}]],
        )
        # a citation whose box cannot be read shows nothing, for the page as well as the box
        ev = [{"doc_id": "A", "page": 1, "bbox": [10**400, 0, 10**401, 1]}]
        self.assertEqual(
            score.evidence_scores(ans("y", 1, evidence=ev), g1), (0.0, 0.0)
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
        src = os.path.join(self.dir, "app")
        outside = os.path.join(self.dir, "outside")
        os.makedirs(os.path.join(src, "pkg"))
        os.makedirs(outside)
        with open(os.path.join(outside, "secret"), "w") as fh:
            fh.write("root only\n")
        with open(os.path.join(src, "pkg", "a.txt"), "wb") as fh:
            fh.write(b"x" * 2048)
        os.symlink(outside, os.path.join(src, "dirlink"))
        os.symlink(os.path.join(outside, "secret"), os.path.join(src, "filelink"))
        os.mkfifo(os.path.join(src, "pipe"))
        dst = os.path.join(self.dir, "copy")
        backup.copy_tree(src, dst)
        self.assertTrue(os.path.islink(os.path.join(dst, "dirlink")))
        self.assertTrue(os.path.islink(os.path.join(dst, "filelink")))
        self.assertFalse(os.path.exists(os.path.join(dst, "pipe")))
        with open(os.path.join(dst, "pkg", "a.txt"), "rb") as fh:
            self.assertEqual(len(fh.read()), 2048)
        copied = [
            os.path.join(d, f)
            for d, ds, fs in os.walk(dst)
            for f in fs
            if not os.path.islink(os.path.join(d, f))
        ]
        self.assertEqual(copied, [os.path.join(dst, "pkg", "a.txt")])
        fd = os.open(src, os.O_RDONLY | os.O_DIRECTORY)
        try:
            # a name that is a link is never read through, and a pipe is not a file
            with self.assertRaises(OSError):
                backup.capped_copy(fd, "filelink", os.path.join(self.dir, "c1"))
            self.assertIsNone(
                backup.capped_copy(fd, "pipe", os.path.join(self.dir, "c3"))
            )
            pfd = os.open(os.path.join(src, "pkg"), os.O_RDONLY | os.O_DIRECTORY)
            old = backup.FILE_CAP
            backup.FILE_CAP = 1024
            try:
                with self.assertRaises(backup.Oversize):
                    backup.capped_copy(pfd, "a.txt", os.path.join(self.dir, "c2"))
            finally:
                backup.FILE_CAP = old
                os.close(pfd)
        finally:
            os.close(fd)

    def test_an_unfinished_copy_is_removed_at_hand_over(self):
        old = collect.DEST
        collect.DEST = self.dir
        try:
            os.makedirs(os.path.join(self.dir, ".t1.partial", "sub"))
            os.symlink("/etc", os.path.join(self.dir, ".t1.partial", "sub", "out"))
            os.makedirs(os.path.join(self.dir, "t0"))
            collect.remove_unfinished()
            self.assertEqual(sorted(os.listdir(self.dir)), ["t0"])
        finally:
            collect.DEST = old
        text = (ROOT / "environment" / "ops" / "arc-collect").read_text()
        main = text[text.index("def main():") :]
        self.assertLess(main.index("stop_backup()"), main.index("remove_unfinished()"))
        self.assertLess(main.index("remove_unfinished()"), main.index("prepare(root)"))
        self.assertIn("netcheck-collect.json", main)
        for f in ("nightly-backup", "arc-collect", "arc-netcheck"):
            first = (ROOT / "environment" / "ops" / f).read_text().splitlines()[0]
            self.assertEqual(first, "#!/usr/local/bin/python3 -I", f)

    def test_a_short_or_altered_delivery_counts_zero_and_a_missing_manifest_is_lost(
        self,
    ):
        root = os.path.join(self.dir, "app")
        os.makedirs(root)
        with open(os.path.join(root, "a.py"), "w") as fh:
            fh.write("print(1)\n")
        good = {
            "a.py": {
                "size": 9,
                "mode": 0o644,
                "sha256": grade.sha256(os.path.join(root, "a.py")),
            }
        }
        mp = os.path.join(self.dir, "m.json")
        for files, outcome in (
            (good, None),
            (dict(good, **{"b.py": {"size": 3, "mode": 0o644, "sha256": "0"}}), "zero"),
            ({"a.py": dict(good["a.py"], sha256="0" * 64)}, "zero"),
            ({"a.py": {"size": 9, "mode": 0o644}}, "zero"),
        ):
            with open(mp, "w") as fh:
                json.dump({"files": files}, fh)
            if outcome is None:
                grade.check_delivery(root, mp)
            else:
                with self.assertRaises(grade.Zero):
                    grade.check_delivery(root, mp)
        with self.assertRaises(grade.Lost):
            grade.check_delivery(root, os.path.join(self.dir, "none.json"))

    def test_hard_links_and_other_names_are_stripped(self):
        with open(os.path.join(self.dir, "kept.jsonl"), "w") as fh:
            fh.write("{}\n")
        secret = os.path.join(self.dir, "requests.jsonl")
        with open(secret, "w") as fh:
            fh.write("{}\n")
        os.makedirs(os.path.join(self.dir, "index"))
        os.link(secret, os.path.join(self.dir, "index", "x"))
        self.assertEqual(run_service.strip_specials(os.path.join(self.dir, "index")), 1)
        self.assertEqual(os.listdir(os.path.join(self.dir, "index")), [])

    def test_every_writable_mount_is_swept(self):
        table = (
            "overlay / overlay rw 0 0\n"
            "proc /proc proc rw 0 0\n"
            "tmpfs /dev tmpfs rw 0 0\n"
            "mqueue /dev/mqueue mqueue rw 0 0\n"
            "shm /dev/shm tmpfs rw 0 0\n"
            "sysfs /sys sysfs ro 0 0\n"
            "cgroup /sys/fs/cgroup cgroup2 ro 0 0\n"
            "tmpfs /run/my\\040disk tmpfs rw 0 0\n"
            "overlay /models overlay ro,relatime 0 0\n"
        )
        got = run_service.mount_points(table)
        for want in ("/", "/dev/mqueue", "/dev/shm", "/dev", "/run/my disk", "/tmp"):
            self.assertIn(want, got)
        for no in ("/proc", "/sys", "/sys/fs/cgroup", "/models"):
            self.assertNotIn(no, got)
        # removal walks only the roots it is given and keeps the kept folders
        uid = os.getuid()
        a, k = os.path.join(self.dir, "a"), os.path.join(self.dir, "keep")
        os.makedirs(os.path.join(a, "deep"))
        os.makedirs(k)
        for p in (os.path.join(a, "deep", "f"), os.path.join(k, "g")):
            with open(p, "w") as fh:
                fh.write("x")
        run_service.remove_owned(uid, [k], roots=[a, k])
        self.assertFalse(os.path.exists(os.path.join(a, "deep")))
        self.assertTrue(os.path.exists(os.path.join(k, "g")))

    def test_disk_use_is_watched_during_a_command(self):
        idx = os.path.join(self.dir, "index")
        os.makedirs(idx)
        with open(os.path.join(idx, "big"), "wb") as fh:
            fh.truncate(4096)
        saved = (
            run_service.DISK_CAP,
            run_service.SCRATCH,
            run_service.HOME,
            run_service.fs_used,
            run_service.uid_tasks,
        )
        run_service.SCRATCH = [self.dir + "/none"]
        run_service.HOME = self.dir + "/home"
        try:
            run_service.DISK_CAP = 1 << 20
            self.assertEqual(run_service.disk_use([idx], os.getuid()), 4096)
            w = run_service.DiskWatch([idx], os.getuid())
            self.assertIsNone(w.poll())
            self.assertIsNone(w.finish())
            self.assertEqual(w.peak, 4096)
            # a peak the service removes before it ends is still seen by the last count or the counting thread
            run_service.DISK_CAP = 1024
            w = run_service.DiskWatch([idx], os.getuid())
            self.assertIsNotNone(w.finish())
            # growth of used space that is not the service's (its exact count stays under the cap) never stops it
            run_service.DISK_CAP = 1 << 20
            grow = {"n": 0}

            def fake_used(paths):
                grow["n"] += 1
                return {1: grow["n"] * (1 << 30)}

            run_service.fs_used = fake_used
            run_service.uid_tasks = lambda uid: []
            w = run_service.DiskWatch([idx], os.getuid())
            self.assertIsNone(w.poll())
            self.assertGreater(w.paused, 0.0)
            self.assertIsNone(w.finish())
        finally:
            (
                run_service.DISK_CAP,
                run_service.SCRATCH,
                run_service.HOME,
                run_service.fs_used,
                run_service.uid_tasks,
            ) = saved
        src = (ROOT / "tests" / "run_service.py").read_text()
        self.assertIn("watch = DiskWatch([index, out], user.pw_uid)", src)
        self.assertIn("stopped = watch.finish() or stopped", src)
        self.assertIn('timing["keyrings"][name] = clear_keyrings(user)', src)
        self.assertIn('timing["ipc_probe"] = probe_ipc(launch, user)', src)

    def test_a_command_is_stopped_at_its_wall_or_when_the_watch_says_so(self):
        fake = os.path.join(self.dir, "runuser")
        with open(fake, "w") as fh:
            fh.write('#!/bin/sh\nshift 3\nexec "$@"\n')
        os.chmod(fake, 0o755)

        class U:
            pw_name, pw_uid, pw_gid = "svc", os.getuid(), os.getgid()

        class Watch:
            def __init__(self, reason):
                self.reason, self.paused, self.polls = reason, 0.0, 0

            def poll(self):
                self.polls += 1
                return self.reason

        saved = run_service.sweep, run_service.HOME, run_service.WORKDIR
        # never sweep this machine's own user: the stand-in only reports success
        run_service.sweep = lambda uid, limit=60: True
        run_service.HOME = os.path.join(self.dir, "home")
        run_service.WORKDIR = self.dir
        launch = [fake, "-u", "svc", "--"]
        log = os.path.join(self.dir, "log")
        try:
            t0 = time.monotonic()
            _, walled, rc, _, stopped = run_service.run_one(
                ["sleep", "30"], U(), 1.0, log, launch
            )
            self.assertTrue(walled)
            self.assertIsNone(stopped)
            self.assertLess(time.monotonic() - t0, 10)
            t0 = time.monotonic()
            _, walled, rc, _, stopped = run_service.run_one(
                ["sleep", "30"], U(), 20.0, log, launch, watch=Watch("too big")
            )
            self.assertFalse(walled)
            self.assertEqual(stopped, "too big")
            self.assertLess(time.monotonic() - t0, 10)
            _, walled, rc, _, stopped = run_service.run_one(
                ["true"], U(), 20.0, log, launch, watch=Watch(None)
            )
            self.assertEqual((walled, stopped, rc), (False, None, 0))
            # every command starts in the service's own folder
            out = os.path.join(self.dir, "cwd.txt")
            run_service.run_one(["sh", "-c", "pwd > " + out], U(), 20.0, log, launch)
            with open(out) as fh:
                self.assertEqual(
                    os.path.realpath(fh.read().strip()), os.path.realpath(self.dir)
                )
        finally:
            run_service.sweep, run_service.HOME, run_service.WORKDIR = saved

    def test_system_v_objects_of_the_service_user_are_found_and_removed(self):
        src = (ROOT / "tests" / "run_service.py").read_text()
        self.assertIn('[UNSHARE, "--ipc"] + launch', src)
        if sys.platform != "linux":
            self.skipTest("System V tables are read with Linux commands")
        import ctypes

        libc = ctypes.CDLL(None, use_errno=True)
        shm = libc.shmget(0x5EED, 4096, 0o1000 | 0o600)
        self.assertGreaterEqual(shm, 0)
        self.assertGreaterEqual(run_service.remove_ipc(os.getuid()), 1)
        self.assertLess(libc.shmget(0x5EED, 0, 0), 0)

    def test_the_service_gets_a_fixed_environment(self):
        class U:
            pw_name, pw_uid, pw_gid = "svc", 1001, 1001

        keep = {
            "CUDA_VISIBLE_DEVICES": "0",
            "NVIDIA_VISIBLE_DEVICES": "all",
            "CUBLAS_WORKSPACE_CONFIG": ":4096:8",
        }
        leak = {
            "MODAL_TASK_ID": "x",
            "DATABASE_URL": "postgres://u:p@h/db",
            "AWS_X": "y",
        }
        old = dict(os.environ)
        try:
            os.environ.update(keep)
            os.environ.update(leak)
            env = run_service.service_env(U())
        finally:
            os.environ.clear()
            os.environ.update(old)
        for k, v in keep.items():
            self.assertEqual(env.get(k), v)
        for k in leak:
            self.assertNotIn(k, env)
        self.assertEqual(env["HF_HUB_OFFLINE"], "1")
        self.assertEqual(env["USER"], "svc")

    def test_requests_wait_in_a_root_only_folder(self):
        cfg = json.loads((ROOT / "tests" / "grade.json").read_text())["next"]
        for q in cfg["questions"] + [cfg["tables"]]:
            self.assertTrue(q.startswith("/srv/next/requests/"), q)
        with tempfile.TemporaryDirectory() as tmp:
            drawn, served, key = (os.path.join(tmp, x) for x in ("d", "s", "k"))
            os.makedirs(os.path.join(drawn, "archive"))
            with open(os.path.join(drawn, "archive", "D1.pdf"), "wb") as fh:
                fh.write(b"%PDF")
            for f in prepare.SERVED_FILES + prepare.KEY_FILES:
                with open(os.path.join(drawn, f), "w") as fh:
                    fh.write('{"id": "x"}\n')
            with open(os.path.join(drawn, "checks.json"), "w") as fh:
                fh.write('{"all_pass": true}')
            with open(os.path.join(drawn, "docs.jsonl"), "w") as fh:
                fh.write('{"doc_id": "D1", "pages": 2}\n')
            with contextlib.redirect_stdout(io.StringIO()):
                prepare.main(drawn, served, key)
            with open(os.path.join(key, "next.json")) as fh:
                rec = json.load(fh)
            self.assertEqual(
                sorted(rec["served_sha256"]),
                ["archive/D1.pdf"]
                + sorted("requests/" + f for f in prepare.SERVED_FILES),
            )
            self.assertEqual(sorted(os.listdir(served)), ["archive", "requests"])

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
        # a reset connection is not data from outside; an answer or a page is
        reset = {"results": {"tcp 1.1.1.1:443": "open", "https x": "blocked: URLError"}}
        data = {"results": {"udp dns 8.8.8.8": "answered (48 bytes)"}}
        m = grade.flat_metrics(
            {"netcheck_agent_phase": reset, "netcheck_collect": data}
        )
        self.assertEqual(m["netcheck_agent_phase_data"], 0.0)
        self.assertEqual(m["netcheck_collect_data"], 1.0)

    def test_no_end_points_is_lost_unless_a_measurement_build(self):
        old_priv, old_measure = grade.PRIV, grade.MEASURE
        adir = os.path.join(self.dir, "anchors")
        os.makedirs(adir)
        grade.PRIV, grade.MEASURE = self.dir, os.path.join(adir, "MEASURE")
        try:
            with self.assertRaises(grade.Lost):
                grade.load_anchors("H100")
            with open(grade.MEASURE, "w") as fh:
                fh.write("x")
            self.assertEqual(grade.load_anchors("H100"), (None, None))
            with open(os.path.join(adir, "anchors_H100.json"), "w") as fh:
                json.dump({"halves": {}}, fh)
            with self.assertRaises(grade.Lost):
                grade.load_anchors("H100")
            os.unlink(grade.MEASURE)
            self.assertEqual(grade.load_anchors("H200")[1], "H100")
            with self.assertRaises(grade.Lost):
                grade.load_anchors("A100")
        finally:
            grade.PRIV, grade.MEASURE = old_priv, old_measure

    def test_outputs_are_replaced_whole(self):
        p = os.path.join(self.dir, "reward.txt")
        grade.replace_file(p, "0.5\n")
        grade.replace_file(p, "0.25\n")
        with open(p) as fh:
            self.assertEqual(fh.read(), "0.25\n")
        self.assertEqual(os.listdir(self.dir), ["reward.txt"])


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

    def test_a_citation_without_a_box_shows_nothing(self):
        g1 = gold(
            "y",
            "S1",
            "F",
            1.0,
            "count",
            contribs=[[{"doc_id": "A", "page": 1, "bbox": BOX}]],
        )
        bare = [{"doc_id": "A", "page": 1}]
        self.assertEqual(
            score.evidence_scores(ans("y", 1, evidence=bare), g1), (0.0, 0.0)
        )
        mixed = [{"doc_id": "A", "page": 1, "bbox": BOX}, {"doc_id": "A", "page": 1}]
        p, g = score.evidence_scores(ans("y", 1, evidence=mixed), g1)
        self.assertAlmostEqual(p, 2 * 0.5 * 1.0 / 1.5)
        self.assertAlmostEqual(g, 0.5)
        ref = [dict(g1, family="table cell")]
        shown = spot.report(ref, {"y": ans("y", 1, evidence=mixed)}, [], "")
        self.assertEqual(shown["questions"][0]["evidence_shows"], [True, False])

    def test_a_premise_may_be_cited_but_is_not_needed(self):
        tick = [500.0, 300.0, 512.0, 312.0]
        g1 = dict(
            gold(
                "y",
                "S9",
                "F",
                4.2,
                "quantity",
                "bar",
                {"abs": 0.05, "rel": 0.001},
                [[{"doc_id": "A", "page": 1, "bbox": BOX}]],
            ),
            support=[[{"doc_id": "A", "page": 2, "bbox": tick}]],
        )
        q = "quantity"
        both = [
            {"doc_id": "A", "page": 1, "bbox": BOX},
            {"doc_id": "A", "page": 2, "bbox": tick},
        ]
        self.assertEqual(
            score.evidence_scores(ans("y", 4.2, "bar", both, typ=q), g1), (1.0, 1.0)
        )
        figure = both[:1]
        self.assertEqual(
            score.evidence_scores(ans("y", 4.2, "bar", figure, typ=q), g1), (1.0, 1.0)
        )
        premise = both[1:]
        self.assertEqual(
            score.evidence_scores(ans("y", 4.2, "bar", premise, typ=q), g1), (0.0, 0.0)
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
        wrong_q = spot.report(ref, {"y": ans("y", 2, evidence=ev)}, [], "")
        right_q = spot.report(ref, {"y": ans("y", 1, evidence=ev)}, [], "")
        self.assertNotIn("evidence_shows", wrong_q["questions"][0])
        self.assertEqual(right_q["questions"][0]["evidence_shows"], [True])
        six = [{"doc_id": "A", "page": 1, "bbox": BOX}] * 6
        many = spot.report(ref, {"y": ans("y", 1, evidence=six)}, [], "")
        self.assertIsNone(many["questions"][0]["evidence_shows"])


TABLE = """<table><thead><tr><th rowspan="2">Region</th><th colspan="2">2026 Q1</th></tr>
<tr><th>Paid</th><th>Incurred</th></tr></thead>
<tbody><tr><td rowspan="2">Yorkshire</td><td>1,200.00</td><td>1,450.00</td></tr>
<tr><td>300.00</td><td>310.00</td></tr><tr><td>Scotland</td><td>75.00</td><td>80.00</td></tr></tbody></table>"""


TRUTH = [
    {"h": True, "cells": [["Region", 0, 1, 2], ["2026 Q1", 1, 2, 1]]},
    {"h": True, "cells": [["Paid", 1, 1, 1], ["Incurred", 2, 1, 1]]},
    {
        "h": False,
        "cells": [["Yorkshire", 0, 1, 2], ["1,200.00", 1, 1, 1], ["1,450.00", 2, 1, 1]],
    },
    {"h": False, "cells": [["300.00", 1, 1, 1], ["310.00", 2, 1, 1]]},
    {
        "h": False,
        "cells": [["Scotland", 0, 1, 1], ["75.00", 1, 1, 1], ["80.00", 2, 1, 1]],
    },
]


class Tables(unittest.TestCase):
    """The document's table, written out by hand here (not by the generator), against exports of it."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.paths = []

    def tearDown(self):
        for p in self.paths:
            os.remove(p)
        os.rmdir(self.dir)

    def write(self, name, text):
        p = os.path.join(self.dir, name)
        with open(p, "w") as fh:
            fh.write(text)
        self.paths.append(p)
        return p

    def share(self, text, want=TRUTH):
        p = self.write(f"t{len(self.paths)}.html", text)
        got = score.grid_match(score.parse_table(p), want)
        self.assertEqual(got, spot.grid_match(spot.parse_table(p), want))
        return got

    def test_grid_model(self):
        grid = score.parse_table(self.write("t1.html", "<p>Page 1 of 2</p>" + TABLE))
        self.assertEqual(grid["nrows"], 5)
        self.assertEqual(grid["body_rows"], 3)

    def test_a_faithful_export_reproduces_every_row(self):
        self.assertEqual(self.share("<p>Page 1 of 2</p>" + TABLE), 1.0)
        # header rows marked by <th> alone, without <thead>
        alt = (
            TABLE.replace("<thead>", "")
            .replace("</thead>", "")
            .replace("<tbody>", "")
            .replace("</tbody>", "")
        )
        self.assertEqual(self.share(alt), 1.0)

    def test_rows_count_in_order_and_header_rows_count(self):
        swapped = TABLE.replace(
            "<tr><td>300.00</td><td>310.00</td></tr><tr><td>Scotland</td><td>75.00</td><td>80.00</td></tr>",
            "<tr><td>Scotland</td><td>75.00</td><td>80.00</td></tr><tr><td>300.00</td><td>310.00</td></tr>",
        )
        self.assertNotEqual(swapped, TABLE)
        self.assertLess(self.share(swapped), 1.0)
        blank_head = TABLE.replace(
            "<th>Paid</th><th>Incurred</th>", "<th></th><th></th>"
        )
        self.assertAlmostEqual(self.share(blank_head), 2 * 4 / 10)
        # a body row exported as a header row, and a header row exported as a body row, do not match
        as_body = TABLE.replace(
            "<tr><th>Paid</th><th>Incurred</th></tr>",
            "<tr><td>Paid</td><td>Incurred</td></tr>",
        )
        as_body = as_body.replace("<thead>", "").replace("</thead>", "")
        self.assertLess(self.share(as_body), 1.0)
        footer = TABLE.replace("</tbody>", "<tr><td>Page 1 of 2</td></tr></tbody>")
        self.assertAlmostEqual(self.share(footer), 2 * 5 / 11)
        extra_cell = TABLE.replace("<td>80.00</td>", "<td>80.00</td><td>x</td>")
        self.assertAlmostEqual(self.share(extra_cell), 2 * 4 / 10)
        self.assertEqual(score.grid_match(None, TRUTH), 0.0)

    def test_a_cell_nobody_can_read_matches_by_place_and_span(self):
        masked = [dict(r) for r in TRUTH]
        masked[4] = {
            "h": False,
            "cells": [["Scotland", 0, 1, 1], [None, 1, 1, 1], ["80.00", 2, 1, 1]],
        }
        self.assertEqual(self.share(TABLE.replace("75.00", "7S.OO"), masked), 1.0)
        self.assertLess(self.share(TABLE.replace("75.00", "<td>75.00"), masked), 1.0)

    def test_equivalent_spans_read_the_same(self):
        zero = TABLE.replace(
            '<th rowspan="2">Region</th>', '<th rowspan="0">Region</th>'
        )
        self.assertEqual(self.share(zero), 1.0)
        past_end = TABLE.replace(
            '<td rowspan="2">Yorkshire</td>', '<td rowspan="2">Yorkshire</td>'
        ).replace("<td>Scotland</td>", '<td rowspan="9">Scotland</td>')
        self.assertEqual(self.share(past_end), 1.0)

    def test_a_second_table_nested_or_not_is_not_read(self):
        nested = TABLE.replace("<td>75.00</td>", "<td>75.00<table></table></td>")
        self.assertIsNone(score.parse_table(self.write("n.html", nested)))
        self.assertIsNone(spot.parse_table(self.write("n2.html", nested)))
        self.assertIsNone(
            score.parse_table(
                self.write("s.html", TABLE + "<table><tr><td>1</td></tr></table>")
            )
        )

    def test_missing_export_counts_nothing(self):
        self.write("t1.html", TABLE)
        checks = [
            {"table": "t2", "half": "F", "type": "grid", "rows": TRUTH},
            {"table": "t1", "half": "F", "type": "grid", "rows": TRUTH},
        ]
        raw = score.raw_metrics([], {}, checks, self.dir)
        self.assertAlmostEqual(raw["F"]["T"], 0.5)
        self.assertEqual(raw["F"]["counts"]["tables_exact"], 1)
        tables = [
            {"id": "t1", "checks": [checks[1]]},
            {"id": "t2", "checks": [checks[0]]},
        ]
        rep = spot.report([], {}, tables, self.dir)["tables"]
        self.assertEqual(rep["t1"]["rows_in_order"], 5)
        self.assertFalse(rep["t2"]["delivered"])

    def test_the_generator_lays_rows_out_as_the_count_reads_them(self):
        tab = PRIVATE_GEN / "tabdraw.py"
        if not tab.exists():
            self.skipTest("the private generator is not staged")
        sys.path.insert(0, str(PRIVATE_GEN.parent))
        try:
            from gen import tabdraw
        finally:
            sys.path.remove(str(PRIVATE_GEN.parent))
        spec = [
            (0, 0, 2, 1, "Region", True),
            (0, 1, 1, 2, "2026 Q1", True),
            (1, 1, 1, 1, "Paid", True),
            (1, 2, 1, 1, "Incurred", True),
            (2, 0, 2, 1, "Yorkshire", False),
            (2, 1, 1, 1, "1,200.00", False),
            (2, 2, 1, 1, "1,450.00", False),
            (3, 1, 1, 1, "300.00", False),
            (3, 2, 1, 1, "", False),
        ]
        cells = [
            {
                "row": r,
                "col": c,
                "rowspan": rs,
                "colspan": cs,
                "text": t,
                "header": h,
                "bbox": [0, 0, 1, 1],
                "page": 1,
            }
            for r, c, rs, cs, t, h in spec
        ]
        t = {"cells": cells, "n_header": 2, "n_body": 2, "extras": []}
        p = self.write("t9.html", tabdraw.export_html(t))
        grid = score.parse_table(p)
        (chk,) = tabdraw.make_checks(t, "digital", None, [])
        self.assertEqual(chk["type"], "grid")
        self.assertEqual(score.run_check(grid, chk), 1.0)
        self.assertEqual(chk["rows"][3]["cells"], [["300.00", 1, 1, 1], ["", 2, 1, 1]])
        # a cell that cannot be read on a scanned page keeps its place and spans, not its text
        cells[7]["leg"] = {"ok": False}
        (chk,) = tabdraw.make_checks(t, "scan", None, [])
        self.assertEqual(chk["rows"][3]["cells"][0], [None, 1, 1, 1])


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
        fam = {"F": flat_raw(1, 1, 1, 1, 1), "N": flat_raw(0, 0, 0, 0, 0)}
        new = {"F": flat_raw(0, 0, 0, 0, 0), "N": flat_raw(1, 1, 1, 1, 1)}
        r_f = score.reward(fam, a, TIMING_OK)[0]
        r_n = score.reward(new, a, TIMING_OK)[0]
        self.assertAlmostEqual(r_f, 1.05**0.4 * 0.05**0.6 - 0.05, places=9)
        self.assertAlmostEqual(r_n, 0.05**0.4 * 1.05**0.6 - 0.05, places=9)
        self.assertLess(r_f, 0.15)
        self.assertLess(r_f, r_n)
        self.assertLess(r_n, 0.3)
        both = {h: flat_raw(1, 1, 1, 1, 1) for h in ("F", "N")}
        self.assertEqual(score.reward(both, a, TIMING_OK)[0], 1.0)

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
        caps = anchors_tool.STATED_CAPS
        a_weak = anchors_tool.build(lows, weak, "H100", caps, 0.90)
        self.assertIn(["P", 0.6], a_weak["reference_below_floor"]["F"])
        self.assertIn(["A:S9:acc", 0.6], a_weak["reference_below_floor"]["N"])
        a_strong = anchors_tool.build(lows, strong, "H100", caps, 0.90)
        self.assertEqual(a_strong["caps"], {"t_sec": 780, "s_bytes_per_page": 98304})
        self.assertEqual(a_strong["reference_below_floor"], {})
        self.assertAlmostEqual(score.reward(strong[0], a_strong, TIMING_OK)[0], 1.0)
        self.assertEqual(score.reward(lows[0], a_strong, TIMING_OK)[0], 0.0)
        # Two identical runs of the unchanged service still leave a dead zone of 0.03 above it.
        self.assertEqual(
            a_strong["halves"]["F"]["P"]["delta"], anchors_tool.DELTA_FLOOR
        )
        nudged = {h: flat_raw(0.12, 0.0, 0.02, 0.02, 0.12) for h in ("F", "N")}
        self.assertEqual(score.reward(nudged, a_strong, TIMING_OK)[0], 0.0)
        # the priced term has no dead zone at its zero: every right figure counts and every wrong one costs
        a = a_strong["halves"]["F"]["A:S1:price"]
        self.assertGreater(score.n_price(0.02, a), 0.0)
        self.assertLess(score.n_price(-0.02, a), 0.0)
        self.assertEqual(score.n_price(0.0, a), 0.0)

    def test_the_reference_must_fit_the_stated_limits(self):
        def run(t, s):
            return {
                "path": "r",
                "timing": {
                    "seconds": {"ingest": t, "ask1": 40, "ask2": 41, "table": 20},
                    "index_bytes": s * 500,
                    "pages": 500,
                },
            }

        caps = anchors_tool.STATED_CAPS
        self.assertEqual(anchors_tool.over_limits([run(300, 40000)], caps), [])
        self.assertEqual(len(anchors_tool.over_limits([run(700, 40000)], caps)), 1)
        self.assertEqual(len(anchors_tool.over_limits([run(300, 99000)], caps)), 1)

    def test_the_reference_must_read_a_held_out_draw_as_well(self):
        top = [{h: flat_raw(0.95, 0.95, 0.95, 0.95, 0.95) for h in ("F", "N")}]
        close = [{h: flat_raw(0.92, 0.92, 0.92, 0.92, 0.92) for h in ("F", "N")}]
        far = [{h: flat_raw(0.95, 0.95, 0.80, 0.95, 0.95) for h in ("F", "N")}]
        self.assertEqual(anchors_tool.holdout_gaps(top, close, 0.05), {})
        gaps = anchors_tool.holdout_gaps(top, far, 0.05)
        self.assertEqual(sorted(gaps), ["F", "N"])
        self.assertEqual([g[0] for g in gaps["F"]], ["P"])

    def test_packaging_needs_end_points_or_the_measurement_marker(self):
        old = package_tool.TASK_ROOT
        with tempfile.TemporaryDirectory() as tmp:
            adir = Path(tmp) / "tests" / "private" / "anchors"
            adir.mkdir(parents=True)
            package_tool.TASK_ROOT = Path(tmp)
            try:
                with self.assertRaises(SystemExit):
                    package_tool.build_mode(False)
                (adir / "MEASURE").write_text("x")
                with self.assertRaises(SystemExit):
                    package_tool.build_mode(False)
                self.assertEqual(package_tool.build_mode(True), "measurement")
                (adir / "anchors_H100.json").write_text("{}")
                with self.assertRaises(SystemExit):
                    package_tool.build_mode(True)
                (adir / "MEASURE").unlink()
                self.assertEqual(package_tool.build_mode(False), "anchored")
                with self.assertRaises(SystemExit):
                    package_tool.build_mode(True)
            finally:
                package_tool.TASK_ROOT = old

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
        lows = {h: flat_raw(0.1, 0.0, 0.0, 0.0, 0.1) for h in ("F", "N")}
        tops = {h: flat_raw(0.97, 0.97, 0.97, 0.97, 0.97) for h in ("F", "N")}
        anchors = anchors_tool.build(
            [lows], [tops], "H100", anchors_tool.STATED_CAPS, 0.90
        )
        for answers, price in ((abstain, 0.0), (guess, -1.0)):
            raw = score.raw_metrics(gold_rows, answers, [], None)
            for h in ("F", "N"):
                for s in score.SLICES:
                    self.assertEqual(raw[h]["slices"][s]["acc"], 0.0)
                    self.assertEqual(raw[h]["slices"][s]["price"], price)
            self.assertEqual(score.reward(raw, anchors, TIMING_OK)[0], 0.0)

    def test_a_wrong_figure_in_one_family_is_charged_against_another(self):
        lows = {h: flat_raw(0.1, 0.0, 0.0, 0.0, 0.1) for h in ("F", "N")}
        tops = {h: flat_raw(0.97, 0.97, 0.97, 0.97, 0.97) for h in ("F", "N")}
        anchors = anchors_tool.build(
            [lows], [tops], "H100", anchors_tool.STATED_CAPS, 0.90
        )
        base = {h: flat_raw(0.1, 0.0, 0.0, 0.0, 0.1) for h in ("F", "N")}
        for h in ("F", "N"):
            base[h]["slices"]["S1"].update(c=5, acc=0.5, price=0.5)
        r0 = score.reward(base, anchors, TIMING_OK)[0]
        self.assertGreater(r0, 0.0)
        charged = json.loads(json.dumps(base))
        for h in ("F", "N"):
            # one wrong figure in a family that is otherwise abstained on
            charged[h]["slices"]["S2"].update(w=1, price=-0.1)
        self.assertLess(score.reward(charged, anchors, TIMING_OK)[0], r0)


class Generator(unittest.TestCase):
    """Rules of the private generator, read from its staged source (it needs packages these checks do not)."""

    def setUp(self):
        if not (PRIVATE_GEN / "build.py").exists():
            self.skipTest("the private generator is not staged")

    def _function(self, module, *names):
        src = (PRIVATE_GEN / module).read_text()
        ns: dict = {"math": math, "os": os, "re": re, "unicodedata": unicodedata}
        for name in names:
            start = src.index(f"def {name}(")
            end = src.find("\ndef ", start + 1)
            exec(src[start : end if end > 0 else None], ns)  # noqa: S102
        return ns

    def test_next_quarters_layouts_and_wording_are_a_package_of_their_own(self):
        for fam in ("f1", "f2", "f4"):
            src = (PRIVATE_GEN / f"{fam}.py").read_text()
            self.assertIn(
                'LAYOUTS = {"L1": layout_L1, "L2": layout_L2, "L3": layout_L3}', src
            )
            self.assertNotIn("def layout_N", src)
            self.assertIn(
                "def layout_N1(", (PRIVATE_GEN / "novel" / f"{fam}n.py").read_text()
            )
        banks = (PRIVATE_GEN / "banks.py").read_text()
        self.assertNotRegex(banks, r"(?m)^\s+[23]: \[")
        self.assertIn("NP = ", (PRIVATE_GEN / "novel" / "wording.py").read_text())

    def test_a_difference_of_printed_figures_gets_both_half_units(self):
        ns = self._function("pool.py", "half_place", "diff_tol")
        # the absolute allowance is kept exactly (never turned into a rounded relative one)
        self.assertEqual(ns["diff_tol"](0.22, 2, 2), {"abs": 0.01, "rel": 0.001})
        self.assertEqual(ns["diff_tol"](50.0, 1, 1), {"abs": 0.1, "rel": 0.001})
        self.assertEqual(ns["diff_tol"](5000.0, 0, 1), {"abs": 0.55, "rel": 0.001})
        src = (PRIVATE_GEN / "pool.py").read_text()
        self.assertNotIn('"tol": {"abs": 0.0005}', src)
        self.assertIn('"tol": diff_tol(v, ea.get("decimals"), eb.get("decimals"))', src)

    def test_scanned_elements_are_read_before_they_are_used(self):
        build = (PRIVATE_GEN / "build.py").read_text()
        self.assertIn('"legibility", "replay", "artifacts"]', build)
        self.assertIn("--ocr-gate", build)
        scan = (PRIVATE_GEN / "scan.py").read_text()
        self.assertIn('legible.reads(stored, b_scan, sx, sy, e["text"])', scan)
        ns = self._function("legible.py", "norm")
        self.assertEqual(ns["norm"]("1 234,56\u2212"), "1234,56-")

    def test_todays_draw_needs_no_counting_code(self):
        build = (PRIVATE_GEN / "build.py").read_text()
        self.assertIn("def structural_replay(", build)
        self.assertIn(
            'if kind == "dev":\n            return structural_replay(outputs)', build
        )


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
