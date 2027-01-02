"""The processes of one user, found in /proc and ended by root.

/proc is read as bytes (a process may name itself anything), every thread of every process is
looked at whatever its state (a process whose first thread has exited still runs in the others),
and a task counts as the user's when any of its uids is the user's. Root sends the signals, so
the user's processes can neither block nor stop them; a child that has dropped to the user's uid
also sends each signal to all of them at once (kill(-1)), which a process that forks cannot
outrun. A task with SIGKILL pending counts as ended: it runs no more code of its own. Process 1
and the caller's own ancestors are never signalled and never counted, whatever their uid.
"""

from __future__ import annotations

import ctypes
import os
import pwd
import signal
import subprocess
import time

GONE = (b"Z", b"X")
STOPPED = (b"T", b"t")
KILL_BIT = 1 << (signal.SIGKILL - 1)
IPC_RMID = 0


def ids(user: str) -> tuple[int, int]:
    entry = pwd.getpwnam(user)
    return entry.pw_uid, entry.pw_gid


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


def _killed(fields: dict[bytes, bytes]) -> bool:
    """Whether SIGKILL is pending for the task (its own or its process's)."""
    for key in (b"SigPnd", b"ShdPnd"):
        try:
            if int(fields.get(key, b"0"), 16) & KILL_BIT:
                return True
        except ValueError:
            continue
    return False


def _state(fields: dict[bytes, bytes] | None, uid: int) -> bytes | None:
    if fields is None:
        return None
    try:
        uids = {int(x) for x in fields.get(b"Uid", b"").split()}
    except ValueError:
        return None
    if uid not in uids:
        return None
    state = (fields.get(b"State", b"?").split() or [b"?"])[0]
    return b"X" if state not in GONE and _killed(fields) else state


def protected() -> set[int]:
    """Process 1, this process and its ancestors."""
    out = {1}
    pid = os.getpid()
    for _ in range(512):
        out.add(pid)
        fields = _fields(b"/proc/%d/status" % pid)
        try:
            pid = int((fields or {}).get(b"PPid", b"0").split()[0])
        except (ValueError, IndexError):
            break
        if pid <= 0 or pid in out:
            break
    return out


def tasks(uid: int) -> list[tuple[int, int, bytes]]:
    """(process id, thread id, state) of every thread of `uid`, in any state."""
    found: list[tuple[int, int, bytes]] = []
    try:
        pids = os.listdir(b"/proc")
    except OSError:
        return found
    keep = protected()
    for pid in pids:
        if not pid.isdigit() or int(pid) in keep:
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


def live(uid: int) -> list[tuple[int, int, bytes]]:
    return [t for t in tasks(uid) if t[2] not in GONE]


def _send(found: list[tuple[int, int, bytes]], sig: int) -> None:
    for pid, tid, _ in found:
        for target in {pid, tid}:
            try:
                os.kill(target, sig)
            except (ProcessLookupError, PermissionError):
                pass


def _as_user(uid: int, gid: int, sig: int) -> None:
    """kill(-1, sig) from a child dropped to `uid`; root ends the child if it hangs. Not used when
    a protected process runs as `uid`, since kill(-1) would reach it too."""
    if any(_state(_fields(b"/proc/%d/status" % p), uid) for p in protected()):
        return
    try:
        child = os.fork()
    except OSError:
        return
    if child == 0:  # pragma: no cover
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


def _reap() -> None:
    while True:
        try:
            if os.waitpid(-1, os.WNOHANG)[0] == 0:
                return
        except ChildProcessError:
            return


def stop(user: str, seconds: float) -> dict:
    """SIGSTOP every task of `user` until none runs, or `seconds` pass."""
    uid, gid = ids(user)
    passes = 0
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        running = [t for t in live(uid) if t[2] not in STOPPED]
        if not running:
            break
        passes += 1
        _send(running, signal.SIGSTOP)
        if passes == 1:
            _as_user(uid, gid, signal.SIGSTOP)
        time.sleep(0.01)
    running = [t for t in live(uid) if t[2] not in STOPPED]
    return {"stop_passes": passes, "still_running": len(running)}


def end(user: str, seconds: float) -> dict:
    """SIGKILL every task of `user` until none is alive, or `seconds` pass; one pass is always
    made, whatever time the stopping took."""
    uid, gid = ids(user)
    passes = 1
    deadline = time.monotonic() + seconds
    _send(tasks(uid), signal.SIGKILL)
    if live(uid):
        _as_user(uid, gid, signal.SIGKILL)
    while time.monotonic() < deadline:
        left = live(uid)
        if not left:
            break
        passes += 1
        _send(left, signal.SIGKILL)
        _reap()
        time.sleep(0.02)
    _reap()
    return {"kill_passes": passes, "left_alive": len(live(uid))}


