"""What the agent sees holds no grading vocabulary, and no file names a model."""

from __future__ import annotations

import re
from pathlib import Path

TASK = Path(__file__).resolve().parents[1]
FORBIDDEN = re.compile(r"judg|verif|rubric|grader|grading|graded|hidden|ladder|score|candidate|submission|logfire|"
                       r"pydantic|oddish|harbor", re.IGNORECASE)
# Built from pieces so this file does not itself spell a model name. GPT-2 (an architecture) is allowed.
_VENDORS = ("gp" + "t", "clau" + "de", "gem" + "ini", "lla" + "ma", "mis" + "tral")
MODEL_ID = re.compile(r"\b(" + "|".join(_VENDORS) + r")-?(?!2\b)[0-9][a-z0-9.\-]*|\b(" + "|".join(_VENDORS[1:])
                      + r")-[a-z]+-[0-9]|\bo[134]-(mini|pro)\b", re.IGNORECASE)
SKIP_DIRS = {"experiment", "__pycache__", ".venv", "private", ".pytest_cache"}


def visible_files() -> list[Path]:
    files = [TASK / "instruction.md"]
    for root in (TASK / "common", TASK / "environment"):
        files += [p for p in root.rglob("*") if p.is_file() and not SKIP_DIRS & set(p.parts)
                  and p.suffix != ".lock"]
    return files


def test_agent_visible_files_have_no_grading_vocabulary():
    hits = []
    for path in visible_files():
        for n, line in enumerate(path.read_text(errors="replace").splitlines(), 1):
            if FORBIDDEN.search(line):
                hits.append(f"{path.relative_to(TASK)}:{n}: {line.strip()[:100]}")
    assert not hits, "\n".join(hits)


def test_no_model_identifiers_anywhere():
    hits = []
    for path in TASK.rglob("*"):
        if not path.is_file() or SKIP_DIRS & set(path.relative_to(TASK).parts) or path.suffix in (".lock", ".png"):
            continue
        for n, line in enumerate(path.read_text(errors="replace").splitlines(), 1):
            if MODEL_ID.search(line):
                hits.append(f"{path.relative_to(TASK)}:{n}: {line.strip()[:100]}")
    assert not hits, "\n".join(hits)


def test_measured_runs_see_only_types_and_references():
    dockerfile = (TASK / "tests" / "Dockerfile").read_text()
    copied = re.findall(r"COPY (.+) /opt/verifier-lib/", dockerfile)
    assert copied == ["delay_lab/__init__.py delay_lab/types.py", "delay_lab/references/", "verifier/worker.py"]
