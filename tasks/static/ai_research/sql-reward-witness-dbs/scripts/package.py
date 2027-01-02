"""Package the task as the flat bundle that is uploaded, and print its content hash.

Usage: python3 -I package.py --private-dir PRIVATE [--output DIR]

The graded cases are built once, before packaging, with
    PY tests/grader/casegen.py PRIVATE/seed.key PRIVATE
(PY: Python 3.12 with duckdb 1.5.6), which writes cases.json, schemas.json, gold.json, answers.json, stats.json and
build.json into PRIVATE, outside this task directory. This script refuses to package unless build.json says the
cases were built from this key and from the builder sources exactly as they are now.

The bundle holds only what Harbor and the two images read: task.toml, instruction.md, environment/, tests/ (with
tests/private/ holding only cases.json, schemas.json and gold.json) and solution/, plus solution/build/answers.json,
the reference databases solve.sh installs. The key itself is not shipped. Development folders (checks/, scripts/,
experiment/), the README and caches stay out. Before packaging it also checks that the modules shared by
solution/witness/ and tests/grader/ are byte-identical, and that every rule definition checks/check.py
shares with tests/grader/rules.py is identical in source.

The content hash is the SHA-256 of the sorted JSON map of every file's own SHA-256; the bundle goes to
OUTPUT/<first 12 hex digits>/<task slug>/, so packaging twice from the same tree gives the same directory.
"""

import argparse
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

TASK_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TASK_ROOT / "checks"))

import shared_rules

SKIP_PARTS = {"__pycache__", ".pytest_cache", ".DS_Store", ".git", ".ruff_cache"}
EXECUTABLE = {"tests/test.sh", "solution/solve.sh"}
SHARED = ("rules.py", "dbgen.py", "sqlast.py", "search.py")
SHIPPED_CASES = ("cases.json", "schemas.json", "gold.json")


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def check_cases(private, grader):
    key = private / "seed.key"
    if not key.is_file():
        raise SystemExit("missing private seed.key")
    text = key.read_text()
    if not re.fullmatch(r"[0-9a-f]{64}\n?", text):
        raise SystemExit("private seed.key must hold 64 hex digits")
    rec_path = private / "build.json"
    if not rec_path.is_file():
        raise SystemExit(
            "no case build in the private input directory (run casegen.py first)"
        )
    rec = json.loads(rec_path.read_text())
    if rec.get("key_sha256") != _sha(text.strip().encode()):
        raise SystemExit("the private cases were built from another key")
    now = {p.name: _sha(p.read_bytes()) for p in sorted(grader.glob("*.py"))}
    if rec.get("sources") != now:
        changed = sorted(
            set(now) ^ set(rec.get("sources", {}))
            | {k for k in now if rec.get("sources", {}).get(k) != now[k]}
        )
        raise SystemExit(
            "the builder changed since the cases were built: %s" % ", ".join(changed)
        )
    if rec.get("references_per_family") is None or rec.get("families") is None:
        raise SystemExit("build.json is incomplete")
    for name, digest in rec.get("outputs", {}).items():
        if _sha((private / name).read_bytes()) != digest:
            raise SystemExit("private input %s changed after the build" % name)
    for name in (*SHIPPED_CASES, "answers.json"):
        if name not in rec.get("outputs", {}):
            raise SystemExit("build.json does not list %s" % name)


def collect(private):
    private = Path(private).resolve()
    if private.is_relative_to(TASK_ROOT.resolve()):
        raise SystemExit("private case inputs must be outside the task directory")
    grader = TASK_ROOT / "tests" / "grader"
    check_cases(private, grader)
    for name in SHARED:
        if (TASK_ROOT / "solution" / "witness" / name).read_bytes() != (
            grader / name
        ).read_bytes():
            raise SystemExit(
                "solution/witness/%s differs from tests/grader/%s" % (name, name)
            )
    diff = shared_rules.differences(
        grader / "rules.py", TASK_ROOT / "checks" / "check.py"
    )
    if diff:
        raise SystemExit("check.py and rules.py differ in: %s" % ", ".join(diff))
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
                raise SystemExit("%s is a link; the bundle holds files only" % rel)
            if rel.parts[:2] == ("tests", "private"):
                continue
            if rel.parts[:2] == ("solution", "build"):
                continue
            if path.is_file():
                content[rel.as_posix()] = path.read_bytes()
    for name in SHIPPED_CASES:
        content["tests/private/" + name] = (private / name).read_bytes()
    content["solution/build/answers.json"] = (private / "answers.json").read_bytes()
    return dict(sorted(content.items()))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--private-dir", type=Path, required=True)
    ap.add_argument("--output", type=Path, default=TASK_ROOT / "experiment" / "dist")
    a = ap.parse_args()
    content = collect(a.private_dir)
    slug = re.search(
        r'^name = "abundant/([^"]+)"', content["task.toml"].decode(), flags=re.MULTILINE
    ).group(1)
    digests = {k: _sha(v) for k, v in content.items()}
    h = _sha(json.dumps(digests, sort_keys=True).encode())
    out = a.output / h[:12] / slug
    if out.exists():
        shutil.rmtree(out)
    for rel, data in content.items():
        p = out / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        p.chmod(0o755 if rel in EXECUTABLE else 0o644)
    total = sum(len(v) for v in content.values())
    print("%s  %d files, %.1f MB  %s" % (h[:12], len(content), total / 1e6, out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
