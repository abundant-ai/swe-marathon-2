"""Build a flat bundle from the task checkout and a maintained external release."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
import tomllib
from pathlib import Path

sys.dont_write_bytecode = True

import sync
from external_paths import (
    TASK,
    directory,
    external,
    fresh_directory,
    load_file,
    require_disjoint,
    require_missing,
    save_file,
)

SKIP = {"__pycache__", ".DS_Store", ".pytest_cache", ".ruff_cache"}
EXECUTABLE = {
    "environment/agent/agent",
    "environment/worker/worker-serve",
    "environment/hooks/agent-handover",
    "environment/staging/bin/stagectl",
    "tests/test.sh",
    "tests/starter/agent",
    "tests/app/staging/bin/stagectl",
    "solution/solve.sh",
    "solution/reference/agent",
}
LIMIT = 100 << 20


def wanted(rel: Path) -> bool:
    if SKIP.intersection(rel.parts) or rel.suffix == ".pyc":
        return False
    for root in (Path("environment/staging"), Path("tests/app/staging")):
        if rel.is_relative_to(root):
            parts = rel.relative_to(root).parts
            if parts and (
                parts[0] == "cell"
                or (
                    parts[0] == "bin"
                    and len(parts) > 1
                    and parts != ("bin", "stagectl")
                )
            ):
                return False
    return rel.parts[:3] != ("tests", "private", "gen")


def files(path: Path, prefix: Path, include) -> dict[str, bytes]:
    """Read included ordinary files without following excluded trees or links."""
    content = {}
    with directory(path) as parent:
        for name in sorted(os.listdir(parent)):
            rel = prefix / name
            if not include(rel):
                continue
            mode = os.stat(name, dir_fd=parent, follow_symlinks=False).st_mode
            if stat.S_ISDIR(mode):
                content.update(files(path / name, rel, include))
            elif stat.S_ISREG(mode):
                content[rel.as_posix()] = load_file(path / name)
            else:
                raise ValueError(f"not an ordinary bundle entry: {rel}")
    return content


def public_file(rel: Path) -> bool:
    return rel.parts[:2] not in {("tests", "private"), ("solution", "gold")} and wanted(
        rel
    )


def collect(release: Path) -> dict[str, bytes]:
    content = {name: load_file(TASK / name) for name in ("task.toml", "instruction.md")}
    for top in ("environment", "tests", "solution"):
        content.update(files(TASK / top, Path(top), public_file))
    for name in ("tests/private/cases", "tests/private/fleet", "solution/gold"):
        subtree = files(release / name, Path(name), wanted)
        if not subtree:
            raise ValueError(f"missing release content: {name}")
        content.update(subtree)
    return dict(sorted(content.items()))


def check_sync(content: dict[str, bytes]) -> None:
    """Check the synchronized copies from the captured bundle projection."""

    def local_path(path: Path) -> str:
        return path.relative_to(sync.TASK).as_posix()

    def tree(path: Path) -> dict[str, bytes]:
        prefix = local_path(path) + "/"
        return {
            name.removeprefix(prefix): data
            for name, data in content.items()
            if name.startswith(prefix)
        }

    for src, dst in sync.pairs():
        name = local_path(src)
        if name not in content or content[name] != content.get(local_path(dst)):
            raise ValueError(f"stale grader copy: {local_path(dst)}")
    for src, dst in sync.TREES.items():
        origin = tree(src)
        if not origin or origin != tree(dst):
            raise ValueError(f"stale grader tree: {local_path(dst)}")


def package(release: Path, output: Path) -> dict:
    release, output = external(release), external(output)
    require_disjoint(release, output)
    require_missing(output)
    content = collect(release)
    check_sync(content)
    task_name = tomllib.loads(content["task.toml"].decode())["task"]["name"]
    match = re.fullmatch(r"abundant/([a-z0-9][a-z0-9_-]*)", task_name)
    if match is None:
        raise ValueError("invalid task slug")
    digests = {name: hashlib.sha256(data).hexdigest() for name, data in content.items()}
    bundle_hash = hashlib.sha256(
        json.dumps(digests, sort_keys=True).encode()
    ).hexdigest()
    size = sum(map(len, content.values()))
    if size > LIMIT:
        raise ValueError(f"the bundle is {size} bytes, over {LIMIT}")
    fresh_directory(output)
    bundle = output / bundle_hash[:12] / match[1]
    for name, data in content.items():
        save_file(bundle / name, data, 0o755 if name in EXECUTABLE else 0o644)
    return {
        "bundle": str(bundle),
        "hash": bundle_hash,
        "files": len(content),
        "bytes": size,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(package(args.release, args.output)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
