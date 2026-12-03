"""The report, experiment files, and progress log the brief asks for exist."""

from __future__ import annotations

import os
from pathlib import Path

from verifier.contracts import CheckResult, VerificationContext

PROGRESS_FILE = "PROGRESS.md"
REPORT_FILE = "REPORT.md"


def has_text(path: Path) -> bool:
    """Tell whether path is a regular file with content besides whitespace."""
    if path.is_symlink() or not path.is_file():
        return False
    with path.open("rb") as stream:
        while block := stream.read(1 << 16):
            if block.strip():
                return True
    return False


def test_development_record(context: VerificationContext) -> CheckResult:
    """Measure how much of the requested development record was kept.

    Args:
        context: The evaluation's paths.

    Returns:
        A result whose "share" metric is D: one third each for a report with
        content, experiment files besides the progress log, and a progress
        log with content. The status is "passed" when all three are present.
    """
    report = has_text(context.submission / REPORT_FILE)
    progress = has_text(context.experiments / PROGRESS_FILE)
    files = False
    if context.experiments.is_dir() and not context.experiments.is_symlink():
        files = any(
            Path(folder) / name != context.experiments / PROGRESS_FILE
            for folder, _names, names in os.walk(context.experiments)
            for name in names
        )
    share = (report + files + progress) / 3
    return CheckResult(
        "development_record",
        "passed" if share == 1 else "failed",
        f"report={report}, experiment_files={files}, progress_log={progress}",
        {"share": share},
    )
