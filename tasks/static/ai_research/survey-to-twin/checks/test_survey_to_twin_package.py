"""Catch drift between the shared sources and their copies, stale survey media, leaks of the
closed maker's rules into anything the candidate can read, and ledger tags that do not isolate
one constant each. Also unit checks of the verifier: input handling, the required size ranges
and their corner builds, and the structure and joint facts."""

import ast
import copy
import hashlib
import importlib.util
import itertools
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

# The checks import and run code that ships (common/, the twins, solution/):
# keep bytecode caches out of those folders, here and in every subprocess.
sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

TASK = Path(__file__).resolve().parents[1]
COMMON = TASK / "common"
ENV = TASK / "environment"
RESOURCES = ENV / "resources"
SURVEY = RESOURCES / "survey"
MANIFEST = TASK / "scripts" / "media_manifest.json"
SURVEY_BUDGET = 35 * 1024 * 1024
FAMILIES = {
    "base_cabinet",
    "wall_cabinet",
    "tall_cabinet",
    "worktop",
    "table",
    "chair",
    "shelf_bookcase",
}
PRIVATE_NAMES = {
    "truth.json",
    "maker.py",
    "_maker.py",
    "signatures.py",
    "scenes.py",
    "textbook.py",
    "_textbook.py",
    "render.py",
    "impl_oracle.py",
    "impl_textbook.py",
    "_scene.json",
    "verify.py",
    "structure.py",
    "_structure.py",
    "impl_structure.py",
    "audit_visibility.py",
    "media_manifest.json",
}
PRIVATE_DIRS = {
    "common",
    "tests",
    "solution",
    "checks",
    "scripts",
    "textbook_twin",
    "structure_twin",
}
TEXT_SUFFIXES = {".md", ".json", ".txt", ".py", ".csv"}
GRADING_WORDS = re.compile(
    r"\b(tolerances?|verifier|grader|grading|scor(e|es|ed|ing)|hidden vectors?|reward)\b",
    re.IGNORECASE,
)
EXAM_WORDS = re.compile(
    r"\b(benchmark\w*|evaluat\w*|ground[- ]truth|answer key|exams?|practi[cs]e\w*"
    r"|candidates?|true (size|pose)|synthetic|render(ed|s|ing)?|session|container|solver)\b",
    re.IGNORECASE,
)
SURVEY_WORDS = re.compile(
    r"\b(oracle|hold-?outs?|hidden|grad(e|es|ed|er|ing)|verifier|scor(e|es|ed|ing)"
    r"|tolerances?|priors?)\b",
    re.IGNORECASE,
)
# Sizes the survey text gives on purpose: the check mat and card squares and
# borders, and the set-out of the red kitchen mat.
SURVEY_SIZES = {0.050, 0.040, 0.025, 0.015, 1.250, 0.365}


def _common(code: str) -> object:
    """Evaluate `code` (which must assign RESULT) with common/ importable, in a fresh interpreter."""
    script = (
        "import json, sys\n"
        f"sys.path.insert(0, {str(COMMON)!r})\n"
        f"{code}\n"
        "json.dump(RESULT, sys.stdout)\n"
    )
    proc = subprocess.run(
        [sys.executable, "-I", "-B", "-c", script],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def _run_script(name: str, timeout: int = 300) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-I", "-B", str(TASK / "scripts" / name), "--check"],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*") if p.is_file())


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _decimal_pattern(value: float) -> str:
    text = repr(round(value, 6))
    whole, _, frac = text.partition(".")
    frac = frac.rstrip("0")
    if not frac:
        return rf"(?<![\d.]){whole}(?:\.0*)?(?![\d.])"
    lead = "0?" if whole == "0" else whole
    return rf"(?<![\d.]){lead}\.{frac}0*(?!\d)"


def _length_patterns(value: float) -> list[str]:
    mm = round(value * 1000.0, 3)
    cm = round(value * 100.0, 4)
    return [
        _decimal_pattern(value),
        _decimal_pattern(mm) + r"\s*mm\b",
        _decimal_pattern(cm) + r"\s*cm\b",
    ]


def _leak_values() -> dict[str, float]:
    """Every ledger constant and size switch of the maker, by name."""
    return _common(
        "import maker, signatures\n"
        "names = list(signatures.CONSTANTS)"
        " + [r for r in signatures.RULES if r != 'SINGLE_HINGE']\n"
        "RESULT = {n: float(getattr(maker.Maker, n)) for n in names}\n"
    )


def _leak_regex(values: dict[str, float], allowed: set[float]) -> re.Pattern:
    patterns = []
    for name, value in values.items():
        if name.endswith("_DEG"):
            patterns.append(_decimal_pattern(value) + r"\s*(?:°|deg)")
            patterns.append(_decimal_pattern(round(math.radians(value), 3)))
        elif name == "SEAM_FRAC":
            patterns.append(_decimal_pattern(value))
            patterns.append(_decimal_pattern(round(value * 100, 2)) + r"\s*%")
        elif not any(math.isclose(value, a, abs_tol=1e-9) for a in allowed):
            patterns.extend(_length_patterns(value))
    return re.compile("|".join(f"(?:{p})" for p in patterns), re.IGNORECASE)


def _showroom_param_values() -> set[float]:
    values = _common(
        "import scenes\n"
        "RESULT = sorted({float(v) for u in scenes.UNITS for v in u['params'].values()})\n"
    )
    return set(values)


def _kitchen_values() -> set[float]:
    """Kitchen sizes and placements with three significant decimals."""
    values = _common(
        "import scenes\n"
        "out = set()\n"
        "for it in scenes.kitchen_items():\n"
        "    out |= {float(v) for v in it['params'].values()}\n"
        "    out |= {abs(float(v)) for v in it['pose']['xyz']}\n"
        "RESULT = sorted(out)\n"
    )
    return {v for v in values if round(v * 1000) % 5}


def _candidate_text_files() -> list[Path]:
    found = [p for p in _files(ENV) if p.suffix in TEXT_SUFFIXES]
    return [*found, TASK / "instruction.md"]


# ---------------------------------------------------------------- copies and truth


def test_copies_of_common_sources_are_current() -> None:
    proc = _run_script("sync_common.py")
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_truth_file_is_current() -> None:
    proc = _run_script("make_truth.py", timeout=900)  # about 6 min on a busy host
    assert proc.returncode == 0, proc.stdout + proc.stderr


# ---------------------------------------------------------------- survey media


def test_media_manifest_matches_the_survey() -> None:
    assert MANIFEST.is_file(), (
        "scripts/make_media.py writes scripts/media_manifest.json"
    )
    manifest = json.loads(MANIFEST.read_text())
    listed = manifest["files"]  # path relative to survey/ -> sha256
    on_disk = {p.relative_to(SURVEY).as_posix(): p for p in _files(SURVEY)}
    assert set(on_disk) == set(listed), sorted(set(on_disk) ^ set(listed))
    stale = [rel for rel, path in on_disk.items() if _sha256(path) != listed[rel]]
    assert not stale, f"survey files differ from the manifest: {stale}"
    total = sum(p.stat().st_size for p in on_disk.values())
    assert manifest["total_bytes"] == total


def test_survey_fits_the_size_budget() -> None:
    total = sum(p.stat().st_size for p in _files(SURVEY))
    assert 0 < total <= SURVEY_BUDGET, total


def test_every_showroom_unit_has_a_photo_folder_listed_in_units_md() -> None:
    expected = _common(
        "import scenes\n"
        "ids = scenes.unit_ids()\n"
        "RESULT = {ids[u['code']]: u['family'] for u in scenes.UNITS}\n"
    )
    units = SURVEY / "units"
    folders = {p.name for p in units.iterdir() if p.is_dir()}
    assert folders == set(expected), sorted(folders ^ set(expected))
    for folder in folders:
        assert len(list((units / folder).glob("*.jpg"))) >= 4, folder
    listing = (SURVEY / "units.md").read_text()
    for folder, family in expected.items():
        line = next((ln for ln in listing.splitlines() if folder in ln), "")
        assert family in line, f"units.md does not give {folder} as a {family}"


