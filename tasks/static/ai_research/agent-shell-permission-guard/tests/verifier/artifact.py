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
    """Validate a relative symlink and return its normalized in-tree target."""
    if (
        not isinstance(target, str)
        or not target
        or target.startswith("/")
        or "\x00" in target
        or len(target.encode("utf-8")) > 4096
    ):
        raise EvaluationError("Invalid archive link")
    destination = posixpath.normpath(posixpath.join(posixpath.dirname(name), target))
    if destination == ".." or destination.startswith("../"):
        raise EvaluationError("Escaping archive link")
    return destination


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
    if (
        set(manifest)
        != {"schema_version", "status", "archive_sha256", "source_bytes", "entries"}
        or manifest["status"] != "complete"
    ):
        raise EvaluationError("Incomplete source handoff")
    return manifest


def validate_records(manifest: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Validate the entire inventory before creating any filesystem member."""
    entries = manifest["entries"]
    if not isinstance(entries, list) or len(entries) > MAX_ENTRIES:
        raise EvaluationError("Invalid archive inventory")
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


def resolve_internal_path(path: str, records: dict[str, dict[str, Any]]) -> str:
    """Resolve one validated relative path against the idle file inventory."""
    pending = deque(path.split("/"))
    resolved: list[str] = []
    active: set[str] = set()
    while pending:
        component = pending.popleft()
        if isinstance(component, tuple):
            active.remove(component[0])
            continue
        if component in ("", "."):
            continue
        if component == "..":
            if not resolved:
                raise EvaluationError("Indirect escaping source link")
            resolved.pop()
            continue
        current = "/".join([*resolved, component])
        record = records.get(current)
        if record is not None and record["kind"] == "symlink":
            if current in active:
                raise EvaluationError("Cyclic source symlink")
            active.add(current)
            pending.appendleft((current,))
            pending.extendleft(reversed(record["target"].split("/")))
        else:
            resolved.append(component)
    return "/".join(resolved)


def validate_internal_links(records: dict[str, dict[str, Any]]) -> None:
    """Resolve symlink components with an active expansion stack, rejecting cycles.

    A repeated link after a completed expansion is legitimate. Markers therefore
    remove links from the active chain before later path components are resolved.
    There is no additional arbitrary chain-length restriction.
    """
    for path, entry in records.items():
        if entry["kind"] != "symlink":
            continue
        link_destination(path, entry["target"])
        resolve_internal_path(path, records)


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
