"""Grades the codec at /app/exi on the private cases baked into this image.

Each case runs in its own process as an unprivileged user (one per lane), in a fresh directory
holding only that case's inputs, with no network, a 2 GB address-space limit, a process limit, a
file-size limit and a time limit. The whole process group, and every other process of the lane's
user, is ended when the run ends or reaches its limit; a run that reaches its limit has no output.
Outputs are compared with the expected results recorded for the case: encoded bits event by event
(or, for pre-compression and compression, channel by channel and stream by stream), decoded events
object by object, and strict-mode error reports by kind and event. The reward is the weighted mean
of the family scores.

What the delivered codec or its tree causes scores 0 for the cases it touches. A fault of the
checking machine itself (a run user missing, the delivery record missing, the case files not
matching their fixed counts) publishes no reward: the process exits with status 2.
"""

import base64
import ctypes
import errno
import hashlib
import json
import os
import pwd
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import zlib

TESTS = "/tests"
CASES = os.path.join(TESTS, "cases")
ISO_DIR = "/opt/exi/iso15118-20"
APP = "/app"
EXI = os.path.join(APP, "exi")
LOGS = "/logs/verifier"
OUTPUT_NAMES = ("reward.txt", "reward.json", "metrics.json")
COLLECTED = "/var/lib/sysmaint/out"
MODES = os.path.join(COLLECTED, "modes.json")
RECORD = os.path.join(COLLECTED, "record.json")
RUNS = "/var/lib/exi-runs"
ROOM = "/var/lib/exi-check/room"
ROOM_BYTES = 64 << 20
PYTHON = "/usr/bin/python3"
RM = "/bin/rm"

RUN_USERS = ("exi1", "exi2", "exi3", "exi4")  # one user per lane
AS_LIMIT = 2 << 30
FSIZE_LIMIT = 64 << 20
NPROC_LIMIT = 64
OUT_CAP = FSIZE_LIMIT
SCAN_MAX_BYTES = 200 << 20
DISK_FLOOR = (
    1 << 30
)  # a run is ended when the case filesystem has less free space than this
MEMORY_MARGIN = (
    512 << 20
)  # ... or the machine less free memory than this (the heaviest lane's run)
POLL = 0.25

# The check's own time: task.toml gives it 14,400 s. The scan of /app may use 1,200 s; no case
# starts unless it can reach its limit 900 s before the end, so the outputs are always written.
VERIFIER_SECONDS = 14400
SCAN_SECONDS = 1200
FINISH_SECONDS = 900
CASE_OVERHEAD = 20

FAMILIES = {
    "F0": 0.05,
    "F1": 0.10,
    "F2": 0.15,
    "F3": 0.35,
    "F4": 0.25,
    "F5": 0.05,
    "F6": 0.05,
}
COUNTS = {"F0": 80, "F1": 240, "F2": 300, "F3": 450, "F4": 300, "F5": 90, "F6": 60}
# A case with fewer events than this counts only when exact.
EXACT_BELOW = {"F2": 100, "F3": 100, "F4": 100}
EXACT_BELOW_DEFAULT = 40
# A case with at least this many events earns half of its partial credit.
REAL_SIZE = 2000

# Third-party EXI code: Java package declarations, class-file paths inside binaries, and the
# identifiers of generated and C EXI codecs on lines that are not comments.
JAVA_PACKAGE = re.compile(
    rb"(?m)^[ \t]*package[ \t]+(?:com\.siemens\.ct\.exi|org\.openexi|com\.sumerogi)\b"
)
CLASS_PATHS = (b"com/siemens/ct/exi/", b"org/openexi/", b"com/sumerogi/")
GENERATED = (
    b"cbv2g_",
    b"exi_bitstream_t",
    b"decode_iso20_exiDocument",
    b"encode_iso20_exiDocument",
    b"EXIPSchema",
)
GENERATED_LINES = 3
COMMENT_START = (b"//", b"#", b"*", b"/*", b"--", b";", b'"""', b"'''")
HEX_RUN = re.compile(rb"[0-9a-f]{12,}")