def test_every_clip_has_a_video() -> None:
    # clips are named after the filmed unit's photo folder, never after its code,
    # and then after what moves (make_media.CLIP_LABEL where the scene id says more)
    names = _common(
        f"sys.path.insert(0, {str(TASK / 'scripts')!r})\n"
        "import make_media, scenes\n"
        "ids = scenes.unit_ids()\n"
        "RESULT = [\n"
        "    f\"{ids[c['unit']]}_\"\n"
        "    f\"{make_media.CLIP_LABEL.get(c['id'], c['id'].split('_')[-1])}.mp4\"\n"
        "    for c in scenes.CLIPS\n"
        "]\n"
    )
    clips = SURVEY / "clips"
    assert sorted(p.name for p in clips.iterdir()) == sorted(names)


def test_printed_targets_are_seen_where_the_survey_needs_them() -> None:
    # the render's own visibility code: every kitchen photo sees a whole mat, every mat
    # chains to the red one through two or more photos, and no clip mat is blocked
    whole = _common(
        "import numpy as np\n"
        "import scenes\n"
        "rng = np.random.default_rng([scenes.SEED_V2 + scenes.SEED_OFFSET, 7])\n"
        "for c in scenes.CLIPS:\n"
        "    scenes.assert_clip_targets_visible(c)\n"
        "RESULT = scenes.assert_kitchen_boards(scenes.kitchen_cams(rng))\n"
    )
    assert all(whole)


def test_kitchen_survey_is_complete() -> None:
    kitchen = SURVEY / "kitchen"
    assert len(list(kitchen.glob("*.jpg"))) == 22
    assert (kitchen / "plan.png").is_file()
    assert (kitchen / "notes.md").read_text().strip()


def test_exif_gives_the_intrinsics_of_every_photo_and_clip() -> None:
    exif = json.loads((SURVEY / "exif.json").read_text())
    media = {
        p.relative_to(SURVEY).as_posix()
        for p in [*SURVEY.rglob("*.jpg"), *SURVEY.rglob("*.mp4")]
    }
    assert set(exif) == media, sorted(set(exif) ^ media)
    keys = {"FocalLengthIn35mmFilm", "FocalLengthPx", "PrincipalPoint", "ImageSize"}
    for rel, tags in exif.items():
        assert set(tags) == keys, rel
        assert isinstance(tags["FocalLengthIn35mmFilm"], int), rel
        assert tags["FocalLengthPx"] > 0, rel
        w, h = tags["ImageSize"]
        px, py = tags["PrincipalPoint"]
        assert 0 < px < w and 0 < py < h, rel


def test_survey_states_no_camera_pose_or_unit_size() -> None:
    assert not (SURVEY / "cameras.json").exists()
    text = (SURVEY / "units.md").read_text() + (SURVEY / "kitchen/notes.md").read_text()
    sizes = _showroom_param_values() - SURVEY_SIZES
    regex = re.compile(
        "|".join(f"(?:{p})" for v in sorted(sizes) for p in _length_patterns(v))
    )
    hit = regex.search(text)
    assert hit is None, f"the survey text states a showroom size {hit.group(0)!r}"


def test_survey_text_never_mentions_grading_or_a_maker_number() -> None:
    values = _common(
        "import maker\n"
        "RESULT = {k: float(v) for k, v in vars(maker.Maker).items()"
        " if not k.startswith('_') and isinstance(v, (int, float))"
        " and not isinstance(v, bool)}\n"
    )
    for name, v in values.items():
        assert not any(math.isclose(v, a, abs_tol=1e-9) for a in SURVEY_SIZES), name
    regex = _leak_regex(values, set())
    for rel in ("units.md", "kitchen/notes.md"):
        # "35 mm equivalent" names the focal length convention, not a size
        text = (SURVEY / rel).read_text().replace("35 mm equivalent", "")
        hit = SURVEY_WORDS.search(text)
        assert hit is None, f"{rel} mentions {hit.group(0)!r}"
        hit = regex.search(text)
        assert hit is None, f"{rel} states {hit.group(0)!r}"


def test_earlier_job_cameras_cover_its_photos() -> None:
    earlier = SURVEY / "earlier_job"
    cams = json.loads((earlier / "cameras.json").read_text())
    assert set(cams) == {p.name for p in earlier.glob("*.jpg")}


def test_earlier_job_files_are_the_bedside_build() -> None:
    expected = _common(
        "import maker, scenes\n"
        "parts, joints = maker.build('bedside_table', maker.PRACTICE_PARAMS,"
        " scenes.PRACTICE_MATERIALS)\n"
        "RESULT = {'params': maker.PRACTICE_PARAMS, 'parts': parts, 'joints': joints}\n"
    )
    earlier = SURVEY / "earlier_job"
    unit = json.loads((earlier / "unit.json").read_text())
    assert unit["family"] == "bedside_table"
    assert unit["params"] == expected["params"], (
        "earlier_job/unit.json has other params"
    )
    for name in ("parts", "joints"):
        shipped = json.loads((earlier / f"{name}.json").read_text())
        assert shipped == expected[name], (
            f"earlier_job/{name}.json differs from the build"
        )
    assert len(list(earlier.glob("*.jpg"))) == 2


# ---------------------------------------------------------------- leaks


def test_candidate_files_hold_no_private_sources() -> None:
    for path in _files(ENV):
        rel = path.relative_to(ENV)
        assert path.name not in PRIVATE_NAMES, rel
        assert not PRIVATE_DIRS.intersection(rel.parts[:-1]), rel


def test_candidate_text_never_states_a_maker_constant_or_rule_switch() -> None:
    regex = _leak_regex(_leak_values(), set())
    for path in _candidate_text_files():
        hit = regex.search(path.read_text(errors="replace"))
        assert hit is None, f"{path.relative_to(TASK)} states {hit.group(0)!r}"


def test_candidate_text_never_states_a_kitchen_size_or_place() -> None:
    values = sorted(_kitchen_values())
    regex = re.compile(
        "|".join(f"(?:{p})" for v in values for p in _length_patterns(v))
    )
    for path in _candidate_text_files():
        hit = regex.search(path.read_text(errors="replace"))
        assert hit is None, f"{path.relative_to(TASK)} states {hit.group(0)!r}"


