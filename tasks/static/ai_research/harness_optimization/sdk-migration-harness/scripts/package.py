"""Package the task as the flat bundle that is uploaded, and print its content hash and size.

    python3 scripts/package.py [--output DIR]

The bundle holds only what Harbor and the two images read: task.toml, instruction.md,
environment/, tests/ (with the private fleet and its cases, without the generator in
tests/private/gen) and solution/ (with the gold migrations). Development folders (checks/,
scripts/, experiment/) and the README stay out. The private fleet (tests/private/) and the gold
migrations (solution/gold/) are not in the repository; make them first with
scripts/fleetgen/fleet.py, and run scripts/sync.py.

The content hash is the SHA-256 of the sorted JSON map of every file's SHA-256; the bundle goes to
OUTPUT/<first 12 hex digits>/<slug>/, so packaging twice from the same tree gives the same place.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
SKIP = {"__pycache__", ".DS_Store", ".pytest_cache", ".ruff_cache"}
EXECUTABLE = {
    "environment/agent/agent",
    "environment/worker/worker-serve",
    "environment/hooks/agent-handover",
    "environment/staging/bin/stagectl",
    "tests/test.sh",
    "tests/starter/agent",
    "tests/app/staging/bin/stagectl",
    "solution/solve.sh",
    "solution/reference/agent",
}
LIMIT = 100 << 20


def wanted(rel: Path) -> bool:
    if SKIP.intersection(rel.parts) or rel.suffix == ".pyc":
        return False
    for root in (Path("environment/staging"), Path("tests/app/staging")):
        if rel.is_relative_to(root):
            parts = rel.relative_to(root).parts
            if parts[0] == "cell" or (
                parts[0] == "bin" and parts != ("bin", "stagectl")
            ):
                return False
    return rel.parts[:3] != ("tests", "private", "gen")


def collect() -> dict[str, bytes]:
    for need in (
        TASK / "tests" / "private" / "cases",
        TASK / "tests" / "private" / "fleet",
        TASK / "solution" / "gold",
    ):
        if not need.is_dir() or not any(need.iterdir()):
            raise SystemExit(
                f"missing {need.relative_to(TASK)}: run the fleet generator first"
            )
    content = {
        name: (TASK / name).read_bytes() for name in ("task.toml", "instruction.md")
    }
    for top in ("environment", "tests", "solution"):
        for path in sorted((TASK / top).rglob("*")):
            rel = path.relative_to(TASK)
            if path.is_symlink():
                raise SystemExit(f"{rel} is a link; the bundle holds files only")
            if path.is_file() and wanted(rel):
                content[rel.as_posix()] = path.read_bytes()
    return dict(sorted(content.items()))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=TASK / "experiment" / "dist")
    args = parser.parse_args()
    if subprocess.run(
        [sys.executable, str(TASK / "scripts" / "sync.py"), "--check"], check=False
    ).returncode:
        raise SystemExit("tests/ copies are stale: run scripts/sync.py")
    content = collect()
    slug = re.search(
        r'^name = "abundant/([^"]+)"', content["task.toml"].decode(), flags=re.MULTILINE
    ).group(1)
    digests = {rel: hashlib.sha256(data).hexdigest() for rel, data in content.items()}
    bundle_hash = hashlib.sha256(
        json.dumps(digests, sort_keys=True).encode()
    ).hexdigest()
    size = sum(len(data) for data in content.values())
    if size > LIMIT:
        raise SystemExit(f"the bundle is {size} bytes, over {LIMIT}")
    out = args.output / bundle_hash[:12] / slug
    if out.exists():
        shutil.rmtree(out)
    for rel, data in content.items():
        path = out / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        path.chmod(0o755 if rel in EXECUTABLE else 0o644)
    print(
        json.dumps(
            {
                "bundle": str(out),
                "hash": bundle_hash,
                "files": len(content),
                "bytes": size,
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
