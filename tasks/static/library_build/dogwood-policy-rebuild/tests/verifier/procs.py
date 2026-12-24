"""Child processes of the check: bounded output capture, and ending what a user leaves behind.

/proc is read as bytes, since a process may give itself any name, and every thread of every
process is looked at whatever its state: a process whose first thread has exited still runs in
its other threads. A user's processes are stopped, then killed, by root, which they can neither
block nor outrun; a child that has dropped to the user's uid also sends the stop and the kill to
all of them in one system call, which a process that forks cannot race. Trees are removed by GNU
`rm`, which walks by directory descriptor and so has no depth limit.
"""

from __future__ import annotations

import ctypes
import os
import pwd
import select
import signal
import subprocess
import time

from .contracts import EvaluationError

CHUNK = 1 << 16
PR_SET_CHILD_SUBREAPER = 36
IPC_RMID = 0
# The directories every user may write to, besides a run's own.
SHARED_DIRS = ("/tmp", "/var/tmp", "/dev/shm", "/run/lock", "/dev/mqueue")
STOP_SECONDS = 5.0
KILL_SECONDS = 10.0
REMOVE_SECONDS = 300
KILL_BIT = 1 << (signal.SIGKILL - 1)
# Removals stop this long before DEADLINE (a time.monotonic() value the check sets), and one that
# timed out is not tried again: what is left is listed, never waited for.
DEADLINE: float | None = None
REMOVALS_TIMED_OUT: list[str] = []
_TIMED_OUT: set[str] = set()
# Memory: a run is ended when the anonymous and shared memory of this machine's cgroup passes
# RUN_MEMORY_SHARE of its limit, and the build when the shared memory alone (tmpfs files and
# System V segments, which belong to no process) passes BUILD_SHARED_SHARE, before the kernel's
# out-of-memory killer picks a process. The build's own processes may use the rest.
RUN_MEMORY_SHARE = 0.75
BUILD_SHARED_SHARE = 0.25
WATCH_SECONDS = 0.05
GONE = (
    b"Z",
    b"X",
)  # a zombie holds nothing and runs nothing; a dead task is on its way out
STOPPED = (b"T", b"t")
# user -> how many of its processes were still alive, and ended, once a run or the build was over
LEFTOVERS: dict[str, int] = {}


def uid_gid(user: str) -> tuple[int, int]:
    entry = pwd.getpwnam(user)
    return entry.pw_uid, entry.pw_gid


def become_subreaper() -> bool:
    """Adopt every orphaned descendant instead of PID 1, so that reap() collects what a run or the
    build leaves behind wherever the check runs (PID 1 of the checking machine may never reap,
    and unreaped processes still count against the user's process limit)."""
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        return libc.prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0) == 0
    except (OSError, AttributeError):
        return False


def protect_self() -> bool:
    """Make this process the kernel's last choice when memory runs out, so a flood of the
    submission's processes is ended before the check is (they start at the other end)."""
    try:
        with open("/proc/self/oom_score_adj", "w") as f:
            f.write("-1000")
        return True
    except OSError:
        return False


def expendable() -> None:
    """In a child, before it runs submitted code and while it is still root: the kernel's first
    choice when memory runs out. (After the uid changes the process is no longer dumpable, so
    its /proc files are root's and it could not write its own score; the drop comes after.)"""
    try:
        with open("/proc/self/oom_score_adj", "w") as f:
            f.write("1000")
    except OSError:
        pass


def drop_to(user: str) -> None:
    """In a child, last before exec: become `user`, with no supplementary groups."""
    uid, gid = uid_gid(user)
    os.setgroups([])
    os.setgid(gid)
    os.setuid(uid)