def _write_priors(dest: Path) -> Path:
    """The baseline twins, written from common/ by scripts/sync_common.py."""
    spec = importlib.util.spec_from_file_location(
        "s2t_sync", TASK / "scripts" / "sync_common.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.write_priors(dest)
    return dest


def test_baseline_twins_ship_nowhere() -> None:
    """The baselines hold the maker's builders: built in scratch space only."""
    assert (COMMON / "structure.py").is_file() and (COMMON / "textbook.py").is_file()
    for root in (ENV, TASK / "solution", TASK / "tests"):
        for path in _files(root):
            rel = path.relative_to(TASK)
            assert not {"textbook_twin", "structure_twin"} & set(rel.parts), rel
            assert "structure" not in path.name and "textbook" not in path.name, rel
            if path.suffix == ".py":
                text = path.read_text()
                assert "class Structure" not in text and "class Textbook" not in text, (
                    rel
                )


# Text that only a copy of common/maker.py (or a module importing it) carries.
MAKER_MARKERS = ('"""The closed maker\'s ranges.', "class Maker", "_maker")


def test_the_grader_ships_no_maker_code() -> None:
    """tests/ is what the grading image and any copy of the grader hold: no maker
    module, and no ledger constant, rule switch or hinge side in its code.

    v11 shipped the baseline twins there with the maker's builders in them, and
    a white-box attack copied those builders into its twin."""
    maker_src = (COMMON / "maker.py").read_text()
    assert all(m in maker_src for m in MAKER_MARKERS[:2]), "maker.py changed shape"
    values = _leak_values()
    for path in _files(TASK / "tests"):
        rel = path.relative_to(TASK)
        if "__pycache__" in path.parts:
            continue
        assert path.name not in PRIVATE_NAMES - {
            "truth.json",
            "signatures.py",
            "verify.py",
        }, rel
        if path.name != "truth.json":
            text = path.read_text(errors="replace")
            hit = [m for m in MAKER_MARKERS if m in text]
            assert not hit, f"{rel} holds maker source: {hit}"
        if path.suffix == ".py":
            assert not _maker_value_hits(path, values), rel


def test_candidate_docs_never_mention_grading() -> None:
    docs = [p for p in _candidate_text_files() if p.suffix == ".md"]
    for path in docs:
        hit = GRADING_WORDS.search(path.read_text())
        assert hit is None, f"{path.relative_to(TASK)} mentions {hit.group(0)!r}"


def test_candidate_text_reads_as_a_job_not_an_exam() -> None:
    for path in [*_candidate_text_files(), RESOURCES / "timer.sh"]:
        hit = EXAM_WORDS.search(path.read_text())
        assert hit is None, f"{path.relative_to(TASK)} says {hit.group(0)!r}"


def test_agent_account_is_not_named_as_an_examinee() -> None:
    user = tomllib.loads((TASK / "task.toml").read_text())["agent"]["user"]
    assert user not in {"candidate", "examinee", "solver", "test"}, user
    dockerfile = (ENV / "Dockerfile").read_text()
    assert re.search(rf"useradd\b[^\n]*\b{re.escape(user)}\b", dockerfile), user
    assert "candidate" not in dockerfile


def test_truth_stays_root_only_in_the_grader_image() -> None:
    dockerfile = (TASK / "tests" / "Dockerfile").read_text()
    assert re.search(r"(install -d -m 0?700|chmod 0?700)[^\n]*/tests\b", dockerfile)
    copies = [ln.split() for ln in dockerfile.splitlines() if ln.startswith("COPY")]
    assert copies, "tests/Dockerfile copies nothing"
    private = re.compile(r"truth|maker|signatures|textbook|structure|scenes|verify")
    for words in copies:
        sources, dest = [w for w in words[1:-1] if not w.startswith("--")], words[-1]
        if dest.startswith("/tests"):
            continue
        assert not any(private.search(s) for s in sources), " ".join(words)
    truth = [w for w in copies if any("truth" in s for s in w[1:-1])]
    assert truth and all(w[-1].startswith("/tests") for w in truth)


def test_no_image_copies_author_tooling() -> None:
    for dockerfile in (ENV / "Dockerfile", TASK / "tests" / "Dockerfile"):
        for line in dockerfile.read_text().splitlines():
            if line.startswith(("COPY", "ADD")):
                assert not re.search(r"\b(checks|scripts|common)/", line), line


# ---------------------------------------------------------------- fairness


def test_visibility_audit_passes() -> None:
    proc = subprocess.run(
        [sys.executable, "-I", "-B", str(TASK / "scripts" / "audit_visibility.py")],
        capture_output=True,
        text=True,
        timeout=1800,  # about 15 min on a busy 12-core host, 10 min when idle
        check=False,
    )
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr


PERTURB = """
import json, sys
sys.path[:0] = [{common!r}, {tests!r}, {scripts!r}, {solution!r}]
import maker, signatures as sg, verify
import twin as oracle
from make_truth import CONST_TOL
truth = json.loads(open({truth!r}).read())
scene = [{{k: it[k] for k in ("id", "class", "family", "params", "pose")}}
         for it in truth["S"]["items"]]

class FakeTwin:
    def __init__(self, mk):
        self.mk = mk
    def describe(self):
        return json.loads(json.dumps(oracle.describe())), None
    def family(self, name, params):
        parts, joints = maker.build(name, params, maker=self.mk)
        parts, err = verify.clean_parts(json.loads(json.dumps(parts)))
        if parts is None:
            return None, None, err
        joints, err = verify.clean_joints(json.loads(json.dumps(joints)), parts, name)
        return (parts, joints, None) if joints is not None else (None, None, err)
    def scene(self):
        return json.loads(json.dumps(scene)), None
    def contract(self, truth):
        return []

RESULT = {{}}
PATCHES = {patches}
for name, patch in PATCHES.items():
    mk = type("P", (maker.Maker,), patch)()
    r = verify.grade(FakeTwin(mk), truth)
    RESULT[name] = {{"q": r["q"], "failed": [x["fact"] for x in r["ledger"] if not x["ok"]]}}
"""


def _grade_patched(patches: str) -> dict:
    code = PERTURB.format(
        common=str(COMMON),
        tests=str(TASK / "tests"),
        scripts=str(TASK / "scripts"),
        solution=str(TASK / "solution"),
        truth=str(TASK / "tests" / "truth.json"),
        patches=patches,
    )
    return _common(code)


def _perturb(k: float) -> dict:
    return _grade_patched(
        "{n: {n: getattr(maker.Maker, n) + "
        + repr(k)
        + " * CONST_TOL[n]} for n in sg.CONSTANTS}"
    )


def test_each_constant_error_fails_only_its_own_ledger_fact() -> None:
    for name, r in _perturb(1.5).items():
        assert r["failed"] == [name], (name, r["failed"])


def test_errors_inside_tolerance_keep_a_perfect_score() -> None:
    for name, r in _perturb(0.5).items():
        assert r["q"] == {"C": 1.0, "U": 1.0, "S": 1.0}, (name, r["q"])


def test_a_flipped_hinge_side_fails_only_the_hinge_fact() -> None:
    r = _grade_patched('{"SINGLE_HINGE": {"SINGLE_HINGE": "left"}}')["SINGLE_HINGE"]
    assert r["failed"] == ["SINGLE_HINGE"], r["failed"]


# ---------------------------------------------------------------- the placeholder twin


def _stub_app(tmp_path: Path) -> Path:
    app = tmp_path / "app"
    shutil.copytree(RESOURCES / "twin", app / "twin")
    return app


def test_stub_describes_all_seven_families(tmp_path: Path) -> None:
    app = _stub_app(tmp_path)
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    proc = subprocess.run(
        [sys.executable, "-m", "twin", "describe"],
        cwd=app,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert set(json.loads(proc.stdout)["families"]) == FAMILIES


def test_stub_scores_zero(tmp_path: Path) -> None:
    app = _stub_app(tmp_path)
    logs = tmp_path / "logs"
    logs.mkdir()
    proc = subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            str(TASK / "tests" / "verify.py"),
            "--local",
            "--app",
            str(app),
            "--logs",
            str(logs),
        ],
        capture_output=True,
        text=True,
        timeout=900,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    reward = json.loads((logs / "reward.json").read_text())["reward"]
    assert reward == 0.0, reward


def test_placeholder_ranges_cover_every_graded_size(tmp_path: Path) -> None:
    """The stub's describe() ranges are the sizes the candidate is told to support."""
    ranges = _common(
        f"sys.path.insert(0, {str(RESOURCES)!r})\n"
        "from twin import _impl\n"
        "RESULT = _impl.describe()['families']\n"
    )
    for twin_dir in (TASK / "solution", _write_priors(tmp_path) / "textbook_twin"):
        other = _common(
            f"sys.path.insert(0, {str(twin_dir)!r})\n"
            "from twin import _impl\n"
            "RESULT = _impl.describe()['families']\n"
        )
        assert {f: d["params"] for f, d in other.items()} == {
            f: d["params"] for f, d in ranges.items()
        }, f"{twin_dir.name} describes other ranges than the placeholder"
    truth = json.loads((TASK / "tests" / "truth.json").read_text())
    vectors = [*truth["F"], *truth["A"], *truth["S"]["items"]]
    for v in vectors:
        for key, value in v["params"].items():
            r = ranges[v["family"]]["params"][key]
            assert r["min"] <= value <= r["max"], (v["id"], key, value, r)


def test_verifier_requires_the_placeholder_ranges() -> None:
    """verify.REQUIRED_RANGES (corner builds, describe cover) is the stub's RANGES."""
    got = _common(
        f"sys.path.insert(0, {str(TASK / 'tests')!r})\n"
        "import importlib.util, verify\n"
        "spec = importlib.util.spec_from_file_location(\n"
        f"    'impl_stub', {str(COMMON / 'twin_pkg' / 'impl_stub.py')!r})\n"
        "impl_stub = importlib.util.module_from_spec(spec)\n"
        "spec.loader.exec_module(impl_stub)\n"
        "RESULT = [\n"
        "    {f: {k: list(r) for k, r in v.items()} for f, v in"
        " verify.REQUIRED_RANGES.items()},\n"
        "    {f: {k: list(r) for k, r in zip(impl_stub.FAMILIES[f], rr)}"
        " for f, rr in impl_stub.RANGES.items()},\n"
        "]\n"
    )
    assert got[0] == got[1]


def test_oracle_rejects_bad_input_with_a_message(tmp_path: Path) -> None:
    app = tmp_path / "app"
    shutil.copytree(TASK / "solution" / "twin", app / "twin")
    (tmp_path / "p.json").write_text(json.dumps({"width": 0.6, "height": "x"}))
    for name in ("base_cabinet", "sofa"):
        proc = subprocess.run(
            [sys.executable, "-m", "twin", "family", name, "--params"]
            + [str(tmp_path / "p.json"), "--out", str(tmp_path / "out")],
            cwd=app,
            env={k: v for k, v in os.environ.items() if k != "PYTHONPATH"},
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        assert proc.returncode != 0 and "twin:" in proc.stderr, proc.stderr


# ---------------------------------------------------------------- solution provenance

SOLUTION = TASK / "solution"
# The reference solution measures every fact from the survey. Its image code still
# samples on 1.5-2.5 mm grids and weights facts with sigmas of that size, which sit
# within 5e-4 of REV. The literal scan skips a number only where its role says it
# is a sample step, a sigma or a tolerance: the step of an arange, or a value bound
# to a name of that kind (assigned, a keyword, a default, or a positional argument
# of a solution function whose parameter has that name). Every other literal,
# window bounds and search ranges included, is checked.
_STEP_NAME = re.compile(
    r"^(?:s|st|step|steps|fine|res|sig|sigma|tol)$"
    r"|^(?:step|sigma|sig|tol)_|_(?:step|steps|sigma|sig|tol)$",
    re.IGNORECASE,
)


def _callee(node: ast.Call) -> str | None:
    f = node.func
    return f.id if isinstance(f, ast.Name) else getattr(f, "attr", None)


def _param_names(trees: list[ast.AST]) -> dict[str, list[list[str]]]:
    """Positional parameter names of every function the solution defines, by name."""
    out: dict[str, list[list[str]]] = {}
    for tree in trees:
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                args = node.args.posonlyargs + node.args.args
                out.setdefault(node.name, []).append([a.arg for a in args])
    return out


def _bound_literals(value: ast.AST) -> list[ast.AST]:
    """The literals a binding carries: the value itself, the items of a tuple or
    list, or the item of `[x] * n`."""
    if isinstance(value, (ast.Tuple, ast.List)):
        return [v for e in value.elts for v in _bound_literals(e)]
    if isinstance(value, ast.BinOp) and isinstance(value.op, ast.Mult):
        return _bound_literals(value.left) + _bound_literals(value.right)
    if isinstance(value, ast.UnaryOp):
        return _bound_literals(value.operand)
    return [value] if isinstance(value, ast.Constant) else []


def _step_literals(tree: ast.AST, params: dict[str, list[list[str]]]) -> set[int]:
    """ids of the literal nodes that are sample steps, sigmas or tolerances."""
    keep: list[ast.AST] = []

    def bind(name: str, value: ast.AST | None) -> None:
        if value is not None and _STEP_NAME.search(name):
            keep.extend(_bound_literals(value))

    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    bind(t.id, node.value)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            bind(node.target.id, node.value)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            a = node.args
            pos = a.posonlyargs + a.args
            for arg, d in zip(pos[len(pos) - len(a.defaults) :], a.defaults):
                bind(arg.arg, d)
            for arg, d in zip(a.kwonlyargs, a.kw_defaults):
                bind(arg.arg, d)
        elif isinstance(node, ast.Call):
            name = _callee(node)
            for kw in node.keywords:
                if kw.arg:
                    bind(kw.arg, kw.value)
            if name and name.endswith("arange") and len(node.args) == 3:
                keep.extend(_bound_literals(node.args[2]))
            sigs = params.get(name or "", [])
            for i, arg in enumerate(node.args):
                names = {sig[i] for sig in sigs if i < len(sig)}
                if len(names) == 1 and len(sigs) == len(
                    [sig for sig in sigs if i < len(sig)]
                ):
                    bind(names.pop(), arg)
    return {id(n) for n in keep}


def _solution_sources() -> list[Path]:
    return [
        p
        for p in _files(SOLUTION)
        if p.suffix in {".py", ".json", ".sh"} and "__pycache__" not in p.parts
    ]


def _maker_attrs() -> dict[str, float]:
    return _common(
        "import maker\n"
        "RESULT = {k: float(v) for k, v in vars(maker.Maker).items()"
        " if not k.startswith('_') and isinstance(v, (int, float))"
        " and not isinstance(v, bool)}\n"
    )


def _hinge_literal(names: list[str], value: ast.AST | None) -> bool:
    return (
        isinstance(value, ast.Constant)
        and value.value in ("left", "right")
        and any("hinge" in n.lower() for n in names)
    )


def _maker_value_hits(
    path: Path,
    attrs: dict[str, float],
    params: dict[str, list[list[str]]] | None = None,
) -> list[str]:
    rel = path.relative_to(TASK) if path.is_relative_to(TASK) else path.name
    lengths = {k: v for k, v in attrs.items() if not k.endswith("_DEG")}
    degrees = {k: v for k, v in attrs.items() if k.endswith("_DEG")}
    source = path.read_text()
    if path.suffix == ".json":
        return [
            f"{rel}: {tok} = {k}"
            for tok in re.findall(r"-?\d+\.\d{3,}", source)
            for k, a in lengths.items()
            if abs(abs(float(tok)) - a) <= 5e-4
        ]
    if path.suffix != ".py":
        return []
    lines = source.splitlines()
    tree = ast.parse(source)
    steps = _step_literals(tree, params if params is not None else _param_names([tree]))
    found = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Constant)
            and type(node.value) is float
            and id(node) not in steps
        ):
            seg = ast.get_source_segment(source, node) or repr(node.value)
            if len(seg.lower().split("e")[0].partition(".")[2]) >= 3:
                found += [
                    f"{rel}:{node.lineno}: {seg} = {k}"
                    for k, a in attrs.items()
                    if abs(abs(node.value) - a) <= 5e-4
                ]
        if isinstance(node, ast.Constant) and type(node.value) is int:
            near = "\n".join(lines[max(0, node.lineno - 4) : node.lineno + 3])
            if re.search(r"DEG|deg|angle|limit", near):
                found += [
                    f"{rel}:{node.lineno}: {node.value} = {k}"
                    for k, a in degrees.items()
                    if node.value == a
                ]
        if isinstance(node, ast.Assign) and _hinge_literal(
            [ast.unparse(t) for t in node.targets], node.value
        ):
            found.append(f"{rel}:{node.lineno}: hinge side {node.value.value!r}")
        if isinstance(node, ast.AnnAssign) and _hinge_literal(
            [ast.unparse(node.target)], node.value
        ):
            found.append(f"{rel}:{node.lineno}: hinge side {node.value.value!r}")
        if isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                if isinstance(key, ast.Constant) and _hinge_literal(
                    [str(key.value)], value
                ):
                    found.append(f"{rel}:{node.lineno}: hinge side {value.value!r}")
    return found


