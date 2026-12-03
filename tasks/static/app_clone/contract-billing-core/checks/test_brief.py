"""The brief and every file the working machine shows: size, characters and wording."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VISIBLE = [ROOT / "instruction.md", *sorted((ROOT / "environment").rglob("*"))]
WORDS = re.compile(
    r"\b(benchmark|evaluat\w*|eval|graded?|grading|test harness|hidden|scor\w*|seeds?|verif\w*|"
    r"oracle|reward|harbor|oddish|claude|opus|budget|deadline|told apart|indistinguishable|"
    r"sealed|rubric|lago)\b",
    re.IGNORECASE,
)
# words a billing brief uses in their ordinary sense
ALLOWED = {"verify", "verified"}


def visible_texts():
    for path in VISIBLE:
        if (
            path.is_file()
            and path.suffix in (".md", ".py", ".json", "")
            and "staging" not in path.parts
        ):
            yield path, path.read_text(encoding="utf-8")


def test_brief_size_and_characters():
    raw = (ROOT / "instruction.md").read_bytes()
    assert len(raw) < 100_000
    text = raw.decode("utf-8")
    assert all(ord(ch) < 0x10000 for ch in text)
    assert not any(0x1F000 <= ord(ch) or 0x2600 <= ord(ch) <= 0x27BF for ch in text)


def test_no_process_or_checking_words_in_what_the_solver_sees():
    bad = []
    for path, text in visible_texts():
        if path.name in ("fsmaint-sweep", "fsmaint-reserve"):
            continue
        for match in WORDS.finditer(text):
            if match.group(0).lower() not in ALLOWED:
                bad.append(f"{path.relative_to(ROOT)}: {match.group(0)}")
    assert not bad, bad


def test_no_time_budget_in_the_brief():
    text = (ROOT / "instruction.md").read_text()
    assert not re.search(r"\b\d+\s*(hours?|days? of work|h\b)", text)
