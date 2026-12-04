"""Running the submitted checker on one package or one session, as an unprivileged user.

Each run starts in a fresh folder with an opaque random name that holds a copy of the package,
as one of the lane users (nc0, nc1, ...), in its own session, under prlimit (address space,
processes, file size, no core). One monitor thread watches the resident memory of every lane
user and the free space of the run folders. After each run every task of the lane user is
ended and its System V IPC objects are removed, so nothing a run leaves behind reaches a later
run.
"""

import json
import os
import pwd
import queue
import secrets
import shutil
import signal
import subprocess
import threading
import time
from dataclasses import dataclass

PROGRAM = "/app/rebuild/noir-check"
RUNS = "/var/lib/noircheck/runs"
PACKAGE_SECONDS = 10.0
FIRST_CHECK_SECONDS = 10.0
LATER_CHECK_SECONDS = 2.0
OUTPUT_BYTES = 8 << 20
MAX_DIAGNOSTICS = 1000
FILE_BYTES = 256 << 20
PROCESSES = 256
CLEANUP_SECONDS = 3.0
MONITOR_INTERVAL = 0.1


@dataclass(frozen=True)
class Limits:
    address_space: int
    resident: int


# The submitted checker: 2 GiB of address space per process and 2 GiB resident across its
# processes. The reference (nargo behind its shim) runs with more room, so a limit is never the
# reason its report differs from the recorded one.
CANDIDATE = Limits(address_space=2 << 30, resident=2 << 30)
REFERENCE = Limits(address_space=16 << 30, resident=6 << 30)

FIELDS = (
    ("severity", str),
    ("file", str),
    ("line", int),
    ("column", int),
    ("message", str),
)


class RunFailed(Exception):
    """The submitted program failed this run (crash, limit, or output that does not parse)."""


def _limited(args, limits):
    """The command line under prlimit, which sets the limits and then runs the program."""
    return [
        "/usr/bin/prlimit",
        f"--as={limits.address_space}",
        f"--fsize={FILE_BYTES}",
        f"--nproc={PROCESSES}",
        "--core=0",
        "--",
    ] + list(args)


def lane_user(lane):
    return pwd.getpwnam(f"nc{lane}")


