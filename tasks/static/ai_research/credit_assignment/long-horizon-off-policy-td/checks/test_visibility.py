"""Files the agent can read must not describe the assessment.

The agent image holds the brief, ``credit_lab``, and the environment's
dependency files. "evaluation" is allowed: it names policy evaluation.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VISIBLE = [ROOT / "instruction.md", ROOT / "environment" / "Dockerfile", ROOT / "environment" / "pyproject.toml",
           *sorted((ROOT / "common" / "credit_lab").rglob("*.py")), ROOT / "common" / "credit_lab" / "README.md",
           *sorted(p for p in (ROOT / "common" / "formal").iterdir() if p.is_file())]
FORBIDDEN = re.compile(r"judg|jugde|verif|rubric|grader|grading|\bgraded?\b|hidden|ladder|\bscor(e|ed|es|ing)\b|"
                       r"candidate|submission|logfire|pydantic|oddish|harbor", re.IGNORECASE)


def test_visible_files_have_no_grading_vocabulary() -> None:
    hits = [f"{path.relative_to(ROOT)}:{n}: {line.strip()[:80]}" for path in VISIBLE
            for n, line in enumerate(path.read_text().splitlines(), 1) if FORBIDDEN.search(line)]
    assert not hits, "\n".join(hits)


def test_agent_image_copies_only_runtime_inputs() -> None:
    dockerfile = (ROOT / "environment" / "Dockerfile").read_text()
    copies = [line for line in dockerfile.splitlines() if line.startswith(("COPY", "ADD"))]
    assert all(not re.search(r"checks|scripts|tests|experiment|verifier|private", line) for line in copies), copies
    assert any(line.startswith("COPY formal/") for line in copies), copies
    assert "pydantic" not in (ROOT / "environment" / "pyproject.toml").read_text()


def test_verifier_image_closes_private_tree() -> None:
    dockerfile = (ROOT / "tests" / "Dockerfile").read_text()
    assert "chmod -R go-rwx /tests" in dockerfile and "COPY private/ /tests/private/" in dockerfile
    assert "/opt/verifier-lib/worker.py" in dockerfile
