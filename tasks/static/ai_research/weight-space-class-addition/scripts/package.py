"""Stage the runtime bundle for upload. Author-side; never shipped.

Copies only the files the runner needs into experiment/dist/<task-name>/: task.toml,
instruction.md, the agent image inputs (environment/), the verifier image inputs (tests/,
including the generated tests/private/ test files) and the reference solution (solution/). The README, checks/, scripts/ and experiment/ stay out.

usage: python scripts/package.py
"""

import shutil
import sys
from pathlib import Path

TASK = Path(__file__).resolve().parents[1]
NAME = "swe-m2_ai-research_weight-space-class-addition"
RUNTIME = ("task.toml", "instruction.md", "environment", "tests", "solution")


def package(task: Path, out: Path) -> Path:
    """Copy the runtime files of the task into a fresh bundle directory.

    Called by main before an upload. Deletes any earlier bundle at the destination.

    Args:
        task: Task root holding the maintained sources.
        out: Directory that receives the bundle; replaced if it exists.

    Returns:
        The bundle directory.

    Raises:
        FileNotFoundError: The generated private test files are missing; run build_assets.py.
    """
    private = task / "tests" / "private" / "test-images.u8"
    if not private.exists():
        raise FileNotFoundError(
            f"{private} is missing; run scripts/build_assets.py first"
        )
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    ignore = shutil.ignore_patterns("__pycache__", ".pytest_cache", "data")
    for name in RUNTIME:
        src = task / name
        if src.is_dir():
            shutil.copytree(src, out / name, ignore=ignore)
        else:
            shutil.copy2(src, out / name)
    return out


def main() -> None:
    """Build the bundle under experiment/dist and print its path."""
    print(package(TASK, TASK / "experiment" / "dist" / NAME))


if __name__ == "__main__":
    sys.exit(main())
