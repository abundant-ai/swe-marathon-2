"""Run registered checks in order and aggregate them into a result."""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path
from urllib.parse import unquote

from verifier.judging.evidence import EXPERIMENTS_CHARS, PAPER_CHARS, PROGRESS_CHARS, read_document
from verifier.contracts import CheckResult, RegisteredCheck, VerificationContext, VerificationResult
from verifier.registry import JUDGES
from verifier.scoring import combine


def run_checks(context: VerificationContext, checks: Sequence[RegisteredCheck]) -> VerificationResult:
    """Run each check whose prerequisites passed; skip the rest with a reason.

    ``EvaluationError`` from a check propagates: the evaluation is invalid.
    """
    names = [c.name for c in checks]
    if len(set(names)) != len(names):
        raise ValueError("duplicate check names")
    for check in checks:
        for prerequisite in check.prerequisites:
            if prerequisite not in names[: names.index(check.name)]:
                raise ValueError(f"{check.name} depends on {prerequisite}, which is not registered before it")
    for check in checks:
        failed = [p for p in check.prerequisites if context.completed[p].status != "passed"]
        if failed:
            result = CheckResult(check.name, "skipped", f"prerequisite failed: {', '.join(failed)}", {"score": 0.0})
        elif check.name in JUDGES and not context.judges_enabled:
            result = CheckResult(check.name, "skipped", "judges disabled for this local run", {"score": 0.0})
        else:
            result = check.run(context)
        context.completed[check.name] = result
    results = tuple(context.completed[name] for name in names)
    gate = all(r.status == "passed" for r, c in zip(results, checks, strict=True) if c.mandatory)
    components = {r.requirement: float(r.metrics.get("score", 0.0)) for r in results if r.requirement in
                  context.scoring.weights}
    reward = combine(components, gate, context.scoring)
    # The reward keeps partial credit for earlier priorities; a pass also needs the written work.
    written = {name: document_present(context.app, relative, cap) for name, relative, cap in WRITTEN}
    written["experiment_code"] = experiment_code_present(context.app)
    written["linked_figure"] = linked_figure_present(context.app)
    return VerificationResult(passed=gate and all(written.values()), checks=results,
                              metrics={**components, "reward": reward,
                                       **{f"{name}_present": float(ok) for name, ok in written.items()}})


# The required written deliverables, read with the same caps as the judges.
WRITTEN = (("paper", "report/paper.md", PAPER_CHARS),
           ("experiments", "experiments/README.md", EXPERIMENTS_CHARS),
           ("progress", "dev/PROGRESS.md", PROGRESS_CHARS))


IMAGE_SUFFIXES = (".svg", ".png", ".jpg", ".jpeg", ".gif", ".webp")
LINK = re.compile(r"\]\(\s*<?([^)>\s]+)>?(?:\s+\"[^\"]*\")?\s*\)|src=[\"']([^\"']+)[\"']")


def _regular(path: Path, root: Path) -> bool:
    """A regular file inside ``root`` reached without symbolic links."""
    try:
        relative = path.relative_to(root)
    except ValueError:
        return False
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            return False
    return path.is_file()


def experiment_code_present(app: Path) -> bool:
    """Whether ``experiments/`` holds a non-empty Python script as a regular file."""
    root = app / "experiments"
    if not root.is_dir() or root.is_symlink():
        return False
    return any(_regular(p, app) and p.stat().st_size > 0 for p in root.rglob("*.py"))


def linked_figure_present(app: Path) -> bool:
    """Whether the paper links an image file that exists under ``report/figures/``."""
    paper = read_document(app, "report/paper.md", PAPER_CHARS)
    if paper is None:
        return False
    figures = (app / "report" / "figures").resolve()
    for match in LINK.finditer(paper.text):
        target = unquote((match.group(1) or match.group(2)).split("#")[0].split("?")[0])
        if not target.lower().endswith(IMAGE_SUFFIXES) or "://" in target:
            continue
        path = app / "report" / target.lstrip("/") if not target.startswith("/app/") else app / target[5:]
        try:
            inside = path.resolve().is_relative_to(figures)
        except OSError:
            continue
        if inside and _regular(path, app):
            return True
    return False


def document_present(app, relative: str, cap: int) -> bool:
    """Whether ``relative`` is a regular file, reached without symbolic links, with text within ``cap``."""
    document = read_document(app, relative, cap)
    return document is not None and bool(document.text.strip())