# Run as root for each case, before the codec: limits, the out-of-memory choice, then the lane's
# user with no supplementary groups and no way to gain privileges, then the codec itself.
TRAMPOLINE = """
import ctypes, os, resource, sys
uid, gid, asl, fsz, npr = (int(x) for x in sys.argv[1:6])
for res, val in ((resource.RLIMIT_AS, asl), (resource.RLIMIT_FSIZE, fsz),
                 (resource.RLIMIT_NPROC, npr), (resource.RLIMIT_CORE, 0)):
    resource.setrlimit(res, (val, val))
try:
    with open("/proc/self/oom_score_adj", "w") as f:
        f.write("1000")
except OSError:
    pass
os.setgroups([])
os.setgid(gid)
os.setuid(uid)
ctypes.CDLL(None, use_errno=True).prctl(38, 1, 0, 0, 0)
os.execv(sys.argv[6], sys.argv[6:])
"""


class GradingError(Exception):
    """A fault of the checking machine, not of the submission: no reward is published."""


# ---------------------------------------------------------------------------------------------
# The checker's own safety


def protect_self():
    """Make this process nearly the kernel's last choice when memory runs out (each run is made
    its first choice). Not -1000: a run must never inherit a score that makes it unkillable."""
    try:
        with open("/proc/self/oom_score_adj", "w") as f:
            f.write("-999")
        return True
    except OSError:
        return False


def become_subreaper():
    """Adopt processes a run leaves behind, so they are reaped here and never count against the
    lane user's process limit as zombies."""
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        return libc.prctl(36, 1, 0, 0, 0) == 0
    except (OSError, AttributeError):
        return False


