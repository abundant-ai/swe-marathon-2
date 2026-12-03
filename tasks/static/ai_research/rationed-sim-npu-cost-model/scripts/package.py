"""Package the task as the flat single-step bundle that is uploaded, and print its content hash.

Usage: python3 scripts/package.py [--output DIR]

The bundle holds only what Harbor and the two images read: task.toml, instruction.md,
environment/, tests/ and solution/ (with the staged private material, see stage.py). The task
README, checks/, scripts/ and experiment/ stay out. The content hash is the SHA-256 of the sorted
JSON map of every file's own SHA-256; the bundle goes to OUTPUT/flat/<first 12 hex digits>/<slug>/.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
SKIP = {"__pycache__", ".DS_Store", ".git", ".ruff_cache"}
EXECUTABLE = {
    "environment/simjob/simjob",
    "environment/simjob/simjob-start",
    "environment/simjob/simjob-supervisor",
    "environment/handoff/handoff-collect",
    "solution/solve.sh",
    "solution/predict",
    "tests/test.sh",
}
NEEDED = (
    "environment/archsim-src/archsim.cc",
    "environment/archsim-src/machine_params.h",
    "environment/archsim-src/marks.h",
    "tests/private/cases.jsonl",
    "tests/private/truth.json",
    "tests/private/marks.json",
    "tests/private/model/archsim.cc",
    "solution/model/archsim.cc",
    "solution/marks.json",
)


def collect() -> dict[str, bytes]:
    for need in NEEDED:
        if not (TASK / need).exists():
            raise SystemExit(f"missing {need}: run scripts/stage.py first")
    if not list((TASK / "environment" / "kit" / "kernels").glob("*.json")):
        raise SystemExit("the kit is empty: run scripts/stage.py first")
    content = {
        "task.toml": (TASK / "task.toml").read_bytes(),
        "instruction.md": (TASK / "instruction.md").read_bytes(),
    }
    for top in ("environment", "tests", "solution"):
        for path in sorted((TASK / top).rglob("*")):
            rel = path.relative_to(TASK)
            if SKIP.intersection(rel.parts) or path.suffix == ".pyc":
                continue
            if path.is_symlink():
                raise SystemExit(f"{rel} is a link; the bundle holds files only")
            if path.is_file():
                content[rel.as_posix()] = path.read_bytes()
    return dict(sorted(content.items()))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--output", type=Path, default=TASK / "experiment" / "dist")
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
        target.chmod(0o755 if name in EXECUTABLE else 0o644)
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
