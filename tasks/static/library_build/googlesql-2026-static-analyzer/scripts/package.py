"""Package the task as the flat single-step bundle that is uploaded, and print its content hash.

usage: python3 -I scripts/package.py --private DIR --oracle DIR [--output DIR] [--check-only]

The bundle holds only what the task runner and the two images read: `task.toml`, `instruction.md`,
`environment/` (its Dockerfile, the contract files, the documentation, the examples and the pack
step), `tests/` (the checker, its Dockerfile and the private documents with their recorded results)
and `solution/` (`solve.sh`, `gsqla`, `ATTRIBUTION.txt` and the reference tool, staged from
outside the repository). The README, `scripts/`, `checks/` and `experiment/` stay out.

Needs, from the private folder (outside this repository): gold.json, catalogs/ and docs/, checked
against tests/gold.sha256 (the digest the checker's image verifies when it is built).

Needs, from the oracle folder (outside this repository): execute_query.xz, the official
execute_query_linux 2026.12.1 release build compressed with xz, checked against its digest.

The content hash is the SHA-256 of the sorted JSON map of every file's own SHA-256; the bundle
goes to OUTPUT/flat/<first 12 hex digits>/<task slug>/, so packaging twice gives the same folder.
"""

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
SKIP_PARTS = {"__pycache__", ".pytest_cache", ".DS_Store", ".git", ".ruff_cache"}
ORACLE = (
    "execute_query.xz",
    "f98e690ca54feecd17bfcfc1bb3e6a950fad1dbf40a41dd2c6d0d7263bfba5e3",
)
EXECUTABLE = {
    "solution/solve.sh",
    "solution/gsqla",
    "tests/test.sh",
    "environment/pack/pack-analyzer",
}


def wanted(rel):
    return not (SKIP_PARTS.intersection(rel.parts) or rel.suffix == ".pyc")


def private_inputs(private):
    """The private documents, checked against the digest the checker's image verifies."""
    out = {}
    gold = (private / "gold.json").read_bytes()
    want = (TASK / "tests" / "gold.sha256").read_text().split()[0]
    if hashlib.sha256(gold).hexdigest() != want:
        raise SystemExit("gold.json does not have the digest in tests/gold.sha256")
    out["tests/private/gold.json"] = gold
    doc = json.loads(gold)
    for c in sorted({d["catalog"] for d in doc["documents"]}):
        out[f"tests/private/catalogs/{c}.sql"] = (
            private / "catalogs" / f"{c}.sql"
        ).read_bytes()
    for d in doc["documents"]:
        out[f"tests/private/docs/{d['id']}.sql"] = (
            private / "docs" / f"{d['id']}.sql"
        ).read_bytes()
    return out


def oracle_inputs(oracle):
    name, want = ORACLE
    data = (oracle / name).read_bytes()
    if hashlib.sha256(data).hexdigest() != want:
        raise SystemExit(f"{name} does not have its pinned digest")
    return {f"solution/{name}": data}


def collect(private, oracle):
    content = {
        "task.toml": (TASK / "task.toml").read_bytes(),
        "instruction.md": (TASK / "instruction.md").read_bytes(),
    }
    for top in ("environment", "tests", "solution"):
        for path in sorted((TASK / top).rglob("*")):
            rel = path.relative_to(TASK)
            if path.is_symlink():
                raise SystemExit(f"a link in the bundle: {rel}")
            if not (path.is_file() and wanted(rel)):
                continue
            if (
                rel.parts[:2] == ("tests", "private")
                or rel.as_posix() == f"solution/{ORACLE[0]}"
            ):
                continue
            content[rel.as_posix()] = path.read_bytes()
    content.update(private_inputs(private))
    content.update(oracle_inputs(oracle))
    return content


def digest(content):
    files = {k: hashlib.sha256(v).hexdigest() for k, v in sorted(content.items())}
    return hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--private", required=True)
    ap.add_argument("--oracle", required=True)
    ap.add_argument("--output", default=str(TASK / "experiment" / "bundles"))
    ap.add_argument("--check-only", action="store_true")
    a = ap.parse_args()
    content = collect(Path(a.private), Path(a.oracle))
    h = digest(content)
    total = sum(len(v) for v in content.values())
    print(json.dumps({"hash": h, "files": len(content), "bytes": total}))
    if a.check_only:
        return 0
    out = Path(a.output) / "flat" / h[:12] / TASK.name
    if out.exists():
        shutil.rmtree(out)
    for rel, data in content.items():
        p = out / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        p.chmod(0o755 if rel in EXECUTABLE else 0o644)
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
