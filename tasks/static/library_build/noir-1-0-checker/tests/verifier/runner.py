"""Running the submitted checker on one package or one session, as an unprivileged user.

Each run starts in a fresh folder that holds a copy of the package, as one of the lane users
(nc0, nc1, ...), in its own process group, with limits on time, memory, processes, file size
and output. Whatever the lane user left running is ended after the run.
"""

import json
import os
import pwd
import queue
import shutil
import signal
import subprocess
import threading
import time

PROGRAM = "/app/rebuild/noir-check"
RUNS = "/var/lib/noircheck/runs"
PACKAGE_SECONDS = 10.0
FIRST_CHECK_SECONDS = 10.0
LATER_CHECK_SECONDS = 2.0
MEMORY_BYTES = 2 << 30
OUTPUT_BYTES = 8 << 20
FILE_BYTES = 256 << 20
PROCESSES = 256

FIELDS = (
    ("severity", str),
    ("file", str),
    ("line", int),
    ("column", int),
    ("message", str),
)


class RunFailed(Exception):
    """The submitted program failed this run (crash, limit, or output that does not parse)."""


def _limited(args):
    """The command line under prlimit, which sets the limits and then runs the program."""
    return [
        "/usr/bin/prlimit",
        f"--as={MEMORY_BYTES}",
        f"--fsize={FILE_BYTES}",
        f"--nproc={PROCESSES}",
        "--core=0",
        "--",
    ] + list(args)


def lane_user(lane):
    return pwd.getpwnam(f"nc{lane}")


def end_user_processes(uid):
    """End every process owned by uid (they all belong to the lane that just ran)."""
    for _ in range(5):
        found = False
        for pid in os.listdir("/proc"):
            if not pid.isdigit():
                continue
            try:
                if os.stat("/proc/" + pid).st_uid == uid:
                    found = True
                    os.kill(int(pid), signal.SIGKILL)
            except (FileNotFoundError, ProcessLookupError, PermissionError):
                pass
        if not found:
            return
        time.sleep(0.05)


def prepare_folder(unit_id, lane, files):
    pw = lane_user(lane)
    base = os.path.join(RUNS, f"{unit_id}-{lane}")
    if os.path.lexists(base):
        shutil.rmtree(base)
    os.makedirs(base, mode=0o700)
    os.chown(base, pw.pw_uid, pw.pw_gid)
    pkg = os.path.join(base, "pkg")
    home = os.path.join(base, "home")
    tmp = os.path.join(base, "tmp")
    for d in (pkg, home, tmp):
        os.makedirs(d)
    for rel, text in files.items():
        path = os.path.join(pkg, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
    for dp, dns, fns in os.walk(base):
        for n in dns + fns:
            os.lchown(os.path.join(dp, n), pw.pw_uid, pw.pw_gid)
    return base, pkg, home, tmp


def _env(home, tmp):
    return {
        "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        "HOME": home,
        "TMPDIR": tmp,
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "TZ": "UTC",
    }


def _spawn(args, lane, cwd, home, tmp, extra_groups, stdin):
    pw = lane_user(lane)
    return subprocess.Popen(
        _limited(args),
        cwd=cwd,
        env=_env(home, tmp),
        stdin=stdin,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        user=pw.pw_uid,
        group=pw.pw_gid,
        extra_groups=list(extra_groups),
        start_new_session=True,
        close_fds=True,
    )


def _kill(proc):
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass


def parse_diagnostic(obj):
    if not isinstance(obj, dict):
        raise RunFailed("a diagnostic is not an object")
    out = {}
    for name, typ in FIELDS:
        v = obj.get(name)
        if typ is int and (isinstance(v, bool) or not isinstance(v, int)):
            raise RunFailed(f"field {name} is not an integer")
        if typ is str and not isinstance(v, str):
            raise RunFailed(f"field {name} is not a string")
        out[name] = v
    if out["severity"] not in ("error", "warning"):
        raise RunFailed("unknown severity")
    return out


def parse_lines(data):
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as e:
        raise RunFailed("output is not UTF-8") from e
    diags = []
    for line in text.split("\n"):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except ValueError as e:
            raise RunFailed("a line is not JSON") from e
        diags.append(parse_diagnostic(obj))
    return diags


def run_package(unit_id, lane, files, extra_groups=()):
    """Return the diagnostics the program printed for the package; RunFailed on failure."""
    base, pkg, home, tmp = prepare_folder(unit_id, lane, files)
    proc = _spawn(
        [PROGRAM, pkg], lane, pkg, home, tmp, extra_groups, subprocess.DEVNULL
    )
    chunks, size = [], [0]
    over = threading.Event()

    def reader():
        while True:
            b = (
                proc.stdout.read1(65536)
                if hasattr(proc.stdout, "read1")
                else proc.stdout.read(65536)
            )
            if not b:
                return
            size[0] += len(b)
            if size[0] > OUTPUT_BYTES:
                over.set()
                return
            chunks.append(b)

    t = threading.Thread(target=reader, daemon=True)
    t.start()
    try:
        proc.wait(timeout=PACKAGE_SECONDS)
    except subprocess.TimeoutExpired:
        _kill(proc)
        raise RunFailed("over the time limit")
    finally:
        _kill(proc)
        t.join(timeout=5)
        end_user_processes(lane_user(lane).pw_uid)
        shutil.rmtree(base, ignore_errors=True)
    if over.is_set():
        raise RunFailed("over the output limit")
    if proc.returncode is not None and proc.returncode < 0:
        raise RunFailed(f"ended by signal {-proc.returncode}")
    return parse_lines(b"".join(chunks))


def run_session(unit_id, lane, files, steps, extra_groups=()):
    """Return a list with one entry per check: a diagnostic list, or None once the run failed."""
    base, pkg, home, tmp = prepare_folder(unit_id, lane, files)
    proc = _spawn(
        [PROGRAM, "--session", pkg], lane, pkg, home, tmp, extra_groups, subprocess.PIPE
    )
    lines = queue.Queue()
    size = [0]

    def reader():
        buf = b""
        while True:
            b = (
                proc.stdout.read1(65536)
                if hasattr(proc.stdout, "read1")
                else proc.stdout.read(65536)
            )
            if not b:
                lines.put(None)
                return
            size[0] += len(b)
            if size[0] > OUTPUT_BYTES:
                lines.put(None)
                return
            buf += b
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                if line.strip():
                    lines.put(line)

    t = threading.Thread(target=reader, daemon=True)
    t.start()
    results = []
    n_checks = sum(1 for s in steps if s.get("check"))
    try:
        for step in steps:
            try:
                proc.stdin.write((json.dumps(step) + "\n").encode("utf-8"))
                proc.stdin.flush()
            except (BrokenPipeError, OSError):
                break
            if not step.get("check"):
                continue
            limit = FIRST_CHECK_SECONDS if not results else LATER_CHECK_SECONDS
            try:
                line = lines.get(timeout=limit)
            except queue.Empty:
                break
            if line is None:
                break
            try:
                obj = json.loads(line.decode("utf-8"))
                if not isinstance(obj, dict) or not isinstance(
                    obj.get("diagnostics"), list
                ):
                    raise RunFailed("a reply is not an object with diagnostics")
                results.append([parse_diagnostic(d) for d in obj["diagnostics"]])
            except (ValueError, UnicodeDecodeError, RunFailed):
                break
    finally:
        try:
            proc.stdin.close()
        except OSError:
            pass
        _kill(proc)
        t.join(timeout=5)
        end_user_processes(lane_user(lane).pw_uid)
        shutil.rmtree(base, ignore_errors=True)
    return results + [None] * (n_checks - len(results))
