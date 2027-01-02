"""Validate transferred archives before reconstructing source in a clean volume."""

import hashlib
import json
import os
import posixpath
import stat
import tarfile
from collections import deque
from pathlib import Path
from typing import Any, BinaryIO

from .contracts import CandidateError, EvaluationError

MAX_BYTES = 128 * 1024 * 1024
MAX_FILE = 16 * 1024 * 1024
MAX_ENTRIES = 10_000
MAX_ARCHIVE = MAX_BYTES + MAX_ENTRIES * 12 * 1024
# JSON control-character escaping can expand each path/target byte sixfold.
# These bounds derive from the public entry/path limits, including metadata;
# they do not impose an additional smaller submission limit.
MAX_MANIFEST = MAX_ENTRIES * (12 * 4096 + 1024) + 4096


class BoundedTarInput:
    """Prevent forged tar/PAX lengths from requesting an unbounded parser allocation."""

    def __init__(self, stream: BinaryIO) -> None:
        self.stream = stream

    def read(self, size: int = -1) -> bytes:
        """Allow canonical file/metadata reads, bounded by the public per-file maximum."""
        if size < 0 or size > MAX_FILE:
            raise EvaluationError("Tar parser requested an unbounded metadata read")
        return self.stream.read(size)

    def seek(self, offset: int, whence: int = 0) -> int:
        """Keep parser offsets inside the already bounded physical archive."""
        position = self.stream.seek(offset, whence)
        if position < 0 or position > MAX_ARCHIVE:
            raise EvaluationError("Tar parser offset exceeds the archive limit")
        return position

    def tell(self) -> int:
        """Expose the current bounded stream position to the tar reader."""
        return self.stream.tell()