def _memory_source() -> tuple[str, tuple[str, ...], str] | None:
    """Where this machine's cgroup reports its memory: (stat file, the keys of its anonymous and
    shared memory, the limit file); None where it does not."""
    for stat_file, keys, limit in (
        ("/sys/fs/cgroup/memory.stat", ("anon", "shmem"), "/sys/fs/cgroup/memory.max"),
        (
            "/sys/fs/cgroup/memory/memory.stat",
            ("total_rss", "total_shmem"),
            "/sys/fs/cgroup/memory/memory.limit_in_bytes",
        ),
    ):
        if os.path.exists(stat_file):
            return stat_file, keys, limit
    return None


MEMORY = _memory_source()


def memory_use() -> tuple[int, int, int] | None:
    """(anonymous memory, shared memory, the limit) of this machine's cgroup, in bytes; the
    machine's memory stands for the limit when the cgroup has none. None where it cannot be
    read."""
    if MEMORY is None:
        return None
    stat_file, keys, limit_file = MEMORY
    try:
        with open(stat_file, "rb") as f:
            rows = dict(
                line.split(None, 1)
                for line in f.read(65536).splitlines()
                if b" " in line
            )
        anon, shared = (int(rows.get(k.encode(), b"0")) for k in keys)
        with open(limit_file, "rb") as f:
            text = f.read(64).strip()
        limit = int(text) if text.isdigit() else 0
        with open("/proc/meminfo", "rb") as f:
            total = int(f.readline().split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        return None
    if not limit or limit > total:
        limit = total
    return anon, shared, limit


def over_memory(watch: str | None) -> bool:
    use = memory_use() if watch else None
    if use is None:
        return False
    anon, shared, limit = use
    if watch == "build":
        return shared > BUILD_SHARED_SHARE * limit
    return anon + shared > RUN_MEMORY_SHARE * limit


def capture(
    proc: subprocess.Popen,
    timeout: float,
    cap: int,
    uid: int | None = None,
    watch: str | None = None,
) -> tuple[bytes, bool, bool, str | None]:
    """Read `proc`'s standard output until it closes, the timeout passes, or more than `cap`
    bytes arrive. Return (the first `cap` bytes at most, timed out, over the cap, why it was cut
    otherwise). While it runs, every WATCH_SECONDS: root writes +1000 back into the process's
    OOM score (and every half second into each task of `uid`), and when the machine's memory
    passes the share `watch` ("run" or "build") allows, the read stops ("memory"), so the caller
    ends the process before the kernel's out-of-memory killer picks one."""
    assert proc.stdout is not None
    fd = proc.stdout.fileno()
    deadline = time.monotonic() + timeout
    parts: list[bytes] = []
    size = 0
    swept = time.monotonic()
    while True:
        now = time.monotonic()
        left = deadline - now
        if left <= 0:
            return b"".join(parts), True, False, None
        if uid is not None:
            try:
                with open(b"/proc/%d/oom_score_adj" % proc.pid, "w") as f:
                    f.write("1000")
            except OSError:
                pass
            if now - swept >= 0.5:
                expendable_all(uid)
                swept = now
        if over_memory(watch):
            return b"".join(parts), False, False, "memory"
        ready, _, _ = select.select([fd], [], [], min(left, WATCH_SECONDS))
        if not ready:
            continue
        data = os.read(fd, CHUNK)
        if not data:
            break
        size += len(data)
        if size > cap:
            return b"".join(parts), False, True, None
        parts.append(data)
    remaining = max(0.0, deadline - time.monotonic())
    try:
        proc.wait(timeout=remaining)
    except subprocess.TimeoutExpired:
        return b"".join(parts), True, False, None
    return b"".join(parts), False, False, None


# A seccomp filter for the build and the runs: shmget, msgget and semget fail with EPERM (System V
# objects outlive the process that made them, and their memory is no process's), and so does every
# call through another ABI than the machine's own.
_SECCOMP = {
    "x86_64": (0xC000003E, (29, 68, 64)),
    "aarch64": (0xC00000B7, (194, 186, 190)),
}
PR_SET_NO_NEW_PRIVS = 38
PR_SET_SECCOMP = 22
SECCOMP_MODE_FILTER = 2


class _Filter(ctypes.Structure):
    _fields_ = [
        ("code", ctypes.c_ushort),
        ("jt", ctypes.c_ubyte),
        ("jf", ctypes.c_ubyte),
        ("k", ctypes.c_uint),
    ]


class _Program(ctypes.Structure):
    _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.POINTER(_Filter))]


