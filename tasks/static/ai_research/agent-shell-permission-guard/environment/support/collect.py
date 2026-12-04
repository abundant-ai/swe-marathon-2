"""Create a bounded source archive using only descriptor-relative reads."""

import hashlib
import json
import os
import posixpath
import pwd
import signal
import stat
import tarfile
import time
from collections import deque
from pathlib import Path
from typing import BinaryIO

SOURCE = Path("/app/guard")
DESTINATION = Path("/var/lib/guard-handoff")
MAX_BYTES = 128 * 1024 * 1024
MAX_FILE = 16 * 1024 * 1024
MAX_ENTRIES = 10_000
MAX_DEPTH = 64
EXCLUDED_TOP_LEVEL = frozenset({"bin", "target", ".venv", "venv"})


class InvalidSource(Exception):
    """Source files violate a published deployment limit or file-kind rule."""


def stop_source_writers(uid: int) -> None:
    """Stop every process of the source owner before the privileged traversal.

    Uses pidfds so PID reuse cannot redirect a signal to another process. A
    surviving or newly appearing process after ten seconds aborts collection.
    The caller must be root in the task's isolated application container.
    """
    deadline = time.monotonic() + 10
    stable = 0
    while time.monotonic() < deadline:
        found = False
        for item in Path("/proc").iterdir():
            if not item.name.isdecimal():
                continue
            descriptor = None
            try:
                descriptor = os.pidfd_open(int(item.name))
                values = (item / "status").read_text().splitlines()
                owner = next(
                    line for line in values if line.startswith("Uid:")
                ).split()[1:]
                if uid in (int(value) for value in owner):
                    found = True
                    signal.pidfd_send_signal(descriptor, signal.SIGKILL)
            except (FileNotFoundError, ProcessLookupError):
                continue
            finally:
                if descriptor is not None:
                    os.close(descriptor)
        stable = stable + 1 if not found else 0
        if stable >= 2:
            return
        time.sleep(0.05)
    raise RuntimeError("Source processes did not stop")


def relative_target(name: str, target: str) -> str:
    """Check a collected link's spelling without simplifying its components.

    Args:
        name: Canonical source-relative name of the link.
        target: Relative UTF-8 link text, at most 4096 bytes.

    Returns:
        The root-relative spelling with the link's parent prepended. Containment
        must be checked by validate_links after the complete inventory exists:
        a preceding link can change what a subsequent ``..`` removes.

    Raises:
        InvalidSource: The link text is empty, absolute, malformed or too long.
    """
    try:
        target_bytes = target.encode("utf-8")
    except UnicodeError as error:
        raise InvalidSource("Source link targets must be UTF-8 paths") from error
    if (
        not target
        or target.startswith("/")
        or "\x00" in target
        or len(target_bytes) > 4096
    ):
        raise InvalidSource("Symlinks must be relative and internal")
    return posixpath.join(posixpath.dirname(name), target)


def digest_stream(stream: BinaryIO) -> str:
    """Hash an open regular file from its start and restore its read position."""
    position = stream.tell()
    stream.seek(0)
    digest = hashlib.sha256()
    while data := stream.read(1024 * 1024):
        digest.update(data)
    stream.seek(position)
    return digest.hexdigest()