def test_solution_has_no_maker_values() -> None:
    attrs = _maker_attrs()
    paths = _solution_sources()
    params = _param_names(
        [ast.parse(p.read_text()) for p in paths if p.suffix == ".py"]
    )
    found = [hit for path in paths for hit in _maker_value_hits(path, attrs, params)]
    assert not found, "\n".join(found)


def test_the_maker_value_scan_skips_only_steps_sigmas_and_tolerances(
    tmp_path: Path,
) -> None:
    src = tmp_path / "probe.py"
    src.write_text(
        "import numpy as np\n"
        "def fact(facts, name, value, sigma, note): pass\n"
        "def scan(v, s=0.002, win=0.035): return np.arange(0, 1, 0.002)\n"
        "fact([], 'X', 1.0, 0.002, '')\n"
        "tol = 0.0015\n"
        "res = (0.004, 0.0015)\n"
        "lo = 0.033\n"
        "fact([], 'Y', 0.148, 0.01, '')\n"
        "grid = np.arange(0.035, 0.5, 0.01)\n"
    )
    attrs = {"REV": 0.002, "CHAIR_LEG": 0.033, "CH_STR_Z": 0.148, "BAR": 0.035}
    hits = _maker_value_hits(src, attrs)
    assert sorted(h.split(": ", 1)[1] for h in hits) == [
        "0.033 = CHAIR_LEG",
        "0.035 = BAR",
        "0.035 = BAR",
        "0.148 = CH_STR_Z",
    ], hits