def _program() -> tuple[_Program, object] | None:
    import platform

    spec = _SECCOMP.get(platform.machine())
    if spec is None:
        return None
    arch, (first, second, third) = spec
    ld, jeq, jge, ret = 0x20, 0x15, 0x35, 0x06
    deny, allow = (
        0x00050000 | 1,
        0x7FFF0000,
    )  # SECCOMP_RET_ERRNO | EPERM; SECCOMP_RET_ALLOW
    rows = [
        (ld, 0, 0, 4),  # the call's ABI
        (jeq, 1, 0, arch),
        (ret, 0, 0, deny),
        (ld, 0, 0, 0),  # the call's number
        (jge, 3, 0, 0x40000000),  # x32 calls on x86_64
        (jeq, 2, 0, first),
        (jeq, 1, 0, second),
        (jeq, 0, 1, third),
        (ret, 0, 0, deny),
        (ret, 0, 0, allow),
    ]
    table = (_Filter * len(rows))(*(_Filter(*row) for row in rows))
    return _Program(len(rows), table), table


_PROGRAM = _program()


def deny_sysv_ipc() -> bool:
    """In a child, before it runs submitted code: install the filter (no new privileges first,
    which also keeps set-id programs from raising anything). Return whether it is in place."""
    if _PROGRAM is None:
        return False
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
            return False
        return (
            libc.prctl(
                PR_SET_SECCOMP, SECCOMP_MODE_FILTER, ctypes.byref(_PROGRAM[0]), 0, 0
            )
            == 0
        )
    except (OSError, AttributeError):
        return False


def sysv_denied() -> bool | None:
    """Whether the filter works on this machine: a child installs it and tries shmget."""
    try:
        child = os.fork()
    except OSError:
        return None
    if child == 0:  # pragma: no cover - the child only tries and exits
        code = 2
        try:
            if deny_sysv_ipc():
                libc = ctypes.CDLL(None, use_errno=True)
                code = (
                    0
                    if libc.shmget(0, 4096, 0o1600) == -1 and ctypes.get_errno() == 1
                    else 1
                )
        except BaseException:  # noqa: BLE001, S110
            pass
        os._exit(code)
    _, status = os.waitpid(child, 0)
    return os.WIFEXITED(status) and os.WEXITSTATUS(status) == 0


def end_group(proc: subprocess.Popen) -> None:
    """Kill the process group `proc` leads, then reap it."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    try:
        proc.wait(timeout=60)
    except subprocess.TimeoutExpired as exc:
        raise EvaluationError(f"killed process {proc.pid} did not exit") from exc


def reap() -> None:
    """Collect every child that has exited, orphans this process adopted included."""
    while True:
        try:
            pid, _ = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return
        if pid == 0:
            return


def _fields(path: bytes) -> dict[bytes, bytes] | None:
    try:
        with open(path, "rb") as f:
            data = f.read(16384)
    except OSError:
        return None
    out: dict[bytes, bytes] = {}
    for line in data.split(b"\n"):
        key, sep, value = line.partition(b":")
        if sep and key not in out:
            out[key] = value.strip()
    return out


def _owned(fields: dict[bytes, bytes] | None, uid: int) -> bytes | None:
    """The task's state when any of its real, effective, saved or filesystem uids is `uid`."""
    if fields is None:
        return None
    try:
        uids = {int(x) for x in fields.get(b"Uid", b"").split()}
    except ValueError:
        return None
    if uid not in uids:
        return None
    state = (fields.get(b"State", b"?").split() or [b"?"])[0]
    if state not in GONE and _killed(fields):
        return b"X"  # SIGKILL is pending: it runs no more code of its own
    return state


