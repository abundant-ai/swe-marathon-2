"""Package the task as the flat bundle that is uploaded, and print its content hash.

Usage: python3 -I package.py [--output DIR]

The bundle holds only what Harbor and the two images read: task.toml, instruction.md, environment/, tests/ (with
the private key in tests/private/seed.key, which is not committed) and solution/. solution/build/ is added to the
bundle only: the case builder from tests/grader/ and the same key, which solve.sh runs to work out the reference
databases. The modules shared by solution/witness/ and tests/grader/ must be byte-identical. Development folders
(checks/, scripts/, experiment/), the README and caches stay out.

The content hash is the SHA-256 of the sorted JSON map of every file's own SHA-256; the bundle goes to
OUTPUT/<first 12 hex digits>/<task slug>/, so packaging twice from the same tree gives the same directory.
"""

import argparse
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

TASK_ROOT = Path(__file__).resolve().parent.parent
SKIP_PARTS = {"__pycache__", ".pytest_cache", ".DS_Store", ".git", ".ruff_cache"}
EXECUTABLE = {"tests/test.sh", "solution/solve.sh"}
SHARED = ("rules.py", "dbgen.py", "sqlast.py", "search.py")


def collect():
    key = TASK_ROOT / "tests" / "private" / "seed.key"
    if not key.is_file():
        raise SystemExit("missing tests/private/seed.key")
    if not re.fullmatch(r"[0-9a-f]{64}\n?", key.read_text()):
        raise SystemExit("tests/private/seed.key must hold 64 hex digits")
    grader = TASK_ROOT / "tests" / "grader"
    for name in SHARED:
        if (TASK_ROOT / "solution" / "witness" / name).read_bytes() != (
            grader / name
        ).read_bytes():
            raise SystemExit(
                "solution/witness/%s differs from tests/grader/%s" % (name, name)
            )
    content = {
        "task.toml": (TASK_ROOT / "task.toml").read_bytes(),
        "instruction.md": (TASK_ROOT / "instruction.md").read_bytes(),
    }
    for top in ("environment", "tests", "solution"):
        for path in sorted((TASK_ROOT / top).rglob("*")):
            rel = path.relative_to(TASK_ROOT)
            if SKIP_PARTS.intersection(rel.parts) or rel.suffix == ".pyc":
                continue
            if path.is_symlink():
                raise SystemExit("%s is a link; the bundle holds files only" % rel)
            if rel.parts[:2] == ("tests", "private") and rel.name != "seed.key":
                continue
            if path.is_file():
                content[rel.as_posix()] = path.read_bytes()
    for path in sorted(grader.glob("*.py")):
        content["solution/build/" + path.name] = path.read_bytes()
    content["solution/build/seed.key"] = key.read_bytes()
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
    out = a.output / h[:12] / slug
    if out.exists():
        shutil.rmtree(out)
    for rel, data in content.items():
        p = out / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        p.chmod(0o755 if rel in EXECUTABLE else 0o644)
    total = sum(len(v) for v in content.values())
    print("%s  %d files, %.1f MB  %s" % (h[:12], len(content), total / 1e6, out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