# ------------------------------------------------------------------ tasks of a lane user
def _read(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        return b""


def _state(stat_text):
    """The state letter from /proc/.../stat (the field after the parenthesised name)."""
    end = stat_text.rfind(b")")
    if end < 0:
        return ""
    return stat_text[end + 2 : end + 3].decode("ascii", "replace")


def _alive(pid):
    """True when some task of the process is not a zombie (a thread can outlive its leader)."""
    try:
        tids = os.listdir(f"/proc/{pid}/task")
    except OSError:
        return _state(_read(f"/proc/{pid}/stat")) not in ("Z", "X", "")
    return any(
        _state(_read(f"/proc/{pid}/task/{t}/stat")) not in ("Z", "X", "") for t in tids
    )


def _uids(status):
    """The real, effective, saved and filesystem uids from /proc/PID/status.

    Read from the status text rather than the directory's owner, which a process can turn to
    root by making itself non-dumpable.
    """
    for line in status.split(b"\n"):
        if line.startswith(b"Uid:"):
            try:
                return {int(x) for x in line.split()[1:]}
            except ValueError:
                return set()
    return set()


def _processes():
    """(pid, status text) for every process."""
    try:
        names = os.listdir("/proc")
    except OSError:
        return
    for name in names:
        if name.isdigit():
            yield int(name), _read(f"/proc/{name}/status")


def user_pids(uid):
    """Pids of the live processes that run as uid."""
    return [pid for pid, st in _processes() if uid in _uids(st) and _alive(pid)]


def _kill_pids(pids):
    for pid in pids:
        try:
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


_KILL_ALL = (
    "import os, signal\ntry:\n os.kill(-1, signal.SIGKILL)\nexcept OSError:\n pass\n"
)


def _kill_all_as(uid, gid):
    """kill(-1, SIGKILL) from a process of uid itself: every other task of that user at once."""
    try:
        subprocess.run(
            ["/usr/bin/python3", "-I", "-S", "-c", _KILL_ALL],
            user=uid,
            group=gid,
            extra_groups=[],
            env={"PATH": "/usr/bin:/bin"},
            cwd="/",
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=CLEANUP_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def end_user_processes(uid, gid=None):
    """End every task of uid. Returns the number of live processes still left (normally 0)."""
    deadline = time.monotonic() + CLEANUP_SECONDS
    if gid is not None:
        _kill_all_as(uid, gid)
    while True:
        left = user_pids(uid)
        if not left:
            return 0
        if time.monotonic() > deadline:
            return len(left)
        _kill_pids(left)
        time.sleep(0.02)


def remove_ipc(uid):
    """Remove the System V shared memory, message queues and semaphores uid owns or created."""
    for table, flag, id_col in (
        ("shm", "-m", "shmid"),
        ("msg", "-q", "msqid"),
        ("sem", "-s", "semid"),
    ):
        rows = _read(f"/proc/sysvipc/{table}").decode("ascii", "replace").split("\n")
        head = rows[0].split() if rows else []
        try:
            at_id, at_uid, at_cuid = (
                head.index(id_col),
                head.index("uid"),
                head.index("cuid"),
            )
        except ValueError:
            continue
        for row in rows[1:]:
            cols = row.split()
            if len(cols) <= max(at_id, at_uid, at_cuid):
                continue
            if str(uid) in (cols[at_uid], cols[at_cuid]):
                try:
                    subprocess.run(
                        ["/usr/bin/ipcrm", flag, cols[at_id]],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=CLEANUP_SECONDS,
                        check=False,
                    )
                except (OSError, subprocess.SubprocessError):
                    pass


def clean_lane(lane):
    """End every task of the lane user and remove its IPC objects; the count of tasks left."""
    pw = lane_user(lane)
    left = end_user_processes(pw.pw_uid, pw.pw_gid)
    remove_ipc(pw.pw_uid)
    return left


# ------------------------------------------------------------------ memory and disk
def _resident(pid, status):
    """Proportional resident bytes of a process (smaps_rollup), else its VmRSS."""
    for text, key in (
        (_read(f"/proc/{pid}/smaps_rollup"), b"Pss:"),
        (status, b"VmRSS:"),
    ):
        for line in text.split(b"\n"):
            if line.startswith(key):
                try:
                    return int(line.split()[1]) * 1024
                except (IndexError, ValueError):
                    return 0
    return 0


class Monitor:
    """One thread for all lanes: the resident memory of each watched user and the free disk.

    A user over its limit, or every watched user when the run folders' free space falls below
    the floor, is marked and its processes are killed; the run then fails with that reason.
    """

    def __init__(self):
        self.lock = threading.Lock()
        self.watched = {}
        self.reasons = {}
        self.disk_floor = None
        self.thread = None
        self.errors = 0

    def set_disk_floor(self, floor):
        self.disk_floor = floor

    def watch(self, uid, resident):
        with self.lock:
            self.watched[uid] = resident
            self.reasons.pop(uid, None)
            if self.thread is None:
                self.thread = threading.Thread(target=self._loop, daemon=True)
                self.thread.start()

    def release(self, uid):
        """Stop watching uid; return why its run was ended, or None."""
        with self.lock:
            self.watched.pop(uid, None)
            return self.reasons.pop(uid, None)

    def _mark(self, uid, reason):
        with self.lock:
            if uid in self.watched and uid not in self.reasons:
                self.reasons[uid] = reason

    def _free(self):
        try:
            st = os.statvfs(RUNS)
        except OSError:
            return None
        return st.f_bavail * st.f_frsize

    def check_once(self):
        with self.lock:
            watched = dict(self.watched)
        if not watched:
            return
        usage, pids = {}, {}
        for pid, status in _processes():
            for uid in _uids(status) & set(watched):
                usage[uid] = usage.get(uid, 0) + _resident(pid, status)
                pids.setdefault(uid, []).append(pid)
                break
        for uid, limit in watched.items():
            if usage.get(uid, 0) > limit:
                self._mark(uid, "memory")
                _kill_pids(pids.get(uid, []))
        free = self._free()
        if self.disk_floor is not None and free is not None and free < self.disk_floor:
            for uid in watched:
                self._mark(uid, "disk")
                _kill_pids(pids.get(uid, []))

    def _loop(self):
        while True:
            time.sleep(MONITOR_INTERVAL)
            try:
                self.check_once()
            except Exception:  # noqa: BLE001 - the monitor must keep running
                self.errors += 1


MONITOR = Monitor()


# ------------------------------------------------------------------ run folders
def new_run_folder():
    """A fresh folder path under RUNS whose name says nothing about the unit."""
    while True:
        base = os.path.join(RUNS, secrets.token_hex(12))
        if not os.path.lexists(base):
            return base


def prepare_folder(lane, files):
    pw = lane_user(lane)
    base = new_run_folder()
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
        "PYTHONDONTWRITEBYTECODE": "1",
    }


def _spawn(args, lane, cwd, home, tmp, extra_groups, stdin, limits):
    """Start the program as the lane user. Its OOM score is raised at once, so if the machine
    runs short of memory the kernel ends the submission's processes, not the checking
    program."""
    pw = lane_user(lane)
    proc = _popen(args, pw, cwd, home, tmp, extra_groups, stdin, limits)
    try:
        with open(f"/proc/{proc.pid}/oom_score_adj", "w") as f:
            f.write("1000")
    except OSError:
        pass
    return proc


def _popen(args, pw, cwd, home, tmp, extra_groups, stdin, limits):
    return subprocess.Popen(
        _limited(args, limits),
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


def _finish(proc, lane, base, threads):
    """End the run: every task of the lane user first, then the pipe threads, then the folder."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    clean_lane(lane)
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass
    for t in threads:
        t.join(timeout=5)
    shutil.rmtree(base, ignore_errors=True)


def _read_into(stream, sink, size, over):
    while True:
        b = stream.read1(65536) if hasattr(stream, "read1") else stream.read(65536)
        if not b:
            return
        size[0] += len(b)
        if size[0] > OUTPUT_BYTES:
            over.set()
            return
        sink(b)


# ------------------------------------------------------------------ output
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


def parse_list(items):
    if len(items) > MAX_DIAGNOSTICS:
        raise RunFailed("more diagnostics than the limit")
    return [parse_diagnostic(d) for d in items]


def parse_lines(data):
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as e:
        raise RunFailed("output is not UTF-8") from e
    items = []
    for line in text.split("\n"):
        if not line.strip():
            continue
        try:
            items.append(json.loads(line))
        except ValueError as e:
            raise RunFailed("a line is not JSON") from e
        if len(items) > MAX_DIAGNOSTICS:
            raise RunFailed("more diagnostics than the limit")
    return parse_list(items)


# ------------------------------------------------------------------ one package
def run_package(lane, files, extra_groups=(), limits=CANDIDATE):
    """Return the diagnostics the program printed for the package; RunFailed on failure.

    RunFailed carries "over the time limit" when the program ran out its time.
    """
    uid = lane_user(lane).pw_uid
    base, pkg, home, tmp = prepare_folder(lane, files)
    MONITOR.watch(uid, limits.resident)
    proc = _spawn(
        [PROGRAM, pkg], lane, pkg, home, tmp, extra_groups, subprocess.DEVNULL, limits
    )
    chunks, size = [], [0]
    over = threading.Event()
    t = threading.Thread(
        target=_read_into, args=(proc.stdout, chunks.append, size, over), daemon=True
    )
    t.start()
    timed_out = False
    try:
        proc.wait(timeout=PACKAGE_SECONDS)
    except subprocess.TimeoutExpired:
        timed_out = True
    finally:
        _finish(proc, lane, base, [t])
        reason = MONITOR.release(uid)
    if reason:
        raise RunFailed(f"over the {reason} limit")
    if timed_out:
        raise RunFailed("over the time limit")
    if over.is_set():
        raise RunFailed("over the output limit")
    if proc.returncode is not None and proc.returncode < 0:
        raise RunFailed(f"ended by signal {-proc.returncode}")
    return parse_lines(b"".join(chunks))


# ------------------------------------------------------------------ one session
def run_session(lane, files, steps, extra_groups=(), limits=CANDIDATE):
    """Return a list with one entry per check: a diagnostic list, or None once the run failed.

    Requests are written by a writer thread, so a program that stops reading its input only
    runs out its own time. Each check's time starts when its request is queued, and the next
    request is queued only after the reply to a check has been read.
    """
    uid = lane_user(lane).pw_uid
    base, pkg, home, tmp = prepare_folder(lane, files)
    MONITOR.watch(uid, limits.resident)
    proc = _spawn(
        [PROGRAM, "--session", pkg],
        lane,
        pkg,
        home,
        tmp,
        extra_groups,
        subprocess.PIPE,
        limits,
    )
    replies = queue.Queue()
    size = [0]
    over = threading.Event()
    pending = [b""]

    def sink(b):
        pending[0] += b
        while b"\n" in pending[0]:
            line, pending[0] = pending[0].split(b"\n", 1)
            if line.strip():
                replies.put(line)

    def reader():
        _read_into(proc.stdout, sink, size, over)
        replies.put(None)

    requests = queue.Queue()

    def writer():
        while True:
            item = requests.get()
            if item is None:
                break
            try:
                proc.stdin.write(item)
                proc.stdin.flush()
            except (OSError, ValueError):
                return
        try:
            proc.stdin.close()
        except (OSError, ValueError):
            pass

    tr = threading.Thread(target=reader, daemon=True)
    tw = threading.Thread(target=writer, daemon=True)
    tr.start()
    tw.start()
    results = []
    n_checks = sum(1 for s in steps if s.get("check"))
    try:
        for step in steps:
            requests.put((json.dumps(step) + "\n").encode("utf-8"))
            if not step.get("check"):
                continue
            limit = FIRST_CHECK_SECONDS if not results else LATER_CHECK_SECONDS
            try:
                line = replies.get(timeout=limit)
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
                results.append(parse_list(obj["diagnostics"]))
            except (ValueError, UnicodeDecodeError, RunFailed):
                break
    finally:
        requests.put(None)
        _finish(proc, lane, base, [tr, tw])
        MONITOR.release(uid)
    return results + [None] * (n_checks - len(results))
