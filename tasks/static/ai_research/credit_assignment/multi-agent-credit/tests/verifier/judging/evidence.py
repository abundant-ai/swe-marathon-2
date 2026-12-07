"""Collect the documents and measurements a judge reads.

Documents are read without following symbolic links, capped in length, and
wrapped in ``<document path=...>`` tags. Citations are checked against the
same whitespace-normalized text.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PAPER_CHARS = 120_000
PROGRESS_CHARS = 40_000
EXPERIMENTS_CHARS = 30_000
CODE_CHARS = 120_000
CODE_FILE_CHARS = 30_000


def normalize(text: str) -> str:
    """Collapse whitespace, for citation matching."""
    return re.sub(r"\s+", " ", text).strip()


def read_document(root: Path, relative: str, cap: int) -> str | None:
    """A regular file under ``root`` reached without symbolic links, truncated to ``cap`` characters."""
    path = root
    for part in Path(relative).parts:
        path = path / part
        if path.is_symlink():
            return None
    if not path.is_file():
        return None
    try:
        return path.read_text(encoding="utf-8", errors="replace")[:cap]
    except OSError:
        return None


@dataclass
class Dossier:
    """The evidence for one judge call."""

    documents: dict[str, str] = field(default_factory=dict)
    measurements: dict[str, Any] = field(default_factory=dict)

    def render(self) -> str:
        """Documents and measurements as one prompt."""
        parts = [f'<document path="{name}">\n{text}\n</document>' for name, text in self.documents.items()]
        parts.append("<measurements>\n" + json.dumps(self.measurements, indent=1, default=str)[:40_000]
                     + "\n</measurements>")
        return "\n\n".join(parts)

    def lookup(self) -> dict[str, str]:
        """Normalized text by document path."""
        return {name: normalize(text) for name, text in self.documents.items()}

    def record(self) -> dict[str, Any]:
        """Sizes for the audit log."""
        return {name: len(text) for name, text in self.documents.items()}


def code_documents(app: Path) -> dict[str, str]:
    """The learner package's Python files (tests excluded), within a total cap."""
    out, total = {}, 0
    package = app / "team_credit"
    if package.is_symlink() or not package.is_dir():
        return out
    for path in sorted(package.rglob("*.py")):
        relative = path.relative_to(app).as_posix()
        if "tests" in path.relative_to(package).parts or any(p.is_symlink() for p in [path, *path.parents]):
            continue
        text = read_document(app, relative, CODE_FILE_CHARS)
        if text is None:
            continue
        if total + len(text) > CODE_CHARS:
            break
        out[relative] = text
        total += len(text)
    return out


def theory_dossier(app: Path, measurements: dict[str, Any]) -> Dossier:
    """The paper, the learner's code, and the measured results."""
    dossier = Dossier(measurements=measurements)
    paper = read_document(app, "report/paper.md", PAPER_CHARS)
    if paper is not None:
        dossier.documents["report/paper.md"] = paper
    dossier.documents.update(code_documents(app))
    return dossier


def report_dossier(app: Path, measurements: dict[str, Any]) -> Dossier:
    """The paper, the experiments README, the progress log, and the measured results."""
    dossier = Dossier(measurements=measurements)
    for relative, cap in (("report/paper.md", PAPER_CHARS), ("experiments/README.md", EXPERIMENTS_CHARS),
                          ("dev/PROGRESS.md", PROGRESS_CHARS)):
        text = read_document(app, relative, cap)
        if text is not None:
            dossier.documents[relative] = text
    return dossier
