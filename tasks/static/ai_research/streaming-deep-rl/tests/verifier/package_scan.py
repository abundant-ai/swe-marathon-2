"""Inspect the submitted research record without importing anything from it."""

from __future__ import annotations

import re
from pathlib import Path

CODE_SPAN = re.compile(r"(?<!`)(`+)(?!`)((?:.|\n(?![ \t]*\n))+?)(?<!`)\1(?!`)")


TABLE_ROW = re.compile(r"^\s*\|.*\d.*\|.*\d.*\|\s*$")
MAX_SOURCE_BYTES = 1024 * 1024


def _regular(path: Path) -> bool:
    """Return whether ``path`` is a regular file of modest size and not a link."""
    return (
        path.is_file()
        and not path.is_symlink()
        and path.stat().st_size <= MAX_SOURCE_BYTES
    )


def _span_texts(text: str) -> set[str]:
    """Return the content of every inline code span, read the way Markdown reads it.

    One leading and one trailing space are dropped when the span has both and
    is not all spaces. The fully stripped content is accepted as well, so a
    key may be padded for readability, and so is a key written as a quoted
    string literal, which is how it appears in the source of the state dict.
    """
    spans: set[str] = set()
    for match in CODE_SPAN.finditer(text):
        content = " ".join(match.group(2).splitlines())
        spans.add(content.strip(" \t"))
        if content.startswith(" ") and content.endswith(" ") and content.strip(" "):
            content = content[1:-1]
        spans.add(content)
        bare = content.strip(" \t")
        if len(bare) > 2 and bare[0] == bare[-1] and bare[0] in "\"'":
            spans.add(bare[1:-1])
    return spans


def record_problems(
    app_root: Path, state_keys: tuple[str, ...], tasks: tuple[str, ...]
) -> list[str]:
    """List what is missing from the research record.

    Args:
        app_root: Restored ``/app``.
        state_keys: Top-level keys of the learner's state on every task run;
            the report's state inventory has to contain each of them.
        tasks: The development tasks the results table has to cover. A name
            counts in any letter case, with or without spaces, hyphens or
            underscores between its words.

    The check is structural. It establishes that the report names both
    learners, the three conditions and every development task, carries a
    table of numbers, and comes with a baseline learner and a script. It
    does not establish that the numbers were measured.

    Returns:
        One sentence per problem; empty when the record is complete.
    """
    report = app_root / "REPORT.md"
    if not report.is_file() or report.is_symlink():
        return ["REPORT.md is missing"]
    text = report.read_text(errors="replace")
    problems: list[str] = []
    spans = _span_texts(text)
    missing = [key for key in state_keys if key not in spans]
    if missing:
        problems.append(
            f"state inventory does not list as inline code: {', '.join(missing)}"
        )
    squeezed = re.sub(r"[\s_-]+", "", text).lower()
    absent = [task for task in tasks if task.lower() not in squeezed]
    if absent:
        problems.append(f"report has no results for: {', '.join(absent)}")
    wanted = {
        "the streamer learner": ("streamer",),
        "the baseline learner": ("baseline",),
        "the dropouts condition": ("dropout",),
        "the late-rewards condition": ("laterewards",),
        "the change condition": ("change",),
    }
    unnamed = [
        label
        for label, words in wanted.items()
        if not any(word in squeezed for word in words)
    ]
    if unnamed:
        problems.append(f"report does not mention: {', '.join(unnamed)}")
    rows = [line for line in text.splitlines() if TABLE_ROW.match(line)]
    if len(rows) < len(tasks):
        problems.append("report has no results table with a row of numbers per task")
    experiments = app_root / "experiments"
    if not experiments.is_dir() or experiments.is_symlink():
        return [*problems, "experiments/ is missing"]
    baseline = experiments / "baseline"
    sources = [
        baseline / "__init__.py" if baseline.is_dir() else experiments / "baseline.py"
    ]
    if not any(
        _regular(path) and "make_learner" in path.read_text(errors="replace")
        for path in sources
    ):
        problems.append("experiments/ has no baseline learner exporting make_learner")
    scripts = [
        path
        for path in experiments.glob("*.py")
        if _regular(path) and path.name != "baseline.py" and path.stat().st_size > 0
    ]
    if not scripts:
        problems.append("experiments/ has no script that reproduces the results")
    return problems
