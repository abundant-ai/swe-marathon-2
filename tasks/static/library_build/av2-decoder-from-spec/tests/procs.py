"""The processes of the build user and the run users, found in /proc and ended by root.

/proc is read as bytes (a process may name itself anything), and every thread of every process is
looked at whatever its state: a process whose first thread has exited still runs in its other threads.
A task counts as a user's when any of its uids is the user's, and a task with SIGKILL pending counts as
ended (it runs no more code of its own). Root sends the signals, which the user's processes can neither
block nor outrun; a child that has dropped to the user's uid also sends each signal to all of them in one
system call (kill(-1)), which a process that forks cannot race. Trees are removed by GNU `rm`, which
walks by directory descriptor and so has no depth limit.
"""

import ctypes
import os
import pwd
import signal
import subprocess
import time

GONE = (b"Z", b"X")
STOPPED = (b"T", b"t")
KILL_BIT = 1 << (signal.SIGKILL - 1)
PR_SET_CHILD_SUBREAPER = 36
IPC_RMID = 0
SHARED_DIRS = ("/tmp", "/var/tmp", "/dev/shm", "/run/lock", "/dev/mqueue")
STOP_SECONDS = 5.0
KILL_SECONDS = 10.0


def ids(user):
    entry = pwd.getpwnam(user)
    return entry.pw_uid, entry.pw_gid


def become_subreaper():
    """Adopt every orphaned descendant, so that reap() collects what a run or the build leaves."""
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        return libc.prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0) == 0
    except (OSError, AttributeError):
        return False


def protect_self():
    """Make this process the kernel's last choice when memory runs out."""
    try:
        with open("/proc/self/oom_score_adj", "w") as f:
            f.write("-1000")
        return True
    except OSError:
        return False


def _fields(path):
    try:
        with open(path, "rb") as f:
            data = f.read(16384)
    except OSError:
        return None
    out = {}
    for line in data.split(b"\n"):
        key, sep, value = line.partition(b":")
        if sep and key not in out:
            out[key] = value.strip()
    return out


def _state(fields, uid):
    if fields is None:
        return None
    try:
        uids = {int(x) for x in fields.get(b"Uid", b"").split()}
    except ValueError:
        return None
    if uid not in uids:
        return None
    state = (fields.get(b"State", b"?").split() or [b"?"])[0]
    if state not in GONE:
        for key in (b"SigPnd", b"ShdPnd"):
            try:
                if int(fields.get(key, b"0"), 16) & KILL_BIT:
                    return b"X"
            except ValueError:
                continue
    return state


def tasks(uid):
    """(process id, thread id, state) of every thread in /proc that runs as `uid`, in any state."""
    found = []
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
        if not tids:
            state = _state(_fields(base + b"/status"), uid)
            if state is not None:
                found.append((int(pid), int(pid), state))
            continue
        for tid in tids:
            state = _state(_fields(base + b"/task/" + tid + b"/status"), uid)
            if state is not None:
                found.append((int(pid), int(tid), state))
    return found


def live(uid):
    return [t for t in tasks(uid) if t[2] not in GONE]


def resident(uid):
    """Resident memory of every live process of `uid`, in bytes."""
    total = 0
    for pid in {pid for pid, _, _ in live(uid)}:
        fields = _fields(b"/proc/%d/status" % pid) or {}
        try:
            total += int((fields.get(b"VmRSS") or b"0 kB").split()[0]) * 1024
        except (ValueError, IndexError):
            continue
    return total


def _send(found, sig):
    for pid, tid, _ in found:
        for target in {pid, tid}:  # a thread's id reaches its whole process too
            try:
                os.kill(target, sig)
            except (ProcessLookupError, PermissionError):
                pass


def _as_user(uid, gid, sig):
    """kill(-1, sig) from a child dropped to `uid`; root ends the child if it does not finish."""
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
        if os.waitpid(child, os.WNOHANG)[0]:
            return
        time.sleep(0.002)
    try:
        os.kill(child, signal.SIGKILL)
    except ProcessLookupError:
        pass
    os.waitpid(child, 0)


def reap():
    """Collect every child that has exited, orphans adopted as subreaper included."""
    while True:
        try:
            if os.waitpid(-1, os.WNOHANG)[0] == 0:
                return
        except ChildProcessError:
            return


def end_user(user):
    """Stop, then kill, every task of `user`, sweeping until none is alive. Returns how many tasks
    are still alive at the end: none, unless the machine itself fails to end them."""
    uid, gid = ids(user)
    deadline = time.monotonic() + STOP_SECONDS
    while time.monotonic() < deadline:  # a stopped process cannot fork
        running = [t for t in live(uid) if t[2] not in STOPPED]
        if not running:
            break
        _send(running, signal.SIGSTOP)
    _send(tasks(uid), signal.SIGKILL)
    _as_user(uid, gid, signal.SIGSTOP)
    _as_user(uid, gid, signal.SIGKILL)
    deadline = time.monotonic() + KILL_SECONDS
    while time.monotonic() < deadline:
        left = live(uid)
        if not left:
            break
        _send(left, signal.SIGKILL)
        reap()
        time.sleep(0.005)
    reap()
    return len(live(uid))


def remove_tree(*paths, seconds=300):
    """Remove files or whole trees at any depth, without following links or leaving the filesystem.
    Only call it once no process of the trees' owner is left. Returns whether all are gone."""
    if not paths:
        return True
    try:
        subprocess.run(
            ["/bin/rm", "-rf", "--one-file-system", "--", *paths],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=seconds,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        pass
    return not any(os.path.lexists(p) for p in paths)


def remove_files_of(user, dirs=SHARED_DIRS):
    """Remove what `user` left at the top of `dirs`; returns how many entries were found."""
    uid, _ = ids(user)
    found = 0
    for top in dirs:
        try:
            with os.scandir(os.fsencode(top)) as listing:
                mine = []
                for e in listing:
                    try:
                        if e.stat(follow_symlinks=False).st_uid == uid:
                            mine.append(e.path)
                    except OSError:
                        continue
        except OSError:
            continue
        found += len(mine)
        for start in range(0, len(mine), 500):
            remove_tree(*mine[start : start + 500])
    return found


def remove_ipc_of(user):
    """Remove the System V shared memory, queues and semaphores `user` owns or made; they outlive
    the process that made them. Returns how many were removed."""
    uid, _ = ids(user)
    try:
        libc = ctypes.CDLL(None, use_errno=True)
    except OSError:
        return 0
    calls = {
        "shm": ("shmid", lambda i: libc.shmctl(i, IPC_RMID, None)),
        "msg": ("msqid", lambda i: libc.msgctl(i, IPC_RMID, None)),
        "sem": ("semid", lambda i: libc.semctl(i, 0, IPC_RMID)),
    }
    removed = 0
    for kind, (column, rmid) in calls.items():
        try:
            with open(f"/proc/sysvipc/{kind}", "rb") as f:
                lines = f.read(1 << 22).decode("ascii", "replace").splitlines()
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
                    removed += rmid(int(cols[at_id])) == 0
            except (IndexError, ValueError):
                continue
    return removed


def clear_user(user):
    """End every process of `user`, then remove what it left in the shared folders and its System V
    objects. Returns how many of its tasks are still alive (none, unless the machine fails)."""
    left = end_user(user)
    if not left:
        remove_files_of(user)
        remove_ipc_of(user)
    return left
