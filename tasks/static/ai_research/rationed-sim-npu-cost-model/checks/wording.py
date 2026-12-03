"""Wording and size checks over the files that ship.

- instruction.md: under 100,000 bytes, ASCII only (so no emoji or characters outside the BMP).
- Everything the working machine shows the session user (the brief, the documents, wr2kit, the
  kit and the `simjob` client): none of the words below that read as a test of the user.
- Every shipped file: no infrastructure, model or author-process names, no local paths, no
  TODO-style markers.

Usage: python3 checks/wording.py   (exit 1 on any finding)
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
VISIBLE = [
    "instruction.md",
    "environment/docs",
    "environment/kit",
    "environment/wr2kit",
    "environment/simjob/simjob",
]
VISIBLE_WORDS = re.compile(
    r"benchmark|evaluat|\beval\b|graded|grading|grader|test harness|hidden|\btests?\b|\btesting\b|"
    r"score|probe|microbenchmark|\bseeds?\b|verif|reward|told apart|indistinguishable",
    re.IGNORECASE,
)
SHIPPED = ["instruction.md", "task.toml", "environment", "tests", "solution"]
SHIPPED_WORDS = re.compile(
    r"oddish|harbor|\bmodal\b|forge|taskforge|claude|opus|sonnet|haiku|anthropic|\bgpt|codex|gemini|"
    r"deepseek|TODO|FIXME|XXX|HACK|/Users/|~/Documents|swe-m2-pr|qa round|too easy|calibrat",
    re.IGNORECASE,
)
ALLOWED_SHIPPED = {("task.toml", "abundant/swe-m2_ai-research")}
PRIVATE_PARTS = {"private", "model", "__pycache__"}


def files(entries: list[str]):
    for e in entries:
        p = TASK / e
        if p.is_file():
            yield p
        elif p.is_dir():
            for f in sorted(p.rglob("*")):
                if f.is_file() and not PRIVATE_PARTS.intersection(
                    f.relative_to(TASK).parts
                ):
                    yield f


def main() -> int:
    bad = []
    data = (TASK / "instruction.md").read_bytes()
    if len(data) >= 100_000:
        bad.append(f"instruction.md is {len(data)} bytes")
    if any(b > 127 for b in data):
        bad.append("instruction.md has non-ASCII bytes")
    for f in files(VISIBLE):
        text = f.read_text(encoding="utf-8", errors="replace")
        for n, line in enumerate(text.splitlines(), 1):
            for m in VISIBLE_WORDS.finditer(line):
                bad.append(f"{f.relative_to(TASK)}:{n}: visible word {m.group(0)!r}")
    for f in files(SHIPPED):
        if f.suffix in (".json",) and "kit" in f.parts:
            continue
        text = f.read_text(encoding="utf-8", errors="replace")
        rel = f.relative_to(TASK).as_posix()
        for n, line in enumerate(text.splitlines(), 1):
            for m in SHIPPED_WORDS.finditer(line):
                if any(rel == a and s in line for a, s in ALLOWED_SHIPPED):
                    continue
                bad.append(f"{rel}:{n}: shipped word {m.group(0)!r}")
    for b in bad:
        print(b)
    print(f"instruction.md: {len(data)} bytes; findings: {len(bad)}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
