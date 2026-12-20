"""Run the submitted predictor on one batch, as the unprivileged user `predict`.

The batch file is written into a fresh working folder owned by `predict`; `predict IN OUT` runs
there with no network (the checking machine has none), 4 GiB of address space per process, at
most 512 processes and threads of its user, 256 open files per process, 256 MiB per written file,
one thread per numeric library, a 10-second CPU budget for its whole process tree (measured, with
a hard per-process backstop) and 30 seconds of wall time. Orphaned children are re-parented to
this process (it is a child subreaper) so their CPU time is counted; when the predictor exits or
runs out of time, every process of `predict` is killed and reaped before the output is read, and
the working folder and whatever `predict` left in the shared temporary folders are removed
afterwards.

A failure to start the predictor that is not the predictor's own (any set-up step, or exec
failing for a reason other than the file's format or a missing interpreter) is reported to the
parent through a close-on-exec pipe and raised as LaunchFault after one retry.
"""

from __future__ import annotations

import ctypes
import errno
import json
import os
import pwd
import resource
import shutil
import signal
import stat
import tempfile
import time

PR_SET_CHILD_SUBREAPER = 36
CPU_BUDGET = 10.0
ADDRESS_SPACE = 4 << 30
WALL_BUDGET = 30.0
OUTPUT_LIMIT = 16 << 20
PROCESSES = 512
OPEN_FILES = 256
FILE_SIZE = 256 << 20
SHARED_TEMP = ("/tmp", "/var/tmp", "/dev/shm")
# exec errors that come from the delivered file itself (a script without an interpreter line, a
# missing interpreter, a binary for another machine): the predictor's own failure
OWN_EXEC_ERRORS = {errno.ENOEXEC, errno.ENOENT, errno.ENOTDIR, errno.ELOOP}

_libc = ctypes.CDLL(None, use_errno=True)


class LaunchFault(RuntimeError):
    """The checking machine could not start the predictor; not the predictor's fault."""


def become_subreaper() -> None:
    _libc.prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0)


def set_oom_score(value: int) -> None:
    try:
        with open("/proc/self/oom_score_adj", "w", encoding="ascii") as f:
            f.write(str(value))
    except OSError:
        pass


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


def remove_owned(uid: int) -> int:
    """Remove everything `predict` left at the top of the shared temporary folders."""
    removed = 0
    for top in SHARED_TEMP:
        try:
            names = os.listdir(top)
        except OSError:
            continue
        for name in names:
            path = os.path.join(top, name)
            try:
                st = os.lstat(path)
            except OSError:
                continue
            if st.st_uid != uid:
                continue
            try:
                if stat.S_ISDIR(st.st_mode):
                    shutil.rmtree(path)
                else:
                    os.unlink(path)
                removed += 1
            except OSError:
                pass
    return removed


def _launch(exe: str, workdir: str, inp: str, out: str, pw) -> tuple[int, int]:
    """Fork the predictor. Returns (pid, read end of the status pipe)."""
    rfd, wfd = os.pipe2(os.O_CLOEXEC)
    pid = os.fork()
    if pid == 0:
        stage = "setup"
        try:
            os.close(rfd)
            os.setsid()
            set_oom_score(1000)
            resource.setrlimit(resource.RLIMIT_AS, (ADDRESS_SPACE, ADDRESS_SPACE))
            resource.setrlimit(resource.RLIMIT_NPROC, (PROCESSES, PROCESSES))
            resource.setrlimit(resource.RLIMIT_CPU, (12, 15))
            resource.setrlimit(resource.RLIMIT_FSIZE, (FILE_SIZE, FILE_SIZE))
            resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
            resource.setrlimit(resource.RLIMIT_NOFILE, (OPEN_FILES, OPEN_FILES))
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
            if fd > 2:
                os.close(fd)
            stage = "exec"
            os.execve(exe, [exe, inp, out], env)
        except OSError as e:
            try:
                os.write(wfd, f"{stage} {e.errno or 0}".encode())
            except OSError:
                pass
        except BaseException:  # noqa: BLE001 - the child reports and leaves, whatever failed
            try:
                os.write(wfd, f"{stage} 0".encode())
            except OSError:
                pass
        finally:
            os._exit(127)
    os.close(wfd)
    return pid, rfd


