"""Run the delivered engine over the private applications, as the unprivileged user `engine`, on
one CPU core, with no network, in a fresh working folder per run.

Applications go in batches of 200 with 60 s each (the stated pace is 1,000 in 60 s); a run also
ends when the user's processes hold more than 1 GiB of memory between them. The results of a run
that ends early are kept up to the first missing or malformed line; the rest of the batch is run
again from the first application without a result, which is passed over if it alone ends a run.
All runs share one time budget; applications not reached within it get no result.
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
MIN_SECONDS = 10.0
MEMORY_BYTES = 1 << 30
OUTPUT_BYTES = 64 << 20
POLL = 0.05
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
    """SIGKILL every process of the user until none is left (bounded)."""
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        left = []
        for pid in os.listdir("/proc"):
            if not pid.isdigit():
                continue
            try:
                if os.stat(f"/proc/{pid}").st_uid == uid:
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


def run_all(
    program: str, apps: list[str], ids: list[str], budget: float
) -> tuple[list, dict]:
    """Results for every application (None where there is none) and a record of the runs."""
    results: list = [None] * len(apps)
    record = {"runs": 0, "ended": {}, "passed_over": 0, "not_reached": 0}
    started = time.monotonic()
    for b0 in range(0, len(apps), BATCH):
        i = b0
        end = min(b0 + BATCH, len(apps))
        while i < end:
            left = budget - (time.monotonic() - started)
            if left <= 1:
                record["not_reached"] += end - i + (len(apps) - end)
                return results, record
            n = end - i
            seconds = min(left, max(MIN_SECONDS, BATCH_SECONDS * n / BATCH))
            out, how = run_once(program, apps[i:end], seconds)
            record["runs"] += 1
            record["ended"][how] = record["ended"].get(how, 0) + 1
            if how.startswith("could not start"):
                record["not_reached"] += len(apps) - i
                return results, record
            k = 0
            while k < n and k < len(out):
                got = parse(out[k], ids[i + k])
                if got is None:
                    break
                results[i + k] = got
                k += 1
            if k == n:
                break
            if how == "finished" and k < n:
                # the run ended cleanly without a result for every application: what it did
                # give, line by line, stands; the rest have none
                for j in range(k, min(n, len(out))):
                    results[i + j] = parse(out[j], ids[i + j])
                break
            if k == 0:
                record["passed_over"] += 1
                i += 1
            else:
                i += k
    return results, record
