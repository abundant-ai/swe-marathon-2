"""Running the submitted checker on one package or one session, as an unprivileged user.

Each run starts in a fresh folder with an opaque random name that holds a copy of the package,
as one of the lane users (nc0, nc1, ...), in its own session, under prlimit (address space,
processes, file size, no core). One monitor thread watches the resident memory of every lane
user, what each run adds to its folder (bytes and entries beyond the package it was given), and
the free space of the run folders' disk.
After each run every task of the lane user is ended, its keyrings are cleared and its System V
IPC objects are removed, so nothing a run leaves behind reaches a later run.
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
MESSAGE_BYTES = 4096
FILE_BYTES = 256 << 20
RUN_DISK_BYTES = 1 << 30
RUN_FILES = 100_000
PROCESSES = 256
CLEANUP_SECONDS = 3.0
MONITOR_INTERVAL = 0.1
DISK_EVERY = 5
SESSION_RESTARTS = 2
# The working image's PATH, so a delivered script finds the same interpreters (no RUSTUP_HOME or
# CARGO_HOME is set, so the Rust toolchain itself is not meant to be run while checking).
RUN_PATH = (
    "/usr/local/cargo/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
)


@dataclass(frozen=True)
class Limits:
    address_space: int
    resident: int
    seconds: float


# The submitted checker: 2 GiB of address space per process, 2 GiB resident across its
# processes, and the stated times. The reference (nargo behind its shim) runs with more room and
# five times the time, so neither a limit nor a slow machine is the reason its report differs
# from the recorded one.
CANDIDATE = Limits(address_space=2 << 30, resident=2 << 30, seconds=1.0)
REFERENCE = Limits(address_space=16 << 30, resident=6 << 30, seconds=5.0)

FIELDS = (
    ("severity", str),
    ("file", str),
    ("line", int),
    ("column", int),
    ("message", str),
)


class RunFailed(Exception):
    """The submitted program failed this run (crash, limit, or output that does not parse)."""


class HostFault(Exception):
    """The checking machine failed during a run (its run folders' disk ran low); never a score."""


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


# Run as the lane user: end every other task of that user, then clear its user and user-session
# keyrings (keyctl KEYCTL_CLEAR on KEY_SPEC_USER_KEYRING and KEY_SPEC_USER_SESSION_KEYRING), so a
# run cannot leave data there for the next one. Kernels or sandboxes without keyrings refuse the
# call, which is fine.
_KILL_ALL = (
    "import ctypes, os, signal\n"
    "try:\n os.kill(-1, signal.SIGKILL)\nexcept OSError:\n pass\n"
    "try:\n"
    " libc = ctypes.CDLL(None, use_errno=True)\n"
    " for ring in (-4, -5):\n"
    "  libc.syscall(ctypes.c_long(250), ctypes.c_long(7), ctypes.c_long(ring))\n"
    "except Exception:\n pass\n"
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


def folder_usage(folder, max_entries=RUN_FILES):
    """(allocated bytes, entries) under folder, without following links; the walk stops once
    it has seen more than max_entries entries."""
    total = entries = 0
    stack = [folder]
    while stack:
        top = stack.pop()
        try:
            it = list(os.scandir(top))
        except OSError:
            continue
        for e in it:
            entries += 1
            if entries > max_entries:
                return total, entries
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            total += st.st_blocks * 512
            if e.is_dir(follow_symlinks=False):
                stack.append(e.path)
    return total, entries


class Monitor:
    """One thread for all lanes: the resident memory of each watched user, the bytes and files
    under each watched run folder, and the free space of the run folders' disk.

    A user over its memory, or a run that has added more than RUN_DISK_BYTES or RUN_FILES entries
    to its folder (wherever in it: TMPDIR, HOME or the package), is marked and the user's
    processes are killed; the run then fails with that reason. When the disk itself runs low
    (below the floor) every watched user is marked "host" and killed: that is a fault of the
    checking machine, never of the submission.
    """

    def __init__(self):
        self.lock = threading.Lock()
        self.watched = {}
        self.reasons = {}
        self.disk_floor = None
        self.thread = None
        self.errors = 0
        self.ticks = 0

    def set_disk_floor(self, floor):
        self.disk_floor = floor

    def watch(self, uid, resident, folder=None):
        """Watch uid's memory and, when folder is given, what the run adds to it: its bytes and
        entries now (the package as given and the empty run folders) are the baseline."""
        baseline = folder_usage(folder) if folder is not None else (0, 0)
        with self.lock:
            self.watched[uid] = (resident, folder, baseline)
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
        self.ticks += 1
        usage, pids = {}, {}
        for pid, status in _processes():
            for uid in _uids(status) & set(watched):
                usage[uid] = usage.get(uid, 0) + _resident(pid, status)
                pids.setdefault(uid, []).append(pid)
                break
        for uid, (limit, _, _) in watched.items():
            if usage.get(uid, 0) > limit:
                self._mark(uid, "memory")
                _kill_pids(pids.get(uid, []))
        if self.ticks % DISK_EVERY == 0:
            for uid, (_, folder, (bytes0, entries0)) in watched.items():
                if folder is None:
                    continue
                used, entries = folder_usage(folder, RUN_FILES + entries0)
                if used - bytes0 > RUN_DISK_BYTES or entries - entries0 > RUN_FILES:
                    self._mark(uid, "disk")
                    _kill_pids(pids.get(uid, []))
        free = self._free()
        if self.disk_floor is not None and free is not None and free < self.disk_floor:
            for uid in watched:
                self._mark(uid, "host")
                _kill_pids(pids.get(uid, []))

    def _loop(self):
        while True:
            time.sleep(MONITOR_INTERVAL)
            try:
                self.check_once()
            except Exception:  # noqa: BLE001 - the monitor must keep running
                self.errors += 1


MONITOR = Monitor()


def _verdict(reason):
    """Turn a monitor reason into the exception for the run (None: no reason)."""
    if reason == "host":
        return HostFault("the run folders' disk fell below its floor during a run")
    if reason:
        return RunFailed(f"over the {reason} limit")
    return None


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
        "PATH": RUN_PATH,
        "HOME": home,
        "TMPDIR": tmp,
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "TZ": "UTC",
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


def _killpg(proc):
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        pass


def _finish(proc, lane, base, threads):
    """End the run: every task of the lane user first, then the pipe threads, then the folder."""
    _killpg(proc)
    clean_lane(lane)
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass
    for t in threads:
        t.join(timeout=5)
    shutil.rmtree(base, ignore_errors=True)


def _chunks(stream):
    while True:
        b = stream.read1(65536) if hasattr(stream, "read1") else stream.read(65536)
        if not b:
            return
        yield b


# ------------------------------------------------------------------ output
BLANK = b" \t\r"


class Lines:
    """Split a byte stream into its lines, for both forms of output.

    A blank line (empty, or only spaces, tabs and carriage returns) is dropped wherever it
    appears and counts toward no limit. A line is measured from its first byte that is not
    blank; one that grows past line_limit bytes is reported once as None, and the rest of it,
    up to its line break, is skipped. feed() returns the complete lines of a chunk; end() the
    last line if the stream ended without a line break.
    """

    def __init__(self, line_limit):
        self.limit = line_limit
        self.buf = bytearray()
        self.skipping = False

    def _take(self, part):
        if self.skipping:
            return []
        if not self.buf:
            part = part.lstrip(BLANK)
        if not part:
            return []
        if len(self.buf) + len(part) > self.limit:
            self.buf = bytearray()
            self.skipping = True
            return [None]
        self.buf += part
        return []

    def pending(self):
        return len(self.buf)

    def feed(self, data):
        out = []
        start = 0
        while True:
            nl = data.find(b"\n", start)
            if nl < 0:
                out += self._take(data[start:])
                return out
            out += self._take(data[start:nl])
            if self.buf:
                out.append(bytes(self.buf))
            self.buf = bytearray()
            self.skipping = False
            start = nl + 1

    def end(self):
        rest = bytes(self.buf) if self.buf and not self.skipping else None
        self.buf = bytearray()
        return rest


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
    if out["line"] < 1 or out["column"] < 1:
        raise RunFailed("a line or column below 1")
    if len(out["message"].encode("utf-8", "surrogatepass")) > MESSAGE_BYTES:
        raise RunFailed("a message over the size limit")
    return out


def parse_list(items):
    if len(items) > MAX_DIAGNOSTICS:
        raise RunFailed("more diagnostics than the limit")
    return [parse_diagnostic(d) for d in items]


def _not_json(name):
    raise ValueError(f"{name} is not JSON")


def _object(line):
    """One JSON object from a line of output (bytes); anything else is a failed run. The line
    must be UTF-8 and strict JSON (NaN and Infinity, which are not JSON, are refused), and a
    decoder failure of any kind (bad syntax, nesting too deep for the decoder, numbers it
    refuses, memory) fails the run rather than the checking program."""
    try:
        text = line.decode("utf-8")
    except UnicodeDecodeError as e:
        raise RunFailed("output is not UTF-8") from e
    s = text.strip(" \t\r")
    if not s.startswith("{"):
        raise RunFailed("a line is not a JSON object")
    try:
        obj = json.loads(s, parse_constant=_not_json)
    except (ValueError, RecursionError, MemoryError) as e:
        raise RunFailed("a line is not JSON") from e
    if not isinstance(obj, dict):
        raise RunFailed("a line is not a JSON object")
    return obj


def parse_lines(data):
    """The diagnostics of a package run's whole output (bytes)."""
    reader = Lines(len(data) + 1)
    lines = reader.feed(data)
    rest = reader.end()
    if rest is not None:
        lines.append(rest)
    if len(lines) > MAX_DIAGNOSTICS:
        raise RunFailed("more diagnostics than the limit")
    return parse_list([_object(line) for line in lines])


def parse_reply(line):
    obj = _object(line)
    if not isinstance(obj.get("diagnostics"), list):
        raise RunFailed("a reply is not an object with diagnostics")
    return parse_list(obj["diagnostics"])


# ------------------------------------------------------------------ one package
def run_package(lane, files, extra_groups=(), limits=CANDIDATE, info=None):
    """Return the diagnostics the program printed for the package; RunFailed on failure.

    RunFailed carries "over the time limit" when the program ran out its time; HostFault when
    the machine's own disk ran low. The output counts toward its limit without its blank lines.
    How the program ended is not used, except that a program ended by SIGXFSZ (a file past
    FILE_BYTES) is over that limit. info, when given, receives the elapsed time and the signal
    that ended the program (0 if none), which the reference's grading checks.
    """
    uid = lane_user(lane).pw_uid
    base, pkg, home, tmp = prepare_folder(lane, files)
    MONITOR.watch(uid, limits.resident, base)
    started = time.monotonic()
    proc = _spawn(
        [PROGRAM, pkg], lane, pkg, home, tmp, extra_groups, subprocess.DEVNULL, limits
    )
    lines = []
    over = threading.Event()

    def reader():
        split = Lines(OUTPUT_BYTES)
        size = 0
        for b in _chunks(proc.stdout):
            got = split.feed(b)
            size += sum(len(x) for x in got if x is not None)
            if None in got or size + split.pending() > OUTPUT_BYTES:
                over.set()
                _killpg(proc)
                return
            lines.extend(got)
        rest = split.end()
        if rest is not None:
            lines.append(rest)

    t = threading.Thread(target=reader, daemon=True)
    t.start()
    timed_out = False
    try:
        proc.wait(timeout=PACKAGE_SECONDS * limits.seconds)
    except subprocess.TimeoutExpired:
        timed_out = True
    finally:
        elapsed = time.monotonic() - started
        code = proc.returncode
        _finish(proc, lane, base, [t])
        reason = MONITOR.release(uid)
    ended_by = -code if code is not None and code < 0 else 0
    if info is not None:
        info["seconds"] = round(elapsed, 3)
        info["signal"] = ended_by
    failure = _verdict(reason)
    if failure:
        raise failure
    if over.is_set():
        raise RunFailed("over the output limit")
    if timed_out:
        raise RunFailed("over the time limit")
    if ended_by == signal.SIGXFSZ:
        raise RunFailed("over the file size limit")
    if len(lines) > MAX_DIAGNOSTICS:
        raise RunFailed("more diagnostics than the limit")
    return parse_list([_object(line) for line in lines])


# ------------------------------------------------------------------ one session
class _Session:
    """One process of a session: its folder, its writer and reader threads, and its replies.

    Replies are the output's lines without its blank lines (Lines). A reply longer than
    OUTPUT_BYTES becomes the marker "over" (the rest of that line is skipped). The reader stops
    after max_replies replies, the number of checks this process can still be sent, so nothing
    written after the reply to the last check is read.
    """

    def __init__(self, lane, files, extra_groups, limits, max_replies):
        self.lane = lane
        self.uid = lane_user(lane).pw_uid
        self.base, pkg, home, tmp = prepare_folder(lane, files)
        MONITOR.watch(self.uid, limits.resident, self.base)
        self.proc = _spawn(
            [PROGRAM, "--session", pkg],
            lane,
            pkg,
            home,
            tmp,
            extra_groups,
            subprocess.PIPE,
            limits,
        )
        self.replies = queue.Queue()
        self.requests = queue.Queue()
        self.max_replies = max_replies
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.writer = threading.Thread(target=self._write, daemon=True)
        self.reader.start()
        self.writer.start()
        self.checks = 0
        self.replayed = False

    def _read(self):
        split = Lines(OUTPUT_BYTES)
        count = 0
        for b in _chunks(self.proc.stdout):
            for line in split.feed(b):
                self.replies.put(("over", None) if line is None else ("line", line))
                count += 1
                if count >= self.max_replies:
                    return
        self.replies.put(("eof", None))

    def _write(self):
        while True:
            item = self.requests.get()
            if item is None:
                break
            if isinstance(item, threading.Event):
                item.set()
                continue
            try:
                self.proc.stdin.write(item)
                self.proc.stdin.flush()
            except (OSError, ValueError):
                return
        try:
            self.proc.stdin.close()
        except (OSError, ValueError):
            pass

    def send(self, step):
        self.requests.put((json.dumps(step) + "\n").encode("utf-8"))

    def flushed(self, seconds):
        """Wait until every request queued so far has been written; False if not in time."""
        mark = threading.Event()
        self.requests.put(mark)
        return mark.wait(seconds)

    def reply(self, seconds):
        try:
            return self.replies.get(timeout=seconds)
        except queue.Empty:
            return ("timeout", None)

    def finish(self):
        self.requests.put(None)
        _finish(self.proc, self.lane, self.base, [self.reader, self.writer])
        return MONITOR.release(self.uid)


def run_session(lane, files, steps, extra_groups=(), limits=CANDIDATE, info=None):
    """Return a list with one entry per check: a diagnostic list, or None for a failed check.

    Each check's time starts when its request is queued (the set and delete requests before it
    were queued earlier), and the next request is queued only after the reply to a check has
    been read. The first check a process of the program is sent (the session's first check, and
    the first after each restart) has FIRST_CHECK_SECONDS, every other LATER_CHECK_SECONDS. A
    check whose reply is late, missing, over the output limit or malformed fails on its own. After a failure other than an oversize reply,
    a fresh process of the program starts from the package on disk, every earlier set and delete
    request is written to it again (outside any check's time), and the session goes on with the
    next check; after SESSION_RESTARTS such restarts the remaining checks fail. If the monitor
    ended any process of the session for memory or disk, every check of the session fails,
    since when that happened is not known.
    """
    n_checks = sum(1 for s in steps if s.get("check"))
    results = [None] * n_checks
    reasons = [None] * n_checks
    seconds = []
    limit_first = FIRST_CHECK_SECONDS * limits.seconds
    limit_later = LATER_CHECK_SECONDS * limits.seconds
    monitor_reasons = []
    restarts = 0
    k = 0
    sess = _Session(lane, files, extra_groups, limits, n_checks)
    try:
        for i, step in enumerate(steps):
            if not step.get("check"):
                sess.send(step)
                continue
            if sess.replayed and not sess.flushed(limit_first):
                got = ("timeout", None)
                elapsed = limit_first
            else:
                limit = limit_first if sess.checks == 0 else limit_later
                t0 = time.monotonic()
                sess.send(step)
                got = sess.reply(limit)
                elapsed = time.monotonic() - t0
            sess.checks += 1
            sess.replayed = False
            seconds.append(round(elapsed, 3))
            restart = False
            if got[0] == "line":
                try:
                    results[k] = parse_reply(got[1])
                except RunFailed as e:
                    reasons[k] = str(e)
                    restart = True
            elif got[0] == "over":
                reasons[k] = "over the output limit"
            else:
                reasons[k] = (
                    "over the time limit" if got[0] == "timeout" else "no reply"
                )
                restart = True
            k += 1
            if restart and k < n_checks:
                monitor_reasons.append(sess.finish())
                sess = None
                if restarts >= SESSION_RESTARTS:
                    for j in range(k, n_checks):
                        reasons[j] = "not run after restarts"
                    break
                restarts += 1
                sess = _Session(lane, files, extra_groups, limits, n_checks - k)
                for earlier in steps[: i + 1]:
                    if not earlier.get("check"):
                        sess.send(earlier)
                sess.replayed = True
    finally:
        if sess is not None:
            monitor_reasons.append(sess.finish())
    if info is not None:
        info.update({"seconds": seconds, "reasons": reasons, "restarts": restarts})
    if "host" in monitor_reasons:
        raise HostFault("the run folders' disk fell below its floor during a session")
    if any(monitor_reasons):
        if info is not None:
            info["reasons"] = ["over the memory or disk limit"] * n_checks
        return [None] * n_checks
    return results
