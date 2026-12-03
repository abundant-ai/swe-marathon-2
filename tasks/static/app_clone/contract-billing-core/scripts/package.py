"""Stage the private material and package the flat single-step bundle that is uploaded; print its content hash.

Usage: python3 -I package.py --private DIR [--output DIR]

DIR is the private folder holding `meterhouse/` (the reference service) and `out/cases.json.gz` (the recorded
timelines). This stages:
- solution/oracle/meterhouse/: the reference as readable source, without the staging gateway;
- environment/staging/meterhouse/: the reference with the staging gateway, as Python 3.12 bytecode only (hash-based
  .pyc files, so packaging twice gives the same bytes; run this script with Python 3.12);
- tests/private/cases.json.gz.

The bundle holds task.toml, instruction.md, environment/, tests/ and solution/; checks/, scripts/, the README and
experiment/ stay out. The content hash is the SHA-256 of the sorted JSON map of every file's SHA-256; the bundle goes
to OUTPUT/flat/<first 12 hex digits>/<task slug>/.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import py_compile
import re
import shutil
import sys
from pathlib import Path

TASK_ROOT = Path(__file__).resolve().parent.parent
SKIP_PARTS = {"__pycache__", ".pytest_cache", ".DS_Store", ".git", ".ruff_cache"}
EXECUTABLE = {
    "environment/fsmaint-reserve",
    "environment/fsmaint-sweep",
    "environment/session-setup",
    "environment/staging-supervisor",
}


def stage(private: Path) -> None:
    if sys.version_info[:2] != (3, 12):
        raise SystemExit(
            "run this with Python 3.12: the staging copy ships 3.12 bytecode"
        )
    source = private / "meterhouse"
    oracle = TASK_ROOT / "solution" / "oracle" / "meterhouse"
    staging = TASK_ROOT / "environment" / "staging" / "meterhouse"
    for target in (oracle, staging):
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True)
    for path in sorted(source.glob("*.py")):
        if path.name != "staging.py":
            shutil.copy2(path, oracle / path.name)
        py_compile.compile(
            str(path),
            cfile=str(staging / (path.stem + ".pyc")),
            dfile=f"meterhouse/{path.name}",
            doraise=True,
            invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH,
        )
    cases = private / "out" / "cases.json.gz"
    if not cases.is_file():
        raise SystemExit(f"missing {cases}: record the timelines first")
    (TASK_ROOT / "tests" / "private").mkdir(exist_ok=True)
    shutil.copy2(cases, TASK_ROOT / "tests" / "private" / "cases.json.gz")


def collect() -> dict[str, bytes]:
    content = {
        "task.toml": (TASK_ROOT / "task.toml").read_bytes(),
        "instruction.md": (TASK_ROOT / "instruction.md").read_bytes(),
    }
    for top in ("environment", "tests", "solution"):
        for path in sorted((TASK_ROOT / top).rglob("*")):
            rel = path.relative_to(TASK_ROOT)
            if SKIP_PARTS.intersection(rel.parts) or (
                path.suffix == ".pyc" and rel.parts[:2] != ("environment", "staging")
            ):
                continue
            if path.is_symlink():
                raise SystemExit(f"{rel} is a link; the bundle holds files only")
            if path.is_file():
                content[rel.as_posix()] = path.read_bytes()
    return dict(sorted(content.items()))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--private", type=Path, required=True)
    ap.add_argument("--output", type=Path, default=TASK_ROOT / "experiment" / "dist")
    a = ap.parse_args()
    stage(a.private)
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
