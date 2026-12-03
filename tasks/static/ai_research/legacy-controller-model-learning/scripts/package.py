"""Package the task as the flat single-step bundle that is uploaded, and print its content hash.

Usage: SH40_STAGE=<folder> python3 -I package.py [--output DIR]

SH40_STAGE names a folder that mirrors the task tree and holds the private runtime inputs, which
this repository does not carry:
  environment/rig/machine.py, environment/rig/theta.json   the controller model the rig serves
  environment/logs/session-NN.log                          the 40 recorded LIMS sessions
  solution/emu/machine.py, solution/emu/theta.json         the same model for the reference
  tests/private/sessions.jsonl.xz                          the sessions and reference responses
They are copied into the task tree first. The bundle holds only what Harbor and the two images
read: task.toml, instruction.md, environment/, tests/ and solution/. The README, scripts/,
checks/, experiment/ and caches stay out. The content hash is the SHA-256 of the sorted JSON map
of every file's own SHA-256; the bundle goes to OUTPUT/flat/<first 12 hex digits>/<slug>/.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
from pathlib import Path

TASK_ROOT = Path(__file__).resolve().parent.parent
STAGED = (
    "environment/rig/machine.py",
    "environment/rig/theta.json",
    "solution/emu/machine.py",
    "solution/emu/theta.json",
    "tests/private/sessions.jsonl.xz",
)
SKIP_PARTS = {"__pycache__", ".pytest_cache", ".DS_Store", ".git", ".ruff_cache"}
EXECUTABLE = {
    "environment/rig/rig",
    "environment/rig/replay-logs",
    "environment/rig/rig-start",
    "environment/rig/rig-supervise",
    "environment/rig/rig-collect",
    "solution/solve.sh",
    "solution/emu/run",
    "tests/test.sh",
}


def stage(src: Path):
    for rel in STAGED:
        dst = TASK_ROOT / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src / rel, dst)
    logs = TASK_ROOT / "environment" / "logs"
    if logs.exists():
        shutil.rmtree(logs)
    shutil.copytree(src / "environment" / "logs", logs)
    if len(list(logs.glob("session-*.log"))) != 40:
        raise SystemExit("expected 40 session logs")


def collect() -> dict[str, bytes]:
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
    for rel in STAGED:
        if rel not in content:
            raise SystemExit(f"missing {rel}")
    return dict(sorted(content.items()))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--output", type=Path, default=TASK_ROOT / "experiment" / "dist")
    a = ap.parse_args()
    src = os.environ.get("SH40_STAGE")
    if not src:
        raise SystemExit("set SH40_STAGE to the private stage folder")
    stage(Path(src))
    content = collect()
    slug = re.search(
        r'^name = "abundant/([^"]+)"', content["task.toml"].decode(), flags=re.MULTILINE
    ).group(1)
    digest = hashlib.sha256(
        json.dumps(
            {k: hashlib.sha256(v).hexdigest() for k, v in content.items()},
            sort_keys=True,
        ).encode()
    ).hexdigest()
    out = a.output / "flat" / digest[:12] / slug
    if out.exists():
        shutil.rmtree(out)
    for rel, data in content.items():
        p = out / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        p.chmod(0o755 if rel in EXECUTABLE else 0o644)
    size = sum(len(v) for v in content.values())
    print(
        json.dumps(
            {"bundle": str(out), "hash": digest, "files": len(content), "bytes": size}
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
