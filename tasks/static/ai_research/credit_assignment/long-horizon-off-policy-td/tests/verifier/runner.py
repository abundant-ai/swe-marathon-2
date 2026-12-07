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
    written = {name: document_present(context.app, relative, cap) for name, relative, cap in WRITTEN}
    written["experiment_code"] = experiment_code_present(context.app)
    written["linked_figure"] = linked_figure_present(context.app)
    if not written["experiment_code"] and "report" in components:
        components["report"] = 0.0  # the experiments must include a Python script to earn report credit
    reward = combine(components, gate, context.scoring)
    # The reward keeps partial credit for earlier priorities; a pass also needs the written work,
    # and a theory assessment that did not fail (judges may be disabled in a local run).
    written["proofs"] = all(r.status != "failed" for r in results if r.requirement == "theory")
    return VerificationResult(passed=gate and all(written.values()), checks=results,
                              metrics={**components, "reward": reward,
                                       **{f"{name}_present": float(ok) for name, ok in written.items()}})


# The required written deliverables, read with the same caps as the judges.
WRITTEN = (("paper", "report/paper.md", PAPER_CHARS),
           ("experiments", "experiments/README.md", EXPERIMENTS_CHARS),
           ("progress", "dev/PROGRESS.md", PROGRESS_CHARS))


IMAGE_SUFFIXES = (".svg", ".png", ".jpg", ".jpeg", ".gif", ".webp")
INLINE_IMAGE = re.compile(r"!\[(?:[^\]\\]|\\.)*\]\(\s*(<[^>]*>|[^\s)]+)(?:\s+(?:\"[^\"]*\"|'[^']*'|\([^)]*\)))?\s*\)")
REFERENCE_IMAGE = re.compile(r"!\[((?:[^\]\\]|\\.)*)\](?:\[([^\]]*)\])?")
DEFINITION = re.compile(r"^ {0,3}\[([^\]]+)\]:\s*(<[^>]*>|\S+)", re.M)
IMG_TAG = re.compile(r"<img\b[^>]*?\bsrc\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s>]+))", re.I)


def image_targets(text: str) -> list[str]:
    """Destinations of image markup only: inline and reference-style Markdown images, and ``<img src>``."""
    targets = [m.group(1) for m in INLINE_IMAGE.finditer(text)]
    definitions = {" ".join(m.group(1).lower().split()): m.group(2) for m in DEFINITION.finditer(text)}
    for m in REFERENCE_IMAGE.finditer(text):
        if text[m.end():m.end() + 1] == "(":
            continue  # an inline image, handled above
        label = m.group(2) if m.group(2) else m.group(1)
        target = definitions.get(" ".join(label.lower().split()))
        if target:
            targets.append(target)
    targets += [next(g for g in m.groups() if g is not None) for m in IMG_TAG.finditer(text)]
    return [t[1:-1] if t.startswith("<") and t.endswith(">") else t for t in targets]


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
    """Whether the paper embeds, with image markup, an image file that exists under ``report/figures/``."""
    paper = read_document(app, "report/paper.md", PAPER_CHARS)
    if paper is None:
        return False
    figures = (app / "report" / "figures").resolve()
    for raw in image_targets(displayed(paper.text)):
        target = unquote(raw.split("#")[0].split("?")[0])
        if not target.lower().endswith(IMAGE_SUFFIXES) or "://" in target:
            continue
        path = app / "report" / target.lstrip("/") if not target.startswith("/app/") else app / target[5:]
        try:
            inside = path.resolve().is_relative_to(figures)
        except OSError:
            continue
        if inside and _regular(path, app) and path.stat().st_size > 0:
            return True
    return False


HTML_COMMENT = re.compile(r"<!--.*?(?:-->|\Z)", re.S)
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,}).*?(?:^ {0,3}\1[`~]*[ \t]*$|\Z)", re.S | re.M)
CODE_SPAN = re.compile(r"(`+)(?!`).+?(?<!`)\1(?!`)", re.S)


def displayed(text: str) -> str:
    """``text`` without HTML comments, fenced code blocks, and code spans, where image markup is not shown."""
    for pattern in (HTML_COMMENT, FENCE, CODE_SPAN):
        text = pattern.sub(" ", text)
    return text


def document_present(app, relative: str, cap: int) -> bool:
    """Whether ``relative`` is a regular file, reached without symbolic links, with text within ``cap``."""
    document = read_document(app, relative, cap)
    return document is not None and bool(document.text.strip())
