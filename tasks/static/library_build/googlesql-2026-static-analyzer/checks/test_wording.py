"""What the solver sees: plain ASCII text under 100 KB for the brief, no grading words, no time
budget. The upstream documentation is scanned too, with the words it uses in their SQL sense allowed
(expression evaluation, HIDDEN columns, a column aliased score, a sampling seed); anything else of
the banned list found there fails. Run: python3 checks/test_wording.py"""

import os
import re
import sys

TASK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
SEEN = ["instruction.md", "environment/brief", "environment/examples"]
BANNED = re.compile(
    r"\b(benchmark|evaluation|evaluat\w+|eval|graded|grading|grader|test harness|hidden|"
    r"score|scoring|verifier|reward|oracle|twin|seed|rubric)\b",
    re.IGNORECASE,
)
BUDGET = re.compile(r"\b\d+\s*(hours?|days?|minutes?)\b", re.IGNORECASE)
DOCS = "environment/docs"
# Words of the banned list that the upstream reference uses in their SQL sense.
DOCS_SQL_SENSE = re.compile(r"^(evaluat\w*|eval|hidden|score|seed)$", re.IGNORECASE)


def files():
    for p in SEEN:
        full = os.path.join(TASK, p)
        if os.path.isfile(full):
            yield full
        else:
            for root, _, names in os.walk(full):
                for n in names:
                    yield os.path.join(root, n)


def main():
    problems = []
    with open(os.path.join(TASK, "instruction.md"), "rb") as h:
        inst = h.read()
    if len(inst) >= 100_000:
        problems.append("instruction.md is 100 KB or more")
    for path in files():
        with open(path, "rb") as h:
            data = h.read()
        try:
            text = data.decode("ascii")
        except UnicodeDecodeError:
            text = data.decode("utf-8")
            if any(ord(c) > 0xFFFF for c in text):
                problems.append(f"{path}: a character outside the BMP")
            if path.endswith("instruction.md"):
                problems.append(f"{path}: not ASCII")
        for m in BANNED.finditer(text):
            problems.append(f"{os.path.relpath(path, TASK)}: '{m.group(0)}'")
        if path.endswith("instruction.md"):
            for m in BUDGET.finditer(text):
                problems.append(f"instruction.md: time budget '{m.group(0)}'")
    for root, _, names in os.walk(os.path.join(TASK, DOCS)):
        for n in names:
            path = os.path.join(root, n)
            with open(path, encoding="utf-8") as h:
                text = h.read()
            for m in BANNED.finditer(text):
                if not DOCS_SQL_SENSE.match(m.group(0)):
                    problems.append(f"{os.path.relpath(path, TASK)}: '{m.group(0)}'")
    for p in problems:
        print(p)
    if problems:
        sys.exit(1)
    print("wording ok")


if __name__ == "__main__":
    main()
