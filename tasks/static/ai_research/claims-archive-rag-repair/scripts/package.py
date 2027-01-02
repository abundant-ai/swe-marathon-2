"""Package the task as the flat single-step bundle that is uploaded, and print its content hash and size.

Usage: python3 -I scripts/package.py [--output DIR] [--measure [--solve FILE]]

The bundle holds only what the runner and the two images read: task.toml, instruction.md, environment/ (the
Dockerfile, the locked package lists, the model fetcher, the service source, the operations hooks, the tickets and
the staged generator with today's seed, from which the image draws today's archive), tests/ (the checking code,
its Dockerfile and the staged private generator, seeds and anchors) and solution/ (solve.sh and the staged
reference service). The README, checks/, scripts/ and experiment/ stay out, as do caches.

Needs, staged beforehand by scripts/stage_private.py and not committed: tests/private/{gen,fonts,seed-a.txt,
seed-b.txt,anchors/}, environment/draw/{gen,fonts,seed-a.txt} and solution/app/. The archive server's copy of the
generator must be the checking machine's without gen/novel/ (next quarter's layouts and wording); its fonts,
today's seed and the generator's package lock must be identical; nothing under environment/ may hold next
quarter's seed, the counting code or gen/novel/; and tests/private/anchors/ must hold either the scale's end points
or the measurement marker (MEASURE), not both and not neither. Otherwise packaging is refused. --measure must be
given to package a measurement build. --solve, for a measurement build only, puts FILE in the bundle as
solution/solve.sh, for a staged service that installs differently from the reference (it counts in the content
hash).

The content hash is the SHA-256 of the sorted JSON map of every file's own SHA-256; the bundle goes to
OUTPUT/<first 12 hex digits>/<task slug>/, so packaging twice from the same tree gives the same directory.

A bundle over LIMIT bytes (100 MiB) is refused: nothing is written and the largest folders are listed. A list of
the shipped service's files that is out of date with environment/app is refused too.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

TASK_ROOT = Path(__file__).resolve().parent.parent
SLUG = TASK_ROOT.name
SKIP_PARTS = {"__pycache__", ".pytest_cache", ".DS_Store", ".git", ".ruff_cache"}
TOP = ("task.toml", "instruction.md", "environment", "tests", "solution")
NEEDS = (
    "tests/private/gen/build.py",
    "tests/private/fonts",
    "tests/private/seed-a.txt",
    "tests/private/seed-b.txt",
    "tests/private/anchors",
    "solution/app/bin/archive",
    "environment/draw/gen/build.py",
    "environment/draw/fonts",
    "environment/draw/seed-a.txt",
)
# Pairs that must hold the same bytes: (environment copy, tests copy), the second without the listed folders.
SAME = (
    ("environment/draw/gen", "tests/private/gen", ("novel",)),
    ("environment/draw/fonts", "tests/private/fonts", ()),
    ("environment/draw/seed-a.txt", "tests/private/seed-a.txt", ()),
    (
        "environment/build/gen-requirements.lock",
        "tests/build/gen-requirements.lock",
        (),
    ),
)
LIMIT = 100 * 1024 * 1024


def wanted(rel: Path) -> bool:
    if SKIP_PARTS.intersection(rel.parts) or rel.suffix == ".pyc":
        return False
    return rel.parts[0] in TOP


def collect() -> dict[str, Path]:
    missing = [n for n in NEEDS if not (TASK_ROOT / n).exists()]
    if missing:
        raise SystemExit(
            "missing (stage them first with scripts/stage_private.py): "
            + ", ".join(missing)
        )
    files = {}
    for top in TOP:
        p = TASK_ROOT / top
        if p.is_file():
            files[top] = p
            continue
        for d, dirs, names in os.walk(p):
            dirs[:] = sorted(x for x in dirs if x not in SKIP_PARTS)
            for n in sorted(names):
                f = Path(d) / n
                rel = f.relative_to(TASK_ROOT)
                if wanted(rel) and f.is_file() and not f.is_symlink():
                    files[rel.as_posix()] = f
    return files


def _file_hashes(p: Path, leave_out: tuple = ()) -> dict[str, str]:
    if p.is_file():
        return {"": hashlib.sha256(p.read_bytes()).hexdigest()}
    out = {}
    for d, dirs, names in os.walk(p):
        dirs[:] = sorted(
            x
            for x in dirs
            if x not in SKIP_PARTS and not (Path(d) == p and x in leave_out)
        )
        for n in sorted(names):
            f = Path(d) / n
            if n in SKIP_PARTS or f.suffix == ".pyc":
                continue
            out[f.relative_to(p).as_posix()] = hashlib.sha256(
                f.read_bytes()
            ).hexdigest()
    return out


def check_copies(files: dict[str, Path]) -> None:
    """The draw stage's inputs match the checking image's (less next quarter's layouts and wording), and neither
    next quarter's seed, its layouts nor the counting code is in environment/."""
    for a, b, leave_out in SAME:
        if _file_hashes(TASK_ROOT / a) != _file_hashes(TASK_ROOT / b, leave_out):
            raise SystemExit(
                f"refused: {a} differs from {b}; re-run scripts/stage_private.py"
            )
    seed_b = (TASK_ROOT / "tests/private/seed-b.txt").read_bytes().strip()
    score = (TASK_ROOT / "tests/score.py").read_bytes()
    for rel, f in files.items():
        if not rel.startswith("environment/"):
            continue
        if "/novel/" in rel or rel.endswith("/score.py"):
            raise SystemExit(f"refused: {rel} is next quarter's or the counting code")
        data = f.read_bytes()
        if data == score or (len(data) < 4096 and data.strip() == seed_b):
            raise SystemExit(
                f"refused: {rel} holds the counting code or next quarter's seed"
            )


def build_mode(measure: bool) -> str:
    """'anchored' or 'measurement', from tests/private/anchors/; refused when it does not match --measure."""
    adir = TASK_ROOT / "tests/private/anchors"
    anchored = bool(sorted(adir.glob("anchors_*.json")))
    marker = (adir / "MEASURE").exists()
    if anchored == marker:
        raise SystemExit(
            "refused: tests/private/anchors/ must hold the end points or the measurement marker, one of them"
        )
    if marker != measure:
        raise SystemExit(
            "refused: this is a measurement build; package it with --measure"
            if marker
            else "refused: --measure given but end points are staged"
        )
    return "measurement" if marker else "anchored"


def digest(files: dict[str, Path]) -> tuple[str, int]:
    each = {}
    total = 0
    for rel, f in sorted(files.items()):
        data = f.read_bytes()
        total += len(data)
        each[rel] = hashlib.sha256(data).hexdigest()
    return hashlib.sha256(json.dumps(each, sort_keys=True).encode()).hexdigest(), total


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--output", type=Path, default=TASK_ROOT / "experiment" / "bundle")
    ap.add_argument("--measure", action="store_true")
    ap.add_argument("--solve", type=Path)
    a = ap.parse_args()
    if a.solve is not None and not a.measure:
        raise SystemExit("refused: --solve is for a measurement build only")
    sys.path.insert(0, str(TASK_ROOT / "scripts"))
    import shipped_manifest

    want = shipped_manifest.render(shipped_manifest.manifest())
    have = (TASK_ROOT / "tests" / "shipped_app.json").read_text()
    if want != have:
        raise SystemExit(
            "tests/shipped_app.json is out of date: run scripts/shipped_manifest.py"
        )
    files = collect()
    check_copies(files)
    mode = build_mode(a.measure)
    if a.solve is not None:
        if not a.solve.is_file() or a.solve.is_symlink():
            raise SystemExit(f"refused: {a.solve} is not a regular file")
        files["solution/solve.sh"] = a.solve.resolve()
    h, total = digest(files)
    if total > LIMIT:
        by_top: dict[str, int] = {}
        for rel, f in files.items():
            key = "/".join(rel.split("/")[:3])
            by_top[key] = by_top.get(key, 0) + f.stat().st_size
        largest = sorted(by_top.items(), key=lambda kv: -kv[1])[:8]
        print(
            json.dumps({"bytes": total, "limit": LIMIT, "largest": largest}, indent=1)
        )
        raise SystemExit("refused: the bundle is over the upload limit")
    dest = a.output.resolve() / h[:12] / SLUG
    if not dest.exists():
        for rel, f in files.items():
            t = dest / rel
            t.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, t)
    print(
        json.dumps(
            {
                "bundle": str(dest),
                "content_sha256": h,
                "build": mode,
                "files": len(files),
                "bytes": total,
                "limit": LIMIT,
            },
            indent=1,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
