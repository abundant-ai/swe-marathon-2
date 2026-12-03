"""Package the task as the flat single-step bundle that is uploaded, and print its content hash.

Usage: python3 package.py [--output DIR]

The bundle holds only what Harbor and the two images read: task.toml, instruction.md,
environment/ (Dockerfile, the service launcher and supervisor, the collect step, the staged team
files and the compiled vendor service), tests/ (Dockerfile, test.sh, verify.py and the staged
private requests, counts and agreement check) and solution/ (solve.sh and the staged counter).
Development folders (checks/, scripts/, experiment/), the README and caches stay out. Run
stage_private.py first.

The content hash is the SHA-256 of the sorted JSON map of every file's own SHA-256; the bundle
goes to OUTPUT/flat/<first 12 hex digits>/<task slug>/, so packaging twice from the same tree
gives the same directory.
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
SKIP_PARTS = {"__pycache__", ".pytest_cache", ".DS_Store", ".git", ".ruff_cache"}
EXECUTABLE = {
    "environment/vendor-start",
    "environment/vendor-supervise",
    "environment/fsmaint/fsmaint-sweep",
    "solution/counter/tokcount",
}
NEEDED = (
    "environment/kit/corpus.tar.xz",
    "environment/kit/v1/ranks.tsv",
    "environment/kit/vendor/samples.jsonl",
    "environment/vendor-service/countd.pyc",
    "environment/vendor-service/counter_v2.pyc",
    "environment/vendor-service/v2.tables",
    "tests/private/requests.jsonl",
    "tests/private/gold.jsonl",
    "tests/private/oracle/agree.py",
    "solution/counter/counter_v2.py",
    "solution/counter/v2.tables",
)
LIMIT_BYTES = 90_000_000


def wanted(rel: Path) -> bool:
    if SKIP_PARTS.intersection(rel.parts):
        return False
    if rel.suffix == ".pyc":
        return rel.parts[:2] == ("environment", "vendor-service")
    return True


def collect() -> dict[str, bytes]:
    for need in NEEDED:
        if not (TASK_ROOT / need).exists():
            raise SystemExit(f"missing {need}: run scripts/stage_private.py first")
    content = {
        "task.toml": (TASK_ROOT / "task.toml").read_bytes(),
        "instruction.md": (TASK_ROOT / "instruction.md").read_bytes(),
    }
    for top in ("environment", "tests", "solution"):
        for path in sorted((TASK_ROOT / top).rglob("*")):
            rel = path.relative_to(TASK_ROOT)
            if path.is_symlink():
                raise SystemExit(f"{rel} is a link; the bundle holds files only")
            if path.is_file() and wanted(rel):
                content[rel.as_posix()] = path.read_bytes()
    return dict(sorted(content.items()))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--output", type=Path, default=TASK_ROOT / "experiment" / "dist")
    a = ap.parse_args()
    content = collect()
    size = sum(len(d) for d in content.values())
    if size > LIMIT_BYTES:
        raise SystemExit(f"bundle is {size} bytes, over {LIMIT_BYTES}")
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
                "bytes": size,
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
