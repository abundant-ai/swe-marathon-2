"""Package the task as the flat single-step bundle that is uploaded, and print its content hash.

Usage: SH40_STAGE=<folder> python3 -I package.py [--output DIR] [--record]

SH40_STAGE names a folder that mirrors the task tree and holds the private runtime inputs, which
this repository does not carry:
  environment/rig/machine.py, environment/rig/theta.json   the controller model the rig serves
  environment/logs/session-NN.txt                          the 40 recorded LIMS sessions
  solution/emu/machine.py, solution/emu/theta.json         the same model for the reference
  tests/private/sessions.jsonl.xz                          the sessions and reference responses
They are copied into the task tree first. The rig's and the reference's copies of the model and
of its parameter set must be identical, and every staged file must match its SHA-256 in
scripts/staged-inputs.sha256 (written once with --record when the private inputs are rebuilt);
otherwise nothing is packaged. The bundle holds only what Harbor and the two images read:
task.toml, instruction.md, environment/, tests/ and solution/. The README, scripts/, checks/,
experiment/ and caches stay out. The content hash is the SHA-256 of the sorted JSON map of every
file's own SHA-256; the bundle goes to OUTPUT/flat/<first 12 hex digits>/<slug>/.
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
RECORD = Path(__file__).resolve().parent / "staged-inputs.sha256"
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
    "tests/emu-canary",
}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def stage(src: Path) -> dict[str, str]:
    """Copy the private inputs in; return {relative path: SHA-256} of every staged file."""
    for rel in STAGED:
        dst = TASK_ROOT / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src / rel, dst)
    logs = TASK_ROOT / "environment" / "logs"
    if logs.exists():
        shutil.rmtree(logs)
    shutil.copytree(src / "environment" / "logs", logs)
    names = sorted(p.name for p in logs.iterdir())
    if names != [f"session-{i:02d}.txt" for i in range(1, 41)]:
        raise SystemExit(
            "expected exactly the 40 session logs session-01.txt .. session-40.txt"
        )
    for name in ("machine.py", "theta.json"):
        if sha256(TASK_ROOT / "environment/rig" / name) != sha256(
            TASK_ROOT / "solution/emu" / name
        ):
            raise SystemExit(f"the rig's and the reference's {name} differ")
    staged = {rel: sha256(TASK_ROOT / rel) for rel in STAGED}
    staged.update({f"environment/logs/{n}": sha256(logs / n) for n in names})
    return dict(sorted(staged.items()))


def check_record(staged: dict[str, str], record: bool):
    text = "".join(f"{h}  {rel}\n" for rel, h in staged.items())
    if record:
        RECORD.write_text(text)
        return
    if not RECORD.exists() or RECORD.read_text() != text:
        raise SystemExit(
            f"the staged inputs do not match {RECORD.name}; nothing packaged"
        )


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
    ap.add_argument("--record", action="store_true", help="write staged-inputs.sha256")
    a = ap.parse_args()
    src = os.environ.get("SH40_STAGE")
    if not src:
        raise SystemExit("set SH40_STAGE to the private stage folder")
    check_record(stage(Path(src)), a.record)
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
