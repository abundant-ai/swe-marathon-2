"""Linux process ownership and cleanup for one dedicated unprivileged account."""

import os
import pwd
import signal
import subprocess
import time
from pathlib import Path

PROC = Path("/proc")
PYTHON = "/usr/local/bin/python3"
CLEANUP_SECONDS = 5.0


class CleanupError(RuntimeError):
    """A dedicated lane could not be certified empty."""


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
        raise RuntimeError("procfs did not supply valid UID and thread fields")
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


def _clear(uid):
    """Require two empty inventories. Both an unreadable boundary and a survivor are errors."""
    if uid <= 0 or uid == os.geteuid():
        raise RuntimeError("cleanup requires a dedicated unprivileged UID")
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


def clear(uid):
    try:
        _clear(uid)
    except (
        AttributeError,
        OSError,
        RuntimeError,
        KeyError,
        subprocess.SubprocessError,
    ) as exc:
        raise CleanupError(f"cannot clear account {uid}: {exc}") from exc
