"""Stage the private inputs into the task folder, and package the flat bundle that is uploaded.

Usage:
    python3 scripts/package.py stage SOURCE CASE_SET   # copy the case set and the reference validator in
    python3 scripts/package.py bundle [--output DIR]    # write the bundle and print its content hash

`stage` reads SOURCE/out/CASE_SET/ (index.jsonl and cases/<id>/{asset, trust.json, gold.json}) and
SOURCE/validator/ (the reference validator); both staged folders are ignored by Git. `bundle` refuses to package
unless checks/oracle_replay.py has replayed the staged reference on the staged cases and examples with no mismatch
and its stamp matches what is staged now.

The bundle holds only what the platform and the two images read: `task.toml`, `instruction.md`, `environment/`,
`tests/` (with the staged private cases) and `solution/` (with the staged reference validator). This README,
`checks/`, `scripts/`, `experiment/`, caches and `.gitignore` files stay out. The content hash is the SHA-256 of the
sorted JSON map of every file's own SHA-256; the bundle goes to OUTPUT/flat/<first 12 hex digits>/<task name>/, so
packaging twice from the same tree gives the same directory.
"""

import argparse
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
SKIP_PARTS = {"__pycache__", ".pytest_cache", ".ruff_cache", ".DS_Store", ".git"}
SKIP_NAMES = {".gitignore"}
EXECUTABLE = {
    "environment/collect/validator-collect",
    "solution/validator/bin/c2pav",
    "tests/test.sh",
}


def stage(source, case_set):
    src_cases = source / "out" / case_set
    dst_private = TASK / "tests" / "private"
    if dst_private.exists():
        shutil.rmtree(dst_private)
    (dst_private / "cases").mkdir(parents=True)
    index = []
    for line in (src_cases / "index.jsonl").read_text().splitlines():
        r = json.loads(line)
        index.append({"id": r["id"], "family": r["family"], "asset": r["asset"]})
        shutil.copytree(src_cases / "cases" / r["id"], dst_private / "cases" / r["id"])
    (dst_private / "index.json").write_text(json.dumps(index, indent=1))
    dst_solution = TASK / "solution" / "validator"
    if dst_solution.exists():
        shutil.rmtree(dst_solution)
    shutil.copytree(
        source / "validator",
        dst_solution,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    print(f"staged {len(index)} cases and the reference validator")


STAMP = TASK / "experiment" / "oracle-stamp.json"


def staged_digest():
    """SHA-256 over the staged reference validator, the private index and every expected report (private and
    example), so that a bundle can only carry expected reports the staged reference reproduced."""
    files = [
        p
        for p in (TASK / "solution" / "validator").rglob("*")
        if p.is_file() and not SKIP_PARTS.intersection(p.parts) and p.suffix != ".pyc"
    ]
    files.append(TASK / "tests" / "private" / "index.json")
    files += (TASK / "tests" / "private" / "cases").glob("*/gold.json")
    files += (TASK / "environment" / "examples").glob("*/expected.json")
    h = hashlib.sha256()
    for p in sorted(files):
        h.update(
            p.relative_to(TASK).as_posix().encode()
            + b"\0"
            + hashlib.sha256(p.read_bytes()).digest()
        )
    return h.hexdigest()


def check_stamp():
    try:
        stamp = json.loads(STAMP.read_text())
    except (OSError, ValueError):
        raise SystemExit(
            "no reference replay stamp: run checks/oracle_replay.py first"
        ) from None
    if stamp.get("mismatches") != 0 or stamp.get("digest") != staged_digest():
        raise SystemExit(
            "the reference replay stamp does not match the staged validator and expected reports: "
            "run checks/oracle_replay.py again"
        )
    return stamp


def collect():
    for need in (
        TASK / "tests" / "private" / "index.json",
        TASK / "solution" / "validator" / "bin" / "c2pav",
    ):
        if not need.exists():
            raise SystemExit(f"missing {need.relative_to(TASK)}: run `stage` first")
    content = {
        "task.toml": (TASK / "task.toml").read_bytes(),
        "instruction.md": (TASK / "instruction.md").read_bytes(),
    }
    for top in ("environment", "tests", "solution"):
        for path in sorted((TASK / top).rglob("*")):
            rel = path.relative_to(TASK)
            if (
                SKIP_PARTS.intersection(rel.parts)
                or rel.suffix == ".pyc"
                or rel.name in SKIP_NAMES
            ):
                continue
            if path.is_symlink():
                raise SystemExit(f"{rel} is a link; the bundle holds files only")
            if path.is_file():
                content[rel.as_posix()] = path.read_bytes()
    return dict(sorted(content.items()))


def bundle(output):
    stamp = check_stamp()
    content = collect()
    slug = re.search(
        r'^name = "abundant/([^"]+)"', content["task.toml"].decode(), flags=re.MULTILINE
    ).group(1)
    hashes = {name: hashlib.sha256(data).hexdigest() for name, data in content.items()}
    digest = hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()
    staging = output.resolve() / "flat" / digest[:12] / slug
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
                "staged_digest": stamp["digest"],
                "private_digest": hashlib.sha256(
                    "".join(
                        f"{n}:{h}\n"
                        for n, h in sorted(hashes.items())
                        if n.startswith("tests/private/")
                    ).encode()
                ).hexdigest(),
            },
            indent=2,
        )
    )


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("stage")
    s.add_argument("source", type=Path)
    s.add_argument("case_set")
    b = sub.add_parser("bundle")
    b.add_argument("--output", type=Path, default=TASK / "experiment" / "dist")
    a = ap.parse_args()
    if a.cmd == "stage":
        stage(a.source, a.case_set)
    else:
        bundle(a.output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
