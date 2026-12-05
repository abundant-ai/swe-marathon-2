"""Stage the runtime files of this task into a folder that can be uploaded.

The upload must not contain the author README, development scripts, checks or
experiments, so the bundle is built by copying only what the runner needs.
"""

from __future__ import annotations

import argparse
import shutil
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ("task.toml", "instruction.md", "environment", "tests", ".dockerignore")
SKIP = shutil.ignore_patterns(".DS_Store", "__pycache__", "*.pyc")


def stage(parent: Path, solution: Path | None) -> Path:
    """Copy the runtime files into a new bundle named after the task.

    Args:
        parent: Directory that will contain the bundle. Created when missing.
        solution: Optional folder to ship as the bundle's `solution/`. When it is
            None the task's own `solution/` is used if it exists.

    Returns:
        The bundle directory to pass to `oddish preflight` or `oddish run`.

    Raises:
        FileExistsError: The bundle already exists; it is never overwritten.
        FileNotFoundError: A required runtime file or the given solution is missing.
    """
    name = tomllib.loads((ROOT / "task.toml").read_text())["task"]["name"].split("/")[
        -1
    ]
    bundle = parent / name
    if bundle.exists():
        raise FileExistsError(bundle)
    chosen = solution if solution is not None else ROOT / "solution"
    if solution is not None and not solution.is_dir():
        raise FileNotFoundError(solution)
    bundle.mkdir(parents=True)
    for entry in RUNTIME:
        source = ROOT / entry
        if not source.exists():
            raise FileNotFoundError(source)
        if source.is_dir():
            shutil.copytree(source, bundle / entry, ignore=SKIP)
        else:
            shutil.copy2(source, bundle / entry)
    if chosen.is_dir():
        shutil.copytree(chosen, bundle / "solution", ignore=SKIP)
    return bundle


def main() -> None:
    """Parse the destination and optional solution folder, stage the bundle and print its path."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("parent", type=Path, help="Directory that will hold the bundle")
    parser.add_argument(
        "--solution", type=Path, default=None, help="Folder to ship as solution/"
    )
    arguments = parser.parse_args()
    print(stage(arguments.parent, arguments.solution))


if __name__ == "__main__":
    main()
