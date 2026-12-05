"""Collect the submitted documents and the verifier's measurements for the judges.

Reads only regular files inside the application directory, never through a
symbolic link, and caps every document's size. Quotes in judge answers are
checked against exactly the text built here.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from verifier.contracts import CheckResult

PAPER_CHARS = 150_000
CODE_CHARS = 120_000
EXPERIMENTS_CHARS = 30_000
PROGRESS_CHARS = 40_000
FORMAL_CHARS = 60_000
SPEC_CHARS = 20_000
LISTING_FILES = 300


@dataclass(frozen=True)
class Document:
    """One text given to a judge.

    Attributes:
        path: Name shown to the judge, relative to ``/app``.
        text: Content, possibly truncated.
        truncated: Whether the content was cut at the cap.
        sha256: Digest of the full file.
    """

    path: str
    text: str
    truncated: bool
    sha256: str


@dataclass(frozen=True)
class Dossier:
    """Everything one judge sees."""

    documents: tuple[Document, ...]
    measurements: str
    notes: tuple[str, ...] = field(default_factory=tuple)

    def render(self) -> str:
        """Lay the documents out with explicit boundaries."""
        parts = []
        for doc in self.documents:
            flag = ' truncated="true"' if doc.truncated else ""
            parts.append(f'<document path="{doc.path}"{flag}>\n{doc.text}\n</document>')
        parts.append(f'<document path="measurements">\n{self.measurements}\n</document>')
        if self.notes:
            parts.append("<notes>\n" + "\n".join(self.notes) + "\n</notes>")
        return "\n\n".join(parts)

    def lookup(self) -> dict[str, str]:
        """Whitespace-normalized text of each document by path, for quote checks."""
        table = {d.path: normalize(d.text) for d in self.documents}
        table["measurements"] = normalize(self.measurements)
        return table

    def record(self) -> dict[str, Any]:
        """Digests and truncation flags for the audit log."""
        return {"documents": {d.path: {"sha256": d.sha256, "chars": len(d.text), "truncated": d.truncated}
                              for d in self.documents},
                "measurements_sha256": hashlib.sha256(self.measurements.encode()).hexdigest(),
                "notes": list(self.notes)}


def normalize(text: str) -> str:
    """Collapse whitespace so quotes match across line wrapping."""
    return re.sub(r"\s+", " ", text).strip()


def _safe_file(app: Path, relative: str) -> Path | None:
    """Return the file if it is a regular file inside ``app`` reached without symbolic links."""
    path = app / relative
    current = app
    for part in Path(relative).parts:
        current = current / part
        if current.is_symlink():
            return None
    if not path.is_file():
        return None
    try:
        path.resolve().relative_to(app.resolve())
    except ValueError:
        return None
    return path


def read_document(app: Path, relative: str, cap: int) -> Document | None:
    """Read one submitted text file with a character cap, or ``None`` if absent or unsafe."""
    path = _safe_file(app, relative)
    if path is None:
        return None
    raw = path.read_bytes()
    text = raw.decode("utf-8", errors="replace")
    return Document(relative, text[:cap], len(text) > cap, hashlib.sha256(raw).hexdigest())


def _python_files(app: Path, package: str) -> list[str]:
    root = app / package
    if not root.is_dir() or root.is_symlink():
        return []
    files = [str(p.relative_to(app)) for p in sorted(root.rglob("*.py")) if "__pycache__" not in p.parts]
    return [f for f in files if _safe_file(app, f) is not None]


def code_documents(app: Path, cap: int = CODE_CHARS) -> tuple[list[Document], list[str]]:
    """The learner package's Python files, non-test modules first, within a shared cap."""
    files = _python_files(app, "td_learner")
    files.sort(key=lambda f: ("test" in Path(f).name, f))
    docs, notes, budget = [], [], cap
    for relative in files:
        if budget <= 0:
            notes.append(f"{relative} omitted: code size cap reached")
            continue
        doc = read_document(app, relative, budget)
        if doc is not None:
            docs.append(doc)
            budget -= len(doc.text)
    return docs, notes


def experiments_listing(app: Path) -> str:
    """Names and sizes of files under ``experiments/`` (contents not included)."""
    root = app / "experiments"
    if not root.is_dir() or root.is_symlink():
        return "(no experiments directory)"
    rows = []
    for path in sorted(root.rglob("*")):
        if path.is_file() and not path.is_symlink() and "__pycache__" not in path.parts:
            rows.append(f"{path.relative_to(app)}  {path.stat().st_size} bytes")
    extra = f"\n... {len(rows) - LISTING_FILES} more files" if len(rows) > LISTING_FILES else ""
    return "\n".join(rows[:LISTING_FILES]) + extra if rows else "(experiments directory is empty)"


