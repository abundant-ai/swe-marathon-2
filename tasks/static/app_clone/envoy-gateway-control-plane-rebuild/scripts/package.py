"""Packages the task as one flat folder of exactly the files the task runner and the two images read,
and prints its content hash.

The package holds task.toml, instruction.md, environment/, tests/ (with the private worlds) and
solution/. The README, checks/ and scripts/ stay out.

Needs, made beforehand and not committed: tests/private/plan.json and tests/private/worlds/, written
by the private world generator, and solution/reference-seal, kept with it.

The content hash is the SHA-256 of the sorted JSON map of every file's own SHA-256; the package goes
to bundle/<first 12 hex digits>/envoy-gateway-control-plane-rebuild/.

    python3 scripts/package.py [--check-only]
"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
SLUG = "envoy-gateway-control-plane-rebuild"
PARTS = ["task.toml", "instruction.md", "environment", "tests", "solution"]
SKIP = {"__pycache__", ".pytest_cache", ".DS_Store", ".ruff_cache"}
NEEDED = ["tests/private/plan.json", "tests/private/worlds", "solution/reference-seal"]


def files():
    out = []
    for part in PARTS:
        p = os.path.join(ROOT, part)
        if os.path.isfile(p):
            out.append(part)
            continue
        for root, dirs, names in os.walk(p):
            dirs[:] = sorted(d for d in dirs if d not in SKIP)
            for n in sorted(names):
                if n in SKIP or n.endswith(".pyc"):
                    continue
                out.append(os.path.relpath(os.path.join(root, n), ROOT))
    return sorted(out)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check-only", action="store_true")
    args = ap.parse_args()
    missing = [n for n in NEEDED if not os.path.exists(os.path.join(ROOT, n))]
    sync = subprocess.run(
        [sys.executable, os.path.join(ROOT, "scripts", "sync_shared.py"), "--check"],
        check=False,
    )
    listing = files()
    digests = {f: sha256(os.path.join(ROOT, f)) for f in listing}
    total = sum(os.path.getsize(os.path.join(ROOT, f)) for f in listing)
    content = hashlib.sha256(json.dumps(digests, sort_keys=True).encode()).hexdigest()
    print(f"{len(listing)} files, {total} bytes, content hash {content[:12]}")
    if missing:
        print("not staged yet: " + ", ".join(missing))
    if sync.returncode or (missing and not args.check_only):
        return 1
    if args.check_only:
        return 0
    dest = os.path.join(ROOT, "bundle", content[:12], SLUG)
    if os.path.exists(dest):
        shutil.rmtree(dest)
    for f in listing:
        out = os.path.join(dest, f)
        os.makedirs(os.path.dirname(out), exist_ok=True)
        shutil.copy2(os.path.join(ROOT, f), out)
    print(dest)
    return 0


if __name__ == "__main__":
    sys.exit(main())
