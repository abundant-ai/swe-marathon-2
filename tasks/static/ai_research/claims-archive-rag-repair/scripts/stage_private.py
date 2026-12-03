"""Stage the git-ignored parts of the task from their private source before packaging.

Usage: python3 -I scripts/stage_private.py --private DIR [--current-archive DIR] [--replace]

From the private source DIR (outside every public repository):
- gen/ and fonts/                    -> tests/private/gen/, tests/private/fonts/
- seeds/seed-a.txt, seeds/seed-b.txt -> tests/private/seed-a.txt, tests/private/seed-b.txt (mode 0600)
- anchors/anchors_<GPU>.json         -> tests/private/anchors/ (the folder always exists, empty until measured)
- oracle/app/                        -> solution/app/

From a rendered current archive (the generator's output for seed A, every self-check passed):
- archive/, questions.jsonl, tables.jsonl -> environment/data/current/
- answers.jsonl                           -> environment/data/current/answers.jsonl, with "slice" renamed "family"

A destination that already exists is left alone unless --replace is given.
"""

from __future__ import annotations

import argparse
import json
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
        TASK_ROOT / "environment" / "data",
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


def stage_current(render: Path, replace: bool) -> list[str]:
    if (render / "NOT_FINAL").exists():
        raise SystemExit("the rendered current archive did not pass its self-checks")
    checks = json.loads((render / "checks.json").read_text(encoding="utf-8"))
    if not checks.get("all_pass"):
        raise SystemExit("the rendered current archive did not pass its self-checks")
    dest = _inside_task(TASK_ROOT / "environment/data/current")
    if dest.exists():
        if not replace:
            return [f"kept {dest.relative_to(TASK_ROOT)}"]
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    shutil.copytree(render / "archive", dest / "archive")
    for f in ("questions.jsonl", "tables.jsonl"):
        shutil.copyfile(render / f, dest / f)
    with (
        open(render / "answers.jsonl", encoding="utf-8") as fh,
        open(dest / "answers.jsonl", "w", encoding="utf-8") as out,
    ):
        for line in fh:
            if not line.strip():
                continue
            row = json.loads(line)
            if "slice" in row:
                row["family"] = row.pop("slice")
            out.write(json.dumps(row, sort_keys=True) + "\n")
    pdfs = len(list((dest / "archive").glob("*.pdf")))
    return [f"staged {dest.relative_to(TASK_ROOT)} ({pdfs} documents)"]


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--private", required=True, type=Path)
    ap.add_argument("--current-archive", type=Path)
    ap.add_argument("--replace", action="store_true")
    a = ap.parse_args()
    lines = stage_private(a.private.resolve(), a.replace)
    if a.current_archive:
        lines += stage_current(a.current_archive.resolve(), a.replace)
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
