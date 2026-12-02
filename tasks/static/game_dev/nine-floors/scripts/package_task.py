"""Assemble the runtime-only Harbor package from allowlisted files.

The reference game in common/engine is staged three times: sealed into the
development image, as the recorder's input in the test image, and as readable source
in the solution. Nothing from checks/, scripts/, experiment/ or the README is copied.
"""

import argparse
import hashlib
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = "swe-m2_game-development_nine-floors"
SKIP = shutil.ignore_patterns(
    "__pycache__", "*.pyc", ".pytest_cache", ".ruff_cache", ".DS_Store"
)
RUNTIME = {
    "environment": (
        ".dockerignore",
        "Dockerfile",
        "requirements.txt",
        "entrypoint.sh",
        "start-reference",
        "reference-supervisor",
        "fsmaint-links",
        "game.py",
        "docs",
    ),
    "tests": (
        ".dockerignore",
        "Dockerfile",
        "test.sh",
        "verify.py",
        "verifier",
        "harness",
    ),
    "solution": ("solve.sh", "oracle.py"),
}
STAGED = (
    ("common/engine", "environment/sealed"),
    ("common/kit", "environment/kit"),
    ("common/engine", "tests/private/engine"),
    ("common/hidden/build_cases.py", "tests/private/build_cases.py"),
    ("common/hidden/record.py", "tests/private/record.py"),
    ("environment/requirements.txt", "tests/requirements.txt"),
    ("common/engine/refgame", "solution/refgame"),
    ("common/engine/LICENSE", "solution/LICENSE"),
)


def copy(source: Path, target: Path) -> None:
    """Copy a file or a directory tree, leaving caches behind.

    Args:
        source: Existing file or directory.
        target: Destination path.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    if source.is_dir():
        shutil.copytree(source, target, ignore=SKIP)
    else:
        shutil.copy2(source, target)


def digest(folder: Path) -> tuple[int, str]:
    """Hash a package by its sorted relative paths and file contents.

    Args:
        folder: Package directory.

    Returns:
        The file count and the SHA-256 over paths and file hashes.
    """
    total = hashlib.sha256()
    files = sorted(p for p in folder.rglob("*") if p.is_file())
    for path in files:
        total.update(str(path.relative_to(folder)).encode())
        total.update(hashlib.sha256(path.read_bytes()).digest())
    return len(files), total.hexdigest()


def package(destination: Path) -> Path:
    """Stage a runtime-only release without modifying the maintained sources.

    Args:
        destination: Parent directory for the package named after the Harbor task.

    Returns:
        Directory that can be passed directly to Oddish and Harbor.
    """
    target = destination / NAME
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    for name in ("task.toml", "instruction.md"):
        copy(ROOT / name, target / name)
    for folder, entries in RUNTIME.items():
        for entry in entries:
            copy(ROOT / folder / entry, target / folder / entry)
    for source, placed in STAGED:
        copy(ROOT / source, target / placed)
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--destination", type=Path, default=ROOT / "experiment/dist")
    built = package(parser.parse_args().destination)
    count, sha = digest(built)
    print(json.dumps({"package": str(built), "files": count, "sha256": sha}))
