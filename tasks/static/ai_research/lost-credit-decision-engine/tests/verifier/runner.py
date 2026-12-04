"""Run the delivered engine over the private applications, as the unprivileged user `engine`, on
one CPU core, with no network, in a fresh working folder per run.

The engine is started as `/usr/local/bin/python3 /app/engine/decide`. Applications go in runs of
200 with 60 s each, start-up included; a run also ends when the user's processes hold more than
1 GiB of resident memory between them. A run's results are kept up to its first missing or
malformed line; a run that writes anything after its last result (beyond one final newline)
gives no results at all. When a run of 200 ends early (a non-zero exit, a signal, the time or the
memory limit), the rest of it goes in runs of 10 with 15 s each; when one of those ends at a
limit, each of its remaining applications runs on its own with 10 s, and when one exits early,
the application it stopped at runs on its own before the rest go on. An application that ends a
run on its own is passed over. A run that ends cleanly keeps its results up to its first missing or
malformed line; the applications after it get none and are not run again.

All runs share one budget of the engine's own run time: each run counts from the moment its process
is started to the moment it ends or is ended. The checking program's own work between runs (ending
processes, clearing folders, waiting before a retried start) does not count. Applications not
reached once the engine has used the budget get no result.

A failure of the machine rather than of the engine (no process could be created, a process of the
engine could not be ended, or the checking program's own work between runs taking so long that the
applications could not all be run) is raised as EvaluationError, so that no reward is written.
"""

from __future__ import annotations

import errno
import json
import os
import pwd
import resource
import shutil
import subprocess
import tempfile
import time

from . import sessionprocs

USER = "engine"
PYTHON = "/usr/local/bin/python3"
WORK = "/var/lib/engine-check"
BATCH = 200
BATCH_SECONDS = 60.0
GROUP = 10
GROUP_SECONDS = 15.0
SINGLE_SECONDS = 10.0
MEMORY_BYTES = 1 << 30
VIRTUAL_BYTES = 4 << 30
FILE_BYTES = 1 << 30
LINE_BYTES = 1 << 20
PROCESSES = 256
OPEN_FILES = 1024
POLL = 0.05
# the checking program's own time between runs, beyond the engine's run-time budget, after which
# the machine (not the engine) is taken to have failed
WALL_SLACK = 600.0
PR_SET_CHILD_SUBREAPER = 36
# errors of starting a process that come and go with the machine's load: retried, then raised
TRANSIENT = (errno.EAGAIN, errno.ENOMEM, errno.EMFILE, errno.ENFILE)
RETRY_WAITS = (0.5, 2.0, 5.0)
# errors that a missing or unusable delivered program causes
CANDIDATE = (errno.ENOENT, errno.EACCES, errno.ENOEXEC)
ENV = {
    "PATH": "/usr/local/bin:/usr/bin:/bin",
    "LANG": "C.UTF-8",
    "LC_ALL": "C.UTF-8",
    "PYTHONDONTWRITEBYTECODE": "1",
    "PYTHONHASHSEED": "0",
    "OMP_NUM_THREADS": "1",
    "OPENBLAS_NUM_THREADS": "1",
    "MKL_NUM_THREADS": "1",
}


class EvaluationError(Exception):
    """The check itself failed; no reward is written."""


def _ids():
    entry = pwd.getpwnam(USER)
    return entry.pw_uid, entry.pw_gid


def become_subreaper() -> bool:
    """Make this process the parent of the engine's orphaned processes, so that they can be
    reaped here instead of staying behind as zombies under a PID 1 that does not reap."""
    try:
        import ctypes

        libc = ctypes.CDLL(None, use_errno=True)
        return libc.prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0) == 0
    except (ImportError, OSError, AttributeError):
        return False


def reap() -> None:
    """Collect every child of this process that has exited."""
    while True:
        try:
            pid, _status = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return
        if pid == 0:
            return


def state_of(stat_text: str) -> str:
    """The state letter of a /proc/<pid>/stat line (the field after the parenthesised name)."""
    rest = stat_text.rpartition(")")[2].split()
    return rest[0] if rest else "?"


def _user_rss(uid: int) -> int:
    total = 0
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            with open(f"/proc/{pid}/status", "rb") as f:
                fields = dict(
                    line.split(b":", 1)
                    for line in f.read().splitlines()
                    if b":" in line
                )
        except OSError:
            continue
        try:
            if int(fields.get(b"Uid", b"-1").split()[1]) != uid:
                continue
            total += int(fields.get(b"VmRSS", b"0 kB").split()[0]) * 1024
        except (ValueError, IndexError):
            continue
    return total


def end_user(strict: bool = True) -> None:
    """SIGKILL every thread of the user, whatever its state (a process whose first thread has
    exited may run on in the others), from root and from a child dropped to the user, until none
    is left, reaping the user's orphans here. With `strict`, a thread still alive after that is a
    failure of the machine."""
    try:
        result = sessionprocs.end(USER, 10)
    finally:
        reap()
    if strict and result.get("left_alive"):
        raise EvaluationError(
            f"{result['left_alive']} thread(s) of the user {USER} could not be ended"
        )