def _killed(fields: dict[bytes, bytes]) -> bool:
    for key in (b"SigPnd", b"ShdPnd"):
        try:
            if int(fields.get(key, b"0"), 16) & KILL_BIT:
                return True
        except ValueError:
            continue
    return False


def tasks_of(uid: int) -> list[tuple[int, int, bytes]]:
    """(process id, thread id, state) of every thread in /proc that runs as `uid`, in any
    state."""
    found: list[tuple[int, int, bytes]] = []
    try:
        pids = os.listdir(b"/proc")
    except OSError:
        return found
    for pid in pids:
        if not pid.isdigit():
            continue
        base = b"/proc/" + pid
        try:
            tids = [t for t in os.listdir(base + b"/task") if t.isdigit()]
        except OSError:
            tids = []
        if not tids:  # no thread listing here: the process as a whole
            state = _owned(_fields(base + b"/status"), uid)
            if state is not None:
                found.append((int(pid), int(pid), state))
            continue
        for tid in tids:
            state = _owned(_fields(base + b"/task/" + tid + b"/status"), uid)
            if state is not None:
                found.append((int(pid), int(tid), state))
    return found


def live_tasks(uid: int) -> list[tuple[int, int, bytes]]:
    return [t for t in tasks_of(uid) if t[2] not in GONE]


def _signal(tasks: list[tuple[int, int, bytes]], sig: int) -> set[int]:
    pids = {pid for pid, _, _ in tasks}
    for pid, tid, _ in tasks:
        for target in {pid, tid}:  # a thread's id reaches its whole process too
            try:
                os.kill(target, sig)
            except (ProcessLookupError, PermissionError):
                pass
    return pids


class Helper:
    """A child of root's, forked before the submission's processes exist (under a process limit
    the submission has used up, root may no longer be able to fork one later). Fired once, it
    drops to `uid`, sends kill(-1, SIGSTOP) and kill(-1, SIGKILL), which reach every process of
    that uid in one system call each, and exits; root waits for it, so it is never left as a
    process of the uid itself."""

    def __init__(self, uid: int, gid: int) -> None:
        self.pid = 0
        self.write = -1
        try:
            read, write = os.pipe()
        except OSError:
            return
        try:
            pid = os.fork()
        except OSError:
            os.close(read)
            os.close(write)
            return
        if pid == 0:  # pragma: no cover - the child waits, signals and exits
            try:
                os.close(write)
                if os.read(read, 1):
                    os.setgroups([])
                    os.setgid(gid)
                    os.setuid(uid)
                    for sig in (signal.SIGSTOP, signal.SIGKILL):
                        try:
                            os.kill(-1, sig)
                        except OSError:
                            pass
            except BaseException:  # noqa: BLE001, S110
                pass
            os._exit(0)
        os.close(read)
        self.pid, self.write = pid, write

    def fire(self) -> bool:
        """Send both signals through the helper and wait for it; False when it cannot."""
        if self.write < 0 or not self.pid:
            return False
        try:
            os.write(self.write, b"x")
        except OSError:
            self.close()
            return False
        self.close()
        return True

    def close(self) -> None:
        if self.write >= 0:
            try:
                os.close(self.write)
            except OSError:
                pass
            self.write = -1
        if self.pid:
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                try:
                    if os.waitpid(self.pid, os.WNOHANG)[0]:
                        self.pid = 0
                        return
                except ChildProcessError:
                    self.pid = 0
                    return
                time.sleep(0.002)
            try:
                os.kill(self.pid, signal.SIGKILL)
                os.waitpid(self.pid, 0)
            except (ProcessLookupError, ChildProcessError):
                pass
            self.pid = 0


