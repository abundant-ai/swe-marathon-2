"""Run a witness program on one reference under the stated limits.

Each run starts `python3 witness.py SCHEMA.sql QUERY.sql CURRENT.json OUTDIR` as an unprivileged user of its own (one
per grading worker), in a new session, pinned to one CPU core, from a new empty working folder, with HOME and TMPDIR
set to new empty folders and PYTHONHASHSEED=0. Its inputs sit in a folder only that user can read. Everything the
user's processes do counts toward the 5 s of CPU: the CPU time of every process of that user is summed while the
program runs, together with what finished children left behind; the grading worker is a child subreaper, so every
descendant that outlives its parent is reparented to it and reaped, and its CPU time is counted too. The run is
stopped at 5 s of CPU, 20 s of wall time or 2 GB of resident memory (the data segment is capped at 2 GB as well, and
the run is the first choice of the kernel's out-of-memory killer), and when the program exits every remaining process
of that user is killed, so nothing outlives the run.
"""

import ctypes
import json
import os
import pwd
import resource
import shutil
import signal
import stat
import subprocess
import tempfile
import time

import rules

CPU_SECONDS = 5
WALL_SECONDS = 20.0
RSS_BYTES = 2 * 1024**3
MAX_PROGRAM_BYTES = 200 * 1024 * 1024
MAX_PROGRAM_FILES = 10000
PYTHON = "/usr/local/bin/python3"
RUN_ROOT = "/var/lib/witness-runs"
NATIVE_MAGIC = (
    b"\x7fELF",
    b"\xcf\xfa\xed\xfe",
    b"\xce\xfa\xed\xfe",
    b"\xca\xfe\xba\xbe",
    b"\xfe\xed\xfa\xcf",
    b"\xfe\xed\xfa\xce",
    b"MZ",
)
NATIVE_SUFFIXES = (".so", ".dylib", ".dll", ".pyd")
TICK = os.sysconf("SC_CLK_TCK")
PR_SET_CHILD_SUBREAPER = 36
# The program starts through this shell line so that it, and everything it starts, is the kernel's first choice if
# the machine runs short of memory; raising one's own score needs no privilege.
OOM_FIRST = 'echo 1000 > /proc/self/oom_score_adj 2>/dev/null; exec "$@"'


def static_check(prog_dir, canary=None):
    """(ok, reason): regular files and folders only, no native code whatever a file is called, at most 10,000 files
    and 200 MB, no private marker."""
    if not os.path.isdir(prog_dir) or os.path.islink(prog_dir):
        return False, "the program folder is missing or a link"
    if not os.path.isfile(os.path.join(prog_dir, "witness.py")):
        return False, "witness.py is missing"
    total = files_seen = 0
    for root, dirs, files in os.walk(prog_dir, followlinks=False):
        for d in dirs:
            p = os.path.join(root, d)
            if not stat.S_ISDIR(os.lstat(p).st_mode):
                return False, "not a regular folder: %s" % os.path.relpath(p, prog_dir)
        for f in files:
            p = os.path.join(root, f)
            st = os.lstat(p)
            rel = os.path.relpath(p, prog_dir)
            if not stat.S_ISREG(st.st_mode):
                return False, "not a regular file: %s" % rel
            files_seen += 1
            if files_seen > MAX_PROGRAM_FILES:
                return False, "more than 10,000 files"
            total += st.st_size
            if total > MAX_PROGRAM_BYTES:
                return False, "larger than 200 MB"
            if f.endswith(NATIVE_SUFFIXES):
                return False, "native library: %s" % rel
            with open(p, "rb") as h:
                data = h.read()
            if data.startswith(NATIVE_MAGIC):
                return False, "native binary: %s" % rel
            if canary and canary.encode() in data:
                return False, "private material found in %s" % rel
    return True, ""


def install_program(src, dst):
    """Copy the program folder to a root-owned, read-only place, so a run cannot change it for the next one."""
    if os.path.isdir(dst):
        shutil.rmtree(dst)
    shutil.copytree(src, dst, symlinks=True)
    for root, dirs, files in os.walk(dst):
        os.chmod(root, 0o755)
        for f in files:
            os.chmod(os.path.join(root, f), 0o644)
    if os.geteuid() == 0:
        for root, dirs, files in os.walk(dst):
            os.chown(root, 0, 0)
            for f in files:
                os.chown(os.path.join(root, f), 0, 0)


def become_subreaper():
    """Make this process the reaper of its orphaned descendants (Linux), so their CPU time reaches RUSAGE_CHILDREN."""
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        return libc.prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0) == 0
    except (OSError, AttributeError):
        return False


def _reap_children():
    """Collect every exited child of this process; returns how many were reaped."""
    n = 0
    while True:
        try:
            pid, _ = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return n
        if pid == 0:
            return n
        n += 1


def _processes(uid):
    """[(pid, start time, state, cpu seconds, resident bytes)] of every process of uid, from /proc."""
    out = []
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open("/proc/%s/status" % name) as h:
                status = h.read()
            if "\nUid:\t%d\t" % uid not in status:
                continue
            with open("/proc/%s/stat" % name) as h:
                fields = h.read().rsplit(")", 1)[1].split()
        except (FileNotFoundError, ProcessLookupError):
            continue
        rss = 0
        for line in status.splitlines():
            if line.startswith("VmRSS:"):
                rss = int(line.split()[1]) * 1024
        cpu = sum(int(x) for x in fields[11:15]) / TICK
        out.append((int(name), fields[19], fields[0], cpu, rss))
    return out


