"""Run the delivered engine over the private applications, as the unprivileged user `engine`, on
one CPU core, with no network, in a fresh working folder per run.

The stated pace is 1,000 applications in 60 s and a single application in 5 s, startup
included. Applications go in batches of 200 with 60 s each; a run also ends when the user's
processes hold more than 1 GiB of memory between them. The results of a run are kept up to the
first missing or malformed line. When a batch run ends early (a non-zero exit, a signal, the
time or the memory limit), the rest of that batch goes in groups of 10 with 15 s each; when a
group ends at a limit, each of its remaining applications runs on its own with 10 s, and when a
group exits early, the application it stopped at runs on its own before the group goes on. An
application that ends a run on its own is passed over. All runs share one time budget;
applications not reached within it get no result.
"""

from __future__ import annotations

import json
import os
import pwd
import resource
import shutil
import signal
import subprocess
import tempfile
import time

USER = "engine"
BATCH = 200
BATCH_SECONDS = 60.0
GROUP = 10
GROUP_SECONDS = 15.0
SINGLE_SECONDS = 10.0
MEMORY_BYTES = 1 << 30
OUTPUT_BYTES = 64 << 20
POLL = 0.05
PR_SET_CHILD_SUBREAPER = 36
ENV = {
    "PATH": "/usr/local/bin:/usr/bin:/bin",
    "LANG": "C.UTF-8",
    "LC_ALL": "C.UTF-8",
    "PYTHONDONTWRITEBYTECODE": "1",
    "OMP_NUM_THREADS": "1",
    "OPENBLAS_NUM_THREADS": "1",
    "MKL_NUM_THREADS": "1",
}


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


def end_user(uid: int) -> None:
    """SIGKILL every live process of the user until none is left (bounded). Zombies (state Z) and
    dead entries (X) hold nothing and cannot be killed again, so they are not waited for."""
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        reap()
        left = []
        for pid in os.listdir("/proc"):
            if not pid.isdigit():
                continue
            try:
                if os.stat(f"/proc/{pid}").st_uid != uid:
                    continue
                with open(f"/proc/{pid}/stat", encoding="ascii", errors="replace") as f:
                    if state_of(f.read()) in ("Z", "X"):
                        continue
                left.append(int(pid))
            except OSError:
                continue
        if not left:
            return
        for pid in left:
            try:
                os.kill(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        time.sleep(0.05)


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
        resource.setrlimit(resource.RLIMIT_FSIZE, (OUTPUT_BYTES, OUTPUT_BYTES))
        resource.setrlimit(resource.RLIMIT_NPROC, (256, 256))
        resource.setrlimit(resource.RLIMIT_NOFILE, (1024, 1024))
        resource.setrlimit(resource.RLIMIT_AS, (4 << 30, 4 << 30))
        os.setgroups([])
        os.setgid(gid)
        os.setuid(uid)
        os.chdir(home)

    return apply


def run_once(program: str, lines: list[str], seconds: float) -> tuple[list[str], str]:
    """One run of the program over `lines`; (its output lines, how it ended)."""
    uid, gid = _ids()
    home = tempfile.mkdtemp(prefix="run-", dir="/tmp")
    os.chown(home, uid, gid)
    os.chmod(home, 0o700)
    env = dict(ENV, HOME=home, TMPDIR=home)
    stdin_path = os.path.join(home, ".input")
    with open(stdin_path, "w", encoding="utf-8") as f:
        f.writelines(line + "\n" for line in lines)
    out_fd, out_path = tempfile.mkstemp(prefix="out-", dir="/var/lib/engine-check")
    how = "finished"
    try:
        with open(stdin_path, "rb") as stdin:
            os.unlink(stdin_path)
            try:
                proc = subprocess.Popen(
                    [program],
                    stdin=stdin,
                    stdout=out_fd,
                    stderr=subprocess.DEVNULL,
                    env=env,
                    # the check is single-threaded, so the child set-up is safe
                    preexec_fn=_limits(uid, gid, home),  # noqa: PLW1509
                    close_fds=True,
                )
            except OSError as exc:
                return [], f"could not start: {exc.__class__.__name__}"
        deadline = time.monotonic() + seconds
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
        end_user(uid)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        reap()
        os.close(out_fd)
        out_fd = -1
        with open(out_path, "rb") as f:
            data = f.read(OUTPUT_BYTES)
        text = data.decode("utf-8", "replace")
        return text.split("\n"), how
    finally:
        if out_fd >= 0:
            os.close(out_fd)
        try:
            os.unlink(out_path)
        except OSError:
            pass
        end_user(uid)
        reap()
        shutil.rmtree(home, ignore_errors=True)
        sweep_files(uid)


def parse(line: str, app_id: str):
    try:
        obj = json.loads(line)
    except ValueError:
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
    """Results for every application (None where there is none) and a record of the runs."""
    results: list = [None] * len(apps)
    record = {
        "runs": 0,
        "ended": {},
        "runs_by_kind": {},
        "batches_split": 0,
        "passed_over": 0,
        "not_reached": 0,
        "subreaper": become_subreaper(),
    }
    started = time.monotonic()
    for b0 in range(0, len(apps), BATCH):
        b1 = min(b0 + BATCH, len(apps))
        work = [(b0, b1, "batch")]
        while work:
            lo, hi, kind = work.pop(0)
            left = budget - (time.monotonic() - started)
            if left <= 1:
                pending = (hi - lo) + sum(h - lo2 for lo2, h, _k in work)
                record["not_reached"] += pending + (len(apps) - b1)
                return results, record
            n = hi - lo
            out, how = run_once(program, apps[lo:hi], min(left, seconds_for(kind, n)))
            record["runs"] += 1
            record["ended"][how] = record["ended"].get(how, 0) + 1
            record["runs_by_kind"][kind] = record["runs_by_kind"].get(kind, 0) + 1
            if how.startswith("could not start"):
                pending = (hi - lo) + sum(h - lo2 for lo2, h, _k in work)
                record["not_reached"] += pending + (len(apps) - b1)
                return results, record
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
                # the run ended cleanly without a result for every application: what it did
                # give, line by line, stands; the rest have none
                for j in range(k, min(n, len(out))):
                    results[lo + j] = parse(out[j], ids[lo + j])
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
    return results, record
