"""Package the task as the flat single-step bundle that is uploaded, and print its content hash.

usage: python3 -I scripts/package.py --private DIR [--output DIR] [--check-only]

The bundle holds only what the task runner and the two images read: `task.toml`, `instruction.md`,
`environment/` (its Dockerfile, the docs, the editor's contract, the example programs and their
recorder and runner, the licence meter with its build-time checks, and the pack step), `tests/` (the checker, its Dockerfile,
the recorder and the private case pairs) and `solution/` (`solve.sh`, `roc-check` and the
recorded reports it replays). The README, `scripts/`, `checks/` and `experiment/` stay out.

Needs, from the private folder (outside this repository): cases.jsonl (the case pairs) and
recorded-reports.json (the release build's output on each private program with problems, keyed by
the SHA-256 of its source; the reference replays it). Each pair is shipped with only what the
recording reads: its id, family, the clean and broken programs, and each planted problem's marker,
title, path, line and column. Every program with problems must have its record.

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


def check_replay(cases, replay):
    """Every program with problems has its record in the replay table."""
    table = json.loads(replay)
    for line in cases.decode("utf-8").splitlines():
        if line.strip():
            pair = json.loads(line)
            src = pair["broken"]["main.roc"].encode("utf-8")
            if hashlib.sha256(src).hexdigest() not in table:
                raise SystemExit(f"no recorded reports for {pair['pair']}/broken")


def collect(private):
    cases = private / "cases.jsonl"
    replay = private / "recorded-reports.json"
    for p in (cases, replay):
        if not p.exists():
            raise SystemExit(f"missing {p}")
    check_replay(cases.read_bytes(), replay.read_bytes())
    content = {
        "task.toml": (TASK / "task.toml").read_bytes(),
        "instruction.md": (TASK / "instruction.md").read_bytes(),
        "tests/private/cases.jsonl": export_cases(cases.read_bytes()),
        "solution/recorded-reports.json": replay.read_bytes(),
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
                and str(rel) != "solution/recorded-reports.json"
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
