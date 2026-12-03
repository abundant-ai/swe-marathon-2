"""Run a witness program on one reference under the stated limits.

Each run starts `python3 witness.py SCHEMA.sql QUERY.sql CURRENT.json OUTDIR` as an unprivileged user of its own (one
per grading worker), in a new session, pinned to one CPU core, from a new empty working folder, with HOME and TMPDIR
set to new empty folders and PYTHONHASHSEED=0. Everything the user's processes do counts toward the 5 s of CPU: the
CPU time of every live process of that user is summed while the program runs, together with what finished children
left behind. The run is stopped at 5 s of CPU, 10 s of wall time or 2 GB of resident memory, and when the program
exits every remaining process of that user is killed, so nothing outlives the run.
"""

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
WALL_SECONDS = 10.0
RSS_BYTES = 2 * 1024**3
MAX_PROGRAM_BYTES = 200 * 1024 * 1024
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


def static_check(prog_dir, canary=None):
    """(ok, reason): regular files and folders only, no native code, at most 200 MB, no private marker."""
    if not os.path.isdir(prog_dir) or os.path.islink(prog_dir):
        return False, "the program folder is missing or a link"
    if not os.path.isfile(os.path.join(prog_dir, "witness.py")):
        return False, "witness.py is missing"
    total = 0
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
            total += st.st_size
            if total > MAX_PROGRAM_BYTES:
                return False, "larger than 200 MB"
            if f.endswith(NATIVE_SUFFIXES):
                return False, "native library: %s" % rel
            with open(p, "rb") as h:
                data = h.read()
            if data.startswith(NATIVE_MAGIC) and not f.endswith(
                (".py", ".json", ".txt", ".md", ".sql", ".csv")
            ):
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


def _uid_stats(uid):
    """(cpu seconds, resident bytes, pids) over every live process of uid, from /proc."""
    cpu, rss, pids = 0.0, 0, []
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
        except OSError:
            continue
        pids.append(int(name))
        cpu += sum(int(x) for x in fields[11:15]) / TICK
        for line in status.splitlines():
            if line.startswith("VmRSS:"):
                rss += int(line.split()[1]) * 1024
    return cpu, rss, pids


def _kill_uid(uid):
    for _ in range(50):
        _, _, pids = _uid_stats(uid)
        if not pids:
            return
        for p in pids:
            try:
                os.kill(p, signal.SIGKILL)
            except OSError:
                pass
        time.sleep(0.02)


def run(prog_dir, user, ddl, query, current_text, core=None):
    """Run once. Returns {"status", "cpu", "wall", "peak_rss", "returncode", "ok", "why", "objs", "digest"}."""
    pw = pwd.getpwnam(user)
    uid, gid = pw.pw_uid, pw.pw_gid
    os.makedirs(RUN_ROOT, mode=0o711, exist_ok=True)
    run_dir = tempfile.mkdtemp(prefix="run-", dir=RUN_ROOT)
    os.chmod(run_dir, 0o711)
    try:
        ind = os.path.join(run_dir, "in")
        os.mkdir(ind, 0o755)
        paths = {}
        for name, text in (
            ("schema.sql", ddl),
            ("query.sql", query),
            ("current.json", current_text),
        ):
            paths[name] = os.path.join(ind, name)
            with open(paths[name], "w", encoding="utf-8") as h:
                h.write(text)
            os.chmod(paths[name], 0o644)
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
                PYTHON,
                os.path.join(prog_dir, "witness.py"),
                paths["schema.sql"],
                paths["query.sql"],
                paths["current.json"],
                own["out"],
            ]
        )
        _kill_uid(uid)
        before = resource.getrusage(resource.RUSAGE_CHILDREN)
        t0 = time.monotonic()
        p = subprocess.Popen(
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
                p.wait(timeout=0.05)
                break
            except subprocess.TimeoutExpired:
                pass
            cpu, rss, _ = _uid_stats(uid)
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
        cpu, _, _ = _uid_stats(uid)
        cpu_seen = max(cpu_seen, cpu)
        _kill_uid(uid)
        if p.poll() is None:
            p.kill()
        p.wait()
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
            "returncode": p.returncode,
        }
        if status == "ok" and cpu_used > CPU_SECONDS:
            info["status"] = status = "CPU time over %d s" % CPU_SECONDS
        if status != "ok":
            return dict(info, ok=False, why=status, objs=None, digest=None)
        if p.returncode != 0:
            return dict(
                info,
                ok=False,
                why="exit status %s" % p.returncode,
                objs=None,
                digest=None,
            )
        ok, why, objs = rules.read_outputs(own["out"])
        digest = rules.folder_digest(own["out"]) if ok else None
        return dict(info, ok=ok, why=why, objs=objs, digest=digest)
    finally:
        shutil.rmtree(run_dir, ignore_errors=True)


def dumps_current(obj):
    return json.dumps(obj, indent=1) + "\n"
