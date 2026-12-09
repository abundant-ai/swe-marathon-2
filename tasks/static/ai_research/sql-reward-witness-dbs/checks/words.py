"""Checks on everything the working machine shows: size and characters of instruction.md, and words that must not
appear in it or in any text file under environment/.

usage: python3 -I words.py
"""

import os
import re
import sys

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BANNED = [
    r"benchmark",
    r"\bevaluat\w*",
    r"\beval\b",
    r"\bgraded?\b",
    r"\bgrading\b",
    r"\bgrader\b",
    r"test harness",
    r"\bhidden\b",
    r"\bscor(e|es|ed|ing)\b",
    r"test cases?",
    r"told apart",
    r"tell apart",
    r"indistinguishable",
    r"\boracle\b",
    r"\bprobe\b",
    r"\bverifier\b",
    r"\bharbor\b",
    r"\boddish\b",
    r"\bclaude\b",
    r"\bopus\b",
    r"\bsonnet\b",
    r"\bhaiku\b",
    r"\btime budget\b",
    r"\bhours?\b",
    r"\bdeadline\b",
    r"\bpool\b",
    r"\bmutant",
    r"\bcanary\b",
    r"\bseed\.key\b",
    r"\bz3\b",
]
DOCS = os.path.join("environment", "docs") + os.sep
# The DuckDB reference keeps its own vocabulary ("scores", "hours", "hidden", the verb "evaluate"), but these words
# never appear in it either.
DOC_BANNED = [
    r"benchmark",
    r"\bevaluations?\b",
    r"\beval\b",
    r"graded run",
    r"test harness",
]
# The sample schemas are school and restaurant records, whose columns include a pupil's grade and opening hours.
SAMPLE = os.path.join("environment", "sample") + os.sep
SAMPLE_WORDS = {r"\bgraded?\b", r"\bhours?\b"}


def text_files():
    yield os.path.join(TASK, "instruction.md")
    for root, _, files in os.walk(os.path.join(TASK, "environment")):
        for f in files:
            p = os.path.join(root, f)
            if (
                f.endswith((".md", ".py", ".sql", ".json", ".txt", "Dockerfile"))
                or f == "Dockerfile"
            ):
                yield p


def main():
    bad = []
    ins = os.path.join(TASK, "instruction.md")
    with open(ins, "rb") as h:
        raw = h.read()
    if len(raw) >= 100_000:
        bad.append("instruction.md is %d bytes" % len(raw))
    try:
        txt = raw.decode("ascii")
    except UnicodeDecodeError as e:
        bad.append("instruction.md is not plain ASCII: %s" % e)
        txt = raw.decode("utf-8", "replace")
    if any(ord(c) > 0xFFFF for c in txt):
        bad.append("instruction.md has a character outside the basic plane")
    for p in text_files():
        rel = os.path.relpath(p, TASK)
        with open(p, encoding="utf-8", errors="replace") as h:
            body = h.read()
        for pat in DOC_BANNED if rel.startswith(DOCS) else BANNED:
            if rel.startswith(SAMPLE) and pat in SAMPLE_WORDS:
                continue
            for m in re.finditer(pat, body, re.IGNORECASE):
                line = body.count("\n", 0, m.start()) + 1
                bad.append("%s:%d: %r" % (rel, line, m.group(0)))
    print("instruction.md: %d bytes" % len(raw))
    for b in bad:
        print("FOUND " + b)
    print("%d findings" % len(bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
