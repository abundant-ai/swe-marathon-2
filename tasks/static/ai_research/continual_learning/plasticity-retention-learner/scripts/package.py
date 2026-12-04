"""Assemble the runtime bundle that is submitted for remote trials.

Run scripts/prepare.py first. From the task root:
    python scripts/package.py                     # 12-hour bundle
    python scripts/package.py --debug-minutes 30  # debugging bundle
    python scripts/package.py --references 3      # reference-measurement bundle

The bundle holds task.toml, instruction.md, environment/, and tests/ with
their staged inputs. Authoring scripts, local checks, and the design notes
stay out. A reference-measurement bundle is a separate task: its evaluation
runs scripts/compute_references.py on the GPU and saves the floors and
ceilings, and it is run once with an agent that does nothing. A debugging bundle states its shorter time in the brief and in the
agent limit, so the agent plans for the time it really has. Output goes to
the Git-ignored experiment/bundle/.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
from collections.abc import Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = "swe-m2_ai-research_plasticity-retention-learner"
FULL_SECONDS = 43200
# Each phrase of the brief that states the time, and how it reads for N minutes.
TIME_PHRASES = (
    ("within **12 hours**", "within **{minutes} minutes**"),
    ("at the 12-hour mark", "at the {minutes}-minute mark"),
)
REFERENCE_SECONDS = 43200
REFERENCE_SCRIPT = """#!/usr/bin/env bash
# Measures the floors and ceilings of every stream and saves them.
set -euo pipefail
umask 077
root=/tests/reference
mkdir -p /logs/verifier/references "$root/experiment" "$root/tests/private"
ln -sfn /logs/verifier/references "$root/experiment/references"
ln -sfn /tests/private/datasets "$root/tests/private/datasets"
nvidia-smi > /logs/verifier/references/gpu.txt 2>&1 || true
status=0
for panel in development private; do
  /opt/venv/bin/python "$root/scripts/compute_references.py" "$panel" \\
    --seeds {seeds} {only} >> /logs/verifier/references/log.txt 2>&1 || status=1
done
echo "{{\\"reward\\": 0.0}}" > /logs/verifier/reward.json
exit "$status"
"""
PUBLISHED_SCRIPT = """#!/usr/bin/env bash
# Runs the plain baseline of one published stream and saves its accuracy.
set -euo pipefail
umask 077
root=/tests/reference
mkdir -p /logs/verifier/references
nvidia-smi > /logs/verifier/references/gpu.txt 2>&1 || true
status=0
/opt/venv/bin/python "$root/scripts/reproduce_published.py" {options} \\
  --datasets "$root/environment/data/datasets" /tests/private/datasets \\
  --out /logs/verifier/references >> /logs/verifier/references/log.txt 2>&1 || status=1
