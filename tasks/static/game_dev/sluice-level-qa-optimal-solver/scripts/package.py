"""Build a flat upload bundle from external private inputs and public task source.

Usage: python3 -I package.py RELEASE_DIR --output OUTPUT_DIR

The verified release set enters only OUTPUT_DIR/flat/<digest>/<slug>/tests/private.
The task checkout is read-only. An existing bundle is verified before reuse.
"""

import argparse
import hashlib
import json
import os
import re
import stat
import tomllib
from contextlib import contextmanager
from pathlib import Path, PurePosixPath

TASK = Path(__file__).absolute().parent.parent
SKIP_PARTS = {"__pycache__", ".pytest_cache", ".DS_Store", ".git", "target"}
EXECUTABLE = {"environment/app/audit/build.sh"}
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def absolute(path: Path) -> Path:
    if ".." in path.parts:
        raise ValueError(f"parent traversal is forbidden: {path}")
    return path.absolute()


@contextmanager
def directory(path: Path, *, create: bool = False):
    """Traverse an absolute path with no-follow descriptors."""
    fd = os.open(path.anchor, DIR_FLAGS)
    try:
        for part in path.parts[1:]:
            if create:
                try:
                    os.mkdir(part, dir_fd=fd)
                except FileExistsError:
                    pass
            child = os.open(part, DIR_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def identity(path: Path):
    with directory(path) as fd:
        info = os.fstat(fd)
        return info.st_dev, info.st_ino


def require_disjoint(left: Path, right: Path) -> None:
    """Reject overlap even when the host filesystem accepts path aliases."""

    def ancestors(path):
        result = set()
        for part in (path, *path.parents):
            try:
                result.add(identity(part))
            except FileNotFoundError:
                continue
        return result

    left_id = identity(left)
    try:
        right_id = identity(right)
    except FileNotFoundError:
        right_id = None
    if left_id in ancestors(right) or right_id in ancestors(left):
        raise ValueError("task, private release, and output must be disjoint")


def load_file(path: Path) -> bytes:
    with directory(path.parent) as parent:
        fd = os.open(
            path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent
        )
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError(f"not a regular file: {path}")
            return stream.read()


def save_file(path: Path, data: bytes, mode: int = 0o644) -> None:
    with directory(path.parent, create=True) as parent:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        fd = os.open(path.name, flags, mode, dir_fd=parent)
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            os.fchmod(stream.fileno(), mode)


def collect() -> dict[str, bytes]:
    content = {name: load_file(TASK / name) for name in ("task.toml", "instruction.md")}
    for top in ("environment", "tests", "solution"):
        root = TASK / top
        with directory(root):
            for path in sorted(root.rglob("*")):
                rel = path.relative_to(TASK)
                if rel.parts[:2] == ("tests", "private"):
                    continue
                if SKIP_PARTS.intersection(rel.parts) or rel.suffix == ".pyc":
                    continue
                mode = path.lstat().st_mode
                if stat.S_ISDIR(mode):
                    continue
                if not stat.S_ISREG(mode):
                    raise ValueError(f"not an ordinary bundle entry: {rel}")
                content[rel.as_posix()] = load_file(path)
    return dict(sorted(content.items()))


def collect_release(release: Path) -> dict[str, bytes]:
    gold = load_file(release / "gold.json")
    content = {"tests/private/gold.json": gold}
    names = set()
    for level in json.loads(gold)["levels"]:
        name = level["file"]
        path = PurePosixPath(name)
        if (
            len(path.parts) != 2
            or path.parts[0] != "levels"
            or path.as_posix() != name
            or path.suffix != ".lvl"
            or name in names
        ):
            raise ValueError(f"invalid or duplicate level path: {name!r}")
        names.add(name)
        content[f"tests/private/{name}"] = load_file(release / name)
    with directory(release / "levels") as folder:
        actual = {f"levels/{name}" for name in os.listdir(folder)}
    if actual != names or not names:
        raise ValueError("release levels differ from the nonempty gold manifest")
    return content


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def file_mode(name: str) -> int:
    return 0o755 if name.endswith(".sh") or name in EXECUTABLE else 0o644


def verify_existing(staging: Path, record_path: Path, record: dict) -> None:
    with directory(staging):
        if json.loads(load_file(record_path)) != record:
            raise ValueError("existing bundle receipt differs")
        seen = set()
        for path in staging.rglob("*"):
            mode = path.lstat().st_mode
            if stat.S_ISDIR(mode):
                continue
            name = path.relative_to(staging).as_posix()
            if (
                not stat.S_ISREG(mode)
                or name not in record["file_sha256"]
                or sha(load_file(path)) != record["file_sha256"][name]
                or stat.S_IMODE(mode) != record["file_mode"][name]
            ):
                raise ValueError(f"existing bundle entry differs: {name}")
            seen.add(name)
        if seen != set(record["file_sha256"]):
            raise ValueError("existing bundle files are missing")


def package(release: Path, output: Path) -> dict:
    release, output = absolute(release), absolute(output)
    for left, right in ((TASK, release), (TASK, output), (release, output)):
        require_disjoint(left, right)
    content = collect() | collect_release(release)
    task_name = tomllib.loads(content["task.toml"].decode())["task"]["name"]
    match = re.fullmatch(r"abundant/([a-z0-9][a-z0-9_-]*)", task_name)
    if match is None:
        raise ValueError("invalid task slug")
    hashes = {name: sha(data) for name, data in content.items()}
    digest = sha(json.dumps(hashes, sort_keys=True).encode())
    staging = output / "flat" / digest[:12] / match[1]
    record_path = staging.parent / "bundle.json"
    results = {
        "task_path": str(staging),
        "content_sha256": digest,
        "files": len(content),
        "bytes": sum(map(len, content.values())),
        "file_sha256": hashes,
        "file_mode": {name: file_mode(name) for name in content},
    }
    with directory(staging.parent, create=True) as parent:
        try:
            os.mkdir(staging.name, dir_fd=parent)
        except FileExistsError:
            verify_existing(staging, record_path, results)
            return results
    for name, data in content.items():
        save_file(staging / name, data, results["file_mode"][name])
    save_file(record_path, (json.dumps(results, indent=1) + "\n").encode())
    return results


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("release", type=Path)
    ap.add_argument("--output", type=Path, required=True)
    args = ap.parse_args()
    record = package(args.release, args.output)
    print(
        json.dumps(
            {k: v for k, v in record.items() if k not in {"file_sha256", "file_mode"}},
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
