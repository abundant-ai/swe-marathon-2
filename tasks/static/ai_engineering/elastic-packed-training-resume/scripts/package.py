"""Stage two exact runtime contexts and a bound private workload in a fresh external directory."""

import argparse
import hashlib
import json
import os
import stat
from contextlib import ExitStack, contextmanager
from pathlib import Path

SUITE_SHA256 = "1551be18d8c8fa57d485291d35c4a6aead6e38d933b912a541b6894296363468"
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
IGNORED = {"__pycache__", ".ruff_cache", ".DS_Store", "private"}


def lexical(path: Path) -> Path:
    """Keep symlink components visible to openat and reject ambiguous parent traversal."""
    if ".." in path.parts:
        raise ValueError("parent traversal in package path")
    return path.absolute()


def keep(stack: ExitStack, fd: int) -> int:
    """Register one verified open directory descriptor for deterministic cleanup."""
    stack.callback(os.close, fd)
    return fd


def forbid_checkout(fd: int) -> None:
    """Treat worktree .git files and full checkout .git directories equivalently."""
    try:
        os.stat(".git", dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return
    raise ValueError(
        "private package inputs and destinations must be outside a checkout"
    )


@contextmanager
def directory(path: Path, *, external: bool = False):
    """Open every existing component without following links."""
    path = lexical(path)
    with ExitStack() as stack:
        fd = keep(stack, os.open(path.anchor, DIR_FLAGS))
        if external:
            forbid_checkout(fd)
        for part in path.parts[1:]:
            fd = keep(stack, os.open(part, DIR_FLAGS, dir_fd=fd))
            if external:
                forbid_checkout(fd)
        yield fd


def file_bytes(fd: int, name: str) -> tuple[int, bytes]:
    """Read one stable ordinary file using a directory descriptor."""
    child = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    with os.fdopen(child, "rb") as f:
        a = os.fstat(f.fileno())
        if not stat.S_ISREG(a.st_mode):
            raise ValueError("regular file required: " + name)
        contents = f.read()
        b = os.fstat(f.fileno())
        if (
            a.st_size != len(contents)
            or a.st_mtime_ns != b.st_mtime_ns
            or a.st_ctime_ns != b.st_ctime_ns
            or not os.path.samestat(a, os.stat(name, dir_fd=fd, follow_symlinks=False))
        ):
            raise ValueError("file changed during package snapshot: " + name)
        return (stat.S_IMODE(a.st_mode), contents)


def subtree(parent: int, name: str, key: str, dirs: dict, files: dict) -> None:
    """Collect runtime bytes and directory modes before creating any output."""
    fd = os.open(name, DIR_FLAGS, dir_fd=parent)
    try:
        initial = os.fstat(fd)
        dirs[key] = stat.S_IMODE(initial.st_mode)
        for item in sorted(os.listdir(fd)):
            info = os.stat(item, dir_fd=fd, follow_symlinks=False)
            if stat.S_ISLNK(info.st_mode):
                raise ValueError("source contains a symlink: " + key + "/" + item)
            if item in IGNORED or item.endswith(".pyc"):
                continue
            rel = key + "/" + item
            if stat.S_ISDIR(info.st_mode):
                subtree(fd, item, rel, dirs, files)
            else:
                files[rel] = file_bytes(fd, item)
        if os.fstat(fd).st_ctime_ns != initial.st_ctime_ns or not os.path.samestat(
            initial, os.stat(name, dir_fd=parent, follow_symlinks=False)
        ):
            raise ValueError("source directory changed during packaging")
    finally:
        os.close(fd)


def validate(files: dict) -> None:
    """Require shared runtime modules, wheel inputs, and the dependency build stage to agree."""
    for name in ("install_wheels.py", "wheel-sources.json"):
        if files["environment/" + name] != files["tests/" + name]:
            raise ValueError("dependency input drift")
    stages = [
        files[sub + "/Dockerfile"][1].split(b"FROM packed-runtime AS ", 1)
        for sub in ("environment", "tests")
    ]
    if any(len(parts) != 2 for parts in stages) or stages[0][0] != stages[1][0]:
        raise ValueError("dependency stage drift")

    def product(sub):
        prefix = sub + "/packedlm/"
        return {
            k.removeprefix(prefix): v for k, v in files.items() if k.startswith(prefix)
        }

    if not product("environment") or product("environment") != product("tests"):
        raise ValueError("runtime mirror drift")


@contextmanager
def fresh_output(path: Path):
    """Inspect all existing ancestors and the final name before creating the first directory."""
    path = lexical(path)
    if not path.name:
        raise ValueError("fresh output directory required")
    with ExitStack() as stack:
        fd = keep(stack, os.open(path.anchor, DIR_FLAGS))
        forbid_checkout(fd)
        create = []
        for i, part in enumerate(path.parts[1:-1], 1):
            try:
                child = os.open(part, DIR_FLAGS, dir_fd=fd)
            except FileNotFoundError:
                create = list(path.parts[i:-1])
                break
            fd = keep(stack, child)
            forbid_checkout(fd)
        if not create:
            try:
                os.stat(path.name, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                raise FileExistsError("existing package output: " + str(path))
        # Every missing component, including the final name, is exclusive. An intervening
        # creator or namespace change cannot redirect a write through a replacement link.
        for part in [*create, path.name]:
            os.mkdir(part, mode=0o700, dir_fd=fd)
            fd = keep(stack, os.open(part, DIR_FLAGS, dir_fd=fd))
            forbid_checkout(fd)
        yield fd


def package(task: Path, suite: Path, out: Path) -> dict:
    """Return an exact-file receipt only after successful, external, descriptor-rooted copying."""
    task, suite, out = map(lexical, (task, suite, out))
    if (
        task == suite
        or task in suite.parents
        or suite in task.parents
        or task == out
        or task in out.parents
        or out in task.parents
        or suite == out
        or out in suite.parents
        or suite in out.parents
    ):
        raise ValueError("overlapping source, suite or output")
    dirs = {}
    files = {}
    with directory(task) as task_fd:
        for name in ("instruction.md", "task.toml"):
            files[name] = file_bytes(task_fd, name)
        for name in ("environment", "tests", "solution"):
            subtree(task_fd, name, name, dirs, files)
    with directory(suite.parent, external=True) as parent:
        payload = file_bytes(parent, suite.name)
    if hashlib.sha256(payload[1]).hexdigest() != SUITE_SHA256:
        raise ValueError("private workload mismatch")
    validate(files)
    dirs["tests/private"] = 0o700
    files["tests/private/suite.json"] = payload
    bindings = {}
    with fresh_output(out) as root, ExitStack() as stack:
        opened = {".": root}
        for key in sorted(dirs, key=lambda k: (k.count("/"), k)):
            rel = Path(key)
            fd = opened[str(rel.parent)]
            os.mkdir(rel.name, mode=0o700, dir_fd=fd)
            opened[key] = keep(stack, os.open(rel.name, DIR_FLAGS, dir_fd=fd))
        for key, (mode, data) in sorted(files.items()):
            rel = Path(key)
            fd = opened[str(rel.parent)]
            child = os.open(
                rel.name,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o600,
                dir_fd=fd,
            )
            with os.fdopen(child, "wb") as f:
                f.write(data)
                os.fchmod(f.fileno(), mode)
            if file_bytes(fd, rel.name) != (mode, data):
                raise OSError("copied file differs: " + key)
            bindings[key] = [hashlib.sha256(data).hexdigest(), mode]
        for key, mode in dirs.items():
            os.fchmod(opened[key], mode)
        with directory(out, external=True) as visible:
            if not os.path.samestat(os.fstat(root), os.fstat(visible)):
                raise RuntimeError("output namespace changed during packaging")
    digest = hashlib.sha256(
        json.dumps(bindings, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return {
        "bundle": str(out),
        "files": len(bindings),
        "sha256_content_modes": digest,
        "bindings": bindings,
        "directory_modes": dirs,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("suite", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    print(
        json.dumps(package(Path(__file__).absolute().parents[1], args.suite, args.out))
    )


if __name__ == "__main__":
    main()
