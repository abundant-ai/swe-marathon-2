"""Wording and size gate for everything the working user can read.

Run from the repository root: python3 -I tasks/static/library_build/legacy-controller-model-learning/checks/word_scan.py

Checks instruction.md (plain ASCII, under 100,000 bytes, no time budget) and the agent-visible
files (the quick card, the recorded sessions, the rig client and the log replayer) for words that
frame the work as a test of the agent.
"""

from __future__ import annotations

import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
VISIBLE = [
    ROOT / "instruction.md",
    ROOT / "environment" / "docs" / "SH40-QUICKCARD.txt",
    ROOT / "environment" / "rig" / "rig",
    ROOT / "environment" / "rig" / "replay-logs",
]
VISIBLE += sorted((ROOT / "environment" / "logs").glob("*.txt"))
# Platform and model names are assembled here rather than written out, so this file itself
# carries none of them.
NAMES = [
    "".join(parts)
    for parts in (
        ("odd", "ish"),
        ("har", "bor"),
        ("cla", "ude"),
        ("op", "us"),
        ("son", "net"),
    )
]
BANNED = re.compile(
    r"\b(benchmark\w*|bench|evaluat\w*|eval|graded|grader\w*|grading|test\w*|hidden|scor\w*|"
    r"probe\w*|verif\w*|harness|rubric|checkpoint\w*|reward\w*|told apart|indistinguishable|"
    + "|".join(NAMES)
    + r")\b",
    re.IGNORECASE,
)
TIME_BUDGET = re.compile(r"\b\d+(\.\d+)?\s*(hours?|days?|h)\b", re.IGNORECASE)


def main() -> int:
    bad = 0
    inst = (ROOT / "instruction.md").read_bytes()
    if len(inst) >= 100_000:
        print(f"instruction.md is {len(inst)} bytes")
        bad += 1
    if any(b > 126 or (b < 32 and b not in (9, 10)) for b in inst):
        print("instruction.md has a byte outside printable ASCII")
        bad += 1
    for m in TIME_BUDGET.finditer(inst.decode("ascii", "replace")):
        print(f"instruction.md states a duration: {m.group(0)!r}")
        bad += 1
    for path in VISIBLE:
        if not path.exists():
            continue
        text = path.read_text(encoding="ascii", errors="replace")
        for n, line in enumerate(text.split("\n"), start=1):
            for m in BANNED.finditer(line):
                print(f"{path.relative_to(ROOT)}:{n}: {m.group(0)!r}")
                bad += 1
    print(
        f"{len(inst)} bytes in instruction.md; {len(VISIBLE)} files scanned; {bad} findings"
    )
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
