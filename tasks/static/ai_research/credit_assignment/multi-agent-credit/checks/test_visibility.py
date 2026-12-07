"""Files the agent can see must not mention how it is evaluated."""

from __future__ import annotations

import re

from conftest import ROOT

BANNED = re.compile(r"judg|verif|rubric|grader|grading|graded|hidden|ladder|score|candidate|submission|logfire|"
                    r"pydantic|oddish|harbor", re.IGNORECASE)


def visible_files():
    yield ROOT / "instruction.md"
    for path in (ROOT / "common" / "coop_lab").rglob("*"):
        if path.is_file() and "__pycache__" not in path.parts:
            yield path
    for name in ("Dockerfile", "pyproject.toml"):
        yield ROOT / "environment" / name


def test_no_evaluation_vocabulary():
    hits = []
    for path in visible_files():
        for number, line in enumerate(path.read_text(errors="replace").splitlines(), 1):
            if BANNED.search(line):
                hits.append(f"{path.relative_to(ROOT)}:{number}: {line.strip()[:120]}")
    assert not hits, "\n".join(hits)
