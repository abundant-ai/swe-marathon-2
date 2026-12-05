"""Package the task as the flat single-step bundle that is uploaded, and print its content hash.

Usage: python3 package.py [--output DIR]

The bundle holds only what Harbor and the two images read: task.toml, instruction.md,
environment/ (Dockerfile, the service launcher and supervisor, the service's quota file, the
collect step and the seal check, the team's files and the compiled vendor service), tests/ (Dockerfile, test.sh, verify.py and the staged
private requests, counts and agreement check) and solution/ (solve.sh, the staged counter and
the service's source).
Development folders (checks/, scripts/, experiment/), the README and caches stay out. Run
stage_private.py first, and run this with Python 3.12 (with the `regex` module). Packaging stops
unless:
- the quota in environment/vendor-service.json is the figure the brief and the endpoint's notes
  state;
- each bytecode file of the service compiles, byte for byte, from its readable source in
  solution/ (solution/service/countd.py, solution/counter/counter_v2.py), the three copies of
  v2.tables (the service's, the solution's and the checker's) are identical, and the counter the
  checker's agreement stage proves against the recorded counts (tests/private/oracle/
  counter_v2.py) is the same file as the solution's;
- checks/dry_run.py passes, with its sample gates: length stubs, and the published v1 counter
  under v2's framing and the nearby framings the dry run lists, score 0, while v2's rules over
  v1's vocabulary score above 0; and the staged sample is the release the checker pins.

The content hash is the SHA-256 of the sorted JSON map of every file's own SHA-256; the bundle
goes to OUTPUT/flat/<first 12 hex digits>/<task slug>/, so packaging twice from the same tree
gives the same directory.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

TASK_ROOT = Path(__file__).resolve().parent.parent
SKIP_PARTS = {"__pycache__", ".pytest_cache", ".DS_Store", ".git", ".ruff_cache"}
EXECUTABLE = {
    "environment/vendor-start",
    "environment/vendor-supervise",
    "environment/fsmaint/fsmaint-sweep",
    "solution/counter/tokcount",
}
NEEDED = (
    "environment/kit/corpus.tar.xz",
    "environment/kit/v1/ranks.tsv",
    "environment/kit/vendor/samples.jsonl",
    "environment/vendor-service/countd.pyc",
    "environment/vendor-service/counter_v2.pyc",
    "environment/vendor-service/v2.tables",
    "tests/private/requests.jsonl",
    "tests/private/gold.jsonl",
    "tests/private/oracle/agree.py",
    "tests/private/oracle/twin_v2.py",
    "tests/private/oracle/twin.tables",
    "tests/private/oracle/counter_v2.py",
    "tests/private/oracle/check_rules.py",
    "tests/private/oracle/fuzz_agree.py",
    "checks/private/counter_v1.py",
    "solution/counter/counter_v2.py",
    "solution/counter/v2.tables",
    "solution/service/countd.py",
)
LIMIT_BYTES = 90_000_000
QUOTA_TEXTS = ("instruction.md", "environment/kit/vendor/COUNT-API.md")
BYTECODE = (
    ("environment/vendor-service/countd.pyc", "solution/service/countd.py"),
    ("environment/vendor-service/counter_v2.pyc", "solution/counter/counter_v2.py"),
)
TABLES = (
    "environment/vendor-service/v2.tables",
    "solution/counter/v2.tables",
    "tests/private/oracle/v2.tables",
)
SAME_FILES = (("tests/private/oracle/counter_v2.py", "solution/counter/counter_v2.py"),)
COMPILE = (
    "import py_compile, sys; py_compile.compile(sys.argv[1], cfile=sys.argv[2], "
    "dfile=sys.argv[3], doraise=True, "
    "invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)"
)


def wanted(rel: Path) -> bool:
    if SKIP_PARTS.intersection(rel.parts):
        return False
    if rel.suffix == ".pyc":
        return rel.parts[:2] == ("environment", "vendor-service")
    return True


def check_quota() -> None:
    quota = json.loads((TASK_ROOT / "environment" / "vendor-service.json").read_text())[
        "quota"
    ]
    shown = f"{quota:,}"
    for rel in QUOTA_TEXTS:
        if shown not in (TASK_ROOT / rel).read_text(encoding="utf-8"):
            raise SystemExit(
                f"{rel} does not state the service's quota of {shown} units"
            )


def check_sealed_copies() -> None:
    """The sealed bytecode must be exactly what the solution's readable source compiles to.

    Each file is compiled in a fresh interpreter, as stage_private.py does: marshal's output
    depends on which strings the compiling process already holds.
    """
    with tempfile.TemporaryDirectory() as tmp:
        for pyc, source in BYTECODE:
            built = Path(tmp) / Path(pyc).name
            subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-c",
                    COMPILE,
                    str(TASK_ROOT / source),
                    str(built),
                    Path(source).name,
                ],
                check=True,
            )
            if built.read_bytes() != (TASK_ROOT / pyc).read_bytes():
                raise SystemExit(f"{pyc} is not what {source} compiles to")
    digests = {
        rel: hashlib.sha256((TASK_ROOT / rel).read_bytes()).hexdigest()
        for rel in TABLES
    }
    if len(set(digests.values())) != 1:
        raise SystemExit(f"the copies of v2.tables differ: {digests}")
    for a, b in SAME_FILES:
        da, db = (
            hashlib.sha256((TASK_ROOT / x).read_bytes()).hexdigest() for x in (a, b)
        )
        if da != db:
            raise SystemExit(
                f"{a} and {b} differ: the checker would prove one counter and run another"
            )


def check_dry_run() -> None:
    done = subprocess.run(
        [sys.executable, str(TASK_ROOT / "checks" / "dry_run.py")],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )
    if done.returncode != 0:
        failed = [x for x in done.stdout.splitlines() if x.startswith("FAIL")]
        raise SystemExit("checks/dry_run.py failed:\n" + "\n".join(failed[:20]))


def collect() -> dict[str, bytes]:
    for need in NEEDED:
        if not (TASK_ROOT / need).exists():
            raise SystemExit(f"missing {need}: run scripts/stage_private.py first")
    check_quota()
    check_sealed_copies()
    check_dry_run()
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


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--output", type=Path, default=TASK_ROOT / "experiment" / "dist")
    a = ap.parse_args()
    if sys.version_info[:2] != (3, 12):
        raise SystemExit(
            "run this with Python 3.12: it compiles the images' 3.12 bytecode"
        )
    content = collect()
    size = sum(len(d) for d in content.values())
    if size > LIMIT_BYTES:
        raise SystemExit(f"bundle is {size} bytes, over {LIMIT_BYTES}")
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
        if name.endswith(".sh") or name in EXECUTABLE:
            target.chmod(0o755)
    print(
        json.dumps(
            {
                "task_path": str(staging),
                "content_sha256": digest,
                "files": len(content),
                "bytes": size,
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
