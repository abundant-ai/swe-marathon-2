"""Keeps the shared code identical in every build context.

The lab package lives in environment/lab/portlab/, the reference adapter in solution/adapter/ and
the Envoy Gateway build script in environment/build/.
Both Docker build contexts need copies, because a build sees only its own folder:

    environment/lab/portlab/         -> tests/lab/portlab/
    solution/adapter/portreeve_eg.py -> environment/refgate/adapter/, tests/adapter/
    environment/build/eg_build.py    -> tests/build/eg_build.py

    python3 scripts/sync_shared.py          copy
    python3 scripts/sync_shared.py --check  exit 1 if any copy differs
"""

import filecmp
import os
import shutil
import sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
PAIRS = [
    ("environment/lab/portlab", "tests/lab/portlab"),
    ("solution/adapter/portreeve_eg.py", "environment/refgate/adapter/portreeve_eg.py"),
    ("solution/adapter/portreeve_eg.py", "tests/adapter/portreeve_eg.py"),
    ("environment/build/eg_build.py", "tests/build/eg_build.py"),
]


def files_of(path):
    if os.path.isfile(path):
        return {"": path}
    out = {}
    for root, dirs, files in os.walk(path):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for f in files:
            if f.endswith(".pyc"):
                continue
            p = os.path.join(root, f)
            out[os.path.relpath(p, path)] = p
    return out


def main():
    check = "--check" in sys.argv
    bad = 0
    for src, dst in PAIRS:
        s = files_of(os.path.join(ROOT, src))
        d_path = os.path.join(ROOT, dst)
        if check:
            d = files_of(d_path) if os.path.exists(d_path) else {}
            if set(s) != set(d) or any(
                not filecmp.cmp(s[k], d[k], shallow=False) for k in s
            ):
                print(f"differs: {src} -> {dst}")
                bad += 1
            continue
        if os.path.isdir(d_path):
            shutil.rmtree(d_path)
        for rel, p in s.items():
            out = os.path.join(d_path, rel) if rel else d_path
            os.makedirs(os.path.dirname(out), exist_ok=True)
            shutil.copyfile(p, out)
        print(f"copied {src} -> {dst}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
