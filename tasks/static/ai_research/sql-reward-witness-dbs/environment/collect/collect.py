"""Record regular files and remove unsupported entries before copying the program.

The stop scan runs first. Only regular files count toward the file and byte
limits. A link, FIFO, socket, device or over-budget file is removed and its
path recorded. An incomplete read aborts collection before publication.
"""

import hashlib
import json
import os
import pwd
import signal
import stat
import sys

FOLDER = "/app/witness"
OUT = "/var/lib/witness-collect/out"
USER = "dev"
MAX_FILES = 10000
MAX_BYTES = 200 * 1024 * 1024
STOP_PASSES = 50
DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
Branch = tuple[tuple[str, os.stat_result], ...]


def stop_user(name: str) -> None:
    """Request a stop for each observed process before reading the folder.

    Args:
        name: Local account that owns the working files.

    Raises:
        KeyError: The configured account is absent.
        OSError: A process scan or stop failed for reasons other than exit.
        RuntimeError: Every pass found another process to stop.
    """
    uid = pwd.getpwnam(name).pw_uid
    stopped = set()
    for _ in range(STOP_PASSES):
        fresh = 0
        for pid in os.listdir("/proc"):
            if not pid.isdigit() or pid in stopped:
                continue
            try:
                with open("/proc/%s/status" % pid) as h:
                    if "\nUid:\t%d\t" % uid not in h.read():
                        continue
                os.kill(int(pid), signal.SIGSTOP)
            except (FileNotFoundError, ProcessLookupError):
                continue
            stopped.add(pid)
            fresh += 1
        if not fresh:
            return
    raise RuntimeError("process scan did not settle")


def _hash(parent: int, name: str, expected: os.stat_result) -> str:
    """Read a regular file without following links or blocking on a FIFO.

    Args:
        parent: Open descriptor for the directory being scanned.
        name: Single entry name returned by listdir.
        expected: Its original metadata, already within the byte limit.

    Returns:
        The SHA-256 hex digest of all expected bytes.

    Raises:
        OSError: Opening, reading or closing failed, or the file changed.
    """
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    fd = os.open(name, flags, dir_fd=parent)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or not os.path.samestat(st, expected):
            raise OSError("file identity changed during collection")
        if st.st_size != expected.st_size:
            raise OSError("file size changed during collection")
        h = hashlib.sha256()
        size = 0
        while True:
            chunk = os.read(fd, 1 << 20)
            if not chunk:
                break
            size += len(chunk)
            if size > st.st_size:
                raise OSError("file grew during collection")
            h.update(chunk)
        if size != st.st_size or os.fstat(fd).st_mtime_ns != expected.st_mtime_ns:
            raise OSError("incomplete or changed file during collection")
        return h.hexdigest()
    finally:
        os.close(fd)


def _open_branch(anchor: int, branch: Branch) -> int:
    """Reopen a queued directory one verified component at a time.

    Args:
        anchor: Borrowed descriptor for the fixed program folder.
        branch: Names and identities recorded while scanning the parents.

    Returns:
        A directory descriptor owned by the caller. Each step releases its
        predecessor so the number of open descriptors is independent of depth.

    Raises:
        OSError: A component changed, became a link or could not be opened.
    """
    fd = os.dup(anchor)
    try:
        for name, expected in branch:
            parent = fd
            fd = os.open(name, DIRECTORY_FLAGS, dir_fd=parent)
            os.close(parent)
            if not os.path.samestat(os.fstat(fd), expected):
                raise OSError("directory identity changed during collection")
        return fd
    except BaseException:
        os.close(fd)
        raise


def _inventory(anchor: int) -> tuple[dict[str, dict[str, int | str]], list[str]]:
    """Collect regular files and record violations under one open root.

    Args:
        anchor: Borrowed program root. All descendant I/O uses single names
            relative to verified open directories.

    Returns:
        The regular-file metadata and any refusal reasons.

    Raises:
        OSError: Scanning, hashing, entry removal or revalidation failed.
    """
    files, removed = {}, []
    count = total = 0
    pending: list[Branch] = [()]
    while pending and count <= MAX_FILES and len(removed) < MAX_FILES:
        branch = pending.pop()
        parent = _open_branch(anchor, branch)
        try:
            prefix = "".join(name + "/" for name, _ in branch)
            for name in os.listdir(parent):
                entry = os.lstat(name, dir_fd=parent)
                if stat.S_ISDIR(entry.st_mode):
                    pending.append((*branch, (name, entry)))
                    continue
                rel = prefix + name
                if stat.S_ISREG(entry.st_mode):
                    count += 1
                    if count > MAX_FILES:
                        removed.append("more than %d files" % MAX_FILES)
                        break
                    if entry.st_size <= MAX_BYTES - total:
                        digest = _hash(parent, name, entry)
                        files[rel] = {"size": entry.st_size, "sha256": digest}
                        total += entry.st_size
                        continue
                current = os.lstat(name, dir_fd=parent)
                if (
                    not os.path.samestat(current, entry)
                    or current.st_size != entry.st_size
                ):
                    raise OSError("entry changed before removal")
                os.unlink(name, dir_fd=parent)
                removed.append(rel)
                if len(removed) == MAX_FILES:
                    break
        finally:
            os.close(parent)
        if branch:
            # Reject a moved directory even though its open descriptor was safe.
            os.close(_open_branch(anchor, branch))
    return files, removed


def main() -> int:
    """Publish a fresh inventory only after completing the file checks.

    Returns:
        Zero after replacing the manifest, including a recorded refusal.

    Raises:
        KeyError: The working account is absent.
        RuntimeError: The process scan did not settle.
        OSError: An input, removal or publication operation failed. The
            staging file stays outside the directory copied with the program.
    """
    manifest = os.path.join(OUT, "manifest.json")
    try:
        os.unlink(manifest)
    except FileNotFoundError:
        pass
    stop_user(USER)
    anchor = os.open(FOLDER, DIRECTORY_FLAGS)
    try:
        files, removed = _inventory(anchor)
        if not os.path.samestat(os.fstat(anchor), os.lstat(FOLDER)):
            raise OSError("program directory changed during collection")
    finally:
        os.close(anchor)
    os.makedirs(OUT, mode=0o755, exist_ok=True)
    staged = os.path.join(os.path.dirname(OUT), "manifest.tmp")
    with open(staged, "w", encoding="utf-8") as h:
        json.dump({"files": files, "removed": removed}, h, indent=1, sort_keys=True)
        h.flush()
        os.fsync(h.fileno())
    os.replace(staged, manifest)
    return 0


if __name__ == "__main__":
    sys.exit(main())
