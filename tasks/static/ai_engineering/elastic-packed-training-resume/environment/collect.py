"""Freeze the submitted Python modules and bind them to a privileged transfer receipt."""

import base64
import errno
import hashlib
import json
import os
import pwd
import signal
import stat
import subprocess
import time
from pathlib import Path

PROC = Path("/proc")
PYTHON = "/usr/local/bin/python3"
CLEANUP_SECONDS = 5.0


def _status(directory):
    try:
        data = (directory / "status").read_bytes()
    except (FileNotFoundError, ProcessLookupError):
        return None
    fields = {}
    for line in data.splitlines():
        key, _, value = line.partition(b":")
        if key in (b"Uid", b"Threads", b"State"):
            fields[key] = value.split()
    uids = fields.get(b"Uid", ())
    threads = fields.get(b"Threads", ())
    state = fields.get(b"State", ())
    if (
        not state
        or len(uids) != 4
        or len(threads) != 1
        or not all(v.isdigit() for v in (*uids, *threads))
    ):
        raise RuntimeError("invalid process or thread credentials in procfs")
    return tuple(map(int, uids)), int(threads[0]), state[0]


def _before(deadline):
    if deadline is not None and time.monotonic() >= deadline:
        raise TimeoutError("the process cleanup deadline expired")


def _owns_group(pid, uid, deadline):
    directory = PROC / str(pid)
    leader = _status(directory)
    if leader is None:
        return False
    if uid in leader[0]:
        return True
    if leader[1] == 1 and leader[2] not in (b"Z", b"X", b"x"):
        return False
    # Thread credentials can differ. A dead leader with an unavailable task directory
    # still has credentials; if those do not settle ownership we cannot certify the lane.
    covered = 0
    try:
        tids = os.listdir(directory / "task")
    except (FileNotFoundError, ProcessLookupError):
        tids = []
    for tid in tids:
        _before(deadline)
        if not tid.isdigit():
            raise RuntimeError("unexpected entry in a thread directory")
        status = _status(directory / "task" / tid)
        if status is not None:
            if uid in status[0]:
                return True
            covered += 1
    if covered < leader[1]:
        current = _status(directory)
        if current is not None:
            if uid in current[0]:
                return True
            if current[1] > covered:
                raise RuntimeError("cannot certify the credentials of all live threads")
    return False


def groups(uid, deadline=None):
    found = []
    for name in os.listdir(PROC):
        _before(deadline)
        if name.isdigit() and _owns_group(int(name), uid, deadline):
            found.append(int(name))
    _before(deadline)
    return found


