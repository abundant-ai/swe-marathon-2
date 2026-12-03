"""Checks everything the working machine shows: size and characters of instruction.md, and words that
must not appear in the brief, the documents, the lab, the sandbox client or the example worlds.

    python3 checks/scan_brief.py
"""

import os
import re
import sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
VISIBLE = [
    "instruction.md",
    "environment/docs",
    "environment/lab",
    "environment/refgate/egsandbox",
    "environment/portreeve",
    "environment/build/go-modules",
]
BANNED = [
    r"benchmark",
    r"evaluat\w*",
    r"\beval\b",
    r"graded run",
    r"test harness",
    r"\bhidden\b",
    r"\bgrad(e|er|ed|ing)\b",
    r"\bscor(e|es|ed|ing)\b",
    r"\bseeds?\b",
    r"\btests?\b",
    r"\bverifier\b",
    r"\breward\b",
    r"\boracle\b",
    r"\bharbor\b",
    r"\boddish\b",
    r"told apart",
    r"indistinguishable",
    r"\btime budget\b",
]


def visible_files():
    for rel in VISIBLE:
        p = os.path.join(ROOT, rel)
        if os.path.isfile(p):
            yield p
        else:
            for root, dirs, files in os.walk(p):
                dirs[:] = [d for d in dirs if d != "__pycache__"]
                for f in files:
                    yield os.path.join(root, f)


def main():
    problems = []
    inst = os.path.join(ROOT, "instruction.md")
    with open(inst, "rb") as h:
        data = h.read()
    if len(data) >= 100_000:
        problems.append(f"instruction.md is {len(data)} bytes")
    text = data.decode("utf-8")
    if any(ord(c) > 0xFFFF for c in text):
        problems.append("instruction.md has a character outside the BMP")
    if any(ord(c) > 0x7E and c not in "\n" for c in text):
        problems.append("instruction.md is not plain ASCII")
    n = 0
    for path in visible_files():
        n += 1
        try:
            with open(path, encoding="utf-8") as h:
                body = h.read()
        except UnicodeDecodeError:
            continue
        for pat in BANNED:
            for m in re.finditer(pat, body, re.IGNORECASE):
                line = body.count("\n", 0, m.start()) + 1
                problems.append(f"{os.path.relpath(path, ROOT)}:{line}: {m.group(0)!r}")
    for p in problems:
        print(p)
    print(
        f"{n} visible files scanned, instruction.md {len(data)} bytes, "
        f"{len(problems)} problem(s)"
    )
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
