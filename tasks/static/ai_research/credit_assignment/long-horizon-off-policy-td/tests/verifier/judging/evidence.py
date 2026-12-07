"""Collect the submitted documents and the verifier's measurements for the judges.

Reads only regular files inside the application directory, never through a
symbolic link, and caps every document's size. Quotes in judge answers are
checked against exactly the text built here.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from verifier.contracts import CheckResult
from verifier.formal import SOURCE_CHARS

PAPER_CHARS = 150_000
CODE_CHARS = 120_000
EXPERIMENTS_CHARS = 30_000
EXPERIMENT_FILES_CHARS = 80_000
EXPERIMENT_TEXT_SUFFIXES = (".py", ".sh", ".bash", ".yaml", ".yml", ".toml", ".json", ".jsonl", ".ndjson", ".csv",
                            ".tsv", ".txt", ".log", ".cfg", ".ini", ".conf", ".properties")
EXPERIMENT_TEXT_NAMES = ("Makefile", "makefile")  # other files, Markdown included, only if the README names them
FIGURE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
                ".webp": "image/webp"}
FIGURES = 8
FIGURE_BYTES = 2 << 20
SVG_CHARS = 200_000
PROGRESS_CHARS = 40_000
# Equal to the published source cap, so every accepted Lean project is shown in full.
FORMAL_CHARS = SOURCE_CHARS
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
class Figure:
    """One image given to a judge.

    Attributes:
        path: Path relative to ``/app``.
        media_type: MIME type.
        data: Image bytes.
    """

    path: str
    media_type: str
    data: bytes


@dataclass(frozen=True)
class Dossier:
    """Everything one judge sees."""

    documents: tuple[Document, ...]
    measurements: str
    notes: tuple[str, ...] = field(default_factory=tuple)
    figures: tuple[Figure, ...] = ()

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
                "figures": {f.path: hashlib.sha256(f.data).hexdigest() for f in self.figures},
                "notes": list(self.notes)}


DATA_SUFFIXES = (".jsonl", ".ndjson", ".csv", ".tsv", ".txt", ".log")
DATA_DIRS = ("results", "data", "runs", "logs", "outputs")


def is_data(relative: str) -> bool:
    """Whether an experiments file is data (read after scripts and configurations).

    Data is a file with a data suffix, or a ``.json`` file inside a directory
    named ``results``, ``data``, ``runs``, ``logs``, or ``outputs``. Every
    other ``.json`` file counts as configuration.
    """
    path = Path(relative)
    suffix = path.suffix.lower()
    return suffix in DATA_SUFFIXES or (suffix == ".json" and any(p in DATA_DIRS for p in path.parts[:-1]))


def _is_text(path: Path) -> bool:
    """Whether ``path`` is a regular file (not a link) whose first 8 KiB have no NUL byte.

    Text in another encoding is still text: it is read with undecodable bytes replaced.
    """
    if path.is_symlink():
        return False
    try:
        with path.open("rb") as handle:
            head = handle.read(8192)
    except OSError:
        return False
    return b"\0" not in head


def _mentions(text: str, name: str) -> bool:
    """Whether ``text`` names ``name`` as a whole word or path, not as part of a longer word.

    ``name`` is relative to the experiments directory; it may be written with a
    leading ``./``, ``experiments/``, or ``/app/experiments/``.
    """
    prefix = r"(?:\./|(?:/app/)?experiments/)?"
    return re.search(rf"(?<![\w.\-/]){prefix}{re.escape(name)}(?![\w\-])", text) is not None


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
    """Read one submitted text file with a character cap, or ``None`` if absent, unsafe, or not text."""
    path = _safe_file(app, relative)
    if path is None or not _is_text(path):
        return None  # a file with a NUL in its first 8 KiB is listed by name and size only, never read
    # Read at most four bytes per kept character (the longest UTF-8 sequence) plus one, so a huge
    # file costs no more than its cap; the digest still covers the whole file, read in chunks.
    digest, more = hashlib.sha256(), False
    with path.open("rb") as handle:
        raw = handle.read(4 * cap + 1)
        digest.update(raw)
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
            more = True
    text = raw.decode("utf-8", errors="replace")
    return Document(relative, text[:cap], len(text) > cap or more, digest.hexdigest())


def _python_files(app: Path, package: str) -> list[str]:
    root = app / package
    if not root.is_dir() or root.is_symlink():
        return []
    files = [str(p.relative_to(app)) for p in sorted(root.rglob("*.py")) if "__pycache__" not in p.parts]
    return [f for f in files if _safe_file(app, f) is not None]


def is_test_file(relative: str) -> bool:
    """Whether a learner file is test code: pytest's default file names, ``conftest.py``,
    or anything under a ``tests`` or ``test`` directory."""
    path = Path(relative)
    name = path.name
    return (fnmatch.fnmatch(name, "test_*.py") or fnmatch.fnmatch(name, "*_test.py") or name == "conftest.py"
            or any(part in ("tests", "test") for part in path.parts[:-1]))


def code_documents(app: Path, cap: int = CODE_CHARS) -> tuple[list[Document], list[str]]:
    """The learner package's Python files, non-test modules first, within a shared cap."""
    files = _python_files(app, "td_learner")
    files.sort(key=lambda f: (is_test_file(f), f))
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


