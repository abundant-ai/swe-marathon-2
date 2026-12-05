"""Package the task as the flat single-step bundle that is uploaded, and print its content hash.

usage: python3 -I scripts/package.py [--output DIR] [--check-only]

The bundle holds only what Harbor and the two images read: `task.toml`, `instruction.md`,
`environment/` (its Dockerfile, the docs, the library licences, the example candidates and their
recorder, and the pack step), `tests/` (the grader, its Dockerfile, the library capture and the
expected results, tests/private/gold.json) and `solution/` (`solve.sh`, the launcher, the staged
release archive and the staged source of that build). The README, `scripts/`, the private
authoring tools and `experiment/` stay out.

Needs, made beforehand and not committed: tests/private/gold.json (the expected results) and
solution/release/ and solution/source/ (scripts/stage_oracle.py). With --check-only, the copies
and digests are checked and nothing is written, and a missing staged folder is reported rather
than fatal.

Checked before anything is written: the copies that must be byte-identical (SAME), that the
expected results have the digest tests/gold-sha256.txt pins, and that the staged source is
exactly what solution/source-manifest.txt lists.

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
sys.path.insert(0, str(TASK / "scripts"))
import stage_oracle

SKIP_PARTS = {"__pycache__", ".pytest_cache", ".DS_Store", ".git", ".ruff_cache"}
PRIVATE_KEEP = ("gold.json",)
RELEASE = "solution/release/flow-linux64-v0.343.0.zip"
RELEASE_SHA256 = "efed5e0bba8a764cc444742ad78694d1419298fc0c1cc873c3a1e92c9b9e241a"
EXECUTABLE = {
    "solution/flow",
    "solution/solve.sh",
    "tests/test.sh",
    "environment/examples-src/flow-launcher",
    "environment/pack/pack-rebuild",
    "environment/toolchain-check.sh",
    "tests/toolchain-check.sh",
}
SAME = [
    ("solution/flow", "environment/examples-src/flow-launcher"),
    ("tests/flowcheck/signature.py", "environment/examples-src/flowcheck/signature.py"),
    ("tests/flowcheck/__init__.py", "environment/examples-src/flowcheck/__init__.py"),
    ("tests/toolchain-check.sh", "environment/toolchain-check.sh"),
    ("tests/capture_lib.py", "environment/examples-src/capture_lib.py"),
    ("tests/unpack_release.py", "environment/examples-src/unpack_release.py"),
    ("environment/lib-licenses/LICENSE", "tests/lib-licenses/LICENSE"),
    ("environment/lib-licenses/LICENSE-APACHE", "tests/lib-licenses/LICENSE-APACHE"),
]


def wanted(rel):
    if SKIP_PARTS.intersection(rel.parts) or rel.suffix == ".pyc":
        return False
    if rel.parts[:2] == ("tests", "private"):
        return len(rel.parts) == 3 and rel.parts[2] in PRIVATE_KEEP
    return True


def check_derived():
    gold = TASK / "tests/private/gold.json"
    if not gold.exists():
        raise SystemExit("missing tests/private/gold.json: make it first")
    pinned = (TASK / "tests/gold-sha256.txt").read_text().strip()
    if hashlib.sha256(gold.read_bytes()).hexdigest() != pinned:
        raise SystemExit("tests/private/gold.json does not have the pinned digest")


def collect(check_only):
    for group in SAME:
        data = {(TASK / p).read_bytes() for p in group}
        if len(data) != 1:
            raise SystemExit("these copies differ: {}".format(", ".join(group)))
    check_derived()
    source = TASK / "solution/source/flow-0.343.0"
    if not source.is_dir():
        if not check_only:
            raise SystemExit(
                "missing solution/source/: run scripts/stage_oracle.py first"
            )
        print("note: solution/source/ is not staged yet")
    else:
        wrong = stage_oracle.source_problems(str(source))
        if wrong:
            raise SystemExit(
                "solution/source/ is not the listed source: " + "; ".join(wrong[:5])
            )
    release = TASK / RELEASE
    if not release.exists():
        if not check_only:
            raise SystemExit(f"missing {RELEASE}: run scripts/stage_oracle.py first")
        print(f"note: {RELEASE} is not staged yet")
    elif hashlib.sha256(release.read_bytes()).hexdigest() != RELEASE_SHA256:
        raise SystemExit(f"{RELEASE} does not have the published digest")
    content = {
        "task.toml": (TASK / "task.toml").read_bytes(),
        "instruction.md": (TASK / "instruction.md").read_bytes(),
    }
    for top in ("environment", "tests", "solution"):
        for path in sorted((TASK / top).rglob("*")):
            rel = path.relative_to(TASK)
            if path.is_symlink():
                raise SystemExit(f"{rel} is a link; the bundle holds files only")
            if path.is_file() and wanted(rel):
                content[rel.as_posix()] = path.read_bytes()
    return dict(sorted(content.items()))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--output", type=Path, default=TASK / "experiment" / "dist")
    ap.add_argument("--check-only", action="store_true")
    a = ap.parse_args()
    content = collect(a.check_only)
    slug = re.search(
        r'^name = "abundant/([^"]+)"', content["task.toml"].decode(), flags=re.MULTILINE
    ).group(1)
    hashes = {name: hashlib.sha256(data).hexdigest() for name, data in content.items()}
    digest = hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()
    total = sum(len(d) for d in content.values())
    if not a.check_only:
        staging = a.output.resolve() / "flat" / digest[:12] / slug
        if staging.exists():
            shutil.rmtree(staging)
        for name, data in content.items():
            target = staging / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            if name in EXECUTABLE:
                target.chmod(0o755)
        print(f"task_path {staging}")
    print(
        json.dumps(
            {"content_sha256": digest, "files": len(content), "bytes": total}, indent=2
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
