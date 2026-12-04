"""Stage the private material and package the flat single-step bundle that is uploaded; print its content hash.

Usage: python3 -I package.py --private DIR [--output DIR]

DIR is the private folder holding `meterhouse/` (the reference service), `gen/` and `out/cases.json.gz` (the
recorded timelines). The recording names the reference and generator it was made with; this refuses to stage when
they are not the ones in DIR. This stages:
- solution/oracle/meterhouse/: the reference as readable source, without the staging gateway;
- environment/staging/meterhouse/: the staging gateway and only the modules it imports, as Python 3.12 bytecode
  (hash-based .pyc files, so packaging twice gives the same bytes; run this script with Python 3.12). The service's
  own entry points (server, __main__) are left out;
- tests/private/cases.json.gz, once the check in tests/ has built every unit weight from it.

The bundle holds task.toml, instruction.md, environment/, tests/ and solution/; checks/, scripts/, the README and
experiment/ stay out. The content hash is the SHA-256 of the sorted JSON map of every file's SHA-256; the bundle goes
to OUTPUT/flat/<first 12 hex digits>/<task slug>/.
"""

from __future__ import annotations

import argparse
import ast
import gzip
import hashlib
import json
import py_compile
import re
import shutil
import sys
from pathlib import Path

TASK_ROOT = Path(__file__).resolve().parent.parent
SKIP_PARTS = {"__pycache__", ".pytest_cache", ".DS_Store", ".git", ".ruff_cache"}
EXECUTABLE = {
    "environment/fsmaint-reserve",
    "environment/fsmaint-sweep",
    "environment/session-setup",
    "environment/staging-supervisor",
}


def reference_digest(folder: Path) -> str:
    """One digest over the reference service's modules (the staging gateway left out), by name and content."""
    h = hashlib.sha256()
    for path in sorted(folder.glob("*.py")):
        if path.name == "staging.py":
            continue
        h.update(path.name.encode() + b"\0" + path.read_bytes() + b"\0")
    return h.hexdigest()


def imported(source: Path, name: str) -> set[str]:
    """`name` and every module of the package it imports, directly or not."""
    seen, todo = set(), [name]
    while todo:
        module = todo.pop()
        if module in seen:
            continue
        seen.add(module)
        tree = ast.parse((source / f"{module}.py").read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level == 1:
                if node.module:
                    todo.append(node.module.split(".")[0])
                else:
                    todo.extend(alias.name for alias in node.names)
    return seen | {"__init__"}


def stage(private: Path) -> None:
    if sys.version_info[:2] != (3, 12):
        raise SystemExit(
            "run this with Python 3.12: the staging copy ships 3.12 bytecode"
        )
    source = private / "meterhouse"
    cases = private / "out" / "cases.json.gz"
    if not cases.is_file():
        raise SystemExit(f"missing {cases}: record the timelines first")
    with gzip.open(cases, "rb") as handle:
        meta = json.loads(handle.read()).get("meta") or {}
    wanted = {
        "reference_sha256": reference_digest(source),
        "generator_sha256": hashlib.sha256(
            (private / "gen" / "generate.py").read_bytes()
        ).hexdigest(),
        "recorder_sha256": hashlib.sha256(
            (private / "gen" / "record.py").read_bytes()
        ).hexdigest(),
    }
    stale = [k for k, v in wanted.items() if meta.get(k) != v]
    if stale:
        raise SystemExit(
            f"the recording does not match the private sources ({', '.join(stale)}): record again"
        )
    oracle = TASK_ROOT / "solution" / "oracle" / "meterhouse"
    staging = TASK_ROOT / "environment" / "staging" / "meterhouse"
    for target in (oracle, staging):
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True)
    gateway = imported(source, "staging")
    if {"server", "__main__"} & gateway:
        raise SystemExit("the staging gateway imports the service's entry points")
    for path in sorted(source.glob("*.py")):
        if path.name != "staging.py":
            shutil.copy2(path, oracle / path.name)
        if path.stem not in gateway:
            continue
        py_compile.compile(
            str(path),
            cfile=str(staging / (path.stem + ".pyc")),
            dfile=f"meterhouse/{path.name}",
            doraise=True,
            invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH,
        )
    if reference_digest(oracle) != meta["reference_sha256"]:
        raise SystemExit("the staged reference differs from the recorded one")
    (TASK_ROOT / "tests" / "private").mkdir(exist_ok=True)
    shutil.copy2(cases, TASK_ROOT / "tests" / "private" / "cases.json.gz")
    scorable(TASK_ROOT / "tests" / "private" / "cases.json.gz")


def scorable(cases: Path) -> None:
    """Refuse a recording the check in tests/ cannot score: it must build every unit weight and count every scenario
    unit from it, as it does before it starts the service."""
    sys.path.insert(0, str(TASK_ROOT / "tests"))
    from verifier.l1 import recording_problems

    with gzip.open(cases, "rb") as handle:
        problems = recording_problems(json.loads(handle.read()))
    if problems:
        raise SystemExit(
            "the staged recording cannot be scored by tests/: "
            + "; ".join(problems[:5])
        )


def collect() -> dict[str, bytes]:
    content = {
        "task.toml": (TASK_ROOT / "task.toml").read_bytes(),
        "instruction.md": (TASK_ROOT / "instruction.md").read_bytes(),
    }
    for top in ("environment", "tests", "solution"):
        for path in sorted((TASK_ROOT / top).rglob("*")):
            rel = path.relative_to(TASK_ROOT)
            if SKIP_PARTS.intersection(rel.parts) or (
                path.suffix == ".pyc" and rel.parts[:2] != ("environment", "staging")
            ):
                continue
            if path.is_symlink():
                raise SystemExit(f"{rel} is a link; the bundle holds files only")
            if path.is_file():
                content[rel.as_posix()] = path.read_bytes()
    return dict(sorted(content.items()))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--private", type=Path, required=True)
    ap.add_argument("--output", type=Path, default=TASK_ROOT / "experiment" / "dist")
    a = ap.parse_args()
    stage(a.private)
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
        if name.endswith(".sh") or name in EXECUTABLE:
            target.chmod(0o755)
    print(
        json.dumps(
            {
                "task_path": str(staging),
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
