"""Collect the documents a judge reads, with sizes capped and paths fixed."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

MAX_DOC_CHARS = 120_000
MAX_CODE_CHARS = 60_000
CODE_SUFFIXES = (".py",)


def normalize(text: str) -> str:
    """Collapse whitespace so quotes match across line breaks."""
    return re.sub(r"\s+", " ", text).strip()


@dataclass
class Document:
    path: str
    text: str


@dataclass
class Dossier:
    documents: list[Document]

    def render(self) -> str:
        return "\n\n".join(f'<document path="{d.path}">\n{d.text}\n</document>' for d in self.documents)

    def lookup(self) -> dict[str, str]:
        return {d.path: normalize(d.text) for d in self.documents}

    def record(self) -> list[dict[str, Any]]:
        return [{"path": d.path, "chars": len(d.text)} for d in self.documents]


def _read(path: Path, limit: int) -> str | None:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    return text[:limit] + ("\n[truncated]" if len(text) > limit else "")


def _code(app: Path, budget: int) -> list[Document]:
    docs = []
    root = app / "delay_agent"
    if not root.is_dir():
        return docs
    for path in sorted(root.rglob("*")):
        if path.suffix not in CODE_SUFFIXES or "tests" in path.relative_to(root).parts or path.is_symlink():
            continue
        text = _read(path, budget)
        if text is None:
            continue
        budget -= len(text)
        docs.append(Document(str(path.relative_to(app)), text))
        if budget <= 0:
            break
    return docs


def theory_dossier(app: Path, measurements: dict[str, Any]) -> Dossier | None:
    """Paper, agent code, and the verifier's measured frontiers; None without a paper."""
    paper = _read(app / "report" / "paper.md", MAX_DOC_CHARS)
    if not paper or not paper.strip():
        return None
    docs = [Document("report/paper.md", paper), *_code(app, MAX_CODE_CHARS),
            Document("measurements", json.dumps(measurements, indent=1, default=str))]
    return Dossier(docs)


def report_dossier(app: Path, measurements: dict[str, Any]) -> Dossier | None:
    """Paper, experiment README, progress log, results summary, file listing, and measurements."""
    paper = _read(app / "report" / "paper.md", MAX_DOC_CHARS)
    if not paper or not paper.strip():
        return None
    docs = [Document("report/paper.md", paper)]
    for rel in ("experiments/README.md", "dev/PROGRESS.md"):
        text = _read(app / rel, MAX_DOC_CHARS // 2)
        if text:
            docs.append(Document(rel, text))
    results = _read(app / "report" / "results.json", 40_000)
    if results:
        docs.append(Document("report/results.json", results))
    listing = []
    for sub in ("experiments", "report/figures"):
        base = app / sub
        if base.is_dir():
            listing += [str(p.relative_to(app)) for p in sorted(base.rglob("*")) if p.is_file()][:300]
    docs.append(Document("file listing", "\n".join(listing) or "(no files)"))
    docs.append(Document("measurements", json.dumps(measurements, indent=1, default=str)))
    return Dossier(docs)