echo "{{\\"reward\\": 0.0}}" > /logs/verifier/reward.json
exit "$status"
"""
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


def add_reference_measurement(
    target: Path,
    seeds: int,
    only: list[str],
    plasticity_only: bool = False,
    max_tasks: int | None = None,
    suffix: str = "",
    extra: str = "",
    published: str = "",
) -> None:
    """Turn a bundle into the reference-measurement task.

    Copies the measurement script and what it imports under tests/reference/
    in the layout the script expects, and replaces the evaluation entry point.

    Args:
        target: An assembled bundle.
        seeds: Seeds averaged per stream.
        only: Stream names to measure; empty for all.
        plasticity_only: Skip the retention ceiling.
        max_tasks: Shorten every stream to at most this many tasks.
        suffix: Added to the task name, so that one stream can be a task of
            its own and several can run at the same time.
        extra: Further options passed to the measurement script unchanged.
        published: When set, the options of scripts/reproduce_published.py;
            the evaluation then runs that script instead.
    """
    root = target / "tests" / "reference"
    copies = (
        ("scripts/compute_references.py", "scripts/compute_references.py"),
        ("scripts/reproduce_published.py", "scripts/reproduce_published.py"),
        ("scripts/panel.json", "scripts/panel.json"),
        ("common", "common"),
        ("tests/verifier", "tests/verifier"),
        ("environment/resources", "environment/resources"),
        ("environment/data/datasets", "environment/data/datasets"),
    )
    for source, destination in copies:
        path = ROOT / source
        (root / destination).parent.mkdir(parents=True, exist_ok=True)
        if path.is_dir():
            shutil.copytree(path, root / destination, ignore=IGNORED)
        else:
            shutil.copyfile(path, root / destination)
    selection = "--only " + " ".join(only) if only else ""
    if plasticity_only:
        selection = "--plasticity-only " + selection
    if max_tasks is not None:
        selection = f"--max-tasks {max_tasks} " + selection
    selection = f"{extra} {selection}".strip()
    script = (
        PUBLISHED_SCRIPT.format(options=published)
        if published
        else REFERENCE_SCRIPT.format(seeds=seeds, only=selection)
    )
    (target / "tests" / "test.sh").write_text(script)
    dockerfile = target / "tests" / "Dockerfile"
    dockerfile.write_text(
        dockerfile.read_text().rstrip()
        + "\nCOPY reference/ /tests/reference/\nRUN chmod -R go-rwx /tests\n"
    )
    config = (target / "task.toml").read_text()
    for old, new in (
        (f'name = "abundant/{NAME}"', f'name = "abundant/{NAME}-references{suffix}"'),
        ("timeout_sec = 21600", f"timeout_sec = {REFERENCE_SECONDS}"),
        (f"timeout_sec = {FULL_SECONDS}\nuser", "timeout_sec = 600\nuser"),
    ):
        if config.count(old) != 1:
            raise ValueError(f"Expected exactly one {old!r} in task.toml")
        config = config.replace(old, new)
    (target / "task.toml").write_text(config)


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
    for folder in ("environment", "tests", "solution"):
        shutil.copytree(ROOT / folder, target / folder, ignore=IGNORED)
    brief = (ROOT / "instruction.md").read_text()
    config = (ROOT / "task.toml").read_text()
    if debug_minutes is not None:
        brief = debug_brief(brief, debug_minutes)
        config = debug_config(config, debug_minutes)
    (target / "instruction.md").write_text(brief)
    (target / "task.toml").write_text(config)


def keep_measured_streams(target: Path, names: Sequence[str] = ()) -> list[str]:
    """Reduce a bundle's private panel to the streams that have references.

    For runs made before every stream is measured, or on a chosen part of
    the panel. Datasets that no remaining stream uses are removed from the
    bundle.

    Args:
        target: An assembled bundle.
        names: Streams to keep; empty keeps every stream with references.

    Returns:
        Names of the streams kept.

    Raises:
        ValueError: No stream is left, or a named stream has no references.
    """
    path = target / "tests" / "private" / "panel.json"
    kept = [e for e in json.loads(path.read_text())["streams"] if e.get("reference")]
    if names:
        kept = [e for e in kept if e["config"]["name"] in names]
        if len(kept) != len(set(names)):
            raise ValueError("A named private stream has no references")
    if not kept:
        raise ValueError("No private stream has references yet")
    path.write_text(json.dumps({"streams": kept}, indent=2))
    used = {entry["config"]["dataset"] for entry in kept}
    for archive in (target / "tests" / "private" / "datasets").glob("*.npz"):
        if archive.stem not in used:
            archive.unlink()
    return [entry["config"]["name"] for entry in kept]


def main() -> int:
    """Parse the options and write the bundle."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--debug-minutes", type=int, default=None)
    parser.add_argument(
        "--measured-only",
        action="store_true",
        help="Keep only the private streams that already have references.",
    )
    parser.add_argument(
        "--private-streams",
        nargs="*",
        default=[],
        help="Keep only these private streams; they must have references.",
    )
    parser.add_argument(
        "--references",
        type=int,
        default=None,
        metavar="SEEDS",
        help="Build the reference-measurement bundle with this many seeds.",
    )
    parser.add_argument("--only", nargs="*", default=[], help="Streams to measure.")
    parser.add_argument("--plasticity-only", action="store_true")
    parser.add_argument("--max-tasks", type=int, default=None)
    parser.add_argument("--tag", default="", help="Added to the task name.")
    parser.add_argument(
        "--published", default="", help="Options of reproduce_published.py."
    )
    parser.add_argument(
        "--measure-options", default="", help="Passed to compute_references.py."
    )
    parser.add_argument(
        "--per-stream",
        action="store_true",
        help="Write one bundle per --only stream, to run them in parallel.",
    )
    args = parser.parse_args()
    if args.references is not None:
        groups = [[name] for name in args.only] if args.per_stream else [args.only]
        if args.published:
            groups = [["published"]]
        for group in groups:
            suffix = f"-{group[0]}" if args.per_stream or args.published else ""
            suffix += f"-{args.tag}" if args.tag else ""
            target = (
                ROOT
                / "experiment"
                / "bundle"
                / f"references{suffix}"
                / f"{NAME}-references{suffix}"
            )
            assemble(target, None)
            add_reference_measurement(
                target,
                args.references,
                group,
                args.plasticity_only,
                args.max_tasks,
                suffix,
                args.measure_options,
                args.published,
            )
            print(target)
        return 0
    kind = "full" if args.debug_minutes is None else f"debug-{args.debug_minutes}m"
    target = ROOT / "experiment" / "bundle" / kind / NAME
    assemble(target, args.debug_minutes)
    if args.measured_only or args.private_streams:
        kept = keep_measured_streams(target, args.private_streams)
        print("Private streams kept:", ", ".join(kept))
    print(target)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
