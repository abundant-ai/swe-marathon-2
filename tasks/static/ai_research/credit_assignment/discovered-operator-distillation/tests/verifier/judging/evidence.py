"""Collect the documents and measurements a judge reads, with size caps and safe rendering."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

PAPER_CHARS = 150_000
README_CHARS = 40_000
PROGRESS_CHARS = 60_000
LISTING_ENTRIES = 300
LT_ESCAPE = "\\u003c"


def normalize(text: str) -> str:
    """Collapse whitespace, for verbatim-quote matching."""
    return re.sub(r"\s+", " ", text).strip()


def read_document(app: Path, relative: str, cap: int) -> str | None:
    """A regular UTF-8 file under ``app`` (no symbolic links on the way), cut at ``cap`` characters."""
    path = app / relative
    try:
        current = app
        for part in Path(relative).parts:
            current = current / part
            if current.is_symlink():
                return None
        if not path.is_file():
            return None
        return path.read_text(encoding="utf-8", errors="replace")[:cap]
    except OSError:
        return None


def listing(app: Path, relative: str) -> str:
    """Relative paths and sizes of regular files under a directory, at most ``LISTING_ENTRIES``."""
    root = app / relative
    if not root.is_dir() or root.is_symlink():
        return "(missing)"
    rows = []
    for p in sorted(root.rglob("*")):
        if len(rows) >= LISTING_ENTRIES:
            rows.append("...")
            break
        if p.is_file() and not p.is_symlink() and "__pycache__" not in p.parts:
            rows.append(f"{p.relative_to(app)} ({p.stat().st_size} bytes)")
    return "\n".join(rows) or "(empty)"


@dataclass
class Dossier:
    """Documents for one judge call. Each is rendered as a JSON string inside a <document> tag."""

    documents: dict[str, str] = field(default_factory=dict)

    def add(self, name: str, text: str | None) -> None:
        """Add a document; a missing one is recorded as such."""
        self.documents[name] = text if text is not None else "(missing)"

    def render(self) -> str:
        """All documents, each content JSON-escaped (with ``<`` as ``\\u003c``) so it cannot close its tag."""
        parts = []
        for name, text in self.documents.items():
            body = json.dumps(text, ensure_ascii=False).replace("<", LT_ESCAPE)
            parts.append(f'<document path="{name}">\n{body}\n</document>')
        return "\n\n".join(parts)

    def table(self) -> dict[str, str]:
        """Normalized text by document name, for citation checks."""
        return {name: normalize(text) for name, text in self.documents.items()}


def measurements_text(shared: dict, completed: dict) -> str:
    """The verifier's own measurements, as compact JSON, for the judges to compare claims against."""
    def metric(name: str) -> float | None:
        check = completed.get(name)
        return None if check is None else check.metrics.get("score")
    out = {
        "component_values": {k: metric(k) for k in ("learned", "fidelity", "safe", "safety", "control")},
        "safety": {k: v for k, v in shared.get("safety", {}).items() if k != "rule_probes"},
        "rule_probes_on_small_instances": shared.get("safety", {}).get("rule_probes"),
        "counterexamples": {k: v for k, v in shared.get("counterexample_summary", {}).items() if k != "records"},
        "counterexample_records": shared.get("counterexample_summary", {}).get("records", [])[:50],
        "operators": {name: str(rule) for name, rule in shared.get("rules", {}).items()},
    }
    for name in ("learned", "safe", "fidelity", "control"):
        check = completed.get(name)
        if check is not None and isinstance(check.details, dict):
            out[f"{name}_per_cell"] = check.details.get("cells", check.details)
    return json.dumps(out, default=str)[:60_000]


CODE_CHARS = 20_000
CODE_FILES = 12


def code_documents(app: Path) -> dict[str, str]:
    """Python files directly under ``rule_discovery/`` (not tests), smallest paths first, each capped."""
    root = app / "rule_discovery"
    if not root.is_dir() or root.is_symlink():
        return {}
    out: dict[str, str] = {}
    for p in sorted(root.glob("*.py")):
        if len(out) >= CODE_FILES or p.name.startswith("test"):
            continue
        text = read_document(app, str(p.relative_to(app)), CODE_CHARS)
        if text is not None:
            out[str(p.relative_to(app))] = text
    return out


def theory_dossier(app: Path, shared: dict, completed: dict) -> Dossier | None:
    """The paper, the claim, the rule code, and the measurements; ``None`` without a paper."""
    paper = read_document(app, "report/paper.md", PAPER_CHARS)
    if paper is None or not paper.strip():
        return None
    dossier = Dossier()
    dossier.add("report/paper.md", paper)
    dossier.add("rule_discovery/safety/claim.json", read_document(app, "rule_discovery/safety/claim.json", 20_000))
    for name, text in code_documents(app).items():
        dossier.add(name, text)
    dossier.add("measurements", measurements_text(shared, completed))
    return dossier


def report_dossier(app: Path, shared: dict, completed: dict) -> Dossier | None:
    """The paper, the experiments README, the progress log, file listings, and the measurements."""
    paper = read_document(app, "report/paper.md", PAPER_CHARS)
    if paper is None or not paper.strip():
        return None
    dossier = Dossier()
    dossier.add("report/paper.md", paper)
    dossier.add("experiments/README.md", read_document(app, "experiments/README.md", README_CHARS))
    dossier.add("dev/PROGRESS.md", read_document(app, "dev/PROGRESS.md", PROGRESS_CHARS))
    dossier.add("listing of experiments/", listing(app, "experiments"))
    dossier.add("listing of report/figures/", listing(app, "report/figures"))
    dossier.add("listing of rule_discovery/", listing(app, "rule_discovery"))
    dossier.add("measurements", measurements_text(shared, completed))
    return dossier