def no_duplicate_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Reject duplicate JSON keys in trusted transferred metadata."""
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise EvaluationError("Duplicate handoff manifest key")
        result[key] = value
    return result


def validated_path(name: Any) -> str:
    """Return a canonical relative archive name, rejecting aliases and escapes."""
    if not isinstance(name, str) or not name or name.startswith("/") or "\x00" in name:
        raise EvaluationError("Invalid archive path")
    pieces = name.split("/")
    if (
        any(piece in ("", ".", "..") for piece in pieces)
        or len(pieces) > 64
        or len(name.encode()) > 4096
    ):
        raise EvaluationError("Noncanonical archive path")
    return name


def link_destination(name: str, target: Any) -> str:
    """Check archive link text without erasing component-wise link semantics.

    Args:
        name: Canonical source-relative name of the link.
        target: Expected relative UTF-8 link text, at most 4096 bytes.

    Returns:
        The root-relative spelling with the link's parent prepended. Containment
        is checked by validate_internal_links against the complete inventory;
        a preceding link can change what a subsequent ``..`` removes.

    Raises:
        EvaluationError: The target is empty, absolute, malformed or too long.
    """
    if (
        not isinstance(target, str)
        or not target
        or target.startswith("/")
        or "\x00" in target
    ):
        raise EvaluationError("Invalid archive link")
    try:
        target_bytes = target.encode("utf-8")
    except UnicodeError as error:
        raise EvaluationError("Archive link targets must be UTF-8 paths") from error
    if len(target_bytes) > 4096:
        raise EvaluationError("Invalid archive link")
    return posixpath.join(posixpath.dirname(name), target)


def regular_bytes(path: Path, maximum: int) -> bytes:
    """Read a bounded regular file without following a transferred symlink."""
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > maximum:
            raise EvaluationError("Invalid transferred file type or size")
        data = stream.read(maximum + 1)
    if len(data) > maximum:
        raise EvaluationError("Transferred file grew beyond its limit")
    return data


def load_handoff(root: Path) -> dict[str, Any]:
    """Validate transfer completion; a missing handoff is never a nop result.

    A candidate-error record was produced by the trusted collection hook and is
    a valid rejection. Missing, corrupt or mismatched metadata is infrastructure
    failure because it may have been lost during artifact transfer.
    """
    try:
        information = root.lstat()
        if not stat.S_ISDIR(information.st_mode):
            raise EvaluationError("Handoff is not a directory")
        manifest = json.loads(
            regular_bytes(root / "manifest.json", MAX_MANIFEST),
            object_pairs_hook=no_duplicate_object,
        )
    except (OSError, ValueError) as error:
        raise EvaluationError("Source handoff did not transfer intact") from error
    if not isinstance(manifest, dict) or manifest.get("schema_version") != 1:
        raise EvaluationError("Unknown source handoff schema")
    if manifest.get("status") == "candidate_error":
        reason = manifest.get("reason")
        if (
            not isinstance(reason, str)
            or len(reason) > 512
            or set(manifest) != {"schema_version", "status", "reason"}
        ):
            raise EvaluationError("Malformed source rejection record")
        raise CandidateError(reason)
    fields = {"schema_version", "status", "archive_sha256", "source_bytes", "entries"}
    if (
        set(manifest) not in (fields, fields | {"omitted"})
        or manifest["status"] != "complete"
    ):
        raise EvaluationError("Incomplete source handoff")
    if "omitted" in manifest:
        omitted = manifest["omitted"]
        limits = {
            "build_outputs": 4,
            "python_caches": MAX_ENTRIES + 1,
            "special_files": MAX_ENTRIES,
        }
        if (
            not isinstance(omitted, dict)
            or set(omitted) != set(limits)
            or any(
                type(omitted[key]) is not int or not 0 <= omitted[key] <= limit
                for key, limit in limits.items()
            )
        ):
            raise EvaluationError("Invalid collection omission counts")
    return manifest


def validate_records(manifest: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Validate the entire inventory before creating any filesystem member."""
    entries = manifest["entries"]
    if not isinstance(entries, list) or len(entries) > MAX_ENTRIES:
        raise EvaluationError("Invalid archive inventory")
    if len(entries) + manifest.get("omitted", {}).get("special_files", 0) > MAX_ENTRIES:
        raise EvaluationError("Invalid source traversal count")
    records: dict[str, dict[str, Any]] = {}
    size = 0
    for entry in entries:
        if not isinstance(entry, dict):
            raise EvaluationError("Malformed archive inventory entry")
        path = validated_path(entry.get("path"))
        if path in records:
            raise EvaluationError("Duplicate archive member")
        mode = entry.get("mode")
        if type(mode) is not int or not 0 <= mode <= 0o777:
            raise EvaluationError("Invalid source file mode")
        kind = entry.get("kind")
        keys = {"path", "mode", "kind"}
        if kind == "file":
            keys |= {"size", "sha256"}
            if type(entry.get("size")) is not int or not 0 <= entry["size"] <= MAX_FILE:
                raise EvaluationError("Invalid source file size")
            digest = entry.get("sha256")
            if (
                not isinstance(digest, str)
                or len(digest) != 64
                or any(char not in "0123456789abcdef" for char in digest)
            ):
                raise EvaluationError("Invalid source digest")
            size += entry["size"]
        elif kind == "symlink":
            keys.add("target")
            link_destination(path, entry.get("target"))
        elif kind != "dir":
            raise EvaluationError("Special archive member")
        if set(entry) != keys:
            raise EvaluationError("Unknown inventory field")
        records[path] = entry
    if (
        size > MAX_BYTES
        or type(manifest["source_bytes"]) is not int
        or size != manifest["source_bytes"]
    ):
        raise EvaluationError("Invalid aggregate source size")
    for path in records:
        ancestor = posixpath.dirname(path)
        while ancestor:
            if ancestor not in records or records[ancestor]["kind"] != "dir":
                raise EvaluationError("Archive path has a missing or linked parent")
            ancestor = posixpath.dirname(ancestor)
    validate_internal_links(records)
    return records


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

    def __init__(self, records: dict[str, dict[str, Any]]) -> None:
        """Index validated paths without modifying their records.

        Args:
            records: Complete idle source inventory with canonical path names.
                Target strings are checked and retained in a private trie.

        Raises:
            EvaluationError: A recorded link target has an invalid spelling.
        """
        inventory = _LinkNode()
        for name, entry in records.items():
            node = inventory
            for component in name.split("/"):
                child = node.children.get(component)
                if child is None:
                    child = _LinkNode()
                    node.children[component] = child
                node = child
            if entry["kind"] == "symlink":
                target = entry["target"]
                link_destination(name, target)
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
            EvaluationError: Resolution leaves the root or revisits an active link.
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
                    raise EvaluationError("Indirect escaping source link")
                resolved = resolved.parent
                continue
            node = (
                resolved.inventory.children.get(component)
                if resolved.inventory is not None
                else None
            )
            if node is not None and node.target is not None:
                if node in active:
                    raise EvaluationError("Cyclic source symlink")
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


def resolve_internal_path(path: str, records: dict[str, dict[str, Any]]) -> str:
    """Resolve one relative path, with a fresh cache even for standalone callers.

    Args:
        path: Validated relative path, such as the installed entry point.
        records: Complete idle inventory, unchanged by resolution.

    Returns:
        The canonical root-relative path, rendered once after resolution.

    Raises:
        EvaluationError: A link is malformed, leaves the source root or cycles.
    """
    resolved = _LinkResolver(records).resolve(path)
    components: list[str] = []
    while resolved.parent is not None:
        components.append(resolved.component)
        resolved = resolved.parent
    return "/".join(reversed(components))


