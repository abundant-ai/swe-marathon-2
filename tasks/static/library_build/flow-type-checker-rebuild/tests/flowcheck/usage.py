"""The processes of one user (or one session) and their memory, measured the same way while
recording and while checking.

A process counts as long as one of its tasks (threads) is alive: a task is alive unless its state
is Z (a zombie) or X. So a process whose first thread has ended while others run is still found.
Tasks are found through /proc/PID/task/TID/status (the real uid) and .../stat (the session).

A process's memory is its proportional set size: Pss from smaps_rollup (or the sum of the Pss
lines of smaps where smaps_rollup is missing), read through one of its live tasks. Pss counts each
private page once and each shared page divided among the processes that map it, so the sum over a
group of processes counts every page they share once. When a process's Pss cannot be read (it has
made itself unreadable, for example), its resident size (VmRSS, from the status file anyone can
read) is used instead, which counts its shared pages in full and so can only overstate. Files a
user keeps in the shared-memory folders (/dev/shm, /dev/mqueue) hold memory while no process maps
them, so the checking program adds their allocated size (shm_bytes).

The disk measure counts, besides the files and folders a user owns, the regular files its
processes hold open with no name left (open_unnamed): a deleted temporary file keeps its blocks
until it is closed.
"""

import os
import stat

PROC = "/proc"
SHM_DIRS = ("/dev/shm", "/dev/mqueue")
SHM_ENTRIES = 100_000


def _fields(path):
    out = {}
    with open(path, encoding="utf-8", errors="replace") as h:
        for line in h:
            key, _, rest = line.partition(":")
            out[key] = rest.split()
    return out


def _session(path):
    with open(path, encoding="utf-8", errors="replace") as h:
        return int(h.read().rsplit(")", 1)[1].split()[3])


def tasks(uid=None, session=None):
    """{pid: [live task ids]} for every process that has a live task whose real uid is `uid`, or
    whose session is `session`."""
    found = {}
    for name in os.listdir(PROC):
        if not name.isdigit():
            continue
        tdir = os.path.join(PROC, name, "task")
        try:
            tids = os.listdir(tdir)
        except OSError:
            continue
        for tid in tids:
            if not tid.isdigit():
                continue
            base = os.path.join(tdir, tid)
            try:
                st = _fields(os.path.join(base, "status"))
                if st["State"][0] in ("Z", "X"):
                    continue
                if uid is not None and int(st["Uid"][0]) != uid:
                    continue
                if (
                    session is not None
                    and _session(os.path.join(base, "stat")) != session
                ):
                    continue
            except (OSError, ValueError, KeyError, IndexError):
                continue
            found.setdefault(int(name), []).append(int(tid))
    return found


def _pss_kb(base):
    """Pss in kB of the process whose task folder is `base`, or None when it cannot be read."""
    for name in ("smaps_rollup", "smaps"):
        try:
            with open(
                os.path.join(base, name), encoding="utf-8", errors="replace"
            ) as h:
                total, seen = 0, False
                for line in h:
                    if line.startswith("Pss:"):
                        total += int(line.split()[1])
                        seen = True
                if seen:
                    return total
        except (OSError, ValueError, IndexError):
            continue
    return None


def _rss_kb(base):
    try:
        return int(_fields(os.path.join(base, "status"))["VmRSS"][0])
    except (OSError, ValueError, KeyError, IndexError):
        return None


def pss_of(procs):
    """{pid: Pss in kB or None} for {pid: [live task ids]}."""
    out = {}
    for pid, tids in procs.items():
        out[pid] = None
        for tid in tids:
            got = _pss_kb(os.path.join(PROC, str(pid), "task", str(tid)))
            if got is not None:
                out[pid] = got
                break
    return out


def memory(procs, pss=None):
    """(bytes, method) for {pid: [live task ids]}. `pss` maps pid to Pss in kB where it was read
    elsewhere (by a process of the same user); missing or None values are read here, and failing
    that the resident size is used."""
    pss = dict(pss or {})
    missing = {p: t for p, t in procs.items() if pss.get(p) is None}
    pss.update({p: v for p, v in pss_of(missing).items() if v is not None})
    total, methods = 0, set()
    for pid, tids in procs.items():
        if pss.get(pid) is not None:
            total += pss[pid] * 1024
            methods.add("pss")
            continue
        for tid in tids:
            rss = _rss_kb(os.path.join(PROC, str(pid), "task", str(tid)))
            if rss is not None:
                total += rss * 1024
                methods.add("rss")
                break
    return total, "+".join(sorted(methods)) or "none"


def shm_bytes(uid, dirs=SHM_DIRS, limit=SHM_ENTRIES):
    """(allocated bytes of the files `uid` owns in the shared-memory folders, complete). The walk
    looks at every entry there, whoever owns it, up to `limit`; past that it stops and `complete`
    is False, and the checking program does not take the subtotal for the run's memory: so many
    entries already break the runs' limit on files and folders."""
    total, seen = 0, 0
    for base in dirs:
        if not os.path.isdir(base) or os.path.islink(base):
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            for name in dirnames + filenames:
                seen += 1
                if seen > limit:
                    return total, False
                try:
                    st = os.lstat(os.path.join(dirpath, name))
                except OSError:
                    continue
                if st.st_uid == uid:
                    total += st.st_blocks * 512
            dirnames[:] = [
                d for d in dirnames if not os.path.islink(os.path.join(dirpath, d))
            ]
    return total, True


def open_unnamed(procs, devices):
    """({(device, inode): allocated bytes}, hidden) for the regular files on the disks `devices`
    that the processes {pid: [live task ids]} hold open with no name left (a temporary file deleted
    while open keeps its blocks until it is closed). Read through /proc/PID/task/TID/fd of a live
    task, or /proc/PID/fd; `hidden` counts processes whose open files could not be read (a
    process that is not dumpable, for example)."""
    found, hidden = {}, 0
    for pid, tids in procs.items():
        names, fd_dir = None, None
        denied = False
        tries = [os.path.join(PROC, str(pid), "task", str(t), "fd") for t in tids]
        for fd_dir in [*tries, os.path.join(PROC, str(pid), "fd")]:
            try:
                names = os.listdir(fd_dir)
                break
            except FileNotFoundError:
                continue
            except OSError:
                denied = True
                continue
        if names is None:
            hidden += denied
            continue
        for name in names:
            try:
                st = os.stat(os.path.join(fd_dir, name))
            except OSError:
                continue
            if stat.S_ISREG(st.st_mode) and st.st_nlink == 0 and st.st_dev in devices:
                found[(st.st_dev, st.st_ino)] = st.st_blocks * 512
    return found, hidden
