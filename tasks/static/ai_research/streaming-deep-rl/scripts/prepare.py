"""Stage what both images need and build the upload bundle. Author-side tooling; never shipped.

From the task directory:
    python scripts/prepare.py            # stage, then build dist/<task>
    python scripts/prepare.py --check    # exit 1 if a staged copy has drifted

``common/usrl`` is the only copy of the framework that is edited. This script
copies it into each image's build context (``environment/usrl`` for the
candidate, ``tests/usrl`` for the verifier), where the Dockerfiles install it
at ``/opt/usrl``, and copies the private evaluation settings
(``scripts/eval.json``) to ``tests/private/eval.json``. The staged copies are
git-ignored. The bundle under ``dist/`` holds exactly what is uploaded: both
build contexts, the solution, the instruction and ``task.toml``.
"""

from __future__ import annotations

import filecmp
import shutil
import sys
from pathlib import Path

TASK = Path(__file__).resolve().parents[1]
NAME = "swe-m2_ai-research_streaming-deep-rl"
FRAMEWORK = TASK / "common" / "usrl"
STAGED_FRAMEWORKS = (
    TASK / "environment" / "usrl",
    TASK / "tests" / "usrl",
)
PLAN = TASK / "scripts" / "eval.json"
STAGED_PLAN = TASK / "tests" / "private" / "eval.json"
REVIEW_POINTERS = ("harbor_report =", "source_ref =")
SHIPPED = ("environment", "tests", "solution", "instruction.md", "task.toml")
# Caches, local environments and run outputs are never part of the framework.
LEFT_OUT = (
    "__pycache__",
    ".gitignore",
    ".ruff_cache",
    ".pytest_cache",
    ".venv",
    "*.egg-info",
    "results",
    "report",
    "*.log",
    "*.tmp",
)
SKIPPED = shutil.ignore_patterns(*LEFT_OUT)


def _files(root: Path) -> set[Path]:
    """Return the relative paths of the files under ``root`` that are staged."""
    found: set[Path] = set()
    if not root.is_dir():
        return found
    for path in root.rglob("*"):
        relative = path.relative_to(root)
        if path.is_file() and not any(
            part_path.match(pattern)
            for part_path in (Path(part) for part in relative.parts)
            for pattern in LEFT_OUT
        ):
            found.add(relative)
    return found


def drift() -> list[str]:
    """List staged files that are missing, extra or differ from their source."""
    found: list[str] = []
    source = _files(FRAMEWORK)
    for target in STAGED_FRAMEWORKS:
        staged = _files(target)
        for name in sorted(source | staged):
            if not (
                name in source
                and name in staged
                and filecmp.cmp(FRAMEWORK / name, target / name, shallow=False)
            ):
                found.append(str((target / name).relative_to(TASK)))
    if not (STAGED_PLAN.is_file() and filecmp.cmp(PLAN, STAGED_PLAN, shallow=False)):
        found.append(str(STAGED_PLAN.relative_to(TASK)))
    return found


def stage() -> None:
    """Copy the framework and the evaluation settings into the build contexts."""
    for target in STAGED_FRAMEWORKS:
        shutil.rmtree(target, ignore_errors=True)
        shutil.copytree(FRAMEWORK, target, ignore=SKIPPED)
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