def _launch_status(rfd: int) -> tuple[str, int] | None:
    """None when the exec succeeded (the pipe closed empty), else (stage, errno)."""
    try:
        data = b""
        while True:
            chunk = os.read(rfd, 64)
            if not chunk:
                break
            data += chunk
    finally:
        os.close(rfd)
    if not data:
        return None
    stage, _, code = data.decode("ascii", "replace").partition(" ")
    try:
        return stage, int(code)
    except ValueError:
        return stage, 0


def run_batch(exe: str, work: str, lines: list[str], user: str) -> dict:
    """Run one batch; retries a launch fault once, then raises LaunchFault. `spent` is the time of
    the attempt that ran, from its start to the removal of everything the predictor left; a
    launch fault's attempt is not counted."""
    for attempt in range(2):
        began = time.monotonic()
        result = _run_once(exe, work, lines, user)
        if "launch_fault" not in result:
            result["spent"] = round(time.monotonic() - began, 3)
            return result
        if attempt == 0:
            time.sleep(1.0)
    raise LaunchFault(result["launch_fault"])


def _run_once(exe: str, work: str, lines: list[str], user: str) -> dict:
    pw = pwd.getpwnam(user)
    workdir = tempfile.mkdtemp(prefix="batch-", dir=work)
    try:
        os.chmod(workdir, 0o700)
        os.chown(workdir, pw.pw_uid, pw.pw_gid)
        inp = os.path.join(workdir, "in.jsonl")
        out = os.path.join(workdir, "out.jsonl")
        fd = os.open(inp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o400)
        try:
            data = "".join(lines).encode("utf-8")
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view) :]
            os.fchown(fd, pw.pw_uid, pw.pw_gid)
        finally:
            os.close(fd)
        before = children_cpu()
        start = time.monotonic()
        pid, rfd = _launch(exe, workdir, inp, out, pw)
        launch = _launch_status(rfd)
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
                break
            time.sleep(0.01)
        wall = time.monotonic() - start
        if wall > WALL_BUDGET:
            timed_out = True
        kill_user(pw.pw_uid)
        try:
            os.waitpid(pid, 0)
        except ChildProcessError:
            pass
        reap()
        used = children_cpu() - before
        result = {"cpu": round(used, 3), "wall": round(wall, 3), "timed_out": timed_out}
        if launch is not None:
            stage, code = launch
            if stage == "exec" and code in OWN_EXEC_ERRORS:
                result["exit"] = 127
                result["start_error"] = os.strerror(code)
            else:
                return {
                    "launch_fault": f"{stage}: {os.strerror(code) if code else 'error'}"
                }
        if status is not None:
            result["exit"] = os.waitstatus_to_exitcode(status)
        over = timed_out or used > CPU_BUDGET
        result["over_budget"] = over
        preds: dict = {}
        repeated: set = set()
        if not over:
            preds, repeated = read_output(out)
        result["predictions"] = preds
        result["repeated"] = repeated
        return result
    finally:
        kill_user(pw.pw_uid)
        shutil.rmtree(workdir, ignore_errors=True)
        remove_owned(pw.pw_uid)


def read_output(path: str) -> tuple[dict, set]:
    """The predictions by id, and the ids that were answered more than once. A missing, linked,
    special or oversize output file gives no predictions."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return {}, set()
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode):
            return {}, set()
        data = f.read(OUTPUT_LIMIT + 1)
    if len(data) > OUTPUT_LIMIT:
        return {}, set()
    preds: dict = {}
    repeated: set = set()
    for line in data.splitlines():
        try:
            row = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(row, dict) and isinstance(row.get("id"), str):
            if row["id"] in preds:
                repeated.add(row["id"])
            else:
                preds[row["id"]] = row.get("cycles")
    return preds, repeated