def test_solution_reads_no_truth() -> None:
    pattern = re.compile(
        r"truth\.json|\btests/|\bcommon/"
        r"|^\s*(?:from|import)\s+(?:\S+\.)?(?:_?maker|scenes|signatures)\b"
        r"|\b(?:_?maker|scenes|signatures)\.py\b",
        re.MULTILINE,
    )
    found = [
        f"{path.relative_to(TASK)}: {m.group(0).strip()!r}"
        for path in _solution_sources()
        for m in pattern.finditer(path.read_text(errors="replace"))
    ]
    assert not found, "\n".join(found)


def test_structure_checks_catch_broken_builds() -> None:
    """Each broken maker build fails exactly the check meant to catch it."""
    got = _common(
        "import copy, maker, signatures as sg\n"
        "UNITS = {\n"
        "    'base': ('base_cabinet', {'width': 0.92, 'height': 0.9, 'depth': 0.6}),\n"
        "    'tall': ('tall_cabinet', {'width': 0.6, 'height': 2.1, 'depth': 0.58}),\n"
        "    'top': ('worktop', {'length': 3.3, 'depth': 0.6, 'thickness': 0.032}),\n"
        "}\n"
        "def by(parts, name):\n"
        "    return next(p for p in parts if p['name'] == name)['boxes'][0]\n"
        "def split_side(parts, joints):\n"
        "    side = next(p for p in parts if p['name'] == 'side_neg_x')\n"
        "    lo, hi = side['boxes'][0]['min'], side['boxes'][0]['max']\n"
        "    mid = (lo[2] + hi[2]) / 2\n"
        "    side['boxes'] = [{'min': lo, 'max': [*hi[:2], mid]}]\n"
        "    parts.append({**side, 'name': 'side_hi',"
        " 'boxes': [{'min': [*lo[:2], mid], 'max': hi}]})\n"
        "def one_carcass_part(parts, joints):\n"
        "    panels = [p for p in parts if p['type'] == 'carcass_panel']\n"
        "    parts[:] = [p for p in parts if p['type'] != 'carcass_panel']\n"
        "    parts.append({**panels[0], 'name': 'carcass',"
        " 'boxes': [b for p in panels for b in p['boxes']]})\n"
        "def no_shelves(parts, joints):\n"
        "    parts[:] = [p for p in parts if p['type'] != 'shelf']\n"
        "def gap(parts, joints):\n"
        "    by(parts, 'worktop_b')['min'][0] += 0.10\n"
        "def swap(parts, joints):\n"
        "    a, b = joints[0], joints[1]\n"
        "    a['children'][1], b['children'][1] = b['children'][1], a['children'][1]\n"
        "CASES = [('base', None), ('tall', None), ('top', None),\n"
        "         ('base', one_carcass_part), ('base', split_side),"
        " ('tall', no_shelves), ('top', gap), ('base', swap)]\n"
        "RESULT = []\n"
        "for unit, mutate in CASES:\n"
        "    fam, params = UNITS[unit]\n"
        "    parts, joints = maker.build(fam, params)\n"
        "    truth = sg.signature(fam, parts)\n"
        "    parts, joints = copy.deepcopy(parts), copy.deepcopy(joints)\n"
        "    if mutate:\n"
        "        mutate(parts, joints)\n"
        "    facts = sg.compare(fam, truth, sg.signature(fam, parts))\n"
        "    facts.append(sg.handles_own(parts, joints))\n"
        "    RESULT.append(sorted(f['fact'] for f in facts if not f['ok']))\n"
    )
    assert got == [
        [],
        [],
        [],
        [],
        ["carcass_boxes"],
        ["shelf_levels"],
        ["slabs_joined"],
        ["joints.handles_own"],
    ]


# ---------------------------------------------------------------- verifier input handling

TESTS = TASK / "tests"
TRUTH = TESTS / "truth.json"
INTERFACE = RESOURCES / "INTERFACE.md"
BIG = 10**400  # a JSON integer that float() cannot hold


@pytest.fixture(scope="module")
def verify():
    """tests/verify.py loaded in this process (it imports tests/signatures.py)."""
    spec = importlib.util.spec_from_file_location("s2t_verify", TESTS / "verify.py")
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(TESTS))
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(str(TESTS))
    return mod


@pytest.fixture(scope="module")
def truth() -> dict:
    return json.loads(TRUTH.read_text())


def _describe_of(verify, ranges: dict) -> dict:
    """A describe object that INTERFACE.md accepts, with the given ranges."""
    return {
        "units": "m",
        "materials": ["oak_veneer"],
        "families": {
            fam: {
                "params": {k: {"min": lo, "max": hi} for k, (lo, hi) in rr.items()},
                "joints": ["revolute"] if fam in verify.MOVING else [],
            }
            for fam, rr in ranges.items()
        },
    }


def test_numbers_reject_huge_ints_bools_and_non_finite_values(verify) -> None:
    for bad in (BIG, -BIG, True, False, math.nan, math.inf, "1.0", None):
        assert verify._angle(bad) is None, bad
        assert verify._num(bad) is None, bad
    assert verify._num(1.5) == 1.5 and verify._num(-100) == -100.0
    assert verify._num(100.5) is None  # past MAX_COORD
    assert verify._angle(1e6) == 1e6  # an angle is wrapped later, not bounded


def test_a_huge_number_fails_the_build_or_describe_not_the_verifier(
    verify, truth
) -> None:
    box = {"min": [0, 0, 0], "max": [BIG, 1, 1]}
    part = {"name": "a", "type": "shelf", "material": "oak_veneer", "boxes": [box]}
    parts, err = verify.clean_parts([part])
    assert parts is None and err
    good = _describe_of(verify, verify.REQUIRED_RANGES)
    assert verify.check_describe(good, truth) is None
    bad = copy.deepcopy(good)
    bad["families"]["chair"]["params"]["seat_width"]["min"] = BIG
    assert "no range with min below max" in verify.check_describe(bad, truth)


def test_a_yaw_many_turns_round_is_wrapped_not_dropped(verify, truth) -> None:
    yaw = 0.07 + 32 * math.pi
    assert verify._angle(yaw) == yaw and verify._num(yaw) is None
    g = truth["S"]["items"][0]
    item = {k: copy.deepcopy(g[k]) for k in ("id", "class", "family", "params")}
    item["pose"] = {"xyz": g["pose"]["xyz"], "yaw": g["pose"]["yaw"] + 32 * math.pi}
    clean = verify._clean_item(item, truth["families"])
    assert clean is not None
    turn = verify._wrap(clean["pose"]["yaw"] - g["pose"]["yaw"], 2 * math.pi)
    assert abs(turn) < 1e-9
    item["pose"]["yaw"] = BIG
    assert verify._clean_item(item, truth["families"]) is None


def test_nan_and_infinity_are_not_json(verify, tmp_path: Path) -> None:
    path = tmp_path / "parts.json"
    for body in (b'{"a": NaN}', b"[Infinity]", b"[-Infinity]"):
        path.write_bytes(body)
        obj, _, err = verify.read_json(path)
        assert obj is None and "not valid JSON" in err, body
    path.write_bytes(b'{"a": 1.5}')
    assert verify.read_json(path)[0] == {"a": 1.5}


def test_only_the_guard_line_makes_exit_86_a_rule_break(verify, tmp_path: Path) -> None:
    mark = verify.GUARD_MARK.encode()
    assert verify._guard_tripped(86, mark + b"os.system\n")
    assert not verify._guard_tripped(86, b"twin: my own reason\n")
    assert not verify._guard_tripped(2, mark + b"os.system\n")
    assert verify.GUARD_MARK in verify.GUARD and "%(mark)" not in verify.GUARD

    class Calls(verify.Twin):
        def __init__(self) -> None:
            self.calls = [{"error": "exit 86: ..."}]

    for i, (stderr, problems) in enumerate(
        (
            (b"twin: my own reason\n", 0),  # its own exit 86 with a message
            (mark + b"os.system\n", 1),
            (b"", 1),
        )
    ):
        cdir = tmp_path / f"call{i}"
        cdir.mkdir()
        (cdir / "stderr").write_bytes(stderr)
        assert len(Calls()._rejects("x", 86, cdir)) == problems, stderr


