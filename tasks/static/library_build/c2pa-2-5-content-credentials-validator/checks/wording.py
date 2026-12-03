"""Checks on what the working machine shows: instruction size and characters, and words that frame the work as a
measurement rather than a request. Run: python checks/wording.py"""

import os
import re
import sys

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORDS = re.compile(
    r"\b(benchmark\w*|evaluat\w*|eval|graded?|grading|grader|scor(e|es|ed|ing)|hidden|seeds?|tests?|"
    r"test harness|harness|verifier|reward|oracle|rubric|trial|leaderboard|told apart)\b",
    re.IGNORECASE,
)
TEXT_EXT = {".md", ".txt", ".py", ".json", ".sh", ""}


def shipped_files():
    yield os.path.join(TASK, "instruction.md")
    env = os.path.join(TASK, "environment")
    for dirpath, _, files in os.walk(env):
        for n in files:
            p = os.path.join(dirpath, n)
            if (
                os.path.splitext(n)[1] in TEXT_EXT
                and "expected.json" not in n
                and "trust.json" not in n
            ):
                yield p


def main():
    bad = 0
    ins = os.path.join(TASK, "instruction.md")
    with open(ins, "rb") as f:
        data = f.read()
    text = data.decode("utf-8")
    print(f"instruction.md: {len(data)} bytes")
    if len(data) >= 100_000:
        print("instruction.md is too large")
        bad += 1
    odd = [c for c in text if ord(c) > 0xFFFF or (ord(c) < 32 and c not in "\n\t")]
    if odd:
        print("instruction.md has non-BMP or control characters:", odd[:5])
        bad += 1
    for p in shipped_files():
        try:
            with open(p, encoding="utf-8") as f:
                t = f.read()
        except UnicodeDecodeError:
            continue
        for i, line in enumerate(t.splitlines(), 1):
            for m in WORDS.finditer(line):
                print(
                    f"{os.path.relpath(p, TASK)}:{i}: {m.group(0)!r}: {line.strip()[:100]}"
                )
                bad += 1
    print("wording clean" if not bad else f"{bad} finding(s)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
