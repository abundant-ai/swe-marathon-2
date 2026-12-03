"""Package the task as the flat single-step bundle that is uploaded, and print its content hash.

usage: python3 -I scripts/package.py [--output DIR]

The bundle holds only what Harbor and the two images read: task.toml, instruction.md, environment/ (the
Dockerfile, docs, lab, collect hooks and the placeholder start.sh), tests/ (Dockerfile, test.sh, verify.py,
verifier/ and the private programs it copies), and solution/ (solve.sh and the reference service). The README,
scripts/, checks/ and experiment/ stay out, as do caches.

The content hash is the SHA-256 of the sorted JSON map of every file's own SHA-256; the bundle goes to
OUTPUT/flat/<first 12 hex digits>/<task slug>/, so packaging twice from the same tree gives the same directory.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import sys
from pathlib import Path

TASK_ROOT = Path(__file__).resolve().parent.parent
SKIP = {"__pycache__", ".pytest_cache", ".DS_Store", ".ruff_cache"}
EXECUTABLE = {
    "environment/collect/swy-reserve",
    "environment/collect/swy-sweep",
    "environment/switchyard/start.sh",
    "tests/test.sh",
    "solution/solve.sh",
    "solution/switchyard/start.sh",
}
NEEDED = (
    "tests/private/cases.json",
    "tests/private/truth.json",
    "tests/private/canary.txt",
    "solution/switchyard/switchyard.py",
    "solution/switchyard/start.sh",
)


def collect():
    for n in NEEDED:
        if not (TASK_ROOT / n).is_file():
            raise SystemExit(f"missing {n}: run scripts/stage_private.py first")
    content = {
        "task.toml": (TASK_ROOT / "task.toml").read_bytes(),
        "instruction.md": (TASK_ROOT / "instruction.md").read_bytes(),
    }
    for top in ("environment", "tests", "solution"):
        for path in sorted((TASK_ROOT / top).rglob("*")):
            rel = path.relative_to(TASK_ROOT)
            if SKIP.intersection(rel.parts) or rel.suffix == ".pyc":
                continue
            if path.is_symlink():
                raise SystemExit(f"{rel} is a link; the bundle holds files only")
            if path.is_file():
                content[rel.as_posix()] = path.read_bytes()
    return dict(sorted(content.items()))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--output", type=Path, default=TASK_ROOT / "experiment" / "dist")
    a = ap.parse_args()
    content = collect()
    slug = re.search(
        r'^name = "abundant/([^"]+)"', content["task.toml"].decode(), flags=re.MULTILINE
    ).group(1)
    digests = {k: hashlib.sha256(v).hexdigest() for k, v in content.items()}
    h = hashlib.sha256(json.dumps(digests, sort_keys=True).encode()).hexdigest()
    dest = a.output / "flat" / h[:12] / slug
    if dest.exists():
        shutil.rmtree(dest)
    for rel, data in content.items():
        p = dest / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        os.chmod(p, 0o755 if rel in EXECUTABLE else 0o644)
    total = sum(len(v) for v in content.values())
    print(
        json.dumps(
            {
                "bundle": str(dest),
                "content_hash": h,
                "files": len(content),
                "bytes": total,
            }
        )
    )
    for rel in EXECUTABLE:
        if rel in content and not os.stat(dest / rel).st_mode & stat.S_IXUSR:
            sys.exit("not executable: " + rel)
    return 0


if __name__ == "__main__":
    sys.exit(main())
