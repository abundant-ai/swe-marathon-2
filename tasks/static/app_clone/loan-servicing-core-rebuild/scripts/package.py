"""Builds the upload bundle in experiment/bundle/: the runtime files only, the private sessions and the reference
service's source included, author material left out. Prints the bundle's file count, size and a content digest.

Run from the task directory after private/generate.py has written tests/private/sessions.json.gz:
    python3 scripts/package.py
"""

from __future__ import annotations

import hashlib
import shutil
import sys
from pathlib import Path

TASK = Path(__file__).resolve().parents[1]
OUT = TASK / "experiment" / "bundle"
FILES = ["task.toml", "instruction.md"]
TREES = {
    "environment": (
        "Dockerfile",
        "fsmaint-reserve",
        "fsmaint-sweep",
        "docs",
        "examples",
    ),
    "tests": (
        "Dockerfile",
        "test.sh",
        "verify.py",
        "verifier",
        "private/sessions.json.gz",
    ),
    "solution": ("solve.sh", "run", "larkspur"),
}
LEFT_OUT = {"__pycache__", ".DS_Store", ".ruff_cache"}


def included() -> list[Path]:
    paths = [TASK / name for name in FILES]
    for folder, names in TREES.items():
        for name in names:
            path = TASK / folder / name
            if not path.exists():
                sys.exit(f"missing: {path.relative_to(TASK)}")
            if path.is_dir():
                paths += [
                    p
                    for p in sorted(path.rglob("*"))
                    if p.is_file()
                    and not LEFT_OUT & set(p.parts)
                    and p.suffix != ".pyc"
                ]
            else:
                paths.append(path)
    return paths


def main() -> None:
    if OUT.exists():
        shutil.rmtree(OUT)
    digest, size = hashlib.sha256(), 0
    paths = included()
    for path in paths:
        relative = path.relative_to(TASK)
        target = OUT / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
        data = path.read_bytes()
        size += len(data)
        digest.update(
            relative.as_posix().encode() + b"\0" + hashlib.sha256(data).digest()
        )
    print(
        f"{len(paths)} files, {size:,} bytes, content digest {digest.hexdigest()[:12]}, in {OUT.relative_to(TASK)}"
    )


if __name__ == "__main__":
    main()