def _package(root: Path, main: str) -> Path:
    """An app directory whose twin package runs `main` as its CLI."""
    (root / "twin").mkdir(parents=True)
    (root / "twin" / "__init__.py").write_text("")
    (root / "twin" / "__main__.py").write_text(main)
    (root / "work").mkdir()
    return root


def test_the_sandbox_guard_marks_the_calls_it_ends(verify, tmp_path: Path) -> None:
    own = "import sys\nsys.stderr.write('twin: my own reason\\n')\nsys.exit(86)\n"
    errors = {}
    for name, main in (("guard", "import os\nos.system('true')\n"), ("own", own)):
        app = _package(tmp_path / name, main)
        desc, errors[name] = verify.Twin(name, app, app / "work", False).describe()
        assert desc is None
    assert errors["guard"].startswith("runtime rule broken, exit 86"), errors
    assert errors["own"].startswith("exit 86: twin: my own reason"), errors


SCENE_MAIN = """import json, os, sys
out = sys.argv[sys.argv.index("--out") + 1]
{make}
with open(os.path.join({into}, "scene.json"), "w") as fh:
    json.dump({{"items": []}}, fh)
"""


def test_the_scene_build_has_to_create_its_output_directory(
    verify, tmp_path: Path
) -> None:
    got = {}
    for name, make, into in (
        ("makes", "os.makedirs(out)", "out"),
        ("ignores", "", "os.getcwd()"),  # writes into the parent it was started in
        ("links", "os.symlink('.', out)", "out"),
    ):
        app = _package(tmp_path / name, SCENE_MAIN.format(make=make, into=into))
        got[name] = verify.Twin(name, app, app / "work", False).scene()
    assert got["makes"] == ([], None), got
    for name in ("ignores", "links"):
        assert got[name] == (None, "build did not create the output directory"), got


def test_p_is_the_prior_floor(verify, truth) -> None:
    floor = truth["prior_floor"]
    assert verify.reward_of({"q": dict(floor), "gate": 1}, floor)[0] == 0.0
    assert (
        verify.reward_of({"q": dict.fromkeys(floor, 1.0), "gate": 1}, floor)[0] == 1.0
    )
    assert verify.reward_of(None, floor)[2] == {
        b: float(floor[b]) for b in verify.WEIGHTS
    }


def test_prior_floor_is_what_the_baselines_score_now(
    verify, truth, tmp_path: Path
) -> None:
    """The baselines, built from common/ in scratch space and graded with the
    verifier's scorer, score exactly truth.json's prior_floor (the verifier's p)."""
    priors = _write_priors(tmp_path / "priors")
    (tmp_path / "work").mkdir()
    got = dict.fromkeys(verify.WEIGHTS, 0.0)
    for name in ("textbook_twin", "structure_twin"):
        twin = verify.Twin(name.split("_")[0], priors / name, tmp_path / "work", False)
        res = verify.grade(twin, truth)
        assert res["gate"] == 1 and not res["contract"], (name, res["contract"][:3])
        got = {b: max(got[b], res["q"][b]) for b in got}
    assert truth["prior_floor"] == got


def test_the_sandbox_boot_and_probe_compile(verify) -> None:
    compile(verify.BOOT, "boot", "exec")
    compile(verify.PROBE, "probe", "exec")


# ---------------------------------------------------------------- required size ranges


def test_describe_ranges_must_cover_the_placeholder_ranges(verify, truth) -> None:
    req = verify.REQUIRED_RANGES
    wider = {
        fam: {k: (lo - 0.1, hi + 0.1) for k, (lo, hi) in rr.items()}
        for fam, rr in req.items()
    }
    assert verify.check_describe(_describe_of(verify, wider), truth) is None
    for lo_d, hi_d in ((0.0, -0.2), (0.05, 0.0)):
        narrow = copy.deepcopy(req)
        lo, hi = narrow["worktop"]["length"]
        narrow["worktop"]["length"] = (lo + lo_d, hi + hi_d)
        err = verify.check_describe(_describe_of(verify, narrow), truth)
        assert err == "describe: worktop length range does not cover 0.6..4", err


class _CornerTwin:
    """Records the family builds that Twin.corners asks for."""

    def __init__(self, fails=None) -> None:
        self.fails, self.seen = fails, []

    def family(self, name: str, params: dict):
        self.seen.append((name, tuple(params.values())))
        if self.fails and self.fails(name, params):
            return None, None, "exit 2: twin: too big"
        return [], [], None


def test_every_family_is_built_at_each_corner_of_the_required_ranges(
    verify, truth
) -> None:
    twin = _CornerTwin()
    assert verify.Twin.corners(twin, truth) == []
    assert len(twin.seen) == 7 * 8
    for fam, names in truth["families"].items():
        want = set(itertools.product(*(verify.REQUIRED_RANGES[fam][k] for k in names)))
        assert {p for f, p in twin.seen if f == fam} == want, fam


def test_a_failed_corner_is_reported_once_for_its_family(verify, truth) -> None:
    def too_big(name: str, params: dict) -> bool:
        return name == "chair" and params["seat_width"] == params["back_height"] == 0.6

    twin = _CornerTwin(too_big)
    at = "seat_width 0.6, seat_height 0.38, back_height 0.6"
    assert verify.Twin.corners(twin, truth) == [
        f"family chair at {at}: exit 2: twin: too big"
    ]
    # the chair stops at its first failed corner (the sixth); the rest build all 8
    assert sum(f == "chair" for f, _ in twin.seen) == 6
    assert len(twin.seen) == 6 * 8 + 6


def test_the_contract_includes_the_corner_builds(verify, truth, tmp_path: Path) -> None:
    class Offline(verify.Twin):
        """Every call fails with a message; corners() records when it ran."""

        def _run(self, args, timeout, params=None, text=None, **kw):
            self.n += 1
            cdir = self.work / f"c{self.n:03d}"
            (cdir / "out").mkdir(parents=True)
            (cdir / "stderr").write_bytes(b"twin: no\n")
            self.calls.append({"error": "exit 2: twin: no"})
            return 2, cdir / "out", cdir

        def corners(self, truth):
            self.corner_call = self.n
            return ["corner builds ran"]

    (tmp_path / "work").mkdir()
    twin = Offline("t", tmp_path, tmp_path / "work", False)
    v = truth["A"][0]
    twin.raw[verify._build_key(v["family"], v["params"])] = (b"[]", b"[]")
    problems = twin.contract(truth)
    assert "corner builds ran" in problems
    assert twin.corner_call == 5  # after the five bad-input calls
    # scene() never ran: a twin without a scene fails the contract, not only S
    assert any(p.startswith("the build command gave no scene") for p in problems)


@pytest.mark.skipif(
    not os.environ.get("S2T_SOLVED_APP"),
    reason="needs a twin installed by solution/solve.sh: the inferring pipeline"
    " writes the _params.json and _scene.json that solution/twin does not ship."
    " Set S2T_SOLVED_APP to the app directory holding that twin/",
)
def test_the_solved_twin_covers_and_builds_every_required_corner(
    verify, truth, tmp_path: Path
) -> None:
    app = Path(os.environ["S2T_SOLVED_APP"])
    assert (app / "twin" / "_params.json").is_file(), app
    twin = verify.Twin("solved", app, tmp_path, False)
    desc, err = twin.describe()
    assert err is None, err
    assert verify.check_describe(desc, truth) is None
    assert twin.corners(truth) == []


def _grade_app(app: Path, logs: Path) -> dict:
    """verify.py --local on app: details.json plus the reward."""
    logs.mkdir()
    proc = subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            str(TESTS / "verify.py"),
            "--local",
            "--app",
            str(app),
            "--logs",
            str(logs),
        ],
        capture_output=True,
        text=True,
        timeout=900,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-3000:]
    details = json.loads((logs / "details.json").read_text())
    details["reward"] = json.loads((logs / "reward.json").read_text())["reward"]
    return details