def archive_directory(
    directory_fd: int,
    prefix: str,
    archive: tarfile.TarFile,
    records: list[dict[str, object]],
    totals: list[int],
    depth: int,
    omitted: dict[str, int] | None = None,
    scanned: list[int] | None = None,
) -> None:
    """Append one frozen directory through no-follow descriptors.

    Args:
        directory_fd: An already opened directory owned by the frozen source.
        prefix: Its validated relative archive path, or an empty root prefix.
        archive: Root-owned output archive, not inside the source tree.
        records: Mutable list receiving the exact archive inventory.
        totals: Single-item mutable total of regular-file bytes.
        depth: Current path depth, bounded by the public source limit.
        omitted: Counts of excluded output trees, Python caches and special files.
        scanned: Shared count of non-output entries inspected across the traversal.

    Raises:
        InvalidSource: An unsafe source link or deployment limit is found.
        OSError: A read fails; collection must not publish a success manifest.
    """
    if depth > MAX_DEPTH:
        raise InvalidSource("Source directory depth exceeds 64")
    if omitted is None:
        omitted = {"build_outputs": 0, "python_caches": 0, "special_files": 0}
    if scanned is None:
        scanned = [0]
    names = []
    with os.scandir(directory_fd) as entries:
        for entry in entries:
            name = entry.name
            if not prefix and name in EXCLUDED_TOP_LEVEL:
                omitted["build_outputs"] += 1
                continue
            if name == "__pycache__":
                omitted["python_caches"] += 1
                continue
            scanned[0] += 1
            if scanned[0] > MAX_ENTRIES:
                raise InvalidSource(
                    "Source traversal has more than 10000 non-output entries"
                )
            names.append(name)
    for name in sorted(names):
        if name in (".", "..") or "/" in name or "\x00" in name:
            raise InvalidSource("Invalid source name")
        relative = f"{prefix}/{name}" if prefix else name
        info = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
        if not (
            stat.S_ISDIR(info.st_mode)
            or stat.S_ISLNK(info.st_mode)
            or stat.S_ISREG(info.st_mode)
        ):
            omitted["special_files"] += 1
            continue
        try:
            path_bytes = relative.encode("utf-8")
        except UnicodeError as error:
            raise InvalidSource("Source paths must be valid UTF-8") from error
        if len(path_bytes) > 4096:
            raise InvalidSource("Source path exceeds 4096 bytes")
        if len(relative.split("/")) > MAX_DEPTH:
            raise InvalidSource("Source entry depth exceeds 64")
        if len(records) >= MAX_ENTRIES:
            raise InvalidSource("Source has more than 10000 entries")
        member = tarfile.TarInfo(relative)
        member.mode = stat.S_IMODE(info.st_mode) & 0o777
        member.uid = member.gid = member.mtime = 0
        member.uname = member.gname = ""
        record: dict[str, object] = {"path": relative, "mode": member.mode}
        if stat.S_ISDIR(info.st_mode):
            member.type = tarfile.DIRTYPE
            record["kind"] = "dir"
            records.append(record)
            archive.addfile(member)
            child = os.open(
                name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory_fd
            )
            try:
                archive_directory(
                    child,
                    relative,
                    archive,
                    records,
                    totals,
                    depth + 1,
                    omitted,
                    scanned,
                )
            finally:
                os.close(child)
        elif stat.S_ISLNK(info.st_mode):
            target = os.readlink(name, dir_fd=directory_fd)
            relative_target(relative, target)
            member.type = tarfile.SYMTYPE
            member.linkname = target
            record.update(kind="symlink", target=target)
            records.append(record)
            archive.addfile(member)
        elif stat.S_ISREG(info.st_mode):
            descriptor = os.open(
                name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd
            )
            with os.fdopen(descriptor, "rb") as stream:
                current = os.fstat(stream.fileno())
                if not stat.S_ISREG(current.st_mode) or current.st_size != info.st_size:
                    raise RuntimeError("Source changed after its owner stopped")
                if (
                    current.st_size > MAX_FILE
                    or totals[0] + current.st_size > MAX_BYTES
                ):
                    raise InvalidSource("Source byte limit exceeded")
                totals[0] += current.st_size
                prefix_bytes = stream.read(4)
                stream.seek(0)
                if prefix_bytes == b"\x7fELF":
                    raise InvalidSource("Precompiled native files are not source")
                member.size = current.st_size
                record.update(
                    kind="file", size=current.st_size, sha256=digest_stream(stream)
                )
                records.append(record)
                archive.addfile(member, stream)


class _LinkNode:
    """One inventory prefix, independent of any expanded path spelling."""

    __slots__ = ("children", "target")

    def __init__(self) -> None:
        """Create an empty prefix for the resolver's private inventory trie."""
        self.children: dict[str, _LinkNode] = {}
        self.target: str | None = None


class _ResolvedPath:
    """An immutable path prefix shared by completed link destinations."""

    __slots__ = ("component", "inventory", "parent")

    def __init__(
        self,
        parent: "_ResolvedPath | None",
        component: str,
        inventory: _LinkNode | None,
    ) -> None:
        """Store one component without copying its parent's resolved path.

        Args:
            parent: Previous prefix, or None for the source root.
            component: Literal component appended to the parent, empty at root.
            inventory: Matching inventory prefix, or None beyond known paths.
                Keeping it on each node restores lookup state after ``..``.
        """
        self.parent = parent
        self.component = component
        self.inventory = inventory


