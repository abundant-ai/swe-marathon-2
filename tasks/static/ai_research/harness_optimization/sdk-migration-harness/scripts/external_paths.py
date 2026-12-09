"""No-follow paths for offline release and author outputs."""

import os
import stat
from contextlib import contextmanager
from pathlib import Path

TASK = Path(__file__).absolute().parent.parent
CHECKOUT = next((p for p in TASK.parents if (p / ".git").exists()), TASK)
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


def directory_ancestors(path: Path) -> set[tuple[int, int]]:
    result = set()
    for part in (path, *path.parents):
        try:
            result.add(identity(part))
        except FileNotFoundError:
            continue
    return result


def require_disjoint(left: Path, right: Path) -> None:
    """Reject overlap even when the host filesystem accepts path aliases."""
    left_id = identity(left)
    try:
        right_id = identity(right)
    except FileNotFoundError:
        right_id = None
    if left_id in directory_ancestors(right) or right_id in directory_ancestors(left):
        raise ValueError("paths must be disjoint")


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


def external(path: Path) -> Path:
    candidate = absolute(path)
    require_disjoint(CHECKOUT, candidate)
    return candidate


def external_file(path: Path) -> Path:
    candidate = absolute(path)
    if identity(CHECKOUT) in directory_ancestors(candidate.parent):
        raise ValueError("file must be outside the checkout")
    return candidate


def fresh_directory(path: Path) -> None:
    with directory(path.parent) as parent:
        os.mkdir(path.name, mode=0o700, dir_fd=parent)


def require_missing(path: Path) -> None:
    with directory(path.parent) as parent:
        try:
            os.stat(path.name, dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            return
    raise FileExistsError(path)
