"""The submitted package: reading it once, its limits, and the copy that runs.

Root reads ``/app/learner`` without following links and never imports it. The
limits are pure functions of the snapshot; the adapters read the directory and
write the copy handed to the learner process.
"""

from __future__ import annotations

import io
import lzma
import os
import stat
import tarfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from verifier.contracts import PackageEntry, PackageSnapshot

CACHE_DIRECTORY = "__pycache__"


@dataclass(frozen=True)
class PackageLimits:
    """Published limits on the package.

    Attributes:
        max_total_bytes: Largest sum of file sizes.
        max_compressed_bytes: Largest xz size of the package archive, as
            the published command ``tar -cf - --exclude=__pycache__ -C /app
            learner | xz -9e | wc -c`` prints it.
        compressed_allowance_bytes: How far the grader's own measurement
            may pass ``max_compressed_bytes`` before the package is refused.
            The grader packs the files itself, in sorted order with fixed
            header fields and no directory entries, while the command's
            archive depends on the directory order and the files' times and
            owners. The two sizes are usually within a hundred bytes, the
            grader's the smaller, but the order alone can move the size by
            a couple of hundred bytes either way. With the allowance, a
            package the command measures at the limit is never refused.
        max_entries: Largest number of directory entries inspected; a bound
            on the grader's own work, far above any real package.
        max_path_bytes: Longest path below the package root, a bound that
            keeps the copy made for the learner process inside the system's
            path limit; far above any real package.
    """

    max_total_bytes: int = 150_000
    max_compressed_bytes: int = 32_000
    compressed_allowance_bytes: int = 512
    max_entries: int = 2_000
    max_path_bytes: int = 1_024


def archive_bytes(sources: Mapping[str, bytes]) -> bytes:
    """Pack the package's files into a deterministic tar archive.

    Args:
        sources: File content by POSIX path relative to the package root.

    Returns:
        An uncompressed GNU-format archive with members in sorted path order
        and owner, mode and time fields fixed, so equal packages give equal
        bytes. The GNU format stores a name of any length, where USTAR
        refuses one past 100 bytes.
    """
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=tarfile.GNU_FORMAT) as archive:
        for path in sorted(sources):
            member = tarfile.TarInfo(f"learner/{path}")
            member.size = len(sources[path])
            member.mode = 0o644
            archive.addfile(member, io.BytesIO(sources[path]))
    return buffer.getvalue()


def compressed_size(sources: Mapping[str, bytes]) -> int:
    """Measure the package's size under xz.

    Args:
        sources: File content by relative path.

    Returns:
        Bytes of the xz stream (preset 9, extreme) of :func:`archive_bytes`.
        The published command, ``tar ... | xz -9e | wc -c``, usually prints
        a little more, and at most a few hundred bytes less; see
        ``PackageLimits.compressed_allowance_bytes``.
    """
    return len(
        lzma.compress(
            archive_bytes(sources),
            format=lzma.FORMAT_XZ,
            preset=9 | lzma.PRESET_EXTREME,
        )
    )


def limit_violations(
    snapshot: PackageSnapshot, compressed: int | None, limits: PackageLimits
) -> tuple[str, ...]:
    """List every published limit the package breaks.

    Used by the ``package_limits`` check; performs no I/O.

    Args:
        snapshot: The package as read by :func:`read_package`.
        compressed: xz size from :func:`compressed_size`, or ``None`` when it
            was not measured because the snapshot is incomplete.
        limits: The limits to apply.

    Returns:
        Human-readable violations; empty when the package is acceptable.
    """
    if not snapshot.present:
        return ("learner is missing or is not a directory",)
    problems: list[str] = []
    if len(snapshot.entries) >= limits.max_entries:
        problems.append(f"more than {limits.max_entries - 1} entries")
    for entry in snapshot.entries:
        name = _display(entry.path)
        if len(os.fsencode(entry.path)) > limits.max_path_bytes:
            problems.append(f"{name} is a path longer than {limits.max_path_bytes}")
        if entry.kind == "symlink":
            problems.append(f"{name} is a symbolic link")
        elif entry.kind == "other":
            problems.append(f"{name} is not a regular file")
        elif entry.kind == "file" and not entry.path.endswith(".py"):
            problems.append(f"{name} is not a Python source file")
    if not any(e.path == "__init__.py" and e.kind == "file" for e in snapshot.entries):
        problems.append("__init__.py is missing")
    total = sum(entry.size for entry in snapshot.entries if entry.kind == "file")
    if total > limits.max_total_bytes:
        problems.append(f"{total} bytes in total exceed {limits.max_total_bytes}")
    if compressed is not None and compressed > (
        limits.max_compressed_bytes + limits.compressed_allowance_bytes
    ):
        problems.append(
            f"{compressed} bytes under xz exceed {limits.max_compressed_bytes} "
            f"(measured on the grader's own archive, which is allowed "
            f"{limits.compressed_allowance_bytes} bytes above the limit)"
        )
    if not problems and not snapshot.complete:
        problems.append("the package could not be read completely")
    return tuple(problems)


