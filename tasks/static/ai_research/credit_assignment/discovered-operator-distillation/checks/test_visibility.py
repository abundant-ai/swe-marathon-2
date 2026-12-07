"""Files the solver sees must not mention the evaluation machinery."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FORBIDDEN = re.compile(r"judg|verif|rubric|grader|grading|graded|hidden|ladder|\bscor|candidate|submission|logfire|"
                       r"pydantic|oddish|harbor", re.I)


def visible_files() -> list[Path]:
    files = [ROOT / "instruction.md", *(ROOT / "environment").glob("*")]
    files += [p for p in (ROOT / "common" / "rulelab").rglob("*") if p.is_file() and "__pycache__" not in p.parts]
    return [p for p in files if p.is_file() and p.name != "uv.lock"]


def test_no_evaluation_vocabulary():
    hits = []
    for path in visible_files():
        for i, line in enumerate(path.read_text(errors="replace").splitlines(), 1):
            if FORBIDDEN.search(line):
                hits.append(f"{path.relative_to(ROOT)}:{i}: {line.strip()[:100]}")
    assert not hits, "\n".join(hits)
