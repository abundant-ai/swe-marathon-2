"""Structural checks on the task tree (no Docker): the runner copies match their sources, the
instruction is plain, small and free of grading words, nothing the solver sees names the
platform, a model or the authoring process, no placeholder is left, and the release set's gold
is complete and consistent with its level files."""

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
        if sorted(labels) != sorted(lv["features"]):
            fail(f"{lv['id']}: feature lines and gold disagree")
        if lv["family"] in ("T1", "T2", "T3", "T4"):
            counts[lv["family"]] += 1
        counts["K"] += len(lv["features"])
        if (lv["verdict"] == "solvable") != isinstance(lv["par"], int):
            fail(f"{lv['id']}: par and verdict disagree")
    counts["V"] = len(spec["pairs"])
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
    check_gold()
    for f in FAILS:
        print("FAIL", f)
    print(f"{len(FAILS)} problems")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