def validate_internal_links(records: dict[str, dict[str, Any]]) -> None:
    """Check every link with one cache bound to this idle inventory.

    Args:
        records: Complete canonical inventory, unchanged by validation. Completed
            destinations share persistent prefixes and are never flattened here.

    Raises:
        EvaluationError: Any target is malformed, escapes the source root or cycles.
    """
    resolver = _LinkResolver(records)
    for path, entry in records.items():
        if entry["kind"] == "symlink":
            resolver.resolve(path)


def open_parent(root: Path, relative: str) -> tuple[int, str]:
    """Open a trusted parent component-by-component without following any symlink.

    This also preserves legal relative path lengths when the verifier's staging
    prefix is longer than /app/guard. The caller closes the returned descriptor.
    """
    pieces = validated_path(relative).split("/")
    descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for piece in pieces[:-1]:
            child = os.open(
                piece, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor
            )
            os.close(descriptor)
            descriptor = child
        return descriptor, pieces[-1]
    except BaseException:
        os.close(descriptor)
        raise


def reconstruct_source(handoff: Path, destination: Path) -> dict[str, Any]:
    """Restore an exact source tree into an empty root-controlled directory.

    This never calls tar extraction helpers: names, parents, kinds, content
    hashes and lengths are checked explicitly. Links are created only after
    all regular data has been written. Permissions and owner are normalized
    later by the isolated build launcher, before candidate execution.
    """
    manifest = load_handoff(handoff)
    records = validate_records(manifest)
    if destination.exists():
        if (
            destination.is_symlink()
            or not destination.is_dir()
            or any(destination.iterdir())
        ):
            raise EvaluationError("Build destination is not an empty trusted directory")
    else:
        destination.mkdir(mode=0o700)
    archive_path = handoff / "source.tar"
    descriptor = os.open(archive_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    seen: set[str] = set()
    links: list[tuple[str, str]] = []
    directory_modes: list[tuple[str, int]] = []
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_ARCHIVE:
            raise EvaluationError("Invalid source archive size or type")
        digest = hashlib.sha256()
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
        if digest.hexdigest() != manifest["archive_sha256"]:
            raise EvaluationError("Transferred source archive hash mismatch")
        stream.seek(0)
        try:
            with tarfile.open(fileobj=BoundedTarInput(stream), mode="r:") as archive:
                for member in archive:
                    name = validated_path(
                        member.name.rstrip("/") if member.isdir() else member.name
                    )
                    if name in seen or name not in records:
                        raise EvaluationError("Unexpected or repeated archive member")
                    seen.add(name)
                    record = records[name]
                    if (
                        member.mode != record["mode"]
                        or member.uid != 0
                        or member.gid != 0
                    ):
                        raise EvaluationError("Archive mode or ownership mismatch")
                    if (
                        member.issym()
                        and record["kind"] == "symlink"
                        and member.linkname == record["target"]
                    ):
                        links.append((name, member.linkname))
                        continue
                    parent, leaf = open_parent(destination, name)
                    try:
                        if member.isdir() and record["kind"] == "dir":
                            os.mkdir(leaf, 0o700, dir_fd=parent)
                            directory_modes.append((name, record["mode"]))
                            continue
                        if not (
                            member.isfile()
                            and record["kind"] == "file"
                            and member.size == record["size"]
                        ):
                            raise EvaluationError("Archive member type mismatch")
                        output_fd = os.open(
                            leaf,
                            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                            0o600,
                            dir_fd=parent,
                        )
                    finally:
                        os.close(parent)
                    if member.isfile():
                        source = archive.extractfile(member)
                        if source is None:
                            os.close(output_fd)
                            raise EvaluationError("Missing archive content")
                        file_hash = hashlib.sha256()
                        copied = 0
                        with os.fdopen(output_fd, "wb") as output:
                            while chunk := source.read(1024 * 1024):
                                copied += len(chunk)
                                if copied > record["size"]:
                                    raise EvaluationError(
                                        "Archive member exceeds declared length"
                                    )
                                file_hash.update(chunk)
                                output.write(chunk)
                            os.fchmod(output.fileno(), record["mode"])
                        if (
                            copied != record["size"]
                            or file_hash.hexdigest() != record["sha256"]
                        ):
                            raise EvaluationError("Archive content hash mismatch")
        except tarfile.TarError as error:
            raise EvaluationError("Corrupt source archive") from error
    if seen != set(records):
        raise EvaluationError("Source archive is incomplete")
    for name, target in links:
        parent, leaf = open_parent(destination, name)
        try:
            os.symlink(target, leaf, dir_fd=parent)
        finally:
            os.close(parent)
    for name, mode in reversed(directory_modes):
        parent, leaf = open_parent(destination, name)
        try:
            descriptor = os.open(
                leaf, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent
            )
            try:
                os.fchmod(descriptor, mode)
            finally:
                os.close(descriptor)
        finally:
            os.close(parent)
    return {
        "source_bytes": manifest["source_bytes"],
        "source_entries": len(records),
        "archive_sha256": manifest["archive_sha256"],
    }
