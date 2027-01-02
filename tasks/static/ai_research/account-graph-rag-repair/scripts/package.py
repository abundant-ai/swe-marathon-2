"""Package the task as the flat bundle that is uploaded, and print its content hash.

Usage: python3 -I scripts/package.py [--output DIR]

The bundle holds what Harbor and the two images read: task.toml, instruction.md, environment/
(the Dockerfile, the service, the shipped data, the users' reports and the collect step), tests/
(the grader, its Dockerfile and the private draw with its expected results) and solution/. The
development folders (checks/, scripts/, experiment/), the README and caches stay out. Run
scripts/stage.py first: environment/data/ and tests/private/ are made there and never committed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

TASK_ROOT = Path(__file__).resolve().parent.parent
SKIP_PARTS = {"__pycache__", ".pytest_cache", ".DS_Store", ".git"}
EXECUTABLE = {
    "environment/ops/acct-collect",
    "environment/app/bin/acctgraph",
    "solution/app/bin/acctgraph",
    "tests/svc-limits",
}
NEEDED = (
    "environment/data/current/snapshot/crm/accounts.csv",
    "environment/app/docs/RULINGS.md",
    "tests/private/anchors.json",
    "tests/private/key/gold.jsonl",
    "tests/private/served/night-5/changes.jsonl",
)


def collect() -> dict[str, bytes]:
    for need in NEEDED:
        if not (TASK_ROOT / need).exists():
            raise SystemExit(f"missing {need}: run scripts/stage.py first")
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
                raise SystemExit(f"{rel} is a link; the bundle holds files only")
            if path.is_file():
                content[rel.as_posix()] = path.read_bytes()
    return dict(sorted(content.items()))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--output", type=Path, default=TASK_ROOT / "experiment" / "dist")
    a = ap.parse_args()
    content = collect()
    slug = re.search(
        r'^name = "abundant/([^"]+)"', content["task.toml"].decode(), flags=re.MULTILINE
    ).group(1)
    hashes = {name: hashlib.sha256(data).hexdigest() for name, data in content.items()}
    digest = hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()
    staging = a.output.resolve() / "flat" / digest[:12] / slug
    if staging.exists():
        shutil.rmtree(staging)
    for name, data in content.items():
        target = staging / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        if name.endswith(".sh") or name in EXECUTABLE:
            target.chmod(0o755)
    print(
        json.dumps(
            {
                "task_path": str(staging),
                "content_sha256": digest,
                "files": len(content),
                "bytes": sum(len(d) for d in content.values()),
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