def _end_group(pid, uid, deadline):
    try:
        fd = os.pidfd_open(pid)
    except ProcessLookupError:
        return
    try:
        if _owns_group(pid, uid, deadline):
            try:
                signal.pidfd_send_signal(fd, signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                os.waitid(os.P_PIDFD, fd, os.WEXITED | os.WNOHANG)
            except (ChildProcessError, ProcessLookupError):
                pass
    finally:
        os.close(fd)


def check_proc_visibility() -> None:
    """Require a normal unfiltered procfs and a visible trusted collector in its PID namespace."""
    mounts = []
    for line in (PROC / "self/mountinfo").read_text().splitlines():
        location, separator, filesystem = line.partition(" - ")
        fields = location.split()
        if len(fields) >= 6 and fields[4] == "/proc" and separator:
            mounts.append((fields, filesystem.split()))
    if (
        len(mounts) != 1
        or len(mounts[0][1]) != 3
        or mounts[0][1][0] != "proc"
        or mounts[0][0][3] != "/"
    ):
        raise RuntimeError("cannot verify process filesystem")
    options = set(mounts[0][0][5].split(",")) | set(mounts[0][1][2].split(","))
    if any(
        option.startswith("hidepid=") and option not in {"hidepid=0", "hidepid=off"}
        for option in options
    ):
        raise RuntimeError("filtered process credentials")
    own = _status(PROC / str(os.getpid()))
    if (
        own is None
        or own[0][1] != os.geteuid()
        or str(os.getpid()) not in os.listdir(PROC)
    ):
        raise RuntimeError("trusted collector missing from process inventory")


def quiesce(uid: int) -> None:
    """Require two empty inventories. Both an unreadable boundary and a survivor are errors."""
    if uid <= 0 or uid == os.geteuid():
        raise RuntimeError("cleanup requires a dedicated unprivileged UID")
    check_proc_visibility()
    deadline = time.monotonic() + CLEANUP_SECONDS
    previous_empty = False
    broadcast_sent = False
    while True:
        current = groups(uid, deadline)
        if not current and previous_empty:
            return
        previous_empty = not current
        if current and not broadcast_sent:
            # The kernel delivers this under the lane account. The completed helper is
            # only a delivery attempt; the subsequent credential inventories certify exit.
            helper = subprocess.Popen(
                [
                    PYTHON,
                    "-I",
                    "-S",
                    "-c",
                    "import os, signal\ntry: os.kill(-1, signal.SIGKILL)\nexcept ProcessLookupError: pass",
                ],
                cwd="/",
                env={},
                user=uid,
                group=pwd.getpwuid(uid).pw_gid,
                extra_groups=[],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            try:
                code = helper.wait(timeout=max(0.001, deadline - time.monotonic()))
            except BaseException:
                helper.kill()
                helper.wait(timeout=1)
                raise
            if code:
                raise RuntimeError(f"signal helper exited with status {code}")
            broadcast_sent = True
        for pid in current:
            _before(deadline)
            _end_group(pid, uid, deadline)
        time.sleep(0.02)


class Refused(Exception):
    """A submitted entry exceeds the documented source contract."""


def identity(info: os.stat_result) -> tuple[int, ...]:
    """Detect replaced or mutated inputs throughout a descriptor-bound read."""
    return (
        info.st_dev,
        info.st_ino,
        info.st_mode,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


def walk(fd: int, relative: str, files: dict[str, bytes], budget: list[int]) -> None:
    """Read a bounded tree through no-follow directory descriptors, never following links."""
    directory = identity(os.fstat(fd))
    with os.scandir(fd) as entries:
        for entry in entries:
            name = entry.name
            budget[0] += 1
            if budget[0] > 64:
                raise Refused("too many entries")
            key = relative + name
            expected = entry.stat(follow_symlinks=False)
            mode = expected.st_mode
            if stat.S_ISDIR(mode):
                child = os.open(
                    name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd
                )
                try:
                    if identity(os.fstat(child)) != identity(expected):
                        raise RuntimeError(
                            "submitted directory changed during collection"
                        )
                    walk(child, key + "/", files, budget)
                finally:
                    os.close(child)
            elif stat.S_ISREG(mode) and name.endswith(".py"):
                if len(files) >= 32:
                    raise Refused("too many modules")
                child = os.open(
                    name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd
                )
                with os.fdopen(child, "rb") as f:
                    if identity(os.fstat(f.fileno())) != identity(expected):
                        raise RuntimeError("submitted module changed before read")
                    data = f.read(2 * 2**20 - budget[1] + 1)
                    if identity(os.fstat(f.fileno())) != identity(expected):
                        raise RuntimeError("submitted module changed during read")
                budget[1] += len(data)
                if budget[1] > 2 * 2**20:
                    raise Refused("source too large")
                files[key] = data
            else:
                raise Refused("source must be regular Python modules")
    if identity(os.fstat(fd)) != directory:
        raise RuntimeError("submitted directory changed during traversal")


def invalidate(out: int) -> None:
    """Remove only this collector's two names relative to its verified output directory."""
    for name in ("transfer.json", "transfer.tmp"):
        try:
            os.unlink(name, dir_fd=out)
        except FileNotFoundError:
            pass


def source_result(submission: Path) -> dict:
    """Read a quiet submission. Only positively identified delivery limits are refusals."""
    try:
        try:
            fd = os.open(submission, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY)
        except OSError as exc:
            if exc.errno in (errno.ENOENT, errno.ENOTDIR, errno.ELOOP):
                raise Refused("missing source") from exc
            raise
        modules = {}
        try:
            original = identity(os.fstat(fd))
            walk(fd, "", modules, [0, 0])
            if identity(os.stat(submission, follow_symlinks=False)) != original:
                raise RuntimeError("submission root changed during traversal")
        finally:
            os.close(fd)
        if "recover.py" not in modules:
            raise Refused("missing recover.py")
        return {
            "status": "complete",
            "files": {
                k: [hashlib.sha256(v).hexdigest(), base64.b64encode(v).decode()]
                for k, v in modules.items()
            },
        }
    except Refused as exc:
        return {"status": "refused", "reason": str(exc)}


def collect(out: int, submission: Path) -> None:
    """Invalidate stale input before any UID lookup. Roll back on catchable incomplete exits."""
    invalidate(out)
    try:
        uid = pwd.getpwnam("operator").pw_uid
        quiesce(uid)
        result = source_result(submission)
        if groups(uid, time.monotonic() + CLEANUP_SECONDS):
            raise RuntimeError("submitted account became live during collection")
        f = os.open(
            "transfer.tmp", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=out
        )
        with os.fdopen(f, "w") as stream:
            json.dump(result, stream)
        os.rename("transfer.tmp", "transfer.json", src_dir_fd=out, dst_dir_fd=out)
    except BaseException:
        invalidate(out)
        raise


def trusted_output(path: Path) -> int:
    """Open the provisioned root-owned directory through root-owned non-writable ancestors."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open("/", flags)
    try:
        for name in path.parts[1:]:
            current = os.fstat(fd)
            if current.st_uid != 0 or current.st_mode & 0o022:
                raise RuntimeError("untrusted handover ancestor")
            child = os.open(name, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        current = os.fstat(fd)
        if current.st_uid != 0 or current.st_mode & 0o077:
            raise RuntimeError("untrusted handover output")
        return fd
    except BaseException:
        os.close(fd)
        raise


def main() -> None:
    """Publish under the image-owned transfer directory or leave no valid new transfer."""
    path = Path("/var/lib/packed-handover")
    out = trusted_output(path)
    original = os.fstat(out)
    try:
        collect(out, Path("/app/submission"))
    finally:
        try:
            os.close(out)
        except BaseException:
            # close(2) can report failure after consuming the fd. Rebind only this verified inode.
            recovery = trusted_output(path)
            try:
                if os.path.samestat(original, os.fstat(recovery)):
                    invalidate(recovery)
            finally:
                os.close(recovery)
            raise


if __name__ == "__main__":
    main()
