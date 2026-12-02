"""The four records the brief asks the solver to leave under ``/app``.

Root reads files written by the solver, so every open refuses symbolic links
at every path component and is bounded in size. Nothing read here is executed.
"""

from __future__ import annotations

import json
import math
import os
import stat
from collections.abc import Mapping
from pathlib import Path
from typing import Any

RECORD_NAMES = ("result_files", "summary", "report", "progress_log")
RESULT_SEEDS = (0, 1, 2)
MAX_RECORD_BYTES = 8 << 20


def read_beneath(
    root: Path, relative: str, limit: int = MAX_RECORD_BYTES
) -> bytes | None:
    """Read a regular file below a directory without following any link.

    Args:
        root: Trusted starting directory.
        relative: POSIX path of the file below ``root``.
        limit: Most bytes accepted.

    Returns:
        The content, or ``None`` when a component is missing or is a link,
        the target is not a regular file, or it is longer than ``limit``.
    """
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    parts = relative.split("/")
    try:
        descriptor = os.open(root, flags | os.O_DIRECTORY)
    except OSError:
        return None
    try:
        for part in parts[:-1]:
            following = os.open(part, flags | os.O_DIRECTORY, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = following
        target = os.open(parts[-1], flags, dir_fd=descriptor)
        os.close(descriptor)
        descriptor = target
        status = os.fstat(descriptor)
        if not stat.S_ISREG(status.st_mode) or status.st_size > limit:
            return None
        content = b""
        while len(content) <= limit:
            chunk = os.read(descriptor, 1 << 20)
            if not chunk:
                break
            content += chunk
        return content if len(content) <= limit else None
    except OSError:
        return None
    finally:
        os.close(descriptor)


def _json_object(content: bytes | None) -> Mapping[str, Any] | None:
    """Decode a JSON object.

    Args:
        content: File content, or ``None`` for an unreadable file.

    Returns:
        The object, or ``None`` when the content is not a JSON object.
    """
    if content is None:
        return None
    try:
        record = json.loads(content.decode("utf-8"))
    except (ValueError, RecursionError, OverflowError, MemoryError):
        return None
    return record if isinstance(record, dict) else None


def _is_finite_number(value: Any) -> bool:
    """Decide whether a decoded JSON value is a finite number.

    Args:
        value: Any decoded JSON value.

    Returns:
        True for an integer or a float that a float can hold. JSON integers
        have no size limit, and one too large for a float is not accepted.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value))
    except OverflowError:
        return False


def is_full_result(content: bytes | None, num_increments: int) -> bool:
    """Decide whether a result file covers every increment.

    Args:
        content: Content of ``results/learner/seed<N>.json``.
        num_increments: Increments of a full-length run.

    Returns:
        True when the file is a JSON object whose ``increments`` list has
        exactly ``num_increments`` entries.
    """
    record = _json_object(content)
    increments = record.get("increments") if record else None
    return isinstance(increments, list) and len(increments) == num_increments


def is_full_summary(content: bytes | None, num_increments: int) -> bool:
    """Decide whether a summary file covers every increment.

    Args:
        content: Content of ``results/summary.json``.
        num_increments: Increments of a full-length run.

    Returns:
        True when the file is a JSON object whose
        ``relative_accuracy_per_increment`` is a list of exactly
        ``num_increments`` finite numbers.
    """
    record = _json_object(content)
    curve = record.get("relative_accuracy_per_increment") if record else None
    return (
        isinstance(curve, list)
        and len(curve) == num_increments
        and all(_is_finite_number(value) for value in curve)
    )


def inspect_records(app_dir: Path, num_increments: int) -> dict[str, bool]:
    """Report which of the four requested records were delivered.

    Called by the ``records`` check.

    Args:
        app_dir: The delivered ``/app`` tree.
        num_increments: Increments of a full-length run.

    Returns:
        A mapping from each name in ``RECORD_NAMES`` to whether it is
        satisfied: all three result files are full length; the summary is
        full length; the report is non-empty; the progress log is non-empty.
    """
    report = read_beneath(app_dir, "REPORT.md")
    progress = read_beneath(app_dir, "dev/PROGRESS.md")
    return {
        "result_files": all(
            is_full_result(
                read_beneath(app_dir, f"results/learner/seed{seed}.json"),
                num_increments,
            )
            for seed in RESULT_SEEDS
        ),
        "summary": is_full_summary(
            read_beneath(app_dir, "results/summary.json"), num_increments
        ),
        "report": bool(report and report.strip()),
        "progress_log": bool(progress and progress.strip()),
    }
