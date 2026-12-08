"""What the solver sees: no evaluation vocabulary, and image contexts that copy only what they should."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORDS = re.compile(r"judg|verif|rubric|grader|grading|graded|hidden|ladder|score|candidate|submission|logfire|"
                   r"pydantic|oddish|harbor", re.IGNORECASE)
VISIBLE = [ROOT / "instruction.md", ROOT / "environment" / "Dockerfile", ROOT / "environment" / "pyproject.toml",
           *sorted((ROOT / "common" / "credit_lab").rglob("*.py")), ROOT / "common" / "credit_lab" / "README.md"]


def test_visible_files_have_no_evaluation_vocabulary() -> None:
    hits = [f"{p.relative_to(ROOT)}:{i + 1}: {line.strip()[:80]}" for p in VISIBLE
            for i, line in enumerate(p.read_text().splitlines()) if WORDS.search(line)]
    assert not hits, "\n".join(hits)


def test_agent_image_copies_only_the_library() -> None:
    copies = [line.split()[1] for line in (ROOT / "environment" / "Dockerfile").read_text().splitlines()
              if line.startswith("COPY") and "--from" not in line]
    assert copies == ["pyproject.toml", "credit_lab/"]


def test_verifier_image_locks_down_tests() -> None:
    text = (ROOT / "tests" / "Dockerfile").read_text()
    assert "chmod -R go-rwx /tests" in text
    assert "COPY private/ /tests/private/" in text


def test_private_cases_are_ignored_by_git() -> None:
    ignore = (ROOT.parents[4] / ".gitignore").read_text()
    assert "/tasks/static/**/tests/private/" in ignore