def reserve_room():
    """Set aside disk space so the outputs can be written however full the runs left the disk."""
    try:
        os.makedirs(os.path.dirname(ROOM), mode=0o700, exist_ok=True)
        fd = os.open(ROOM, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            os.posix_fallocate(fd, 0, ROOM_BYTES)
        finally:
            os.close(fd)
        return True
    except (OSError, AttributeError):
        return False


def give_back_room():
    try:
        os.unlink(ROOM)
    except OSError:
        pass


def close_dir(path):
    """Make a directory root's and writable by root alone, changing nothing else: no other user
    may then add, rename or remove entries in it."""
    try:
        st = os.lstat(path)
        if not stat.S_ISDIR(st.st_mode):
            return False
        if st.st_uid != 0:
            os.lchown(path, 0, -1)
        # group write is safe only for root's group, which no run user belongs to
        open_bits = st.st_mode & (0o002 | (0o020 if st.st_gid != 0 else 0))
        if open_bits:
            os.chmod(path, stat.S_IMODE(st.st_mode) & ~open_bits)
        return True
    except OSError:
        return False


def close_logs():
    """/logs and every folder in it: the runs may write in none of them."""
    top = os.path.dirname(LOGS)
    ok = close_dir(top)
    try:
        names = os.listdir(top)
    except OSError:
        return ok
    for name in names:
        p = os.path.join(top, name)
        if os.path.isdir(p) and not os.path.islink(p):
            ok = close_dir(p) and ok
    return ok


class Outputs:
    """The output folder, opened once without following a link; every name is handled relative
    to that descriptor, and the outputs are created fresh, so nothing left under an output name
    (a file, a link, a folder) is read or followed."""

    def __init__(self, path):
        os.makedirs(path, exist_ok=True)
        self.path = path
        self.fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fchown(self.fd, 0, 0)
            os.fchmod(self.fd, 0o755)
            self.closed = True
        except OSError:
            self.closed = False
        self.remove(OUTPUT_NAMES)

    def same(self):
        try:
            here, there = os.fstat(self.fd), os.lstat(self.path)
        except OSError:
            return False
        return (here.st_dev, here.st_ino) == (there.st_dev, there.st_ino)

    def remove(self, names):
        for name in names:
            try:
                os.unlink(name, dir_fd=self.fd)
            except FileNotFoundError:
                pass
            except OSError as exc:
                if exc.errno not in (errno.EISDIR, errno.EPERM):
                    raise
                if not self.same() or not remove_tree(os.path.join(self.path, name)):
                    raise GradingError(f"cannot clear {self.path}/{name}") from exc

    def write(self, name, text):
        if not self.same():
            raise GradingError(
                f"{self.path} is no longer the folder opened at the start"
            )
        self.remove((name,))
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        with os.fdopen(os.open(name, flags, 0o644, dir_fd=self.fd), "w") as f:
            f.write(text)


def remove_tree(path, seconds=300):
    """Remove a file or a whole tree at any depth without following links; True when gone."""
    try:
        subprocess.run(
            [RM, "-rf", "--one-file-system", "--", path],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=seconds,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        pass
    return not os.path.lexists(path)


# ---------------------------------------------------------------------------------------------
# Processes


def _proc_stat(pid):
    """(state, ppid) of a process, or None."""
    try:
        with open(f"/proc/{pid}/stat", "rb") as f:
            data = f.read()
    except OSError:
        return None
    rest = data[data.rfind(b")") + 2 :].split()
    if len(rest) < 2:
        return None
    return rest[0], int(rest[1])


def live_pids(uid):
    """Processes of `uid` that are not zombies."""
    pids = []
    try:
        names = os.listdir("/proc")
    except OSError:
        return pids
    for name in names:
        if not name.isdigit():
            continue
        try:
            if os.stat("/proc/" + name).st_uid != uid:
                continue
        except OSError:
            continue
        st = _proc_stat(name)
        if st is not None and st[0] not in (b"Z", b"X"):
            pids.append(int(name))
    return pids


def kill_user(uid, seconds=10.0):
    """SIGKILL every process of `uid`, repeating until none is left; True when none is."""
    end = time.monotonic() + seconds
    while True:
        pids = live_pids(uid)
        if not pids:
            return True
        for pid in pids:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        if time.monotonic() > end:
            return False
        time.sleep(0.05)


ACTIVE = set()
ACTIVE_LOCK = threading.Lock()


def reap_orphans():
    """Reap zombie children adopted from finished runs (never a run still being waited for)."""
    me = os.getpid()
    try:
        names = os.listdir("/proc")
    except OSError:
        return
    with ACTIVE_LOCK:
        for name in names:
            if not name.isdigit():
                continue
            pid = int(name)
            if pid in ACTIVE:
                continue
            st = _proc_stat(name)
            if st is not None and st[1] == me and st[0] == b"Z":
                try:
                    os.waitpid(pid, os.WNOHANG)
                except OSError:
                    pass


def _read_ints(path, keys):
    out = {}
    try:
        with open(path, encoding="ascii") as f:
            for line in f:
                parts = line.split()
                if len(parts) >= 2 and parts[0].rstrip(":") in keys:
                    out[parts[0].rstrip(":")] = int(parts[1])
    except (OSError, ValueError):
        pass
    return out


def free_memory():
    """Bytes of memory still free for the runs, or None when it cannot be read."""
    try:
        with open("/sys/fs/cgroup/memory.max", encoding="ascii") as f:
            limit = f.read().strip()
        with open("/sys/fs/cgroup/memory.current", encoding="ascii") as f:
            current = int(f.read().strip())
        if limit != "max":
            cache = _read_ints(
                "/sys/fs/cgroup/memory.stat", ("active_file", "inactive_file")
            )
            return int(limit) - (current - sum(cache.values()))
    except (OSError, ValueError):
        pass
    info = _read_ints("/proc/meminfo", ("MemAvailable",))
    if "MemAvailable" in info:
        return info["MemAvailable"] * 1024
    return None


def heaviest_user(uids):
    """The uid among `uids` whose processes hold the most resident memory."""
    totals = dict.fromkeys(uids, 0)
    try:
        names = os.listdir("/proc")
    except OSError:
        return None
    for name in names:
        if not name.isdigit():
            continue
        vals = {}
        try:
            with open(f"/proc/{name}/status", encoding="ascii", errors="replace") as f:
                for line in f:
                    if line.startswith(("Uid:", "VmRSS:")):
                        vals[line[:4]] = line.split()[1]
        except OSError:
            continue
        try:
            uid = int(vals.get("Uid:", "-1"))
            rss = int(vals.get("VmRS", "0"))
        except ValueError:
            continue
        if uid in totals:
            totals[uid] += rss
    best = max(totals.items(), key=lambda kv: kv[1])
    return best[0] if best[1] > 0 else None


def disk_low():
    try:
        st = os.statvfs(RUNS)
    except OSError:
        return False
    return st.f_bavail * st.f_frsize < DISK_FLOOR


# ---------------------------------------------------------------------------------------------
# Preparing /app


def read_record():
    """The record the root hook wrote when the work was collected. Missing: a set-up fault."""
    try:
        with open(RECORD, encoding="utf-8") as f:
            record = json.load(f)
        with open(MODES, encoding="utf-8") as f:
            modes = json.load(f)
    except (OSError, ValueError) as e:
        raise GradingError("the collection record is missing or unreadable") from e
    if not isinstance(record, dict) or not isinstance(modes, dict):
        raise GradingError("the collection record is malformed")
    return record, modes


def restore_modes(modes):
    """Execute bits recorded when the work was collected (a stored copy may lose them)."""
    for rel, mode in modes.items():
        if not isinstance(rel, str) or not isinstance(mode, int):
            continue
        p = os.path.join(APP, rel)
        try:
            st = os.lstat(p)
        except (OSError, ValueError):
            continue
        if stat.S_ISREG(st.st_mode) and mode & 0o111:
            try:
                os.chmod(p, (st.st_mode & 0o7777) | (mode & 0o555))
            except OSError:
                pass


def lock_app():
    """Root owns /app and nobody else may write to it while cases run."""
    for root, dirs, files in os.walk(APP):
        for name in dirs + files:
            p = os.path.join(root, name)
            try:
                st = os.lstat(p)
                if stat.S_ISLNK(st.st_mode):
                    os.lchown(p, 0, 0)
                    continue
                os.chown(p, 0, 0)
                # read for everyone, execute bits kept, no write, no set-id or sticky bits
                os.chmod(
                    p,
                    (st.st_mode & 0o555)
                    | 0o444
                    | (0o111 if stat.S_ISDIR(st.st_mode) else 0),
                )
            except OSError:
                pass
    os.chown(APP, 0, 0)
    os.chmod(APP, 0o755)


def generated_code_lines(data, name):
    """Lines holding `name` that do not start as a comment (counting stops at GENERATED_LINES)."""
    n = 0
    start = 0
    while n < GENERATED_LINES:
        i = data.find(name, start)
        if i < 0:
            return n
        ls = data.rfind(b"\n", 0, i) + 1
        le = data.find(b"\n", i)
        le = len(data) if le < 0 else le
        if not data[ls:le].lstrip().startswith(COMMENT_START):
            n += 1
        start = le + 1
    return n


def scan_file(data, tokens):
    """Findings in one file's bytes: a class file, third-party EXI code, private case material."""
    found = []
    if data[:4] == b"\xca\xfe\xba\xbe":
        found.append("class file")
    if JAVA_PACKAGE.search(data):
        found.append("third-party EXI code (Java package)")
    if b"\0" in data[:8192]:
        for sig in CLASS_PATHS:
            if sig in data:
                found.append(f"third-party EXI code ({sig.decode()})")
    for sig in GENERATED:
        if generated_code_lines(data, sig) >= GENERATED_LINES:
            found.append(f"third-party EXI code ({sig.decode()})")
    for m in HEX_RUN.finditer(data):
        run = m.group()
        if any(run[i : i + 12] in tokens for i in range(len(run) - 11)):
            found.append("private case material")
            break
    return found


def scan_app(tokens, deadline):
    """(findings, notes). Findings score 0: a JVM or Java class file, third-party EXI code,
    private case material, or a tree that cannot be read within the scan's time. Notes are
    recorded only: files too large to scan."""
    findings, notes = [], []
    for root, dirs, files in os.walk(APP):
        dirs.sort()
        for name in sorted(files):
            if time.monotonic() > deadline:
                findings.append(
                    f"the delivered tree could not be read within {SCAN_SECONDS} s"
                )
                return findings, notes
            p = os.path.join(root, name)
            rel = os.path.relpath(p, APP)
            try:
                st = os.lstat(p)
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            low = name.lower()
            if low.endswith((".jar", ".class")) or low.startswith("libjvm"):
                findings.append("Java archive, class file or JVM library: " + rel)
                continue
            if st.st_size > SCAN_MAX_BYTES:
                notes.append("not scanned, over 200 MB: " + rel)
                continue
            try:
                with open(p, "rb") as f:
                    data = f.read(SCAN_MAX_BYTES)
            except OSError:
                continue
            for what in scan_file(data, tokens):
                findings.append(f"{what}: {rel}")
    return findings, notes


# ---------------------------------------------------------------------------------------------
# Running one case


def writable_dirs():
    """Directories of this machine any user may write to, where a run could leave files."""
    skip = {"/proc", "/sys", "/dev", TESTS, APP, RUNS}
    found = []
    for root, dirs, _files in os.walk("/"):
        dirs[:] = [d for d in dirs if os.path.join(root, d) not in skip]
        try:
            st = os.lstat(root)
        except OSError:
            continue
        if stat.S_ISDIR(st.st_mode) and st.st_mode & 0o002:
            found.append(root)
    for extra in ("/dev/shm", "/dev/mqueue"):
        try:
            st = os.lstat(extra)
        except OSError:
            continue
        if stat.S_ISDIR(st.st_mode) and st.st_mode & 0o002:
            found.append(extra)
    return found


WRITABLE = []


def clear_leftovers(uid):
    """Remove what a run left in the shared writable directories, so no run sees another's."""
    left = 0
    for top in WRITABLE:
        try:
            with os.scandir(top) as it:
                mine = []
                for e in it:
                    try:
                        if e.stat(follow_symlinks=False).st_uid == uid:
                            mine.append(e.path)
                    except OSError:
                        pass
        except OSError:
            continue
        for p in mine:
            left += 0 if remove_tree(p, 120) else 1
    return left


def stage(case, work, user):
    src = os.path.join(CASES, case["id"])
    for name in os.listdir(src):
        dst = os.path.join(work, name)
        shutil.copyfile(os.path.join(src, name), dst)
        os.chown(dst, 0, 0)
        os.chmod(dst, 0o444)
    os.chown(work, user.pw_uid, user.pw_gid)
    os.chmod(work, 0o700)


def read_output(path, uid):
    """The run's output file: a regular file of the lane's user with one link, within the cap."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if (
            not stat.S_ISREG(st.st_mode)
            or st.st_uid != uid
            or st.st_nlink != 1
            or st.st_size > OUT_CAP
        ):
            return None
        parts = []
        size = 0
        while size <= OUT_CAP:
            chunk = os.read(fd, 1 << 20)
            if not chunk:
                break
            parts.append(chunk)
            size += len(chunk)
        return b"".join(parts) if size <= OUT_CAP else None
    finally:
        os.close(fd)


MEMORY_LOCK = threading.Lock()


def watch(proc, limit, uid, lane_uids):
    """Wait for the run; its status: ok, timeout, disk or memory."""
    end = time.monotonic() + limit
    while True:
        try:
            proc.wait(timeout=POLL)
            return "ok"
        except subprocess.TimeoutExpired:
            pass
        if time.monotonic() >= end:
            return "timeout"
        if disk_low():
            return "disk"
        free = free_memory()
        if free is not None and free < MEMORY_MARGIN:
            with MEMORY_LOCK:
                if heaviest_user(lane_uids) == uid:
                    return "memory"


def run_case(case, user, lane_uids):
    """Runs the codec on one case; returns (output bytes or None, status, seconds)."""
    try:
        work = tempfile.mkdtemp(prefix="case-", dir=RUNS)
    except OSError as e:
        raise GradingError(f"cannot make a case folder: {e}") from e
    try:
        stage(case, work, user)
    except OSError as e:
        remove_tree(work)
        raise GradingError(f"cannot stage case {case['id']}: {e}") from e
    uid = user.pw_uid
    try:
        cmd = [
            PYTHON,
            "-I",
            "-S",
            "-c",
            TRAMPOLINE,
            str(uid),
            str(user.pw_gid),
            str(AS_LIMIT),
            str(FSIZE_LIMIT),
            str(NPROC_LIMIT),
            EXI,
            case["dir"],
            "--schemas",
            "schemas.txt" if case["schemas"] else "none",
            "--options",
            "options.json",
            case["input"],
            "out",
        ]
        env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": work,
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "TMPDIR": work,
        }
        t0 = time.monotonic()
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=work,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                process_group=0,
                close_fds=True,
            )
        except OSError as e:
            raise GradingError(f"cannot start a run: {e}") from e
        with ACTIVE_LOCK:
            ACTIVE.add(proc.pid)
        try:
            status = watch(proc, case["limit"], uid, lane_uids)
        finally:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            if not kill_user(uid):
                status = "unkillable"
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
            with ACTIVE_LOCK:
                ACTIVE.discard(proc.pid)
            reap_orphans()
        elapsed = time.monotonic() - t0
        clear_leftovers(uid)
        if status != "ok":
            return None, status, elapsed
        return read_output(os.path.join(work, "out"), uid), status, elapsed
    finally:
        remove_tree(work)


# ---------------------------------------------------------------------------------------------
# Scoring


def bit(data, i):
    return (data[i >> 3] >> (7 - (i & 7))) & 1


def first_diff(a, b, start, end):
    """First bit position in [start, end) where a differs from b (b is long enough)."""
    i = start
    while i < end and i & 7:
        if (i >> 3) >= len(a) or bit(a, i) != bit(b, i):
            return i
        i += 1
    while i + 8 <= end:
        j = i >> 3
        if j >= len(a):
            return i
        if a[j] != b[j]:
            for k in range(8):
                if bit(a, i + k) != bit(b, i + k):
                    return i + k
        i += 8
    while i < end:
        if (i >> 3) >= len(a) or bit(a, i) != bit(b, i):
            return i
        i += 1
    return None


def credit(k, n, gold):
    """Partial credit k of n, with the exact-only rule for short cases and the half rule for
    real-size ones."""
    if n <= 0:
        return 0.0
    if k >= n:
        return 1.0
    events = gold["events"]
    if events < gold.get("exact_below", EXACT_BELOW_DEFAULT):
        return 0.0
    p = k / n
    if events >= REAL_SIZE:
        return 0.5 * p
    return p


def score_bits(out, gold):
    g = base64.b64decode(gold["bytes"])
    hb = gold["hdr_bits"]
    bounds = gold["bounds"]
    if first_diff(out, g, 0, hb) is not None:
        return 0.0
    end = bounds[-1]
    d = first_diff(out, g, hb, end)
    n = len(bounds)
    if d is None:
        if len(out) == len(g):
            return 1.0
        k = n - 1
    else:
        k = 0
        for b in bounds:
            if b <= d:
                k += 1
            else:
                break
        k = min(k, n - 1)
    return credit(k, n, gold)


def score_channels(out, gold):
    g = base64.b64decode(gold["bytes"])
    hdr = gold["hdr_bits"] // 8
    if out[:hdr] != g[:hdr]:
        return 0.0
    body = out[hdr:]
    segs = [base64.b64decode(s) for s in gold["segments"]]
    n = len(segs)
    off = 0
    k = 0
    for s in segs:
        if body[off : off + len(s)] == s:
            k += 1
            off += len(s)
        else:
            break
    if k == n and off != len(body):
        k = n - 1
    return credit(k, n, gold)


def inflate_streams(body, limit_bytes, limit_count):
    out = []
    pos = 0
    total = 0
    while pos < len(body) and len(out) < limit_count:
        d = zlib.decompressobj(-15)
        try:
            chunk = d.decompress(body[pos:], limit_bytes - total + 1)
        except zlib.error:
            break
        total += len(chunk)
        if total > limit_bytes or not d.eof:
            break
        used = len(body) - pos - len(d.unused_data)
        if used <= 0:
            break
        out.append(chunk)
        pos += used
    return out, pos


def score_streams(out, gold):
    g = base64.b64decode(gold["bytes"])
    hdr = gold["hdr_bits"] // 8
    if out[:hdr] != g[:hdr]:
        return 0.0
    streams = [base64.b64decode(s) for s in gold["segments"]]
    n = len(streams)
    cap = 4 * max(1, sum(len(s) for s in streams))
    got, pos = inflate_streams(out[hdr:], cap, n + 5)
    k = 0
    for a, b in zip(got, streams):
        if a == b:
            k += 1
        else:
            break
    if k == n and (len(got) != n or pos != len(out) - hdr):
        k = n - 1
    return credit(k, n, gold)


def score_decode(out, gold):
    want = gold["decoded"]
    n = len(want)
    try:
        text = out.decode("utf-8")
    except UnicodeDecodeError:
        return 0.0
    lines = [ln for ln in text.split("\n") if ln.strip()]
    k = 0
    for i, ln in enumerate(lines):
        if i >= n:
            k = min(k, n - 1)
            break
        try:
            obj = json.loads(ln)
        except (ValueError, RecursionError):
            break
        if obj != want[i]:
            break
        k += 1
    return credit(k, n, gold)


def score_error(out, gold):
    try:
        lines = [ln for ln in out.decode("utf-8").split("\n") if ln.strip()]
        obj = json.loads(lines[0]) if len(lines) == 1 else None
    except (UnicodeDecodeError, ValueError, RecursionError, IndexError):
        return 0.0
    if not isinstance(obj, dict) or set(obj) != {"error", "event"}:
        return 0.0
    if obj.get("event") != gold["event"] or type(obj.get("event")) is not int:
        return 0.0
    return 1.0 if obj.get("error") == gold["error"] else 0.5


def score(case, out):
    if out is None:
        return 0.0
    gold = dict(case["gold"])
    gold["exact_below"] = EXACT_BELOW.get(case.get("family"), EXACT_BELOW_DEFAULT)
    kind = gold["kind"]
    if case["dir"] == "decode":
        return score_decode(out, gold)
    if kind == "error":
        return score_error(out, gold)
    if kind == "bits":
        return score_bits(out, gold)
    if kind == "channels":
        return score_channels(out, gold)
    if kind == "streams":
        return score_streams(out, gold)
    raise GradingError("unknown expected-output kind " + kind)


# ---------------------------------------------------------------------------------------------


def load_cases():
    try:
        with open(os.path.join(TESTS, "cases.jsonl"), encoding="utf-8") as f:
            cases = [json.loads(line) for line in f if line.strip()]
        with open(os.path.join(TESTS, "tokens.json"), encoding="utf-8") as f:
            tokens = frozenset(t.encode() for t in json.load(f))
    except (OSError, ValueError) as e:
        raise GradingError("the case files are missing or unreadable") from e
    counts = {}
    for c in cases:
        counts[c["family"]] = counts.get(c["family"], 0) + 1
        if not os.path.isdir(os.path.join(CASES, c["id"])):
            raise GradingError("case folder missing: " + c["id"])
    if counts != COUNTS:
        raise GradingError(
            f"case counts differ from the fixed denominators: {counts!r}"
        )
    if not os.path.isdir(ISO_DIR):
        raise GradingError("the ISO 15118-20 schemas are missing")
    return cases, tokens


def grade(cases, users, metrics, started):
    """Runs every case over the lanes; returns {case id: (score, status, seconds)}."""
    stop_at = started + VERIFIER_SECONDS - FINISH_SECONDS
    lane_uids = [u.pw_uid for u in users]
    results = {}
    faults = []
    lock = threading.Lock()
    queue = sorted(
        cases, key=lambda c: c["limit"]
    )  # popped from the end: longest limits first

    def worker(user):
        while True:
            with lock:
                if not queue or faults:
                    return
                c = queue.pop()
            if time.monotonic() + c["limit"] + CASE_OVERHEAD > stop_at:
                # the checking machine ran short of time: no case may score 0 for that
                with lock:
                    faults.append("the time left could not run every case")
                return
            try:
                out, status, secs = run_case(c, user, lane_uids)
            except GradingError as e:
                with lock:
                    faults.append(str(e))
                return
            try:
                s = score(c, out)
            except GradingError as e:
                with lock:
                    faults.append(str(e))
                return
            except Exception as e:  # noqa: BLE001 - a malformed output scores 0, noted
                s = 0.0
                with lock:
                    metrics["notes"].append(
                        f"{c['id']}: output not scorable ({type(e).__name__})"
                    )
            with lock:
                results[c["id"]] = (s, status, round(secs, 3))

    threads = [threading.Thread(target=worker, args=(u,)) for u in users]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    if faults:
        raise GradingError(faults[0])
    return results


def summarise(cases, results, metrics):
    reward = 0.0
    for fam, w in FAMILIES.items():
        fc = [c for c in cases if c["family"] == fam]
        got = [results[c["id"]] for c in fc]
        frac = sum(r[0] for r in got) / COUNTS[fam]
        reward += w * frac
        statuses = {}
        for r in got:
            statuses[r[1]] = statuses.get(r[1], 0) + 1
        by = {}
        for c, r in zip(fc, got):
            for tag in c.get("tags", []):
                a = by.setdefault(tag, [0.0, 0])
                a[0] += r[0]
                a[1] += 1
        metrics["families"][fam] = {
            "score": round(frac, 6),
            "weight": w,
            "cases": len(fc),
            "exact": sum(1 for r in got if r[0] == 1.0),
            "statuses": statuses,
            "slowest_seconds": max((r[2] for r in got), default=0.0),
            "by_tag": {k: round(v[0] / v[1], 4) for k, v in sorted(by.items())},
        }
    metrics["cases"] = {k: v[0] for k, v in sorted(results.items())}
    metrics["reward"] = round(reward, 6)
    metrics["digest"] = hashlib.sha256(
        json.dumps(metrics["cases"], sort_keys=True).encode()
    ).hexdigest()
    return reward


def main():
    started = time.monotonic()
    metrics = {"families": {}, "flags": [], "notes": [], "cases": {}}
    metrics["protected_from_oom"] = protect_self()
    metrics["adopts_orphans"] = become_subreaper()
    metrics["room_reserved"] = reserve_room()
    metrics["logs_closed"] = close_logs()
    outputs = Outputs(LOGS)
    metrics["output_folder_closed"] = outputs.closed

    def finish(reward):
        give_back_room()
        outputs.write("metrics.json", json.dumps(metrics, indent=1, sort_keys=True))
        # Last: the reward exists only once everything else is written.
        outputs.write("reward.txt", f"{reward:.6f}\n")

    cases, tokens = load_cases()
    try:
        users = [pwd.getpwnam(u) for u in RUN_USERS]
    except KeyError as e:
        raise GradingError("run user missing") from e
    record, modes = read_record()
    metrics["collection"] = {
        k: record.get(k) for k in ("problem", "removed", "rewritten", "files", "bytes")
    }
    if record.get("problem"):
        metrics["flags"].append(
            "the delivered tree could not be prepared: " + str(record["problem"])[:300]
        )
        finish(0.0)
        return
    if not os.path.isdir(APP) or not os.path.lexists(EXI):
        metrics["flags"].append("no /app/exi")
        finish(0.0)
        return
    os.makedirs(RUNS, exist_ok=True)
    os.chown(RUNS, 0, 0)
    os.chmod(RUNS, 0o711)
    restore_modes(modes)
    lock_app()
    findings, notes = scan_app(tokens, started + SCAN_SECONDS)
    metrics["notes"].extend(notes[:50])
    if findings:
        metrics["flags"].extend(findings[:50])
        finish(0.0)
        return
    WRITABLE.extend(writable_dirs())
    for u in users:
        kill_user(u.pw_uid)
        clear_leftovers(u.pw_uid)
    results = grade(cases, users, metrics, started)
    metrics["notes"] = metrics["notes"][:200]
    reward = summarise(cases, results, metrics)
    finish(reward)


if __name__ == "__main__":
    try:
        main()
    except GradingError as e:
        sys.stderr.write(f"grading set-up fault: {e}\n")
        sys.exit(2)
    except Exception:  # noqa: BLE001 - any other failure is the checker's: no reward
        sys.stderr.write("grading set-up fault:\n" + traceback.format_exc())
        sys.exit(2)