def _display(path: str, limit: int = 200) -> str:
    """Shorten a path for a violation message.

    Args:
        path: Path relative to the package root.
        limit: Most characters kept.

    Returns:
        The path, or its start and end around an ellipsis when it is longer.
    """
    if len(path) <= limit:
        return path
    return f"{path[: limit // 2]}...{path[-limit // 2 :]}"


def _kind(mode: int) -> str:
    """Name the entry kind for an ``lstat`` mode.

    Args:
        mode: ``st_mode`` of the entry.

    Returns:
        ``file``, ``directory``, ``symlink`` or ``other``.
    """
    if stat.S_ISREG(mode):
        return "file"
    if stat.S_ISDIR(mode):
        return "directory"
    if stat.S_ISLNK(mode):
        return "symlink"
    return "other"


def _read_regular(path: Path, limit: int) -> bytes | None:
    """Read a regular file without following a link or blocking on a pipe.

    Args:
        path: File to read.
        limit: Most bytes accepted.

    Returns:
        The content, or ``None`` when the path is not a regular file, is
        longer than ``limit``, or cannot be read.
    """
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            return None
        chunks: list[bytes] = []
        remaining = limit + 1
        while remaining > 0:
            chunk = os.read(descriptor, min(remaining, 1 << 20))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        content = b"".join(chunks)
        return content if len(content) <= limit else None
    except OSError:
        return None
    finally:
        os.close(descriptor)


def read_package(root: Path, limits: PackageLimits) -> PackageSnapshot:
    """Read the submitted package once, following no links.

    Called by the ``package_limits`` check as root. Directories named
    ``__pycache__`` are skipped: interpreters create them on import, they are
    never copied to the learner process, and so they carry nothing into a run.

    Args:
        root: The package directory, ``<app>/learner``.
        limits: Bounds the number of entries listed and the bytes read.

    Returns:
        The snapshot. File contents are kept only while the total stays
        inside ``limits.max_total_bytes``; past it ``complete`` is false.
    """
    try:
        if not stat.S_ISDIR(os.lstat(root).st_mode):
            return PackageSnapshot(False, (), {}, False)
    except OSError:
        return PackageSnapshot(False, (), {}, False)
    entries: list[PackageEntry] = []
    ignored: list[str] = []
    pending = [""]
    while pending and len(entries) < limits.max_entries:
        relative = pending.pop()
        try:
            children = sorted(os.scandir(root / relative), key=lambda e: e.name)
        except OSError:
            entries.append(PackageEntry(relative, "other", 0))
            continue
        for child in children:
            path = f"{relative}/{child.name}" if relative else child.name
            try:
                status = child.stat(follow_symlinks=False)
            except OSError:
                entries.append(PackageEntry(path, "other", 0))
                continue
            kind = _kind(status.st_mode)
            if kind == "directory" and child.name == CACHE_DIRECTORY:
                ignored.append(path)
                continue
            entries.append(
                PackageEntry(path, kind, status.st_size if kind == "file" else 0)
            )
            if kind == "directory":
                pending.append(path)
            if len(entries) >= limits.max_entries:
                break
    entries.sort(key=lambda entry: entry.path)
    sources: dict[str, bytes] = {}
    budget = limits.max_total_bytes
    complete = len(entries) < limits.max_entries
    for entry in entries:
        if not complete:
            break
        if entry.kind != "file" or not entry.path.endswith(".py"):
            continue
        content = _read_regular(root / entry.path, budget)
        if content is None:
            complete = False
            break
        sources[entry.path] = content
        budget -= len(content)
    return PackageSnapshot(
        True, tuple(entries), sources if complete else {}, complete, tuple(ignored)
    )


def stage_package(sources: Mapping[str, bytes], destination: Path) -> Path:
    """Write the copy of the package that the learner process imports.

    Called as root after the limits pass. The copy is owned by the caller,
    readable by everyone and writable by nobody, and holds exactly the bytes
    that were measured.

    Args:
        sources: File content by relative path, from the snapshot.
        destination: Directory to create; it must not exist. Its parent is
            what goes on the learner process's import path.

    Returns:
        ``destination``.

    Raises:
        OSError: The copy cannot be written.
    """
    destination.mkdir(mode=0o755)
    for path in sorted(sources):
        target = destination / path
        for parent in reversed(_missing_parents(target, destination)):
            parent.mkdir(mode=0o755)
        descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o444)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(sources[path])
        os.chmod(target, 0o444)
    return destination


def _missing_parents(target: Path, stop: Path) -> Sequence[Path]:
    """List the directories between a file and the package root that do not exist.

    Args:
        target: File about to be written.
        stop: The package root, which exists.

    Returns:
        Missing directories from the deepest to the shallowest.
    """
    missing: list[Path] = []
    parent = target.parent
    while parent != stop and not parent.exists():
        missing.append(parent)
        parent = parent.parent
    return missing
