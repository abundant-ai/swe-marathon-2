"""Stage the git-ignored parts of the task from their private source before packaging.

Usage: python3 -I scripts/stage_private.py --private DIR [--replace]

From the private source DIR (outside every public repository):
- gen/ and fonts/                    -> tests/private/gen/, tests/private/fonts/
- seeds/seed-a.txt, seeds/seed-b.txt -> tests/private/seed-a.txt, tests/private/seed-b.txt (mode 0600)
- anchors/anchors_<GPU>.json         -> tests/private/anchors/ (the folder always exists, empty until measured)
- oracle/app/                        -> solution/app/

For today's archive, which the archive server's image draws in a build stage of its own:
- gen/, fonts/, seeds/seed-a.txt     -> environment/draw/gen/, environment/draw/fonts/, environment/draw/seed-a.txt
- tests/score.py (the counting code) -> environment/draw/score.py
Next quarter's seed never goes to environment/.

A destination that already exists is left alone unless --replace is given.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

TASK_ROOT = Path(__file__).resolve().parent.parent
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store")


def _inside_task(dest: Path) -> Path:
    dest = dest.resolve()
    allowed = [
        TASK_ROOT / "tests" / "private",
        TASK_ROOT / "solution" / "app",
        TASK_ROOT / "environment" / "draw",
    ]
    if not any(dest == a or a in dest.parents for a in allowed):
        raise SystemExit(f"refusing to write outside the staged folders: {dest}")
    return dest


def _replace_tree(src: Path, dest: Path, replace: bool) -> str:
    dest = _inside_task(dest)
    if dest.exists():
        if not replace:
            return f"kept {dest.relative_to(TASK_ROOT)}"
        shutil.rmtree(dest)
    shutil.copytree(src, dest, ignore=IGNORE)
    return f"staged {dest.relative_to(TASK_ROOT)}"


def _replace_file(src: Path, dest: Path, replace: bool, mode: int = 0o644) -> str:
    dest = _inside_task(dest)
    if dest.exists() and not replace:
        return f"kept {dest.relative_to(TASK_ROOT)}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dest)
    os.chmod(dest, mode)
    return f"staged {dest.relative_to(TASK_ROOT)}"


def stage_private(src: Path, replace: bool) -> list[str]:
    for need in (
        "gen/build.py",
        "fonts",
        "seeds/seed-a.txt",
        "seeds/seed-b.txt",
        "oracle/app/bin/archive",
    ):
        if not (src / need).exists():
            raise SystemExit(f"private source lacks {need}")
    out = [
        _replace_tree(src / "gen", TASK_ROOT / "tests/private/gen", replace),
        _replace_tree(src / "fonts", TASK_ROOT / "tests/private/fonts", replace),
        _replace_file(
            src / "seeds/seed-a.txt",
            TASK_ROOT / "tests/private/seed-a.txt",
            replace,
            0o600,
        ),
        _replace_file(
            src / "seeds/seed-b.txt",
            TASK_ROOT / "tests/private/seed-b.txt",
            replace,
            0o600,
        ),
        _replace_tree(src / "oracle/app", TASK_ROOT / "solution/app", replace),
    ]
    anchors = _inside_task(TASK_ROOT / "tests/private/anchors")
    anchors.mkdir(parents=True, exist_ok=True)
    (anchors / ".keep").touch()
    for f in (
        sorted((src / "anchors").glob("anchors_*.json"))
        if (src / "anchors").is_dir()
        else []
    ):
        out.append(_replace_file(f, anchors / f.name, True))
    return out


def stage_draw(src: Path, replace: bool) -> list[str]:
    """Today's seed, the generator and the counting code, for the archive server's draw stage."""
    draw = TASK_ROOT / "environment/draw"
    return [
        _replace_tree(src / "gen", draw / "gen", replace),
        _replace_tree(src / "fonts", draw / "fonts", replace),
        _replace_file(src / "seeds/seed-a.txt", draw / "seed-a.txt", replace, 0o644),
        _replace_file(TASK_ROOT / "tests/score.py", draw / "score.py", True),
    ]


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--private", required=True, type=Path)
    ap.add_argument("--replace", action="store_true")
    a = ap.parse_args()
    lines = stage_private(a.private.resolve(), a.replace)
    lines += stage_draw(a.private.resolve(), a.replace)
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
