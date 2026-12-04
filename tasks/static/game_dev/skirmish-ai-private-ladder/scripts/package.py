"""Stages the private sign-off set and the private AI sources into the task tree, then packages
the flat single-step bundle that is uploaded, printing its content hash.

Usage: python3 -I scripts/package.py RELEASE_DIR CRATES_DIR HOUSE_DIR [--output DIR]

RELEASE_DIR holds gold.json, maps/ and book/ from the private generator and miner. CRATES_DIR
holds the AI crates: vfai and vfb (the shared AI), l1 to l5 (the house levels) and oracle (the
reference AI, with its recorded lines in lines.bin). HOUSE_DIR holds the five house modules
l1.wasm to l5.wasm as built from those crates; their SHA-256 digests must match gold.json. They
are copied into the git-ignored tests/private (maps, positions, values, the house modules and,
in house-src, their sources) and solution/oracle (the reference AI's crates). The bundle is then
built from exactly what Harbor and the two images read: task.toml, instruction.md,
environment/, tests/ and solution/. The README, .gitignore, checks/, scripts/, experiment/,
build output (target/) and caches stay out; a cache directory or a compiled Python file in a
part that ships stops the packaging.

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
SKIP_PARTS = {
    "__pycache__",
    ".pytest_cache",
    ".DS_Store",
    ".git",
    "target",
    ".ruff_cache",
}
EXECUTABLE = {"environment/app/bot/build.sh"}
SHIPPED = ("environment", "tests", "solution")
DEFAULT_OUT = TASK / "experiment" / "dist"
COPY_SKIP = shutil.ignore_patterns("target", "__pycache__", ".DS_Store")


def copy_tree(src: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst, ignore=COPY_SKIP, symlinks=False)


def stage(release: Path, crates: Path, house_dir: Path) -> None:
    gold = json.loads((release / "gold.json").read_text())
    private = TASK / "tests" / "private"
    if private.exists():
        shutil.rmtree(private)
    (private / "maps").mkdir(parents=True)
    (private / "book").mkdir(parents=True)
    shutil.copy2(release / "gold.json", private / "gold.json")
    maps = sorted({g["map"] for g in gold["games"]})
    for m in maps:
        shutil.copy2(release / m, private / m)
    for p in gold["positions"]:
        shutil.copy2(release / p["file"], private / p["file"])
    extra_maps = {p.name for p in (release / "maps").iterdir()} - {
        Path(m).name for m in maps
    }
    extra_book = {p.name for p in (release / "book").iterdir()} - {
        Path(p["file"]).name for p in gold["positions"]
    }
    if extra_maps or extra_book:
        raise SystemExit(
            f"{release} has files gold.json does not name: {sorted(extra_maps | extra_book)[:5]}"
        )
    house = private / "house"
    house.mkdir()
    for level in range(1, 6):
        src = house_dir / f"l{level}.wasm"
        digest = hashlib.sha256(src.read_bytes()).hexdigest()
        if digest != gold["house_sha256"][str(level)]:
            raise SystemExit(f"{src} does not match gold.json")
        shutil.copy2(src, house / f"l{level}.wasm")
    sources = private / "house-src"
    sources.mkdir()
    copy_tree(TASK / "environment" / "app" / "engine", sources / "engine")
    for crate in ["vfai", "vfb"] + [f"l{level}" for level in range(1, 6)]:
        copy_tree(crates / crate, sources / crate)
    oracle = TASK / "solution" / "oracle"
    if oracle.exists():
        shutil.rmtree(oracle)
    oracle.mkdir(parents=True)
    copy_tree(crates / "vfai", oracle / "vfai")
    copy_tree(crates / "vfb", oracle / "vfb")
    copy_tree(crates / "oracle", oracle / "bot")
    if not (oracle / "bot" / "lines.bin").is_file():
        raise SystemExit("the reference crate has no lines.bin")


def refuse_caches() -> None:
    """Stops if a cache directory or compiled Python file sits in a part of the tree that ships."""
    for path in (p for top in SHIPPED for p in (TASK / top).rglob("*")):
        rel = path.relative_to(TASK)
        if (
            path.name in {"__pycache__", ".pytest_cache", ".ruff_cache"}
            or path.suffix == ".pyc"
        ):
            raise SystemExit(f"{rel} is a cache; remove it before packaging")


def collect() -> dict:
    content = {
        "task.toml": (TASK / "task.toml").read_bytes(),
        "instruction.md": (TASK / "instruction.md").read_bytes(),
    }
    for top in SHIPPED:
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
    ap.add_argument("crates", type=Path)
    ap.add_argument("house", type=Path)
    ap.add_argument("--output", type=Path, default=DEFAULT_OUT)
    a = ap.parse_args()
    refuse_caches()
    stage(a.release.resolve(), a.crates.resolve(), a.house.resolve())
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
