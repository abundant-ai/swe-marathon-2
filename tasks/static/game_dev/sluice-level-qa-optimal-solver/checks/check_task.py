"""Structural checks on the task tree (no Docker): the runner copies match their sources, the
instruction is plain, small and free of grading words, nothing the solver sees names the
platform, a model or the authoring process, no placeholder is left, the release limits agree
everywhere they are stated, no Dockerfile reaches checks/ or scripts/, and the release set's
gold is complete and consistent with its level files."""

import json
import re
import sys
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
FAILS = []

SOLVER_VISIBLE = [TASK / "instruction.md", TASK / "environment"]
SHIPPED = SOLVER_VISIBLE + [TASK / "task.toml", TASK / "solution", TASK / "tests"]
GRADING_WORDS = re.compile(
    r"\b(benchmark\w*|evaluat\w*|eval|graded run|test harness|hidden|score\w*|seed\w*|tests?|grader\w*|verifier\w*|reward\w*)\b",
    re.IGNORECASE,
)
INFRA_WORDS = re.compile(
    r"\b(oddish|modal|harbor|claude|opus|sonnet|haiku|anthropic|gpt|codex|gemini|deepseek|forge|taskforge|daytona|swe-marathon|trial\w*|probe\w*|todo|fixme|xxx|hack)\b",
    re.IGNORECASE,
)
LOCAL_PATHS = re.compile(r"(/Users/|~/Documents|/private/tmp|scratchpad)")


def fail(msg):
    FAILS.append(msg)


def files_under(paths):
    for p in paths:
        if p.is_file():
            yield p
        elif p.is_dir():
            for f in sorted(p.rglob("*")):
                if (
                    f.is_file()
                    and "target" not in f.parts
                    and "__pycache__" not in f.parts
                ):
                    yield f


def text_of(f):
    try:
        return f.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return None


def check_runner_copies():
    pairs = [
        (
            TASK / "environment/app/host/sluice_host.c",
            TASK / "tests/runner/host/sluice_host.c",
        )
    ]
    for f in (TASK / "environment/app/sim").rglob("*"):
        if f.is_file() and "target" not in f.parts:
            pairs.append(
                (
                    f,
                    TASK
                    / "tests/runner/sim"
                    / f.relative_to(TASK / "environment/app/sim"),
                )
            )
    pairs.append(
        (TASK / "environment/build/unpack.py", TASK / "tests/runner/unpack.py")
    )
    for a, b in pairs:
        if not b.exists() or a.read_bytes() != b.read_bytes():
            fail(f"runner copy differs from its source: {b.relative_to(TASK)}")


def check_instruction():
    p = TASK / "instruction.md"
    data = p.read_bytes()
    if len(data) >= 100_000:
        fail(f"instruction.md is {len(data)} bytes")
    text = data.decode("utf-8")
    bad = [c for c in text if ord(c) > 0x7E and c not in "\n"]
    if bad:
        fail(f"instruction.md has non-ASCII characters: {sorted(set(bad))[:10]}")
    if re.search(r"\b\d+\s*(hours?|days?|minutes?)\b", text, re.IGNORECASE):
        fail("instruction.md states a time budget")


def check_words():
    for f in files_under(SOLVER_VISIBLE):
        t = text_of(f)
        if t is None:
            continue
        rel = f.relative_to(TASK)
        for m in GRADING_WORDS.finditer(t):
            fail(f"{rel}: solver-visible grading word '{m.group(0)}'")
        for m in re.finditer(r"(?<!\$)\{[A-Z][A-Z0-9_]*\}", t):
            fail(f"{rel}: unfilled placeholder {m.group(0)}")
    for f in files_under(SHIPPED):
        t = text_of(f)
        if t is None:
            continue
        rel = f.relative_to(TASK)
        if f.suffix == ".lvl" or f.name == "answers.json" or "private" in f.parts:
            continue
        for m in INFRA_WORDS.finditer(t):
            word = m.group(0).lower()
            if word in ("hack",) and rel.parts[0] == "tests":
                continue
            fail(f"{rel}: names '{m.group(0)}'")
        if LOCAL_PATHS.search(t):
            fail(f"{rel}: local path")


