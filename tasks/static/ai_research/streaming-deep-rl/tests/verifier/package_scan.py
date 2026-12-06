"""Inspect the submitted research record without importing anything from it."""

from __future__ import annotations

import gzip
import io
import json
import math
import re
from pathlib import Path

MAX_RESULTS_BYTES = 8 * 1024 * 1024
MAX_LOG_BYTES = 256 * 1024 * 1024
CODE_SPAN = re.compile(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)")
LEARNERS = ("streamer", "baseline")
MIN_SEEDS = 3


def _load_log(path: Path) -> list[dict]:
    """Read a runner output file, plain or gzip-compressed, as a list of run records."""
    if path.stat().st_size > MAX_LOG_BYTES:
        raise ValueError("log file is too large")
    data = path.read_bytes()
    if path.suffix == ".gz":
        with gzip.open(io.BytesIO(data)) as stream:
            data = stream.read(MAX_LOG_BYTES + 1)
        if len(data) > MAX_LOG_BYTES:
            raise ValueError("log file is too large")
    records = json.loads(data)
    if not isinstance(records, list):
        raise ValueError("log is not a list of runs")
    return [record for record in records if isinstance(record, dict)]


def _span_texts(text: str) -> set[str]:
    """Return the content of every inline code span, read the way Markdown reads it.

    One leading and one trailing space are dropped when the span has both and
    is not all spaces. The fully stripped content is accepted as well, so a
    key may be padded for readability.
    """
    spans: set[str] = set()
    for match in CODE_SPAN.finditer(text):
        content = match.group(2)
        spans.add(content.strip(" \t"))
        if content.startswith(" ") and content.endswith(" ") and content.strip(" "):
            content = content[1:-1]
        spans.add(content)
    return spans


def _logged_score(record: dict, steps: int) -> float | None:
    """Recompute a run's score from its logged episodes, as the runner defines it.

    Raises:
        ValueError: The record is not a full-length run that finished, or its
            episodes could not have come from the runner: ends that do not
            increase or lie outside the run, or returns that are not finite.
    """
    if record.get("failure") is not None or record.get("steps") != steps:
        raise ValueError("the run did not complete")
    last = 0
    window: list[float] = []
    for end, value in record["episodes"]:
        if isinstance(end, bool) or not isinstance(end, int) or not last < end <= steps:
            raise ValueError("episode ends are not increasing steps of the run")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError("episode return is not a finite number")
        last = end
        if end > 0.9 * steps:
            window.append(float(value))
    return sum(window) / len(window) if window else None


def _results_problems(experiments: Path, tasks: tuple[str, ...], steps: int) -> list[str]:
    """List what ``experiments/results.json`` lacks.

    The file lists runs as ``{"learner", "task", "seed", "steps", "score",
    "log"}``. A run counts when its log, a file written by ``python -m runner
    run --out`` inside ``experiments/``, holds a full-length run of the same
    learner (the last dotted part of the module name it was run as), task and
    seed that reached its last step, and the score recomputed from the logged
    episodes equals the listed score to within 1e-6 (``null`` when no episode
    finished in the scoring window). Runs that stopped early may be listed
    but do not count. ``streamer`` and
    ``baseline`` each need three such runs with distinct seeds on every
    development task.
    """
    path = experiments / "results.json"
    if not path.is_file() or path.is_symlink() or path.stat().st_size > MAX_RESULTS_BYTES:
        return ["experiments/results.json is missing or larger than 8 MiB"]
    try:
        runs = json.loads(path.read_text(errors="replace"))["runs"]
        if not isinstance(runs, list):
            raise TypeError("runs is not a list")
    except (ValueError, KeyError, TypeError) as error:
        return [f"experiments/results.json cannot be read: {error}"]
    root = experiments.resolve()
    logs: dict[Path, list[dict]] = {}
    seeds: dict[tuple[str, str], set[int]] = {}
    for run in runs:
        if not isinstance(run, dict) or run.get("steps") != steps or "score" not in run:
            continue
        learner, task, seed, score, log = (run.get(key) for key in ("learner", "task", "seed", "score", "log"))
        if learner not in LEARNERS or task not in tasks or isinstance(seed, bool) or not isinstance(seed, int):
            continue
        if not isinstance(log, str) or (score is not None and (isinstance(score, bool) or not isinstance(score, (int, float)))):
            continue
        target = (experiments / log).resolve()
        if root not in target.parents or not target.is_file():
            continue
        try:
            if target not in logs:
                logs[target] = _load_log(target)
            matches = [
                record
                for record in logs[target]
                if (str(record.get("learner")).rpartition(".")[2], record.get("task"), record.get("seed"))
                == (learner, task, seed)
                and record.get("total_steps") == steps
            ]
            logged = _logged_score(matches[0], steps) if matches else None
        except (OSError, EOFError):
            logs.setdefault(target, [])
            continue
        except (ValueError, KeyError, TypeError, OverflowError):
            logs.setdefault(target, [])
            continue
        if not matches or (logged is None) != (score is None):
            continue
        try:
            if logged is not None and not math.isclose(logged, float(score), rel_tol=1e-6, abs_tol=1e-6):
                continue
        except OverflowError:
            continue
        seeds.setdefault((learner, task), set()).add(seed)
    return [
        f"experiments/results.json has fewer than {MIN_SEEDS} full-length runs of {learner} on {task} that match their logs"
        for learner in LEARNERS
        for task in tasks
        if len(seeds.get((learner, task), ())) < MIN_SEEDS
    ]


def record_problems(app_root: Path, state_keys: tuple[str, ...], tasks: tuple[str, ...], steps: int) -> list[str]:
    """List what is missing from the research record.

    Args:
        app_root: Restored ``/app``.
        state_keys: Top-level keys of the learner's state on every task run;
            the report's state inventory has to contain each of them.
        tasks: The development tasks the results table has to cover.
        steps: Length of a full run.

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
        problems.append(f"state inventory does not list as inline code: {', '.join(missing)}")
    absent = [task for task in tasks if task not in text]
    if absent:
        problems.append(f"report has no results for: {', '.join(absent)}")
    experiments = app_root / "experiments"
    if not experiments.is_dir() or experiments.is_symlink():
        return problems + ["experiments/ is missing"]
    return problems + _results_problems(experiments, tasks, steps)