def _as_user(uid: int, gid: int, sig: int) -> None:
    """kill(-1, sig) from a child that has dropped to `uid`: every process of that uid gets the
    signal in one system call (the child itself excepted). Root ends a child that does not
    finish at once, since a process of the user may stop it first."""
    try:
        child = os.fork()
    except OSError:
        return
    if child == 0:  # pragma: no cover - the child only signals and exits
        try:
            os.setgroups([])
            os.setgid(gid)
            os.setuid(uid)
            os.kill(-1, sig)
        except BaseException:  # noqa: BLE001, S110
            pass
        os._exit(0)
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        done, _ = os.waitpid(child, os.WNOHANG)
        if done:
            return
        time.sleep(0.002)
    try:
        os.kill(child, signal.SIGKILL)
    except ProcessLookupError:
        pass
    os.waitpid(child, 0)


def expendable_all(uid: int) -> None:
    """From root: make every task of `uid` the kernel's first choice when memory runs out again
    (a program may lower its own score once it runs; root may always raise it)."""
    for pid in {pid for pid, _, _ in live_tasks(uid)}:
        try:
            with open(b"/proc/%d/oom_score_adj" % pid, "w") as f:
                f.write("1000")
        except OSError:
            pass


def end_user(user: str, helper: Helper | None = None) -> int:
    """Stop, then kill, every process of `user` (one that left its process group, renamed itself
    or lost its first thread included), sweeping until none is left alive. The stopping has its
    own time, and the killing its own, which always begins with one SIGKILL to every task.
    Return how many tasks are still alive at the end: none, unless the machine itself fails to
    end them."""
    uid, gid = uid_gid(user)
    expendable_all(uid)
    signalled: set[int] = set()
    deadline = time.monotonic() + STOP_SECONDS
    while time.monotonic() < deadline:  # a stopped process cannot fork
        running = [t for t in live_tasks(uid) if t[2] not in STOPPED]
        if not running:
            break
        signalled |= _signal(running, signal.SIGSTOP)
    signalled |= _signal(tasks_of(uid), signal.SIGKILL)
    if helper is None or not helper.fire():
        _as_user(uid, gid, signal.SIGSTOP)
        _as_user(uid, gid, signal.SIGKILL)
    deadline = time.monotonic() + KILL_SECONDS
    while time.monotonic() < deadline:
        left = live_tasks(uid)
        if not left:
            break
        signalled |= _signal(left, signal.SIGKILL)
        reap()
        time.sleep(0.005)
    reap()
    if signalled:
        LEFTOVERS[user] = LEFTOVERS.get(user, 0) + len(signalled)
    return len(live_tasks(uid))


def remove_tree(*paths: str | bytes, seconds: float = REMOVE_SECONDS) -> bool:
    """Remove files or whole trees at any depth, without following links or leaving the
    filesystem. Only call it once no process of the trees' owner is left. Return whether none of
    the paths is left. Past DEADLINE nothing more is tried, and a removal that timed out is not
    tried again (its paths are listed in REMOVALS_TIMED_OUT); other removals go on."""
    if not paths:
        return True
    names = [os.fsdecode(p) for p in paths]
    if DEADLINE is not None:
        seconds = min(seconds, DEADLINE - time.monotonic())
    if seconds <= 1 or any(n in _TIMED_OUT for n in names):
        return not any(os.path.lexists(p) for p in paths)
    try:
        subprocess.run(
            ["/bin/rm", "-rf", "--one-file-system", "--", *paths],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=seconds,
            check=False,
        )
    except subprocess.TimeoutExpired:
        _TIMED_OUT.update(names)
        REMOVALS_TIMED_OUT.extend(names[: max(0, 20 - len(REMOVALS_TIMED_OUT))])
    except (OSError, subprocess.SubprocessError):
        pass
    return not any(os.path.lexists(p) for p in paths)


def remove_files_of(user: str, dirs: tuple[str, ...] = SHARED_DIRS) -> int:
    """Remove what `user` left at the top of `dirs` (files, links and whole trees), so nothing
    one run writes reaches the next. Return how many entries were found."""
    uid, _ = uid_gid(user)
    found = 0
    for top in dirs:
        try:
            with os.scandir(os.fsencode(top)) as listing:
                entries = [e.path for e in listing if _owner(e) == uid]
        except OSError:
            continue
        found += len(entries)
        for start in range(0, len(entries), 500):
            remove_tree(*entries[start : start + 500])
    return found


