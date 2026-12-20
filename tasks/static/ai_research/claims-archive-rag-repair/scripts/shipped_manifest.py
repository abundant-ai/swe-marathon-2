"""Write tests/shipped_app.json: the sha256 of every file of the service as shipped in environment/app.

Usage: python3 -I scripts/shipped_manifest.py [--check]

The checking code compares a delivered /app with this list; the service exactly as shipped scores 0. The same
files are left out as when the task is packaged (caches and editor files), plus byte-compiled caches, which the
checking code also ignores. With --check, exits 1 when the committed list is out of date.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

TASK_ROOT = Path(__file__).resolve().parent.parent
APP = TASK_ROOT / "environment" / "app"
OUT = TASK_ROOT / "tests" / "shipped_app.json"
SKIP_PARTS = {"__pycache__", ".pytest_cache", ".DS_Store", ".git", ".ruff_cache"}


def manifest() -> dict:
    files = {}
    for d, dirs, names in os.walk(APP):
        dirs[:] = sorted(x for x in dirs if x not in SKIP_PARTS)
        for n in sorted(names):
            p = Path(d) / n
            if n in SKIP_PARTS or n.endswith(".pyc") or p.is_symlink():
                continue
            files[p.relative_to(APP).as_posix()] = hashlib.sha256(
                p.read_bytes()
            ).hexdigest()
    return {"files": files}


def render(m: dict) -> str:
    return json.dumps(m, indent=1, sort_keys=True) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    text = render(manifest())
    if a.check:
        ok = OUT.exists() and OUT.read_text() == text
        print("up to date" if ok else "out of date: run scripts/shipped_manifest.py")
        return 0 if ok else 1
    OUT.write_text(text)
    print(
        f"wrote {OUT.relative_to(TASK_ROOT)} ({len(json.loads(text)['files'])} files)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