def sweep_files(uid: int) -> None:
    """Remove what the user left at the top of the shared temporary folders."""
    for top in ("/tmp", "/var/tmp", "/dev/shm"):
        try:
            entries = list(os.scandir(top))
        except OSError:
            continue
        for e in entries:
            try:
                if e.stat(follow_symlinks=False).st_uid != uid:
                    continue
                if e.is_dir(follow_symlinks=False):
                    shutil.rmtree(e.path, ignore_errors=True)
                else:
                    os.unlink(e.path)
            except OSError:
                continue


def _limits(uid: int, gid: int, home: str):
    def apply():
        os.setsid()
        try:
            os.sched_setaffinity(0, {min(os.sched_getaffinity(0))})
        except (AttributeError, OSError):
            pass
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        resource.setrlimit(resource.RLIMIT_FSIZE, (FILE_BYTES, FILE_BYTES))
        resource.setrlimit(resource.RLIMIT_NPROC, (PROCESSES, PROCESSES))
        resource.setrlimit(resource.RLIMIT_NOFILE, (OPEN_FILES, OPEN_FILES))
        resource.setrlimit(resource.RLIMIT_AS, (VIRTUAL_BYTES, VIRTUAL_BYTES))
        os.setgroups([])
        os.setgid(gid)
        os.setuid(uid)
        os.chdir(home)

    return apply


def start(program: str, stdin, stdout, env: dict, setup):
    """Start the engine; (process, None), or (None, reason) when the delivered program cannot be
    started. Errors of the machine are retried, then raised as EvaluationError."""
    for attempt in range(len(RETRY_WAITS) + 1):
        try:
            proc = subprocess.Popen(
                [PYTHON, program],
                stdin=stdin,
                stdout=stdout,
                stderr=subprocess.DEVNULL,
                env=env,
                # the check is single-threaded, so the child set-up is safe
                preexec_fn=setup,  # noqa: PLW1509
                close_fds=True,
            )
            return proc, None
        except OSError as exc:
            name = errno.errorcode.get(exc.errno, str(exc.errno))
            if exc.errno in TRANSIENT and attempt < len(RETRY_WAITS):
                time.sleep(RETRY_WAITS[attempt])
                continue
            if exc.errno in CANDIDATE and exc.filename == program:
                return None, f"could not start: {name}"
            raise EvaluationError(
                f"the engine's process could not be started: {name}"
            ) from exc
        except subprocess.SubprocessError as exc:
            raise EvaluationError(
                f"the engine's process could not be set up: {exc}"
            ) from exc
    raise EvaluationError("the engine's process could not be started")


def read_output(path: str, n: int) -> tuple[list, bool]:
    """The output's lines as text.split("\\n") would give them, with one final empty element
    dropped: the first n of them (None for a line over LINE_BYTES), and whether anything follows
    them."""
    elems: list = []
    ended = True
    eof = False
    with open(path, "rb") as f:
        while len(elems) < n + 2:
            line = f.readline(LINE_BYTES + 1)
            if not line:
                eof = True
                break
            if len(line) > LINE_BYTES:
                while not line.endswith(b"\n"):
                    line = f.readline(LINE_BYTES + 1)
                    if not line:
                        break
                ended = line.endswith(b"\n")
                elems.append(None)
                continue
            ended = line.endswith(b"\n")
            elems.append(
                line[:-1].decode("utf-8", "replace")
                if ended
                else line.decode("utf-8", "replace")
            )
        else:
            eof = not f.read(1)
    if eof and ended:
        elems.append("")
    if eof and elems and elems[-1] == "":
        elems.pop()
    return elems[:n], len(elems) > n or not eof


def run_once(program: str, lines: list[str], seconds: float) -> tuple[list, str, float]:
    """One run of the program over `lines`; (its output lines, how it ended, its run time: from
    the start of its process to the end of the run)."""
    uid, gid = _ids()
    home = tempfile.mkdtemp(prefix="run-", dir="/tmp")
    os.chown(home, uid, gid)
    os.chmod(home, 0o700)
    env = dict(ENV, HOME=home, TMPDIR=home)
    in_fd, in_path = tempfile.mkstemp(prefix="in-", dir=WORK)
    with os.fdopen(in_fd, "w", encoding="utf-8") as f:
        f.writelines(line + "\n" for line in lines)
    out_fd, out_path = tempfile.mkstemp(prefix="out-", dir=WORK)
    how = "finished"
    try:
        stdin_fd = os.open(in_path, os.O_RDONLY | os.O_NOFOLLOW)
        os.unlink(in_path)
        try:
            proc, failed = start(
                program, stdin_fd, out_fd, env, _limits(uid, gid, home)
            )
        finally:
            os.close(stdin_fd)
        if proc is None:
            return [], failed, 0.0
        began = time.monotonic()
        deadline = began + seconds
        while True:
            try:
                proc.wait(timeout=POLL)
                if proc.returncode != 0:
                    how = f"exit status {proc.returncode}"
                break
            except subprocess.TimeoutExpired:
                pass
            if time.monotonic() > deadline:
                how = "time limit"
                break
            if _user_rss(uid) > MEMORY_BYTES:
                how = "memory limit"
                break
        ran = time.monotonic() - began
        end_user()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        reap()
        os.close(out_fd)
        out_fd = -1
        out, extra = read_output(out_path, len(lines))
        if extra:
            how = (
                "malformed output" if how == "finished" else how + ", malformed output"
            )
            return [], how, ran
        return out, how, ran
    finally:
        if out_fd >= 0:
            os.close(out_fd)
        for path in (in_path, out_path):
            try:
                os.unlink(path)
            except OSError:
                pass
        end_user(strict=False)
        shutil.rmtree(home, ignore_errors=True)
        sweep_files(uid)
        sessionprocs.remove_ipc(USER)