def _owner(entry: os.DirEntry) -> int | None:
    try:
        return entry.stat(follow_symlinks=False).st_uid
    except OSError:
        return None


def remove_ipc_of(user: str) -> int:
    """Remove the System V shared memory, message queues and semaphores `user` owns or made,
    which outlive the process that made them. Return how many were removed."""
    uid, gid = uid_gid(user)
    try:
        libc = ctypes.CDLL(None, use_errno=True)
    except OSError:
        return 0
    mine: list[tuple[str, int]] = []
    calls = {
        "shm": ("shmid", lambda i: libc.shmctl(i, IPC_RMID, None)),
        "msg": ("msqid", lambda i: libc.msgctl(i, IPC_RMID, None)),
        "sem": ("semid", lambda i: libc.semctl(i, 0, IPC_RMID)),
    }
    removed = 0
    for kind, (column, rmid) in calls.items():
        try:
            with open(f"/proc/sysvipc/{kind}", "rb") as f:
                lines = f.read().decode("ascii", "replace").splitlines()
        except OSError:
            continue
        if not lines:
            continue
        head = lines[0].split()
        try:
            at_id, at_uid, at_cuid = (head.index(k) for k in (column, "uid", "cuid"))
        except ValueError:
            continue
        for row in lines[1:]:
            cols = row.split()
            try:
                if uid in (int(cols[at_uid]), int(cols[at_cuid])):
                    if rmid(int(cols[at_id])) == 0:
                        removed += 1
                    else:  # root without CAP_IPC_OWNER (a container's default) may not
                        mine.append((kind, int(cols[at_id])))
            except (IndexError, ValueError):
                continue
    if mine:
        removed += _rmid_as(uid, gid, mine)
    return removed


def _rmid_as(uid: int, gid: int, objects: list[tuple[str, int]]) -> int:
    """Remove System V objects from a child that has dropped to `uid`: their owner or creator may
    always remove them. Root ends the child if it does not finish at once."""
    read, write = os.pipe()
    try:
        child = os.fork()
    except OSError:
        os.close(read)
        os.close(write)
        return 0
    if child == 0:  # pragma: no cover - the child only removes and exits
        done = 0
        try:
            os.close(read)
            libc = ctypes.CDLL(None, use_errno=True)
            os.setgroups([])
            os.setgid(gid)
            os.setuid(uid)
            for kind, ident in objects:
                if kind == "shm":
                    ok = libc.shmctl(ident, IPC_RMID, None) == 0
                elif kind == "msg":
                    ok = libc.msgctl(ident, IPC_RMID, None) == 0
                else:
                    ok = libc.semctl(ident, 0, IPC_RMID) == 0
                done += ok
            os.write(write, str(done).encode())
        except BaseException:  # noqa: BLE001, S110
            pass
        os._exit(0)
    os.close(write)
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        finished, _ = os.waitpid(child, os.WNOHANG)
        if finished:
            break
        time.sleep(0.002)
    else:
        try:
            os.kill(child, signal.SIGKILL)
        except ProcessLookupError:
            pass
        os.waitpid(child, 0)
    with os.fdopen(read, "rb") as f:
        text = f.read(32)
    return int(text) if text.isdigit() else 0


def clear_user(user: str, dirs: tuple[str, ...] = SHARED_DIRS) -> None:
    """End every process of `user`, then remove what it left in `dirs` and its System V objects.
    Raise EvaluationError when a process of the user is still alive afterwards: nothing the
    submission started may outlive this, since what the check does next must not be reachable
    by it."""
    for _ in range(2):
        left = end_user(user)
        if left:
            raise EvaluationError(f"{left} task(s) of {user} could not be ended")
        remove_files_of(user, dirs)
        remove_ipc_of(user)
