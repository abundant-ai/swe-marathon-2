"""Stage the git-ignored parts of the task from their private source before packaging.

Usage: python3 -I scripts/stage_private.py --private DIR [--replace] [--measure] [--draw b|c]
                                          [--solution oracle|reach|boundary]

From the private source DIR (outside every public repository):
- gen/ and fonts/                    -> tests/private/gen/, tests/private/fonts/
- seeds/seed-a.txt                   -> tests/private/seed-a.txt (mode 0600)
- seeds/seed-<draw>.txt              -> tests/private/seed-b.txt (mode 0600): next quarter's seed, or with --draw c
                                        the held-out seed, for a measurement build that checks the reference on a
                                        held-out draw
- anchors/anchors_<GPU>.json         -> tests/private/anchors/, or with --measure only the marker
                                        tests/private/anchors/MEASURE (a measurement build carries no end points)
- <solution>/app/                    -> solution/app/ (the reference service; with --solution reach the generic
                                        service whose reach is measured on the same scale; with --solution boundary a
                                        service that reports what one command can leave for the next)

For today's archive, which the archive server's image draws in a build stage of its own:
- gen/ without gen/novel/ (next quarter's layouts and wording), fonts/, seeds/seed-a.txt
                                     -> environment/draw/gen/, environment/draw/fonts/, environment/draw/seed-a.txt
Neither next quarter's seed, its layouts nor the counting code ever goes to environment/.

A destination that already exists is left alone unless --replace is given; the anchors folder and solution/app are
always staged afresh.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

TASK_ROOT = Path(__file__).resolve().parent.parent
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store")
IGNORE_DRAW = shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store", "novel")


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


def _replace_tree(src: Path, dest: Path, replace: bool, ignore=IGNORE) -> str:
    dest = _inside_task(dest)
    if dest.exists():
        if not replace:
            return f"kept {dest.relative_to(TASK_ROOT)}"
        shutil.rmtree(dest)
    shutil.copytree(src, dest, ignore=ignore)
    return f"staged {dest.relative_to(TASK_ROOT)}"


def _replace_file(src: Path, dest: Path, replace: bool, mode: int = 0o644) -> str:
    dest = _inside_task(dest)
    if dest.exists() and not replace:
        return f"kept {dest.relative_to(TASK_ROOT)}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dest)
    os.chmod(dest, mode)
    return f"staged {dest.relative_to(TASK_ROOT)}"


def stage_private(
    src: Path, replace: bool, measure: bool, draw: str, solution: str
) -> list[str]:
    for need in (
        "gen/build.py",
        "gen/novel/__init__.py",
        "fonts",
        "seeds/seed-a.txt",
        f"seeds/seed-{draw}.txt",
        f"{solution}/app/bin/archive",
    ):
        if not (src / need).exists():
            raise SystemExit(f"private source lacks {need}")
    if draw != "b" and not measure:
        raise SystemExit(
            "a draw other than next quarter's is only for a measurement build"
        )
    if solution != "oracle" and not measure:
        raise SystemExit(
            "a service other than the reference is only for a measurement build"
        )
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
            src / f"seeds/seed-{draw}.txt",
            TASK_ROOT / "tests/private/seed-b.txt",
            True,
            0o600,
        ),
        _replace_tree(src / f"{solution}/app", TASK_ROOT / "solution/app", True),
    ]
    anchors = _inside_task(TASK_ROOT / "tests/private/anchors")
    if anchors.exists():
        shutil.rmtree(anchors)
    anchors.mkdir(parents=True)
    (anchors / ".keep").touch()
    if measure:
        (anchors / "MEASURE").write_text("measurement build: no scale end points\n")
        out.append("staged tests/private/anchors/MEASURE")
        return out
    found = (
        sorted((src / "anchors").glob("anchors_*.json"))
        if (src / "anchors").is_dir()
        else []
    )
    if not found:
        raise SystemExit(
            "no scale end points in the private source; stage a measurement build with --measure"
        )
    for f in found:
        out.append(_replace_file(f, anchors / f.name, True))
    return out


def stage_draw(src: Path, replace: bool) -> list[str]:
    """Today's seed and the generator without next quarter's layouts and wording, for the archive server's draw
    stage."""
    draw = TASK_ROOT / "environment/draw"
    stale = _inside_task(draw / "score.py")
    if stale.exists():
        stale.unlink()
    return [
        _replace_tree(src / "gen", draw / "gen", replace, IGNORE_DRAW),
        _replace_tree(src / "fonts", draw / "fonts", replace),
        _replace_file(src / "seeds/seed-a.txt", draw / "seed-a.txt", replace, 0o644),
    ]


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--private", required=True, type=Path)
    ap.add_argument("--replace", action="store_true")
    ap.add_argument("--measure", action="store_true")
    ap.add_argument("--draw", choices=["b", "c"], default="b")
    ap.add_argument(
        "--solution", choices=["oracle", "reach", "boundary"], default="oracle"
    )
    a = ap.parse_args()
    lines = stage_private(a.private.resolve(), a.replace, a.measure, a.draw, a.solution)
    lines += stage_draw(a.private.resolve(), a.replace)
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