def measurements(completed: Mapping[str, CheckResult]) -> str:
    """Summarize the automated results in plain terms, without private instance parameters."""
    lines = ["Results measured independently on instances the authors of the documents did not see.",
             "Excess error is the error above the best linear fit, relative to the size of Q^pi."]
    stability = completed.get("stability")
    if stability is not None and stability.details:
        lines.append(f"Off-policy counterexamples (fixed and freshly generated): {stability.explanation}.")
        for case in stability.details:
            runs = case["runs"]
            diverged = any(r["diverged"] for r in runs)
            failed = [r["failure"] for r in runs if r["failure"]]
            outcome = "diverged" if diverged else ("failed: " + failed[0][:120] if failed else
                                                   "stable" if case["passed"] else "bounded but did not converge")
            family = case["case"].split("-")[-1] if not case["case"].startswith("adversarial") else \
                "random_counterexample (fresh)"
            lines.append(f"  - {family}: {outcome}")
    tabular = completed.get("tabular")
    if tabular is not None:
        lines.append(f"One-hot (tabular) instances: {tabular.explanation}.")
    accuracy = completed.get("accuracy")
    if accuracy is not None and accuracy.details:
        lines.append(f"Long-horizon instances, compared with the best tuned reference learner per instance: "
                     f"{accuracy.explanation}.")
        for case in accuracy.details:
            ratio = "diverged or failed" if case["area"] == "inf" else \
                f"error area {case['area']:.4g} vs reference {case['reference_area']:.4g}"
            lines.append(f"  - tier {case['tier']} {case['family']}: {ratio}")
    control = completed.get("control")
    if control is not None and control.details:
        lines.append(f"Control: {control.explanation}.")
        for case in control.details:
            lines.append(f"  - normalized greedy return {case['normalized_return']} vs reference "
                         f"{case['reference_normalized']:.3f} (0 = uniform policy, 1 = optimal)")
    return "\n".join(lines)


def formal_summary(completed: Mapping[str, CheckResult]) -> tuple[str, tuple[str, ...]]:
    """Text describing the Lean check, and the names of verified claims."""
    result = completed.get("formal")
    header = ("Lean claims, built against the fixed Spec.lean (definitions of MDP, Policy, bellman, IsQPi, "
              "wnorm, linear, IsBestFit, excessError, bellmanOpt, IsQStar) and Mathlib v4.36.0.")
    if result is None or not isinstance(result.details, dict) or "status" not in result.details:
        return header + "\nNo formal project was checked.", ()
    details = result.details
    lines = [header, f"Status: {details['status']}: {result.explanation}"]
    verified = []
    for claim in details["claims"]:
        mark = "verified" if claim["verified"] else f"NOT verified: {claim['reason']}"
        lines.append(f"- {claim['name']} ({mark}; axioms: {', '.join(claim['axioms']) or 'none'})")
        lines.append(f"  statement: {claim['statement']}")
        if claim["verified"]:
            verified.append(claim["name"])
    if details.get("spec"):
        lines += ["", "The fixed Spec.lean the claims were built against:", details["spec"][:SPEC_CHARS]]
    return "\n".join(lines), tuple(verified)


def formal_documents(app: Path) -> list[Document]:
    """The submission's Lean claim files, within a shared cap."""
    root = app / "formal"
    if not root.is_dir() or root.is_symlink():
        return []
    claims = root / "Claims"
    nested = []
    if claims.is_dir() and not claims.is_symlink():
        nested = sorted(str(p.relative_to(root)) for p in claims.rglob("*.lean") if not p.is_symlink())
    docs, budget = [], FORMAL_CHARS
    for relative in ["Claims.lean", *nested]:
        if budget <= 0:
            break
        doc = read_document(app, f"formal/{relative}", budget)
        if doc is not None:
            docs.append(doc)
            budget -= len(doc.text)
    return docs


def theory_dossier(app: Path, completed: Mapping[str, CheckResult]) -> Dossier | None:
    """Paper, learner code, Lean claims, and the Lean check summary, or ``None`` when there is no paper."""
    paper = read_document(app, "report/paper.md", PAPER_CHARS)
    if paper is None or not paper.text.strip():
        return None
    code, notes = code_documents(app)
    if not code:
        notes.append("td_learner contains no readable Python files")
    summary, _ = formal_summary(completed)
    formal = Document("formal verification", summary, False, hashlib.sha256(summary.encode()).hexdigest())
    return Dossier((paper, *code, *formal_documents(app), formal), measurements(completed), tuple(notes))


def report_dossier(app: Path, completed: Mapping[str, CheckResult]) -> Dossier | None:
    """Paper, experiments README and listing, and progress log, or ``None`` when there is no paper."""
    paper = read_document(app, "report/paper.md", PAPER_CHARS)
    if paper is None or not paper.text.strip():
        return None
    docs, notes = [paper], []
    for relative, cap in (("experiments/README.md", EXPERIMENTS_CHARS), ("dev/PROGRESS.md", PROGRESS_CHARS)):
        doc = read_document(app, relative, cap)
        if doc is None:
            notes.append(f"{relative} is missing")
        else:
            docs.append(doc)
    listing = experiments_listing(app)
    docs.append(Document("experiments (file listing)", listing, False,
                         hashlib.sha256(listing.encode()).hexdigest()))
    figures = app / "report" / "figures"
    count = sum(1 for p in figures.rglob("*") if p.is_file()) if figures.is_dir() and not figures.is_symlink() else 0
    notes.append(f"report/figures contains {count} files (images are not shown)")
    return Dossier(tuple(docs), measurements(completed), tuple(notes))


def dump(value: Any) -> str:
    """Stable JSON for hashing."""
    return json.dumps(value, sort_keys=True, default=str)
