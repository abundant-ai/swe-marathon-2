"""Stage what both images need and build the upload bundle. Author-side tooling; never shipped.

From the task directory:
    python scripts/prepare.py            # stage, then build dist/<task>
    python scripts/prepare.py --check    # exit 1 if a staged copy has drifted

``common/runner`` is the only copy of the runner that is edited. This script
copies it into each image's build context (``environment/app/runner`` for the
candidate, ``tests/trusted/runner`` for the verifier) and copies the private
evaluation plan (``scripts/eval.json``) to ``tests/private/eval.json``. The
staged copies are git-ignored. The bundle under ``dist/`` holds exactly what
is uploaded: both build contexts, the solution, the instruction and
``task.toml``.
"""

from __future__ import annotations

import filecmp
import shutil
import sys
from pathlib import Path

TASK = Path(__file__).resolve().parents[1]
NAME = "swe-m2_ai-research_streaming-deep-rl"
RUNNER = TASK / "common" / "runner"
STAGED_RUNNERS = (
    TASK / "environment" / "app" / "runner",
    TASK / "tests" / "trusted" / "runner",
)
PLAN = TASK / "scripts" / "eval.json"
STAGED_PLAN = TASK / "tests" / "private" / "eval.json"
REVIEW_POINTERS = ("harbor_report =", "source_ref =")
SHIPPED = ("environment", "tests", "solution", "instruction.md", "task.toml")
SKIPPED = shutil.ignore_patterns("__pycache__", ".gitignore", ".ruff_cache")


def drift() -> list[str]:
    """List staged files that are missing or differ from their source."""
    found: list[str] = []
    for target in STAGED_RUNNERS:
        names = {path.name for root in (RUNNER, target) for path in root.glob("*.py")}
        for name in sorted(names):
            source, copy = RUNNER / name, target / name
            if not (
                source.is_file()
                and copy.is_file()
                and filecmp.cmp(source, copy, shallow=False)
            ):
                found.append(str(copy.relative_to(TASK)))
    if not (STAGED_PLAN.is_file() and filecmp.cmp(PLAN, STAGED_PLAN, shallow=False)):
        found.append(str(STAGED_PLAN.relative_to(TASK)))
    return found


def stage() -> None:
    """Copy the runner and the evaluation plan into the build contexts."""
    for target in STAGED_RUNNERS:
        shutil.rmtree(target, ignore_errors=True)
        shutil.copytree(RUNNER, target, ignore=SKIPPED)
    STAGED_PLAN.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(PLAN, STAGED_PLAN)


def bundle() -> Path:
    """Build the upload bundle and return its path."""
    target = TASK / "dist" / NAME
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True)
    for name in SHIPPED:
        source = TASK / name
        if source.is_dir():
            shutil.copytree(source, target / name, ignore=SKIPPED)
        else:
            shutil.copyfile(source, target / name)
    settings = target / "task.toml"
    settings.write_text(
        "".join(
            line
            for line in settings.read_text().splitlines(keepends=True)
            if not line.startswith(REVIEW_POINTERS)
        )
    )
    return target


def main(argv: list[str]) -> int:
    """Stage and bundle, or report drift with ``--check``."""
    if "--check" in argv:
        found = drift()
        for name in found:
            print(f"differs: {name}")
        return 1 if found else 0
    stage()
    print(bundle())
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