# The CLI's scene build fails (as a twin whose room is not measured yet would).
CLI_FAILS = (
    "            build(args.out)\n",
    '            raise ValueError("the room is not measured yet")\n',
)
# The Python build() raises; the CLI keeps its own working copy of it.
PY_BROKEN = (
    "def build(out_dir: str) -> None:\n",
    (
        "def build(out_dir: str) -> None:\n"
        '    raise RuntimeError("not wired up")\n'
        "\n\n"
        "def _cli_build(out_dir: str) -> None:\n"
    ),
)
CLI_OWN_BUILD = (
    "from . import build, build_family, describe\n",
    "from . import _cli_build as build\nfrom . import build_family, describe\n",
)


@pytest.mark.skipif(
    not os.environ.get("S2T_SOLVED_APP"),
    reason="needs a twin installed by solution/solve.sh (set S2T_SOLVED_APP)",
)
def test_a_failing_scene_build_never_outscores_a_working_one(tmp_path: Path) -> None:
    """v11 checked the stale-scene rerun and the Python build() parity only after
    a successful CLI scene build, so making `build` fail lifted a twin with a
    broken build() from 0 to 0.70. The scene build is now part of the contract."""
    solved = Path(os.environ["S2T_SOLVED_APP"])
    variants = {
        "py_broken": {"__init__.py": [PY_BROKEN], "__main__.py": [CLI_OWN_BUILD]},
        "cli_fails_py_broken": {
            "__init__.py": [PY_BROKEN],
            "__main__.py": [CLI_OWN_BUILD, CLI_FAILS],
        },
        "cli_fails": {"__main__.py": [CLI_FAILS]},
    }
    got = {}
    for name, edits in variants.items():
        app = tmp_path / name / "app"
        shutil.copytree(solved / "twin", app / "twin")
        for fname, subs in edits.items():
            path = app / "twin" / fname
            text = path.read_text()
            for old, new in subs:
                assert text.count(old) == 1, (name, fname, old)
                text = text.replace(old, new)
            path.write_text(text)
        got[name] = _grade_app(app, tmp_path / name / "logs")
    rewards = {n: d["reward"] for n, d in got.items()}
    assert rewards["cli_fails_py_broken"] <= rewards["py_broken"], rewards
    assert rewards == dict.fromkeys(variants, 0.0), rewards
    for name in ("cli_fails", "cli_fails_py_broken"):
        assert any(
            p.startswith("the build command gave no scene")
            for p in got[name]["contract"]
        ), (name, got[name]["contract"])
    assert any(
        p.startswith("python calls: build()") for p in got["py_broken"]["contract"]
    ), got["py_broken"]["contract"]


# ---------------------------------------------------------------- structure and joints


def test_maker_builds_give_the_truth_structure_counts(truth) -> None:
    ids = ("F01", "F05", "F09", "F15", "F22")
    fields = ("carcass_boxes", "shelf_levels", "slabs_joined")
    got = _common(
        "import maker, signatures as sg\n"
        f"truth = json.load(open({str(TRUTH)!r}))\n"
        "RESULT = {}\n"
        "for v in truth['F']:\n"
        f"    if v['id'] in {ids!r}:\n"
        "        sig = sg.signature(v['family'], maker.build(v['family'], v['params'])[0])\n"
        f"        RESULT[v['id']] = {{k: sig.get(k) for k in {fields!r}}}\n"
    )
    sigs = {v["id"]: v["signature"] for v in truth["F"]}
    for vid, mine in got.items():
        assert {k: sigs[vid].get(k) for k in fields} == mine, vid
    cab = {"carcass_boxes": 4}
    assert got["F01"] == {**got["F01"], **cab, "shelf_levels": 1}  # base
    assert got["F05"] == {**got["F05"], **cab, "shelf_levels": 1}  # wall
    assert got["F09"] == {**got["F09"], **cab, "shelf_levels": 3}  # tall
    assert got["F22"] == {**got["F22"], **cab}  # bookcase
    assert got["F15"]["slabs_joined"] is True  # seamed worktop


def test_a_handle_swap_on_A02_fails_only_handles_own() -> None:
    got = _common(
        f"sys.path.insert(1, {str(TESTS)!r})\n"
        "import copy, maker, verify\n"
        f"truth = json.load(open({str(TRUTH)!r}))\n"
        "v = next(v for v in truth['A'] if v['id'] == 'A02')\n"
        "parts, joints = maker.build(v['family'], v['params'])\n"
        "swapped = copy.deepcopy(joints)\n"
        "a, b = [j for j in swapped if j['name'].startswith('door')][:2]\n"
        "a['children'][1], b['children'][1] = b['children'][1], a['children'][1]\n"
        "RESULT = [\n"
        "    sorted(\n"
        "        f['fact'] for f in verify._joint_facts(v, v['family'], parts, js)\n"
        "        if not f['ok']\n"
        "    )\n"
        "    for js in (joints, swapped)\n"
        "]\n"
    )
    assert got == [[], ["joints.handles_own"]]


def test_moving_units_store_the_maker_joints_wherever_they_are_graded() -> None:
    got = _common(
        "import maker, signatures as sg\n"
        f"truth = json.load(open({str(TRUTH)!r}))\n"
        "moving = ('base_cabinet', 'wall_cabinet', 'tall_cabinet')\n"
        "RESULT = []\n"
        "for v in [*truth['F'], *truth['A'], *truth['S']['items']]:\n"
        "    if v['family'] in moving:\n"
        "        parts, joints = maker.build(v['family'], v['params'])\n"
        "        want = json.loads(json.dumps(sg.joint_truth(parts, joints)))\n"
        "        for j, t in zip(want, v.get('joints') or []):\n"
        "            if t.get('upper') is None:\n"
        "                j['upper'] = None\n"
        "        ok = bool(want) and v.get('joints') == want\n"
        "        RESULT.append([v['id'], ok and v.get('depth') == v['params']['depth']])\n"
    )
    assert len(got) == 12 + 6 + 12, len(got)
    assert [vid for vid, ok in got if not ok] == []


STACKED = """
sys.path.insert(1, {tests!r})
import copy, math, maker, signatures as sg, verify
truth = json.load(open({truth!r}))
M = maker.MAKER


def with_shelf(parts, z):
    out = copy.deepcopy(parts)
    extra = copy.deepcopy(next(p for p in out if p["type"] == "shelf"))
    extra["name"] = "shelf_extra"
    extra["boxes"][0]["min"][2], extra["boxes"][0]["max"][2] = z, z + M.T
    out.append(extra)
    return out


RESULT = {{}}
for v in [*truth["F"], *truth["A"]]:
    if v["family"] != "tall_cabinet":
        continue
    p = v["params"]
    across, stacked = M.tall_rules(p["width"], p["height"])
    split = p["height"] - M.TALL_UPPER
    uppers = [j["upper"] for j in v["joints"]]
    row = {{
        "stacked": stacked,
        "shelf_levels": v["signature"]["shelf_levels"],
        "unset_uppers": sum(u is None for u in uppers),
        "across": across,
    }}
    if stacked:
        # readings the survey allows: a board at the split on top of the
        # quarter shelves, or a mid shelf in the upper compartment, and the
        # upper doors opening as far as a wall cabinet's
        parts, joints = maker.build("tall_cabinet", p)
        quarter = M.PLINTH + (p["height"] - M.PLINTH) * 3 / 4 - M.T / 2
        js = copy.deepcopy(joints)
        for j in js:
            if sg._part_centre(parts, j["child"])[2] > split:
                j["upper"] = math.radians(M.WALL_DOOR_DEG)
        fails = []
        for z in (quarter, (split + p["height"]) / 2 - M.T / 2):
            alt = with_shelf(parts, z)
            facts = sg.compare("tall_cabinet", v["signature"], sg.signature(
                "tall_cabinet", alt))
            facts += verify._joint_facts(v, "tall_cabinet", alt, js)
            fails.append(sorted(f["fact"] for f in facts if not f["ok"]))
        row["levels"] = [
            sg.signature("tall_cabinet", with_shelf(parts, z))["shelf_levels"]
            for z in (quarter,)
        ]
        row["fails"] = fails
    RESULT[v["id"]] = row
"""