def check_limits():
    host = (TASK / "environment/app/host/sluice_host.c").read_text()
    fuel = int(re.search(r"#define RELEASE_FUEL (\d+)ULL", host).group(1))
    mib = int(re.search(r"#define RELEASE_MEMORY_MIB (\d+)ULL", host).group(1))
    wall = int(re.search(r"#define RELEASE_WALL_SECONDS (\d+)ULL", host).group(1))
    verify = (TASK / "tests/verify.py").read_text()
    if f"MEMORY_MIB = {mib}\n" not in verify:
        fail("verify.py's MEMORY_MIB differs from the host's release memory")
    if f"WALL_LIMIT_S = {wall}\n" not in verify:
        fail("verify.py's WALL_LIMIT_S differs from the host's release wall time")
    fuel_text = f"{fuel:,}"
    for name in ("instruction.md", "environment/app/docs/FORMATS.md"):
        t = (TASK / name).read_text()
        if fuel_text not in t:
            fail(f"{name} does not state the release fuel {fuel_text}")
        if f"{mib} MiB" not in t:
            fail(f"{name} does not state the release memory {mib} MiB")
        if f"{wall} seconds" not in t:
            fail(f"{name} does not state the wall-time limit of {wall} seconds")
    gold = TASK / "tests/private/gold.json"
    if gold.exists():
        spec = json.loads(gold.read_text())
        bad = {lv["fuel"] for lv in spec["levels"]} - {fuel}
        if bad:
            fail(
                f"gold.json levels carry fuel {sorted(bad)}, not the release fuel {fuel}"
            )
    for df in (TASK / "environment/Dockerfile", TASK / "tests/Dockerfile"):
        for m in re.finditer(r"^(COPY|ADD)\b.*$", df.read_text(), re.MULTILINE):
            if re.search(r"\b(checks|scripts|experiment)/", m.group(0)):
                fail(f"{df.relative_to(TASK)} copies development tooling: {m.group(0)}")


def check_gold():
    gold = TASK / "tests/private/gold.json"
    if not gold.exists():
        fail("tests/private/gold.json is missing")
        return
    spec = json.loads(gold.read_text())
    ids = set()
    counts = {f: 0 for f in spec["weights"]}
    for lv in spec["levels"]:
        if lv["id"] in ids:
            fail(f"duplicate level id {lv['id']}")
        ids.add(lv["id"])
        path = TASK / "tests/private" / lv["file"]
        if not path.exists():
            fail(f"missing level file {lv['file']}")
            continue
        text = path.read_text()
        labels = re.findall(r"^feature (\S+)", text, re.MULTILINE)
        if lv["family"] == "T1" and labels:
            fail(f"{lv['id']}: a starter level names features")
        if lv["verdict"] == "unsolvable":
            if lv["features"]:
                fail(f"{lv['id']}: an unwinnable level carries teaching checks")
        elif sorted(labels) != sorted(lv["features"]):
            fail(f"{lv['id']}: feature lines and gold disagree")
        if lv["family"] in ("T1", "T2", "T3", "T4"):
            counts[lv["family"]] += 1
        counts["K"] += len(lv["features"])
        if (lv["verdict"] == "solvable") != isinstance(lv["par"], int):
            fail(f"{lv['id']}: par and verdict disagree")
    counts["V"] = len(spec["pairs"])
    brief = (TASK / "instruction.md").read_text()
    stated = {
        "T1": r"starter levels \((\d+)\)",
        "T2": r"campaign levels \((\d+)\)",
        "T3": r"expert levels \((\d+)\)",
        "T4": r"master levels\s+\((\d+)\)",
        "V": r"design variants \((\d+) pairs",
        "K": r"teaching checks \((\d+) questions",
    }
    for fam, pat in stated.items():
        m = re.search(pat, brief)
        if not m or int(m.group(1)) != spec["units"][fam]:
            fail(
                f"instruction.md states {fam} as {m and m.group(1)}, gold has {spec['units'][fam]}"
            )
    m = re.search(r"release set: (\d+) levels", brief)
    if not m or int(m.group(1)) != len(spec["levels"]):
        fail(
            f"instruction.md states {m and m.group(1)} levels, gold has {len(spec['levels'])}"
        )
    for p in spec["pairs"]:
        for m in p["members"]:
            if m not in ids:
                fail(f"pair {p['id']} names unknown level {m}")
    if counts != spec["units"]:
        fail(f"unit counts {counts} differ from the declared {spec['units']}")
    if sum(spec["weights"].values()) != 100:
        fail("weights do not total 100")


def main():
    check_runner_copies()
    check_instruction()
    check_words()
    check_limits()
    check_gold()
    for f in FAILS:
        print("FAIL", f)
    print(f"{len(FAILS)} problems")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