def describe(user: str, most: int = 500) -> list[dict]:
    """The processes of `user` as they stand: id, parent, state, name and command line."""
    uid, _ = ids(user)
    out: list[dict] = []
    for pid in sorted({pid for pid, _, _ in tasks(uid)}):
        base = b"/proc/%d" % pid
        fields = _fields(base + b"/status") or {}
        try:
            with open(base + b"/cmdline", "rb") as f:
                cmd = f.read(4096).replace(b"\0", b" ").strip()
        except OSError:
            cmd = b""
        try:
            threads = len(os.listdir(base + b"/task"))
        except OSError:
            threads = None
        out.append(
            {
                "pid": pid,
                "start": started_at(pid),
                "ppid": int((fields.get(b"PPid") or b"0").split()[0] or 0),
                "state": (fields.get(b"State", b"?").split() or [b"?"])[0].decode(
                    "ascii", "replace"
                ),
                "threads": threads,
                "name": fields.get(b"Name", b"").decode("utf-8", "backslashreplace"),
                "command": cmd.decode("utf-8", "backslashreplace")[:1000],
            }
        )
        if len(out) >= most:
            break
    return out


def started_at(pid: int) -> float | None:
    """When a process began, in seconds since the epoch (its start in clock ticks since boot,
    field 22 of its stat); None when it cannot be read."""
    try:
        with open(b"/proc/%d/stat" % pid, "rb") as f:
            text = f.read(4096)
        ticks = int(text[text.rindex(b")") + 2 :].split()[19])
        with open("/proc/uptime") as f:
            since_boot = float(f.read().split()[0])
        return round(time.time() - since_boot + ticks / os.sysconf("SC_CLK_TCK"), 2)
    except (OSError, ValueError, IndexError):
        return None


def remove_ipc(user: str) -> dict:
    """Remove the System V shared memory, message queues and semaphores `user` owns or made:
    root's removal first, then, for what root may not remove (no CAP_IPC_OWNER), a child at the
    user's uid, which owns them."""
    uid, gid = ids(user)
    try:
        libc = ctypes.CDLL(None, use_errno=True)
    except OSError:
        return {"found": None, "removed": 0}
    rmid = {
        "shm": lambda i: libc.shmctl(i, IPC_RMID, None),
        "msg": lambda i: libc.msgctl(i, IPC_RMID, None),
        "sem": lambda i: libc.semctl(i, 0, IPC_RMID),
    }
    column = {"shm": "shmid", "msg": "msqid", "sem": "semid"}
    found, removed, mine = 0, 0, []
    for kind, remove in rmid.items():
        try:
            with open(f"/proc/sysvipc/{kind}", "rb") as f:
                lines = f.read(1 << 22).decode("ascii", "replace").splitlines()
        except OSError:
            continue
        if not lines:
            continue
        head = lines[0].split()
        try:
            at_id, at_uid, at_cuid = (
                head.index(k) for k in (column[kind], "uid", "cuid")
            )
        except ValueError:
            continue
        for row in lines[1:]:
            cols = row.split()
            try:
                if uid in (int(cols[at_uid]), int(cols[at_cuid])):
                    found += 1
                    if remove(int(cols[at_id])) == 0:
                        removed += 1
                    else:
                        mine.append((kind, int(cols[at_id])))
            except (IndexError, ValueError):
                continue
    if mine:
        try:
            child = os.fork()
        except OSError:
            child = -1
        if child == 0:  # pragma: no cover - the child only removes and exits
            try:
                os.setgroups([])
                os.setgid(gid)
                os.setuid(uid)
                for kind, ident in mine:
                    rmid[kind](ident)
            except BaseException:  # noqa: BLE001, S110
                pass
            os._exit(0)
        if child > 0:
            deadline, done = time.monotonic() + 5.0, False
            while time.monotonic() < deadline:
                if os.waitpid(child, os.WNOHANG)[0]:
                    done = True
                    break
                time.sleep(0.005)
            if not done:
                try:
                    os.kill(child, signal.SIGKILL)
                    os.waitpid(child, 0)
                except (ProcessLookupError, ChildProcessError):
                    pass
    left = 0
    for kind in rmid:
        try:
            with open(f"/proc/sysvipc/{kind}", "rb") as f:
                rows = f.read(1 << 22).decode("ascii", "replace").splitlines()[1:]
        except OSError:
            continue
        left += sum(1 for row in rows if f" {uid} " in f" {row} ")
    return {"found": found, "removed_by_root": removed, "left": left}


def remove_files(user: str, dirs: tuple[str, ...], seconds: float) -> dict:
    """Remove what `user` owns at the top of `dirs` (files, links, whole trees), within `seconds`
    in all; return how many entries were found and whether every removal finished."""
    uid, _ = ids(user)
    found, finished = 0, True
    deadline = time.monotonic() + seconds
    for top in dirs:
        try:
            with os.scandir(os.fsencode(top)) as entries:
                mine = [e.path for e in entries if _uid_of(e) == uid]
        except OSError:
            continue
        found += len(mine)
        for start in range(0, len(mine), 500):
            left = deadline - time.monotonic()
            if left <= 1:
                return {"found": found, "finished": False}
            try:
                subprocess.run(
                    [
                        "/bin/rm",
                        "-rf",
                        "--one-file-system",
                        "--",
                        *mine[start : start + 500],
                    ],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=left,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError):
                finished = False
    return {"found": found, "finished": finished}


def _uid_of(entry: os.DirEntry) -> int | None:
    try:
        return entry.stat(follow_symlinks=False).st_uid
    except OSError:
        return None