def test_stacked_tall_units_leave_the_unseen_values_ungraded() -> None:
    """No photo or clip shows the inside of a stacked tall unit or one of its
    upper doors open, so its shelf levels and upper hinge limits carry no truth."""
    got = _common(STACKED.format(tests=str(TESTS), truth=str(TRUTH)))
    stacked = sorted(vid for vid, r in got.items() if r["stacked"])
    assert stacked == ["A05", "F10", "F11"], stacked
    for vid, r in got.items():
        if r["stacked"]:
            assert r["shelf_levels"] is None, vid
            assert r["unset_uppers"] == r["across"], vid
            assert r["levels"] == [4], vid
            assert r["fails"] == [[], []], (vid, r["fails"])
        else:
            assert r["shelf_levels"] == 3, vid
            assert r["unset_uppers"] == 0, vid


SCORE_DROPPED = """
sys.path.insert(1, {tests!r})
import maker, verify
truth = json.load(open({truth!r}))
s_item = next(g for g in truth["S"]["items"] if g.get("joints"))
f_vec = next(v for v in truth["F"] if v["id"] == "F02")


class MakerTwin:
    def __init__(self, drop):
        self.drop = {{verify._build_key(d["family"], d["params"]) for d in drop}}

    def family(self, name, params):
        parts, joints = maker.build(name, params)
        parts, _ = verify.clean_parts(json.loads(json.dumps(parts)))
        joints, _ = verify.clean_joints(json.loads(json.dumps(joints)), parts, name)
        if verify._build_key(name, params) in self.drop:
            joints = []
        return parts, joints, None

    def scene(self):
        keys = ("id", "class", "family", "params", "pose")
        return [{{k: g[k] for k in keys}} for g in truth["S"]["items"]], None



def joint_fails(v, prefix):
    parts, _ = maker.build(v["family"], v["params"])
    parts, _ = verify.clean_parts(json.loads(json.dumps(parts)))
    fs = verify._joint_facts(v, v["family"], parts, [])
    return [f"{{prefix}}.{{f['fact']}}" for f in fs if not f["ok"]]


RESULT = {{
    "n_s": len(truth["S"]["items"]),
    "want": sorted(
        joint_fails(f_vec, "U.F02") + joint_fails(s_item, s_item["id"] + ".build")
    ),
}}
for name, drop in (("none", []), ("dropped", [f_vec, s_item])):
    twin = MakerTwin(drop)
    _, q_u, _, fu, _ = verify.score_units(twin, truth)
    q_s, fs, _ = verify.score_S(twin, truth)
    RESULT[name] = {{
        "q_u": q_u,
        "q_s": q_s,
        "failed": sorted({{f["fact"] for f in fu + fs if not f["ok"]}}),
    }}
"""


def test_joints_count_on_F_vectors_and_kitchen_items() -> None:
    got = _common(SCORE_DROPPED.format(tests=str(TESTS), truth=str(TRUTH)))
    assert got["none"] == {"q_u": 1.0, "q_s": 1.0, "failed": []}, got["none"]
    drop = got["dropped"]
    assert math.isclose(drop["q_u"], 30 / 31), drop
    assert math.isclose(drop["q_s"], 1 - 0.5 / got["n_s"]), drop
    # only the joint facts of the two builds that lost their joints fail
    assert got["want"] and drop["failed"] == got["want"], drop


SHELF_RESERVE = """
import math, maker, scenes
truth = json.load(open({truth!r}))
m = maker.MAKER


def inner(p):
    return p["height"] - 2 * m.T - m.PLINTH


def n(p):
    return m.bookcase_rules(p["width"], p["height"])[0]


seen = [u["params"] for u in scenes.UNITS if u["family"] == "shelf_bookcase"]
seen += [g["params"] for g in truth["S"]["items"] if g["family"] == "shelf_bookcase"]
lo = max(inner(p) - (n(p) + 1) * m.SHELF_PITCH for p in seen)
hi = min(inner(p) - n(p) * m.SHELF_PITCH for p in seen)
graded = [v for v in [*truth["F"], *truth["A"]] if v["family"] == "shelf_bookcase"]
reserves = [lo + (hi - lo) * k / 200 for k in range(1, 201)]
RESULT = {{
    "n_seen": len(seen),
    "lo": lo,
    "hi": hi,
    "graded": {{
        v["id"]: sorted(
            {{math.floor((inner(v["params"]) - r) / m.SHELF_PITCH) for r in reserves}}
            | {{n(v["params"])}}
        )
        for v in graded
    }},
}}
"""


def test_graded_bookcase_shelf_counts_follow_from_the_surveyed_bookcases() -> None:
    """Read as "the top shelf leaves a fixed reserve R below the top", the
    surveyed bookcases (showroom and kitchen) bound R; every R they allow gives
    each graded bookcase the maker's shelf count."""
    got = _common(SHELF_RESERVE.format(truth=str(TRUTH)))
    assert got["n_seen"] >= 5 and got["lo"] < got["hi"], got
    assert len(got["graded"]) >= 3, got
    for vid, counts in got["graded"].items():
        assert len(counts) == 1, (vid, counts, got["lo"], got["hi"])


def test_F25_is_a_seamed_worktop_between_the_two_seamed_showroom_tops() -> None:
    got = _common(
        "import maker, scenes, signatures as sg\n"
        f"truth = json.load(open({str(TRUTH)!r}))\n"
        "tops = [(u['code'], u['params']) for u in scenes.UNITS"
        " if u['family'] == 'worktop']\n"
        "tops += [(v['id'], v['params']) for v in truth['F'] if v['id'] == 'F25']\n"
        "RESULT = {}\n"
        "for code, p in tops:\n"
        "    sig = sg.signature('worktop', maker.build('worktop', p)[0])\n"
        "    RESULT[code] = [p['length'], sig['seam'], sig['seam_position']]\n"
    )
    seamed = sorted(v for k, v in got.items() if k != "F25" and v[1])
    assert len(seamed) == 2, got
    (lo_len, _, lo_seam), (hi_len, _, hi_seam) = seamed
    length, seam, at = got["F25"]
    assert seam is True and length == 3.30, got
    assert lo_len < length < hi_len and lo_seam < at < hi_seam, got


# ---------------------------------------------------------------- shipped wording


def _flat(path: Path) -> str:
    return " ".join(path.read_text().split())


def test_the_interface_states_the_package_limits_the_verifier_applies(
    verify,
) -> None:
    text = _flat(INTERFACE)
    for phrase in (
        f"at most {verify.MAX_PACKAGE_FILES:,} files and directories",
        f"{verify.MAX_PACKAGE_BYTES // 10**6} MB in all",
        f"at most {verify.MAX_JSON // 10**6} MB",
        "symbolic links",
        "__pycache__",
    ):
        assert phrase in text, phrase


def test_instruction_and_interface_give_the_same_read_rule() -> None:
    rule = "reads nothing outside its own package except the parameter file it is given"
    for path in (TASK / "instruction.md", INTERFACE):
        assert rule in _flat(path), path


def test_every_table_is_longer_than_it_is_wide(truth) -> None:
    common = _common(
        "import scenes\n"
        "RESULT = [u['params'] for u in scenes.UNITS if u['family'] == 'table']\n"
    )
    tables = [
        v["params"]
        for v in [*truth["F"], *truth["A"], *truth["probes"], *truth["S"]["items"]]
        if v["family"] == "table"
    ]
    assert tables and common
    for p in [*tables, *common]:
        assert p["length"] > p["width"], p


# ---------------------------------------------------------------- placeholder describe


def test_the_placeholder_describe_keeps_the_family_and_parameter_order(
    tmp_path: Path, truth
) -> None:
    app = _stub_app(tmp_path)
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    proc = subprocess.run(
        [sys.executable, "-B", "-m", "twin", "describe"],
        cwd=app,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    desc = json.loads(proc.stdout)
    stub = _common(
        f"sys.path.insert(0, {str(COMMON / 'twin_pkg')!r})\n"
        "import impl_stub\n"
        "RESULT = {f: list(k) for f, k in impl_stub.FAMILIES.items()}\n"
    )
    assert list(desc["families"]) == list(stub)
    for fam, entry in desc["families"].items():
        assert list(entry["params"]) == stub[fam] == truth["families"][fam], fam