def experiment_documents(app: Path, cap: int = EXPERIMENT_FILES_CHARS) -> tuple[list[Document], list[str]]:
    """Text files under ``experiments/`` other than its README: scripts and configurations first, then data.

    Text files in a listed format are included, and so is any other UTF-8
    text file the README names as a whole word or path (scripts often have no extension). Other
    files, figures aside, are listed in the notes as omitted.
    """
    root = app / "experiments"
    if not root.is_dir() or root.is_symlink():
        return [], []
    readme = app / "experiments" / "README.md"
    try:
        # Only the part of the README within its published read limit can name files.
        document = read_document(app, "experiments/README.md", EXPERIMENTS_CHARS)
        named = document.text if document is not None else ""
    except OSError:
        named = ""
    files, notes, unlisted = [], [], set()
    for p in sorted(root.rglob("*")):
        if "__pycache__" in p.parts or not p.is_file() or p == readme:
            continue
        relative = str(p.relative_to(app))
        # Files the README names are read whatever their suffix, if they are text.
        listed = p.suffix.lower() in EXPERIMENT_TEXT_SUFFIXES or p.name in EXPERIMENT_TEXT_NAMES
        if (listed or _mentions(named, p.name) or _mentions(named, str(p.relative_to(root)))) and _is_text(p):
            files.append(relative)
            if not listed:
                unlisted.add(relative)
        elif p.suffix.lower() not in FIGURE_TYPES:
            notes.append(f"{relative} omitted: not a text file in a listed format and not named in "
                         "experiments/README.md")
    files = [f for f in files if f != "experiments/README.md" and _safe_file(app, f) is not None]
    files.sort(key=lambda f: (is_data(f), f in unlisted, f))  # listed scripts, then named files, then data
    docs, budget = [], cap
    for relative in files:
        if budget <= 0:
            notes.append(f"{relative} omitted: experiments size cap reached")
            continue
        doc = read_document(app, relative, budget)
        if doc is not None:
            docs.append(doc)
            budget -= len(doc.text)
    return docs, notes


def figure_files(app: Path) -> tuple[list[Figure], list[Document], list[str]]:
    """Figures under ``report/figures``.

    Raster images (up to ``FIGURES`` of at most ``FIGURE_BYTES`` each) are
    shown as images; SVG files are shown as text documents within a shared
    cap. Anything else is named in the notes.
    """
    root = app / "report" / "figures"
    if not root.is_dir() or root.is_symlink():
        return [], [], ["report/figures is missing"]
    out, svgs, notes, budget = [], [], [], SVG_CHARS
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        relative = str(path.relative_to(app))
        media = FIGURE_TYPES.get(path.suffix.lower())
        if _safe_file(app, relative) is None:
            continue
        if path.suffix.lower() == ".svg":
            doc = read_document(app, relative, budget) if budget > 0 else None
            if doc is None:
                notes.append(f"{relative} is not shown: SVG size cap reached")
            else:
                svgs.append(doc)
                budget -= len(doc.text)
        elif media is None:
            notes.append(f"{relative} is not a PNG, JPEG, GIF, WebP, or SVG image and is not shown")
        elif path.stat().st_size > FIGURE_BYTES:
            notes.append(f"{relative} is larger than {FIGURE_BYTES >> 20} MiB and is not shown")
        elif len(out) >= FIGURES:
            notes.append(f"{relative} is not shown: at most {FIGURES} figures are shown")
        else:
            out.append(Figure(relative, media, path.read_bytes()))
    return out, svgs, notes


