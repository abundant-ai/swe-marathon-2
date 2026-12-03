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


# copies that must be byte-identical: the service build, the recording of the expected counts and
# the reference all run the same model, values and lowering
SAME = (
    (
        "environment/archsim-src/archsim.cc",
        "tests/private/model/archsim.cc",
        "solution/model/archsim.cc",
    ),
    (
        "environment/archsim-src/machine_params.h",
        "tests/private/model/machine_params.h",
        "solution/model/machine_params.h",
    ),
    (
        "environment/simjob/card.py",
        "tests/private/model/card.py",
        "solution/model/card.py",
    ),
    ("environment/wr2kit/wr2kit", "tests/private/model/wr2kit", "tests/wr2kit/wr2kit"),
)


def tree_digest(path: Path) -> str:
    """SHA-256 of a file, or of a folder's sorted (relative path, file SHA-256) list."""
    if path.is_file():
        return hashlib.sha256(path.read_bytes()).hexdigest()
    rows = [
        (f.relative_to(path).as_posix(), hashlib.sha256(f.read_bytes()).hexdigest())
        for f in sorted(path.rglob("*"))
        if f.is_file() and not SKIP.intersection(f.parts) and f.suffix != ".pyc"
    ]
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()


def check_copies() -> dict[str, str]:
    seen: dict[str, str] = {}
    for group in SAME:
        digests = {}
        for rel in group:
            if not (TASK / rel).exists():
                raise SystemExit(f"missing {rel}: run scripts/stage.py first")
            digests[rel] = tree_digest(TASK / rel)
        if len(set(digests.values())) != 1:
            raise SystemExit("copies differ: " + json.dumps(digests, indent=1))
        seen.update(digests)
    return seen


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
    copies = check_copies()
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
                "private_files": {
                    name: hashes[name]
                    for name in content
                    if name.startswith(
                        (
                            "environment/archsim-src/",
                            "tests/private/",
                            "solution/model/",
                        )
                    )
                    or name == "solution/marks.json"
                },
                "same_copies": copies,
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
