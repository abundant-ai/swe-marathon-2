"""Assemble the runtime bundle that is submitted for remote trials.

Run scripts/prepare.py first. From the task root:
    python scripts/package.py                     # 12-hour bundle
    python scripts/package.py --debug-minutes 30  # debugging bundle

The bundle holds task.toml, instruction.md, environment/, and tests/ with
their staged inputs. Authoring scripts, local checks, and the design notes
stay out. A debugging bundle states its shorter time in the brief and in the
agent limit, so the agent plans for the time it really has. Output goes to
the Git-ignored experiment/bundle/.
"""

from __future__ import annotations

import argparse
import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = "swe-m2_ai-research_plasticity-retention-learner"
FULL_SECONDS = 43200
# Each phrase of the brief that states the time, and how it reads for N minutes.
TIME_PHRASES = (
    ("within **12 hours**", "within **{minutes} minutes**"),
    ("at the 12-hour mark", "at the {minutes}-minute mark"),
)
IGNORED = shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache")


def debug_brief(brief: str, minutes: int) -> str:
    """Return the brief with every statement of the time set to minutes.

    Args:
        brief: Text of instruction.md.
        minutes: The debugging time.

    Returns:
        The rewritten brief.

    Raises:
        ValueError: A time phrase is missing or repeated, or another mention
            of 12 hours would be left behind.
    """
    for phrase, replacement in TIME_PHRASES:
        if brief.count(phrase) != 1:
            raise ValueError(f"Expected exactly one {phrase!r} in the brief")
        brief = brief.replace(phrase, replacement.format(minutes=minutes))
    if re.search(r"12[\s-]hours?", brief):
        raise ValueError("The brief still mentions 12 hours")
    return brief


def debug_config(config: str, minutes: int) -> str:
    """Return task.toml with the agent limit set to minutes.

    Args:
        config: Text of task.toml.
        minutes: The debugging time.

    Returns:
        The rewritten configuration.

    Raises:
        ValueError: The 12-hour agent limit is not found exactly once.
    """
    line = f"timeout_sec = {FULL_SECONDS}"
    if config.count(line) != 1:
        raise ValueError("Expected exactly one 12-hour agent limit in task.toml")
    return config.replace(line, f"timeout_sec = {minutes * 60}")


def assemble(target: Path, debug_minutes: int | None) -> None:
    """Write the bundle.

    Args:
        target: Folder to create; replaced when it exists.
        debug_minutes: Debugging time, or None for the 12-hour bundle.

    Raises:
        FileNotFoundError: scripts/prepare.py has not staged its outputs.
    """
    for staged in (ROOT / "environment" / "data", ROOT / "tests" / "private"):
        if not staged.is_dir():
            raise FileNotFoundError(f"Run scripts/prepare.py first: {staged} missing")
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True)
    for folder in ("environment", "tests"):
        shutil.copytree(ROOT / folder, target / folder, ignore=IGNORED)
    brief = (ROOT / "instruction.md").read_text()
    config = (ROOT / "task.toml").read_text()
    if debug_minutes is not None:
        brief = debug_brief(brief, debug_minutes)
        config = debug_config(config, debug_minutes)
    (target / "instruction.md").write_text(brief)
    (target / "task.toml").write_text(config)


def main() -> int:
    """Parse the options and write the bundle."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--debug-minutes", type=int, default=None)
    args = parser.parse_args()
    kind = "full" if args.debug_minutes is None else f"debug-{args.debug_minutes}m"
    target = ROOT / "experiment" / "bundle" / kind / NAME
    assemble(target, args.debug_minutes)
    print(target)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
