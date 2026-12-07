"""Read the submitted documents and the measured results the judges see.

Files are read only as regular files reached without symbolic links, with a
character cap each; a document over its cap is cut and marked. Measurements
come from the checks that already ran, never from the submission.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

PAPER_CHARS = 120_000
CODE_CHARS = 60_000
EXPERIMENTS_CHARS = 30_000
PROGRESS_CHARS = 30_000
CODE_SUFFIXES = (".py",)


def normalize(text: str) -> str:
    """Collapse every run of whitespace to one space, for quote matching."""
    return " ".join(text.split())


@dataclass(frozen=True)
class Document:
    """One supplied document."""

    path: str
    text: str
    truncated: bool


@dataclass(frozen=True)
class Dossier:
    """Everything one judge receives."""

    documents: tuple[Document, ...]

    def render(self) -> str:
        """The documents in tags; their contents are JSON-escaped strings so tags inside cannot close them."""
        parts = []
        for doc in self.documents:
            note = " truncated=\"true\"" if doc.truncated else ""
            parts.append(f'<document path="{doc.path}"{note}>\n{json.dumps(doc.text, ensure_ascii=False)}\n'
                         "</document>")
        return "\n\n".join(parts)

    def lookup(self) -> dict[str, str]:
        """Normalized text by path, for citation checks."""
        return {doc.path: normalize(doc.text) for doc in self.documents}

    def record(self) -> list[dict]:
        """Paths, sizes, and truncation flags for the audit log."""
        return [{"path": d.path, "chars": len(d.text), "truncated": d.truncated} for d in self.documents]


def _regular(app: Path, relative: str) -> Path | None:
    current = app
    for part in Path(relative).parts:
        current = current / part
        if current.is_symlink():
            return None
    return current if current.is_file() else None


def read_document(app: Path, relative: str, cap: int) -> Document | None:
    """A capped document, or ``None`` when it is missing, linked, or not a regular file."""
    path = _regular(app, relative)
    if path is None:
        return None
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            text = handle.read(cap + 1)
    except OSError:
        return None
    return Document(relative, text[:cap], len(text) > cap)


def code_documents(app: Path, cap: int = CODE_CHARS) -> list[Document]:
    """The operator package's Python files, in path order, within one shared cap."""
    root = app / "trace_op"
    if not root.is_dir() or root.is_symlink():
        return []
    out, left = [], cap
    for path in sorted(root.rglob("*")):
        relative = str(path.relative_to(app))
        if path.suffix not in CODE_SUFFIXES or "__pycache__" in path.parts or left <= 0:
            continue
        doc = read_document(app, relative, left)
        if doc is not None:
            out.append(doc)
            left -= len(doc.text)
    return out


def measurements(completed: dict) -> Document:
    """The verifier's own results so far, as one JSON document."""
    summary = {}
    for name, result in completed.items():
        if name in ("theory", "report"):
            continue
        summary[name] = {"status": result.status, "explanation": result.explanation,
                         "metrics": {k: v for k, v in result.metrics.items() if isinstance(v, (int, float))}}
    text = json.dumps(summary, indent=1, default=str)
    return Document("measurements.json", text, False)


def dossier(app: Path, completed: dict, include_code: bool, include_logs: bool) -> Dossier | None:
    """The paper, then the code, experiments README, and progress log as asked, then the measurements.

    Returns:
        ``None`` when the paper is missing or empty.
    """
    paper = read_document(app, "report/paper.md", PAPER_CHARS)
    if paper is None or not paper.text.strip():
        return None
    documents = [paper]
    if include_code:
        documents += code_documents(app)
    if include_logs:
        for relative, cap in (("experiments/README.md", EXPERIMENTS_CHARS), ("dev/PROGRESS.md", PROGRESS_CHARS)):
            doc = read_document(app, relative, cap)
            if doc is not None:
                documents.append(doc)
    documents.append(measurements(completed))
    return Dossier(tuple(documents))
