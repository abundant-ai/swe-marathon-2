"""Run the submitted predictor on one batch, as the unprivileged user `predict`.

The batch file is written into an empty working folder owned by `predict`; `predict IN OUT` runs
there on one CPU, with no network (the checking machine has none), 4 GiB of address space per
process, at most 64 processes, one thread per numeric library, and a 10-second CPU budget for its
whole process tree (measured, with a hard per-process backstop) and 30 seconds of wall time.
Orphaned children are re-parented to this process (it is a child subreaper) so their CPU time is
counted; when the predictor exits or runs out of time, every process of `predict` is killed and
reaped before the output is read.
"""

from __future__ import annotations

import ctypes
import json
import os
import pwd
import resource
import signal
import stat
import time

PR_SET_CHILD_SUBREAPER = 36
CPU_BUDGET = 10.0
ADDRESS_SPACE = 4 << 30
WALL_BUDGET = 30.0
OUTPUT_LIMIT = 16 << 20

_libc = ctypes.CDLL(None, use_errno=True)


def become_subreaper() -> None:
    _libc.prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0)


def user_pids(uid: int) -> list[int]:
    out = []
    for name in os.listdir("/proc"):
        if name.isdigit():
            try:
                if os.stat(f"/proc/{name}").st_uid == uid:
                    out.append(int(name))
            except OSError:
                pass
    return out


def kill_user(uid: int) -> int:
    rounds = 0
    for _ in range(50):
        pids = user_pids(uid)
        if not pids:
            break
        rounds += 1
        for p in pids:
            try:
                os.kill(p, signal.SIGKILL)
            except OSError:
                pass
        reap()
        time.sleep(0.05)
    reap()
    return rounds


def reap() -> None:
    while True:
        try:
            pid, _ = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return
        if pid == 0:
            return


def children_cpu() -> float:
    ru = resource.getrusage(resource.RUSAGE_CHILDREN)
    return ru.ru_utime + ru.ru_stime


def run_batch(exe: str, workdir: str, lines: list[str], user: str, cpu: int) -> dict:
    pw = pwd.getpwnam(user)
    os.makedirs(workdir, mode=0o700)
    os.chown(workdir, pw.pw_uid, pw.pw_gid)
    inp = os.path.join(workdir, "in.jsonl")
    out = os.path.join(workdir, "out.jsonl")
    with open(inp, "w", encoding="utf-8") as f:
        f.write("".join(lines))
    os.chown(inp, pw.pw_uid, pw.pw_gid)
    os.chmod(inp, 0o400)
    before = children_cpu()
    start = time.monotonic()
    pid = os.fork()
    if pid == 0:
        try:
            os.setsid()
            try:
                os.sched_setaffinity(0, {cpu})
            except OSError:
                pass  # CPU time is summed over threads either way
            resource.setrlimit(resource.RLIMIT_AS, (ADDRESS_SPACE, ADDRESS_SPACE))
            resource.setrlimit(resource.RLIMIT_NPROC, (64, 64))
            resource.setrlimit(resource.RLIMIT_CPU, (12, 15))
            resource.setrlimit(resource.RLIMIT_FSIZE, (256 << 20, 256 << 20))
            resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
            resource.setrlimit(resource.RLIMIT_NOFILE, (256, 256))
            os.chdir(workdir)
            os.setgroups([])
            os.setgid(pw.pw_gid)
            os.setuid(pw.pw_uid)
            env = {
                "PATH": "/usr/local/bin:/usr/bin:/bin",
                "HOME": workdir,
                "TMPDIR": workdir,
                "LANG": "C.UTF-8",
                "LC_ALL": "C.UTF-8",
                "OMP_NUM_THREADS": "1",
                "OPENBLAS_NUM_THREADS": "1",
                "MKL_NUM_THREADS": "1",
            }
            fd = os.open(os.devnull, os.O_RDWR)
            for target in (0, 1, 2):
                os.dup2(fd, target)
            os.execve(exe, [exe, inp, out], env)
        finally:
            os._exit(127)
    status = None
    timed_out = False
    while True:
        try:
            got, st = os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            break
        if got == pid:
            status = st
            break
        if time.monotonic() - start > WALL_BUDGET:
            timed_out = True
            break
        time.sleep(0.01)
    wall = time.monotonic() - start
    kill_user(pw.pw_uid)
    try:
        os.waitpid(pid, 0)
    except ChildProcessError:
        pass
    reap()
    used = children_cpu() - before
    result = {"cpu": round(used, 3), "wall": round(wall, 3), "timed_out": timed_out}
    if status is not None:
        result["exit"] = os.waitstatus_to_exitcode(status)
    over = timed_out or used > CPU_BUDGET
    result["over_budget"] = over
    preds: dict = {}
    if not over:
        preds = read_output(out)
    result["predictions"] = preds
    return result


def read_output(path: str) -> dict:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return {}
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode):
            return {}
        data = f.read(OUTPUT_LIMIT + 1)
    if len(data) > OUTPUT_LIMIT:
        return {}
    preds: dict = {}
    for line in data.splitlines():
        try:
            row = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if (
            isinstance(row, dict)
            and isinstance(row.get("id"), str)
            and row["id"] not in preds
        ):
            preds[row["id"]] = row.get("cycles")
    return preds
