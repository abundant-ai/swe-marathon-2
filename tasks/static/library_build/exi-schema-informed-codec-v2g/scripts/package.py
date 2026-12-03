"""Assemble the runtime bundle in experiment/bundle/: task.toml, instruction.md, environment/,
solution/ and tests/ (with the staged private cases). Author notes, checks/ and scripts/ stay out.

usage: python3 scripts/package.py
"""

import hashlib
import os
import shutil
import sys

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(TASK, "experiment", "bundle")
SKIP_DIRS = {"__pycache__", ".ruff_cache", ".git"}
SKIP_SUFFIXES = (".pyc",)


def copy_tree(src, dst):
    for root, dirs, files in os.walk(src):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        rel = os.path.relpath(root, src)
        os.makedirs(os.path.join(dst, rel), exist_ok=True)
        for f in sorted(files):
            if f.endswith(SKIP_SUFFIXES) or f == ".DS_Store":
                continue
            shutil.copy2(os.path.join(root, f), os.path.join(dst, rel, f))


def digest(path):
    h = hashlib.sha256()
    for root, dirs, files in os.walk(path):
        dirs.sort()
        for f in sorted(files):
            p = os.path.join(root, f)
            h.update(os.path.relpath(p, path).encode() + b"\0")
            with open(p, "rb") as fh:
                h.update(hashlib.sha256(fh.read()).digest())
    return h.hexdigest()


def main():
    if not os.path.exists(os.path.join(TASK, "tests", "private", "cases.jsonl")):
        print("stage the private cases first (scripts/stage_private.py)")
        return 1
    if os.path.exists(OUT):
        shutil.rmtree(OUT)
    os.makedirs(OUT)
    for f in ("task.toml", "instruction.md"):
        shutil.copy2(os.path.join(TASK, f), os.path.join(OUT, f))
    for d in ("environment", "solution", "tests"):
        copy_tree(os.path.join(TASK, d), os.path.join(OUT, d))
    size = sum(
        os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(OUT) for f in fs
    )
    print("bundle", OUT, "bytes", size, "digest", digest(OUT)[:12])
    return 0


if __name__ == "__main__":
    sys.exit(main())