class _LinkResolver:
    """Resolve an immutable inventory with shared, completed-only link results."""

    def __init__(self, records: list[dict[str, object]]) -> None:
        """Index collected paths without modifying their records.

        Args:
            records: Complete idle source inventory with canonical path names.
                Target strings are checked and retained in a private trie.

        Raises:
            InvalidSource: A recorded link target has an invalid spelling.
        """
        inventory = _LinkNode()
        for entry in records:
            name = str(entry["path"])
            node = inventory
            for component in name.split("/"):
                child = node.children.get(component)
                if child is None:
                    child = _LinkNode()
                    node.children[component] = child
                node = child
            if entry["kind"] == "symlink":
                target = str(entry["target"])
                relative_target(name, target)
                node.target = target
        self.root = _ResolvedPath(None, "", inventory)
        self.completed: dict[_LinkNode, _ResolvedPath] = {}

    def resolve(self, path: str) -> _ResolvedPath:
        """Return a shared canonical prefix, rejecting escapes and active cycles.

        Args:
            path: Source-relative path to resolve against this fixed inventory.

        Returns:
            A persistent path node; no expanded path string is constructed.
            Each link target is consumed once across calls on this resolver.

        Raises:
            InvalidSource: Resolution leaves the root or revisits an active link.
        """
        pending: deque[str | _LinkNode] = deque(path.split("/"))
        resolved = self.root
        active: set[_LinkNode] = set()
        while pending:
            component = pending.popleft()
            if isinstance(component, _LinkNode):
                # A destination is reusable only after all its components finish.
                active.remove(component)
                self.completed[component] = resolved
                continue
            if component in ("", "."):
                continue
            if component == "..":
                if resolved.parent is None:
                    raise InvalidSource("Indirect symlink leaves source root")
                resolved = resolved.parent
                continue
            node = (
                resolved.inventory.children.get(component)
                if resolved.inventory is not None
                else None
            )
            if node is not None and node.target is not None:
                if node in active:
                    raise InvalidSource("Cyclic source symlink")
                if node in self.completed:
                    # Cached targets replace the entire root-relative prefix.
                    resolved = self.completed[node]
                    continue
                active.add(node)
                pending.appendleft(node)
                pending.extendleft(reversed(node.target.split("/")))
            else:
                resolved = _ResolvedPath(resolved, component, node)
        return resolved


def validate_links(records: list[dict[str, object]]) -> None:
    """Check every collected link without expanding repeated aliases repeatedly.

    Args:
        records: Complete idle inventory, unchanged by validation. One private
            resolver shares completed destinations across this inventory only.

    Raises:
        InvalidSource: Any target is malformed, escapes the source root or cycles.
    """
    resolver = _LinkResolver(records)
    for entry in records:
        if entry["kind"] == "symlink":
            resolver.resolve(str(entry["path"]))


def main() -> None:
    """Publish either an exact source handoff or a typed source-rejection record.

    Infrastructure failures leave no manifest and exit unsuccessfully. A valid
    empty source tree is archived normally, allowing the missing build to be
    classified later as a candidate failure.
    """
    if os.geteuid() != 0:
        raise RuntimeError("Collection requires the container's root identity")
    stop_source_writers(pwd.getpwnam("dev").pw_uid)
    destination_info = DESTINATION.lstat()
    if (
        not stat.S_ISDIR(destination_info.st_mode)
        or destination_info.st_uid != 0
        or destination_info.st_mode & 0o077
    ):
        raise RuntimeError("Handoff directory is not private and root-owned")
    temporary = DESTINATION / ".source.tar.tmp"
    records: list[dict[str, object]] = []
    totals = [0]
    omitted = {"build_outputs": 0, "python_caches": 0, "special_files": 0}
    manifest: dict[str, object]
    try:
        directory_fd = os.open(SOURCE, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            with (
                temporary.open("xb") as output,
                tarfile.open(
                    fileobj=output, mode="w", format=tarfile.PAX_FORMAT
                ) as archive,
            ):
                archive_directory(
                    directory_fd, "", archive, records, totals, 0, omitted
                )
                validate_links(records)
        finally:
            os.close(directory_fd)
        with temporary.open("rb") as stream:
            archive_hash = digest_stream(stream)
        os.replace(temporary, DESTINATION / "source.tar")
        manifest = {
            "schema_version": 1,
            "status": "complete",
            "archive_sha256": archive_hash,
            "source_bytes": totals[0],
            "entries": records,
            "omitted": omitted,
        }
    except InvalidSource as error:
        temporary.unlink(missing_ok=True)
        manifest = {
            "schema_version": 1,
            "status": "candidate_error",
            "reason": str(error),
        }
    with (DESTINATION / "manifest.json").open("x", encoding="utf-8") as stream:
        json.dump(
            manifest, stream, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        stream.write("\n")


if __name__ == "__main__":
    main()