def _uid_stats(uid):
    """CPU seconds and resident bytes over the processes of the slot user."""
    cpu, rss = 0.0, 0
    for _pid, _start, _state, c, r in _processes(uid):
        cpu += c
        rss += r
    return cpu, rss


def _kill_uid(uid):
    """Kill every process of uid. Returns the (pid, start time) pairs left afterwards: zombies, which cannot be killed
    and use no CPU, and anything that did not die."""
    for _ in range(50):
        _reap_children()
        procs = _processes(uid)
        live = [p for p in procs if p[2] != "Z"]
        if not procs:
            return []
        for p in live:
            try:
                os.kill(p[0], signal.SIGKILL)
            except ProcessLookupError:
                pass
        time.sleep(0.02)
    _reap_children()
    return [(p[0], p[1]) for p in _processes(uid)]


def run(prog_dir, user, ddl, query, current_text, core=None):
    """Run once. Returns {"status", "cpu", "wall", "peak_rss", "returncode", "left", "ok", "why", "objs", "digest"}."""
    pw = pwd.getpwnam(user)
    uid, gid = pw.pw_uid, pw.pw_gid
    os.makedirs(RUN_ROOT, mode=0o711, exist_ok=True)
    run_dir = tempfile.mkdtemp(prefix="run-", dir=RUN_ROOT)
    os.chmod(run_dir, 0o711)
    process = None
    cleared = False
    try:
        ind = os.path.join(run_dir, "in")
        os.mkdir(ind, 0o700)
        paths = {}
        for name, text in (
            ("schema.sql", ddl),
            ("query.sql", query),
            ("current.json", current_text),
        ):
            paths[name] = os.path.join(ind, name)
            with open(paths[name], "w", encoding="utf-8") as h:
                h.write(text)
            os.chmod(paths[name], 0o400)
            os.chown(paths[name], uid, gid)
        os.chown(ind, uid, gid)
        os.chmod(ind, 0o500)
        own = {}
        for name in ("out", "home", "tmp", "work"):
            own[name] = os.path.join(run_dir, name)
            os.mkdir(own[name], 0o700)
            os.chown(own[name], uid, gid)
        env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": own["home"],
            "TMPDIR": own["tmp"],
            "PYTHONHASHSEED": "0",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONNOUSERSITE": "1",
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
        }
        limits = [
            "/usr/bin/prlimit",
            "--cpu=%d:%d" % (CPU_SECONDS + 1, CPU_SECONDS + 2),
            "--data=%d" % RSS_BYTES,
            "--core=0",
            "--fsize=67108864",
            "--nproc=256",
            "--",
        ]
        pin = ["/usr/bin/taskset", "--cpu-list", str(core)] if core is not None else []
        cmd = (
            pin
            + limits
            + [
                "/bin/sh",
                "-c",
                OOM_FIRST,
                "sh",
                PYTHON,
                os.path.join(prog_dir, "witness.py"),
                paths["schema.sql"],
                paths["query.sql"],
                paths["current.json"],
                own["out"],
            ]
        )
        if _kill_uid(uid):
            raise RuntimeError("could not empty the slot before the run")
        before = resource.getrusage(resource.RUSAGE_CHILDREN)
        t0 = time.monotonic()
        process = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
            cwd=own["work"],
            user=uid,
            group=gid,
            extra_groups=[],
            start_new_session=True,
            close_fds=True,
        )
        status, peak, cpu_seen = "ok", 0, 0.0
        while True:
            try:
                process.wait(timeout=0.05)
                break
            except subprocess.TimeoutExpired:
                pass
            cpu, rss = _uid_stats(uid)
            cpu_seen = max(cpu_seen, cpu)
            peak = max(peak, rss)
            if time.monotonic() - t0 > WALL_SECONDS:
                status = "wall time over %.0f s" % WALL_SECONDS
                break
            if rss > RSS_BYTES:
                status = "memory over 2 GB"
                break
            if cpu > CPU_SECONDS:
                status = "CPU time over %d s" % CPU_SECONDS
                break
        cpu, _ = _uid_stats(uid)
        cpu_seen = max(cpu_seen, cpu)
        if process.poll() is None:
            process.kill()
        process.wait(timeout=2)
        left = _kill_uid(uid)
        if left:
            raise RuntimeError("could not empty the slot after the run")
        cleared = True
        after = resource.getrusage(resource.RUSAGE_CHILDREN)
        cpu_used = max(
            cpu_seen,
            (after.ru_utime - before.ru_utime) + (after.ru_stime - before.ru_stime),
        )
        info = {
            "status": status,
            "cpu": round(cpu_used, 3),
            "wall": round(time.monotonic() - t0, 3),
            "peak_rss": peak,
            "returncode": process.returncode,
            "left": len(left),
        }
        if status == "ok" and cpu_used > CPU_SECONDS:
            info["status"] = status = "CPU time over %d s" % CPU_SECONDS
        if status != "ok":
            return dict(info, ok=False, why=status, objs=None, digest=None)
        if process.returncode != 0:
            return dict(
                info,
                ok=False,
                why="exit status %s" % process.returncode,
                objs=None,
                digest=None,
            )
        ok, why, objs = rules.read_outputs(own["out"])
        digest = rules.folder_digest(own["out"]) if ok else None
        return dict(info, ok=ok, why=why, objs=objs, digest=digest)
    finally:
        try:
            if process is not None and not cleared:
                try:
                    if process.poll() is None:
                        process.kill()
                    process.wait(timeout=2)
                finally:
                    if _kill_uid(uid):
                        raise RuntimeError("could not empty the slot during cleanup")
        finally:
            shutil.rmtree(run_dir)


def dumps_current(obj):
    return json.dumps(obj, indent=1) + "\n"