def target_miss(case: Mapping) -> str:
    """The largest excess error over the last checkpoints against the allowed value at the same checkpoint."""
    limits = [float(v) for v in case.get("allowed_tail") or []]
    worst = None
    for run in case["runs"]:
        curve = [float(v) for v in (run.get("curve") or [])][-len(limits):] if limits else []
        for value, allowed in zip(curve, limits, strict=False):
            if worst is None or value - allowed > worst[0] - worst[1]:
                worst = (value, allowed)
    return "no curve recorded" if worst is None else \
        f"excess error {worst[0]:.4g} at a late checkpoint where {worst[1]:.4g} was allowed"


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
            if diverged:
                outcome = "diverged"
            elif failed:
                outcome = "failed: " + failed[0][:120]
            elif case["passed"]:
                outcome = "stable, within the finite-budget target at every one of the last checkpoints"
            else:
                outcome = (f"bounded, but missed the finite-budget target: {target_miss(case)}. This is a miss at a "
                           f"fixed budget of steps, not by itself evidence against convergence in the limit")
            family = case["case"].split("-")[-1] if not case["case"].startswith("adversarial") else \
                "random_counterexample (fresh)"
            # Structural parameters let a judge decide whether a theorem's assumptions cover the case;
            # seeds stay private.
            shown = ", ".join(f"{k} = {v:g}" if isinstance(v, (int, float)) else f"{k} = {v}"
                              for k, v in sorted(case.get("params", {}).items()) if "seed" not in k)
            lines.append(f"  - {family}" + (f" ({shown})" if shown else "") + f": {outcome}")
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
    """The submission's Lean claim files, within a shared cap equal to the published source limit.

    A project within the limit is shown whole. Anything cut is named in a
    final note document, so the judge knows what it cannot see.
    """
    root = app / "formal"
    if not root.is_dir() or root.is_symlink():
        return []
    claims = root / "Claims"
    nested = []
    if claims.is_dir() and not claims.is_symlink():
        nested = sorted(str(p.relative_to(root)) for p in claims.rglob("*.lean") if not p.is_symlink())
    docs, budget, omitted = [], FORMAL_CHARS, []
    for relative in ["Claims.lean", *nested]:
        if budget <= 0:
            omitted.append(relative)
            continue
        doc = read_document(app, f"formal/{relative}", budget)
        if doc is not None:
            docs.append(doc)
            budget -= len(doc.text)
            if doc.truncated:
                omitted.append(f"{relative} (cut)")
    if omitted:
        text = ("These Lean files exceed the published size limit and are not shown, so claims that depend "
                "on them cannot be checked against their definitions: " + ", ".join(omitted))
        docs.append(Document("formal/omitted", text, False, hashlib.sha256(text.encode()).hexdigest()))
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
    audit = audit_document(completed)
    return Dossier((paper, *code, *formal_documents(app), formal, audit), measurements(completed), tuple(notes))


def audit_document(completed: Mapping[str, CheckResult]) -> Document:
    """Lines of the learner code that read files, the environment, or similar, found by a text search."""
    contract = completed.get("contract")
    hits = (contract.details or {}).get("source_audit", []) if contract is not None else []
    if hits:
        lines = [f"{h['file']}:{h['line']}: {h['text']}  [{', '.join(h['matches'])}]" for h in hits]
        text = ("A text search of td_learner for file, environment, pickle, subprocess, and socket access "
                "found these lines. They may be harmless (tests, imports); judge whether the learner uses "
                "anything other than the episodes given to update:\n" + "\n".join(lines))
    else:
        text = "A text search of td_learner for file, environment, pickle, subprocess, and socket access found nothing."
    return Document("source audit", text, False, hashlib.sha256(text.encode()).hexdigest())


def report_dossier(app: Path, completed: Mapping[str, CheckResult]) -> Dossier | None:
    """Paper, experiments README, listing, scripts and data, progress log, and figures; ``None`` with no paper."""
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
    scripts, more = experiment_documents(app)
    docs += scripts
    notes += more
    figures, svgs, more = figure_files(app)
    docs += svgs
    notes += more
    return Dossier(tuple(docs), measurements(completed), tuple(notes), tuple(figures))


def dump(value: Any) -> str:
    """Stable JSON for hashing."""
    return json.dumps(value, sort_keys=True, default=str)
