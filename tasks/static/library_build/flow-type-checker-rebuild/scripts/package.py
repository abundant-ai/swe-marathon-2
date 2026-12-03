"""Package the task as the flat single-step bundle that is uploaded, and print its content hash.

usage: python3 -I scripts/package.py [--output DIR] [--check-only]

The bundle holds only what Harbor and the two images read: `task.toml`, `instruction.md`,
`environment/` (its Dockerfile, the docs, the library licences, the example candidates and their
recorder, the examples runner and the pack step), `tests/` (the grader, its Dockerfile, the
recorders, a copy of the example candidates and the private pool it records) and `solution/`
(`solve.sh`, the launcher and the staged release archive). The README, `scripts/`, the private
authoring tools and `experiment/` stay out.

Needs, made beforehand and not committed: tests/private/pool.jsonl (the private pool) and
solution/release/flow-linux64-v0.343.0.zip (scripts/stage_oracle.py). With --check-only, the
copies and digests are checked and nothing is written, and a missing staged archive is reported
rather than fatal.

Checked before anything is written: the copies that must be byte-identical (SAME), the
reference's sealed digest (tests/reference-tree.txt, scripts/reference_tree.py), the docs code
blocks the checking image refuses to share text with (tests/docs-blocks.json, made from
environment/docs), and that the two pins of the examples listing agree.

The content hash is the SHA-256 of the sorted JSON map of every file's own SHA-256; the bundle
goes to OUTPUT/flat/<first 12 hex digits>/<task slug>/, so packaging twice gives the same folder.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TASK / "tests"))
sys.path.insert(0, str(TASK / "scripts"))
import reference_tree
from flowcheck import overlap

SKIP_PARTS = {"__pycache__", ".pytest_cache", ".DS_Store", ".git", ".ruff_cache"}
PRIVATE_KEEP = ("pool.jsonl",)
RELEASE = "solution/release/flow-linux64-v0.343.0.zip"
RELEASE_SHA256 = "efed5e0bba8a764cc444742ad78694d1419298fc0c1cc873c3a1e92c9b9e241a"
EXECUTABLE = {
    "solution/flow",
    "solution/solve.sh",
    "tests/test.sh",
    "tests/flow-launcher",
    "environment/examples-src/flow-launcher",
    "environment/pack/pack-rebuild",
    "environment/toolchain-check.sh",
    "tests/toolchain-check.sh",
}
SAME = [
    ("solution/flow", "tests/flow-launcher", "environment/examples-src/flow-launcher"),
    (
        "tests/flowcheck/signature.py",
        "environment/examples-src/flowcheck/signature.py",
        "environment/examples/flowcheck/signature.py",
    ),
    (
        "tests/flowcheck/__init__.py",
        "environment/examples-src/flowcheck/__init__.py",
        "environment/examples/flowcheck/__init__.py",
    ),
    ("tests/flowcheck/slips.py", "environment/examples-src/flowcheck/slips.py"),
    ("tests/toolchain-check.sh", "environment/toolchain-check.sh"),
    ("tests/record_examples.py", "environment/examples-src/record_examples.py"),
    ("tests/example-candidates.json", "environment/examples-src/candidates.json"),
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


def docs_blocks():
    blocks = []
    for dp, dns, fs in sorted(os.walk(TASK / "environment" / "docs")):
        dns.sort()
        for fn in sorted(fs):
            if fn.endswith((".md", ".mdx")):
                with open(os.path.join(dp, fn), encoding="utf-8") as h:
                    blocks += overlap.docs_blocks(h.read())
    return blocks


def check_derived():
    stored = (TASK / "tests/reference-tree.txt").read_text().strip()
    if stored != reference_tree.digest():
        raise SystemExit(
            "tests/reference-tree.txt is stale: run scripts/reference_tree.py --write"
        )
    if json.loads((TASK / "tests/docs-blocks.json").read_text()) != docs_blocks():
        raise SystemExit("tests/docs-blocks.json does not match environment/docs")
    choice = json.loads((TASK / "tests/frozen-choice.json").read_text())
    examples = json.loads(
        (TASK / "environment/examples-src/frozen-examples.json").read_text()
    )
    if choice.get("pinned") != examples.get("pinned") or (
        choice.get("pinned")
        and choice.get("examples_sha256") != examples.get("examples_sha256")
    ):
        raise SystemExit(
            "frozen-choice.json and frozen-examples.json pin different examples"
        )


def collect(check_only):
    for group in SAME:
        data = {(TASK / p).read_bytes() for p in group}
        if len(data) != 1:
            raise SystemExit("these copies differ: {}".format(", ".join(group)))
    check_derived()
    if not (TASK / "tests/private/pool.jsonl").exists():
        raise SystemExit("missing tests/private/pool.jsonl: make it first")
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
