"""Stage the generated, uncommitted inputs of the task from the private build folder.

Usage: python3 -I scripts/stage.py PRIVATE_DIR

PRIVATE_DIR holds the engine (engine/) and the build's outputs (out/visible, out/private). This
copies:
- out/visible/*.jsonl.xz                -> environment/data/
- out/private/{applications.jsonl.xz, gold.jsonl, tags.jsonl, baseline.json} -> tests/private/
- engine/{decide, engine.py, tables.py, scorecards.py}                       -> solution/engine/

and writes STAGED_SHA256.txt (committed): the sha256 and size of every staged file, which
checks/selfcheck.py --full and scripts/package.py hold the staged files to.
"""

from __future__ import annotations

import hashlib
import shutil
import sys
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
VISIBLE = (
    "decisions-2022-2025.jsonl.xz",
    "applications-2025-2026.jsonl.xz",
    "rescore-answers.jsonl.xz",
)
PRIVATE = ("applications.jsonl.xz", "gold.jsonl", "tags.jsonl", "baseline.json")
ENGINE = ("decide", "engine.py", "tables.py", "scorecards.py")


def copy(src: Path, dest: Path, mode: int = 0o644) -> str:
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dest)
    dest.chmod(mode)
    return hashlib.sha256(dest.read_bytes()).hexdigest()


STAGED = "STAGED_SHA256.txt"


def staged_paths() -> list[str]:
    return (
        [f"environment/data/{n}" for n in VISIBLE]
        + [f"tests/private/{n}" for n in PRIVATE]
        + [f"solution/engine/{n}" for n in ENGINE]
    )


def main() -> int:
    src = Path(sys.argv[1]).resolve()
    for name in VISIBLE:
        copy(src / "out" / "visible" / name, TASK / "environment" / "data" / name)
    for name in PRIVATE:
        copy(src / "out" / "private" / name, TASK / "tests" / "private" / name)
    for name in ENGINE:
        mode = 0o755 if name == "decide" else 0o644
        copy(src / "engine" / name, TASK / "solution" / "engine" / name, mode)
    rows = []
    for rel in staged_paths():
        data = (TASK / rel).read_bytes()
        rows.append(f"{hashlib.sha256(data).hexdigest()}  {len(data)}  {rel}")
    (TASK / STAGED).write_text("\n".join(rows) + "\n")
    print("\n".join(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
