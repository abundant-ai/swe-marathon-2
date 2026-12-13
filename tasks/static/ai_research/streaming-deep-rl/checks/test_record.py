"""Unit tests for the research-record check."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))

from verifier.package_scan import record_problems

TASKS = ("InvertedDoublePendulum", "SpaceInvaders")
BODY = (
    "`streamer` against `baseline` under dropouts, late rewards and a change. `params`\n\n"
    "| task | streamer | baseline |\n| --- | ---: | ---: |\n"
)


def _app(root: Path, names: tuple[str, ...], complete: bool = True) -> Path:
    """Create a submission whose report has one table row per name and return it."""
    experiments = root / "experiments"
    experiments.mkdir()
    rows = "".join(f"| {name} | 1.0 ± 0.1 | 0.5 ± 0.1 |\n" for name in names)
    (root / "REPORT.md").write_text(BODY + rows)
    if complete:
        (experiments / "baseline").mkdir()
        (experiments / "baseline" / "__init__.py").write_text(
            "def make_learner(obs, act, run): ...\n"
        )
        (experiments / "run.py").write_text("print('run')\n")
    return root


def test_spaced_task_names_count(tmp_path: Path) -> None:
    """A report may write task names as words."""
    app = _app(tmp_path, ("Inverted Double Pendulum", "Space Invaders"))
    assert record_problems(app, ("params",), TASKS) == []


def test_missing_task_is_reported(tmp_path: Path) -> None:
    """A development task the report never names is a problem."""
    app = _app(tmp_path, ("SpaceInvaders", "Breakout"))
    assert record_problems(app, ("params",), TASKS) == [
        "report has no results for: InvertedDoublePendulum"
    ]


def test_report_shell_is_reported(tmp_path: Path) -> None:
    """Task names and state keys alone are not a record."""
    (tmp_path / "experiments").mkdir()
    (tmp_path / "REPORT.md").write_text(f"{' '.join(TASKS)} `params`\n")
    problems = record_problems(tmp_path, ("params",), TASKS)
    assert len(problems) == 4


def test_missing_baseline_and_scripts_are_reported(tmp_path: Path) -> None:
    """The experiments directory has to hold a baseline learner and a script."""
    app = _app(tmp_path, TASKS, complete=False)
    assert record_problems(app, ("params",), TASKS) == [
        "experiments/ has no baseline learner exporting make_learner",
        "experiments/ has no script that reproduces the results",
    ]
