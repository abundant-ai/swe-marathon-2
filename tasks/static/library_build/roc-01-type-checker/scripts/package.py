"""Package the task as the flat single-step bundle that is uploaded, and print its content hash.

usage: python3 -I scripts/package.py --private DIR [--output DIR] [--check-only]

The bundle holds only what the task runner and the two images read: `task.toml`, `instruction.md`,
`environment/` (its Dockerfile, the docs, the editor's contract, the example programs and their
recorder and runner, the licence meter with its build-time checks, and the pack step), `tests/` (the checker, its Dockerfile,
the recorder and the private case pairs) and `solution/` (`solve.sh`, `roc-check` and the seal).
The README, `scripts/`, `checks/` and `experiment/` stay out.

Needs, from the private folder (outside this repository): cases.jsonl (the case pairs) and
reference-seal (the seal value whose SHA-256 tests/verify.py holds). Each pair is shipped with
only what the recording reads: its id, family, the clean and broken programs, and each planted
problem's marker, title, path, line and column.

The content hash is the SHA-256 of the sorted JSON map of every file's own SHA-256; the bundle
goes to OUTPUT/flat/<first 12 hex digits>/<task slug>/, so packaging twice gives the same folder.
"""

import argparse
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
SKIP_PARTS = {"__pycache__", ".pytest_cache", ".DS_Store", ".git", ".ruff_cache"}
EXECUTABLE = {
    "solution/solve.sh",
    "solution/roc-check",
    "tests/test.sh",
    "environment/pack/pack-rebuild",
    "environment/licence/licence-checks.sh",
}


PAIR_FIELDS = ("pair", "family", "clean", "broken")
EDIT_FIELDS = ("marker", "title", "path", "line", "col")


def export_cases(data):
    """The case pairs reduced to what tests/record.py reads, one JSON object per line."""
    out = []
    for line in data.decode("utf-8").splitlines():
        if not line.strip():
            continue
        pair = json.loads(line)
        row = {k: pair[k] for k in PAIR_FIELDS}
        row["edits"] = [{k: e[k] for k in EDIT_FIELDS} for e in pair["edits"]]
        out.append(json.dumps(row, sort_keys=True, ensure_ascii=False))
    return ("\n".join(out) + "\n").encode("utf-8")


def wanted(rel):
    return not (SKIP_PARTS.intersection(rel.parts) or rel.suffix == ".pyc")


def collect(private):
    cases = private / "cases.jsonl"
    seal = private / "reference-seal"
    for p in (cases, seal):
        if not p.exists():
            raise SystemExit(f"missing {p}")
    want = re.search(
        r'SEAL_SHA256 = "([0-9a-f]{64})"', (TASK / "tests/verify.py").read_text()
    ).group(1)
    if hashlib.sha256(seal.read_bytes().strip()).hexdigest() != want:
        raise SystemExit("the seal does not match tests/verify.py")
    content = {
        "task.toml": (TASK / "task.toml").read_bytes(),
        "instruction.md": (TASK / "instruction.md").read_bytes(),
        "tests/private/cases.jsonl": export_cases(cases.read_bytes()),
        "solution/reference-seal": seal.read_bytes(),
    }
    for top in ("environment", "tests", "solution"):
        for path in sorted((TASK / top).rglob("*")):
            rel = path.relative_to(TASK)
            if path.is_symlink():
                raise SystemExit(f"a link in the bundle: {rel}")
            if (
                path.is_file()
                and wanted(rel)
                and rel.parts[:2] != ("tests", "private")
                and str(rel) != "solution/reference-seal"
            ):
                content[str(rel)] = path.read_bytes()
    return content


def digest(content):
    files = {k: hashlib.sha256(v).hexdigest() for k, v in sorted(content.items())}
    return hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--private", required=True)
    ap.add_argument("--output", default=str(TASK / "experiment" / "bundles"))
    ap.add_argument("--check-only", action="store_true")
    a = ap.parse_args()
    content = collect(Path(a.private))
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