def parse(line, app_id: str):
    if line is None or len(line) > LINE_BYTES:
        return None
    try:
        obj = json.loads(line)
    except Exception:  # noqa: BLE001 - any line that does not decode is a malformed result
        return None
    if isinstance(obj, dict) and obj.get("application_id") == app_id:
        return obj
    return None


def seconds_for(kind: str, n: int) -> float:
    if kind == "single":
        return SINGLE_SECONDS
    if kind == "group":
        return GROUP_SECONDS
    return min(BATCH_SECONDS, max(SINGLE_SECONDS, BATCH_SECONDS * n / BATCH))


def run_all(
    program: str, apps: list[str], ids: list[str], budget: float
) -> tuple[list, dict]:
    """Results for every application (None where there is none) and a record of the runs.

    `budget` is the engine's own run time, summed over its runs. Applications are left unreached
    only once the engine has used it; if the checking program's own time between runs grows past
    WALL_SLACK beyond the budget first, the machine has failed and EvaluationError is raised."""
    results: list = [None] * len(apps)
    record = {
        "runs": 0,
        "ended": {},
        "runs_by_kind": {},
        "batches_split": 0,
        "passed_over": 0,
        "not_reached": 0,
        "not_started": 0,
        "malformed_runs": 0,
        "engine_seconds": 0.0,
        "subreaper": become_subreaper(),
    }
    started = time.monotonic()
    used = 0.0

    def unreached(lo, hi, work, b1):
        return (hi - lo) + sum(h - lo2 for lo2, h, _k in work) + (len(apps) - b1)

    for b0 in range(0, len(apps), BATCH):
        b1 = min(b0 + BATCH, len(apps))
        work = [(b0, b1, "batch")]
        while work:
            lo, hi, kind = work.pop(0)
            left = budget - used
            if left <= 1:
                record["not_reached"] += unreached(lo, hi, work, b1)
                record["engine_seconds"] = round(used, 1)
                return results, record
            if time.monotonic() - started > budget + WALL_SLACK:
                raise EvaluationError(
                    f"the checking machine took {time.monotonic() - started:.0f} s for "
                    f"{used:.0f} s of the engine's run time; "
                    f"{unreached(lo, hi, work, b1)} application(s) were not run"
                )
            n = hi - lo
            out, how, ran = run_once(
                program, apps[lo:hi], min(left, seconds_for(kind, n))
            )
            used += ran
            record["runs"] += 1
            record["ended"][how] = record["ended"].get(how, 0) + 1
            record["runs_by_kind"][kind] = record["runs_by_kind"].get(kind, 0) + 1
            if how.startswith("could not start"):
                record["not_started"] += unreached(lo, hi, work, b1)
                record["engine_seconds"] = round(used, 1)
                return results, record
            if "malformed output" in how:
                # output after the last result: the run gives nothing
                record["malformed_runs"] += 1
                continue
            k = 0
            while k < n and k < len(out):
                got = parse(out[k], ids[lo + k])
                if got is None:
                    break
                results[lo + k] = got
                k += 1
            if k == n:
                continue
            if how == "finished":
                # the run ended cleanly before giving a result for every application: its
                # results count up to the first missing or malformed line, the rest have none
                continue
            # the run ended early, before the result of application lo + k
            stop = lo + k
            if kind == "single":
                record["passed_over"] += 1
            elif kind == "batch":
                record["batches_split"] += 1
                work[:0] = [
                    (s, min(s + GROUP, hi), "group") for s in range(stop, hi, GROUP)
                ]
            elif how in ("time limit", "memory limit"):
                work[:0] = [(s, s + 1, "single") for s in range(stop, hi)]
            else:
                rest = [(stop + 1, hi, "group")] if stop + 1 < hi else []
                work[:0] = [(stop, stop + 1, "single"), *rest]
    record["engine_seconds"] = round(used, 1)
    return results, record
