"""Package the task as the flat single-step bundle that is uploaded, and print its content hash.

Usage: python3 -I scripts/package.py [--output DIR] [--check-only]

The bundle holds only what the runner and the two images read: task.toml, instruction.md,
environment/ (Dockerfile, requirements, docs, the retro-score service, the collect step and the
staged data), tests/ (the checking program, its Dockerfile and the staged private set) and
solution/ (solve.sh and the staged engine). The README, scripts/, checks/ and experiment/ stay
out. The content hash is the SHA-256 of the sorted JSON map of every file's own SHA-256 and
mode; the bundle goes to OUTPUT/<first 12 hex digits>/<task slug>/.

Before anything is written it checks that every staged file matches STAGED_SHA256.txt, that both
images install the same libraries, and that the staged engine, run over the private applications
under LC_ALL=C.UTF-8 with PYTHONHASHSEED 0 and with 1, writes exactly the expected results.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import lzma
import re
import shutil
import subprocess
import sys
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
TOPS = ("environment", "tests", "solution")
SKIP = {"__pycache__", ".ruff_cache", ".DS_Store", ".git"}
EXECUTABLE = {
    "environment/rescore/rescore",
    "environment/rescore/rescored",
    "environment/rescore/start",
    "environment/collect/collect",
    "tests/test.sh",
    "solution/solve.sh",
    "solution/engine/decide",
}
STAGED = "STAGED_SHA256.txt"
NEEDED = (
    "environment/data/decisions-2022-2025.jsonl.xz",
    "environment/data/applications-2025-2026.jsonl.xz",
    "environment/data/rescore-answers.jsonl.xz",
    "tests/private/applications.jsonl.xz",
    "tests/private/gold.jsonl",
    "tests/private/tags.jsonl",
    "tests/private/baseline.json",
    "solution/engine/decide",
    "solution/engine/engine.py",
    "solution/engine/tables.py",
    "solution/engine/scorecards.py",
)


def collect() -> dict[str, bytes]:
    for need in NEEDED:
        if not (TASK / need).is_file():
            raise SystemExit(f"missing {need}: stage it first (scripts/stage.py)")
    content = {
        "task.toml": (TASK / "task.toml").read_bytes(),
        "instruction.md": (TASK / "instruction.md").read_bytes(),
    }
    for top in TOPS:
        for path in sorted((TASK / top).rglob("*")):
            rel = path.relative_to(TASK)
            if SKIP.intersection(rel.parts) or rel.suffix == ".pyc":
                continue
            if path.is_symlink():
                raise SystemExit(f"{rel} is a link; the bundle holds files only")
            if path.is_file():
                content[rel.as_posix()] = path.read_bytes()
    return dict(sorted(content.items()))


def check_staged() -> None:
    """Every staged file as STAGED_SHA256.txt lists it."""
    rows = (TASK / STAGED).read_text().split("\n")
    listed = 0
    for row in filter(None, rows):
        digest, size, rel = row.split("  ")
        data = (TASK / rel).read_bytes()
        if len(data) != int(size) or hashlib.sha256(data).hexdigest() != digest:
            raise SystemExit(f"{rel} is not the staged file {STAGED} lists")
        listed += 1
    if listed != len(NEEDED):
        raise SystemExit(f"{STAGED} lists {listed} files, {len(NEEDED)} are staged")


def check_images() -> None:
    a = (TASK / "environment" / "requirements.txt").read_bytes()
    b = (TASK / "tests" / "requirements.txt").read_bytes()
    if a != b:
        raise SystemExit("the two images would install different libraries")


def check_gold() -> None:
    """The staged engine writes the expected results byte for byte, whatever the hash seed."""
    with lzma.open(TASK / "tests" / "private" / "applications.jsonl.xz", "rb") as f:
        apps = f.read()
    gold = (TASK / "tests" / "private" / "gold.jsonl").read_bytes()
    for seed in ("0", "1"):
        env = {
            "PATH": "/usr/bin:/bin",
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "PYTHONHASHSEED": seed,
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        out = subprocess.run(
            [sys.executable, str(TASK / "solution" / "engine" / "decide")],
            input=apps,
            capture_output=True,
            check=True,
            env=env,
            timeout=1800,
        ).stdout
        if out != gold:
            raise SystemExit(
                f"the staged engine's results differ from gold.jsonl (seed {seed})"
            )


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--output", type=Path, default=TASK / "experiment" / "dist")
    ap.add_argument("--check-only", action="store_true")
    ap.add_argument(
        "--skip-gold",
        action="store_true",
        help="skip the run of the staged engine (the other checks still run)",
    )
    a = ap.parse_args()
    content = collect()
    check_staged()
    check_images()
    if not a.skip_gold:
        check_gold()
    slug = re.search(
        r'^name = "abundant/([^"]+)"', content["task.toml"].decode(), re.MULTILINE
    ).group(1)
    digests = {
        k: [hashlib.sha256(v).hexdigest(), k in EXECUTABLE] for k, v in content.items()
    }
    whole = hashlib.sha256(json.dumps(digests, sort_keys=True).encode()).hexdigest()
    size = sum(len(v) for v in content.values())
    print(
        json.dumps(
            {"slug": slug, "files": len(content), "bytes": size, "content_hash": whole}
        )
    )
    if a.check_only:
        return 0
    dest = a.output / whole[:12] / slug
    if dest.exists():
        shutil.rmtree(dest)
    for rel, data in content.items():
        path = dest / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        path.chmod(0o755 if rel in EXECUTABLE else 0o644)
    print(dest)
    return 0


if __name__ == "__main__":
    sys.exit(main())
