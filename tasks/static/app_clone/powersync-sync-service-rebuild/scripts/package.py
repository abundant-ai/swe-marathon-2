"""Package the task as the flat single-step bundle that is uploaded, and print its content hash.

usage: python3 -I scripts/package.py (--record | --check) [--output DIR]

The bundle holds only what Harbor and the two images read: `task.toml`, `instruction.md`,
`environment/`, `tests/` (the check, its Dockerfile, and the private files it copies) and
`solution/`. Development folders (`checks/`, `scripts/`, `experiment/`), the README, NOTICE and
caches stay out.

--record  a recording build: tests/private/ holds cases.json and the `record-pass` marker, and no
          expected results; the check then records one pass per run (see tests/verify.py).
--check   a checking build: tests/private/ holds cases.json, gold.json and limits.json (made by
          scripts/merge_passes.py), and no marker.

Either way tests/private.sha256 is rewritten to list every private file, and the image build of
tests/ refuses any other private file or any changed byte. Needs, made beforehand and not
committed: tests/private/cases.json (the private generator; see the README) and
solution/reference-key (kept with the private cases; its SHA-256 is
environment/lab/release-key.sha256).

The content hash is the SHA-256 of the sorted JSON map of every file's own SHA-256; the bundle
goes to OUTPUT/flat/<first 12 hex digits>/<task slug>/, so packaging twice from the same tree
gives the same directory.
"""

import argparse
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

TASK_ROOT = Path(__file__).resolve().parent.parent
PRIVATE = TASK_ROOT / "tests" / "private"
SKIP_PARTS = {"__pycache__", ".pytest_cache", ".ruff_cache", ".DS_Store", ".git"}
EXECUTABLE = {
    "environment/hooks/entrypoint.sh",
    "environment/hooks/fsmaint-sweep",
    "environment/hooks/lab-supervisor",
    "environment/hooks/start-lab",
    "environment/lab/pslab",
    "environment/lab/fieldline-ref",
    "environment/app/start.sh",
    "solution/fieldline-ref",
    "solution/solve.sh",
    "tests/test.sh",
}
MARK = b"recording pass\n"


def stage_private(record):
    if not (PRIVATE / "cases.json").is_file():
        raise SystemExit(
            "missing tests/private/cases.json: make it with the private generator"
        )
    mark = PRIVATE / "record-pass"
    if record:
        for name in ("gold.json", "limits.json"):
            if (PRIVATE / name).exists():
                raise SystemExit(
                    f"tests/private/{name} is present: a recording build has none"
                )
        mark.write_bytes(MARK)
        names = ["cases.json", "record-pass"]
    else:
        for name in ("gold.json", "limits.json"):
            if not (PRIVATE / name).is_file():
                raise SystemExit(
                    f"missing tests/private/{name}: run scripts/merge_passes.py"
                )
        if mark.exists():
            mark.unlink()
        names = ["cases.json", "gold.json", "limits.json"]
    extra = sorted(p.name for p in PRIVATE.iterdir() if p.name not in names)
    if extra:
        raise SystemExit("tests/private holds other files: " + ", ".join(extra))
    lines = [
        f"{hashlib.sha256((PRIVATE / n).read_bytes()).hexdigest()}  {n}\n"
        for n in sorted(names)
    ]
    (TASK_ROOT / "tests" / "private.sha256").write_text(
        "".join(lines), encoding="ascii"
    )


def check_release_key():
    """solution/reference-key (kept with the private cases) must match the lab's committed hash."""
    key = TASK_ROOT / "solution" / "reference-key"
    if not key.is_file():
        raise SystemExit(
            "missing solution/reference-key: stage it from the private kit"
        )
    want = (
        (TASK_ROOT / "environment" / "lab" / "release-key.sha256")
        .read_text()
        .split()[0]
    )
    got = hashlib.sha256(key.read_text(encoding="ascii").strip().encode()).hexdigest()
    if got != want:
        raise SystemExit(
            "solution/reference-key does not match environment/lab/release-key.sha256"
        )


def wanted(rel):
    return not (SKIP_PARTS.intersection(rel.parts) or rel.suffix == ".pyc")


def collect():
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


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--record", action="store_true")
    mode.add_argument("--check", action="store_true")
    ap.add_argument("--output", type=Path, default=TASK_ROOT / "experiment" / "dist")
    a = ap.parse_args()
    check_release_key()
    stage_private(a.record)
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
        if name in EXECUTABLE:
            target.chmod(0o755)
    print(
        json.dumps(
            {
                "task_path": str(staging),
                "mode": "record" if a.record else "check",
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
