"""Stages the private release set into the task tree and packages the flat single-step bundle
that is uploaded, printing its content hash.

Usage: python3 -I package.py RELEASE_DIR [--output DIR]

RELEASE_DIR holds gold.json and levels/ from the private generator.
They are copied into TASK/tests/private (git-ignored there), then the bundle is built from
exactly what Harbor and the two images read: task.toml, instruction.md, environment/, tests/
(the grader, its Dockerfile, the runner sources and the staged release set) and solution/.
The README, .gitignore, checks/, scripts/, experiment/, build output (target/) and caches
stay out: the bundle is built from that list only, so no development tooling can reach it.

The content hash is the SHA-256 of the sorted JSON map of every file's own SHA-256; the bundle
goes to OUTPUT/flat/<first 12 hex digits>/<task slug>/, so packaging twice from the same tree
gives the same directory. A record of the hash and every file's digest is written beside it.
"""

import argparse
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
SKIP_PARTS = {"__pycache__", ".pytest_cache", ".DS_Store", ".git", "target"}
EXECUTABLE = {"environment/app/host/levelcheck", "environment/app/audit/build.sh"}
DEFAULT_OUT = TASK / "experiment" / "dist"


def stage(release: Path) -> None:
    gold = json.loads((release / "gold.json").read_text())
    dest = TASK / "tests" / "private"
    if dest.exists():
        shutil.rmtree(dest)
    (dest / "levels").mkdir(parents=True)
    shutil.copy2(release / "gold.json", dest / "gold.json")
    for lv in gold["levels"]:
        shutil.copy2(release / lv["file"], dest / lv["file"])
    extra = {p.name for p in (release / "levels").iterdir()} - {
        Path(lv["file"]).name for lv in gold["levels"]
    }
    if extra:
        raise SystemExit(
            f"{release}/levels has files gold.json does not name: {sorted(extra)[:5]}"
        )


def collect() -> dict:
    content = {
        "task.toml": (TASK / "task.toml").read_bytes(),
        "instruction.md": (TASK / "instruction.md").read_bytes(),
    }
    for top in ("environment", "tests", "solution"):
        for path in sorted((TASK / top).rglob("*")):
            rel = path.relative_to(TASK)
            if SKIP_PARTS.intersection(rel.parts) or rel.suffix == ".pyc":
                continue
            if path.is_symlink():
                raise SystemExit(f"{rel} is a link; the bundle holds files only")
            if path.is_file():
                content[rel.as_posix()] = path.read_bytes()
    return dict(sorted(content.items()))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("release", type=Path)
    ap.add_argument("--output", type=Path, default=DEFAULT_OUT)
    a = ap.parse_args()
    stage(a.release.resolve())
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
    record = {
        "task_path": str(staging),
        "content_sha256": digest,
        "files": len(content),
        "bytes": sum(len(d) for d in content.values()),
        "file_sha256": hashes,
    }
    (staging.parent / "bundle.json").write_text(json.dumps(record, indent=1) + "\n")
    print(json.dumps({k: v for k, v in record.items() if k != "file_sha256"}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
