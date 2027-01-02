"""Check /app/analyzer/bin/gsqla against the analyzer's recorded results on the private documents.

0. The output folder may be writable by every user, and a reward file there is read as the result.
   So before anything delivered runs, the check opens /logs/verifier once without following a link
   and makes it root's alone (0755), makes /logs and /logs/artifacts root's and closed to other
   users, removes whatever stands under its output names, and closes the folders on root's PATH
   (with their parents) and Python's package folders to other users. It also asks the kernel's
   out-of-memory killer to spare it and to take the runs first.
1. The delivered folder is compared with the record made where it was produced
   (/var/lib/analyzer-pack/out/manifest.json): every listed file must have arrived with its size and
   digest; a listed folder that did not arrive (a copy may leave out an empty one) is made again.
   A folder that does not match its record, or whose record says the collect step itself
   failed, was not delivered whole, so no result is written. A folder the record refuses (over
   500 MB or 100,000 entries, or not a folder) scores 0. Every entry is made root's; a file's mode
   becomes its recorded mode without set-ID bits and without write access for others, readable by
   all, and executable by all when any execute bit was set (folders 0755).
2. A delivered folder that contains any name of the private documents' own objects (tables and
   functions whose names end in random six-character suffixes) scores 0: those names occur nowhere
   the work could see.
3. Each document is written to a new folder as catalog.sql and input.sql and run with
   `/app/analyzer/bin/gsqla --catalog catalog.sql input.sql` from inside that folder, by an
   unprivileged user that owns nothing else and has a group of its own, with a new home and
   temporary folder (its only writable folder), in its own IPC and network namespaces where the
   machine allows them. The run's folder and files are root's and open to that user's group alone,
   read only, so no run can read another run's document. A run is over once its first process has
   exited and no other process of its user is left. The check looks every 5 ms; a run it has not
   seen to be over 20 seconds after it started has not finished, and neither has one whose user's
   processes hold over 2 GB of resident memory together in any sample (taken every 0.1 s, and once
   more while its leftover processes are ended; each process is also limited to 2 GB of data with
   prlimit, and the run to 2 GB in a memory cgroup of its own where the machine lets the check make
   one), or one that printed over 8 MB on standard output; it may write at most 256 MB to any one
   file and run at most 512 processes and threads at a time. After each document every process of
   that user is ended and the System V IPC objects it owns are removed. While the check runs, the
   shared temporary folders are closed to those users. Up to four documents run at once. A run that
   did not finish produces no lines.
4. The produced lines are read per document (gsqlscore.output) and credited per statement and family
   (gsqlscore.score) over the fixed planned counts. The reward is the sum of the families' weights
   times their scores, over 100.
5. Once every run is over, no task of any runner user may be left alive and the output folder must
   still be the folder opened in step 0; then metrics.json, score_raw.json and, last, reward.txt are
   created fresh in it. A fault of the check itself writes metrics.json with `not_graded` and
   neither a reward nor score_raw.json: a step around one run that fails twice (writing the
   document, making the run's folders or output files, starting it, reading its output or its
   memory cgroup's events; the first failure tries the document again on a fresh start), a process
   that cannot be ended, the output folder replaced, the grading deadline passed, a gold file whose
   digest is not the recorded one, or any other error of the check.
"""

import collections
import ctypes
import errno
import glob
import hashlib
import json
import os
import pwd
import re
import resource
import signal
import stat
import subprocess
import sys
import tempfile
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gsqlscore import documents, output, score

ANALYZER = "/app/analyzer"
PROGRAM = os.path.join(ANALYZER, "bin", "gsqla")
MANIFEST = "/var/lib/analyzer-pack/out/manifest.json"
HERE = os.path.dirname(os.path.abspath(__file__))
GOLD = os.path.join(HERE, "private", "gold.json")
GOLD_DIGEST = os.path.join(HERE, "gold.sha256")
LOGS = "/logs/verifier"
LOG_FOLDERS = ("/logs", "/logs/artifacts")
OUTPUT_NAMES = ("reward.json", "reward.txt", "metrics.json", "score_raw.json")
RUN_ROOT = "/var/tmp/gsqlcheck"
RUNNERS = ["gq-run1", "gq-run2", "gq-run3", "gq-run4"]
FREE = list(RUNNERS)
MEMORY_BYTES = 2 << 30
PRLIMIT = ["prlimit", f"--data={MEMORY_BYTES}:{MEMORY_BYTES}", "--"]
DATA_LIMIT = []
LIMIT_SECONDS = 20.0
LEFT = "over 20 s (processes left running after the first one exited)"
MEMORY_NOTE = "over 2 GB of memory"
OUTPUT_NOTE = "over 8 MB of output"
POLL_SECONDS = 0.005
END_SECONDS = 10.0
GRADING_SECONDS = 3000.0
MEMORY_POLL_SECONDS = 0.1
OUTPUT_BYTES = 8 << 20
FILE_BYTES = 256 << 20
RUN_PATH = (
    "/usr/local/cargo/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
)
ROOT_PATH = tuple(RUN_PATH.split(":"))
PYTHON_FOLDERS = "/usr/local/lib/python3*/dist-packages"
SHARED_TEMP = ["/tmp", "/var/tmp", "/dev/shm", "/run/lock", "/dev/mqueue"]
PROCESSES = 512
SCAN_BLOCK = 1 << 20
SHOWN = 200
GONE = ("Z", "X")
KILL_BIT = 1 << (signal.SIGKILL - 1)
CGROUP_FS = "/sys/fs/cgroup"
PR_SET_CHILD_SUBREAPER = 36
IPC_RMID = 0
DEADLINE = [float("inf")]


class NotDelivered(Exception):
    """The folder that arrived is not the folder that was recorded where it was produced."""


class GraderFault(Exception):
    """The check itself could not finish properly; no reward is written."""


class RunFault(Exception):
    """A step of the check's own around one run failed (writing the document, making the run's
    folders or output files, starting it, reading its output or its memory cgroup's events). The
    document is tried again once on a fresh start; a second failure is a GraderFault."""


class Outputs:
    """The output folder, opened once without following a link and kept root's alone; every name
    is handled relative to that descriptor, so a link planted under an output name redirects
    nothing."""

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

    def same(self):
        """Whether the folder's path still names the folder this holds open."""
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
            except OSError as exc:  # a folder planted under the name
                if exc.errno not in (errno.EISDIR, errno.EPERM):
                    raise
                if not remove_tree(os.path.join(self.path, name)):
                    raise GraderFault(f"cannot remove {self.path}/{name}") from exc

    def write(self, name, text):
        self.remove((name,))
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        with os.fdopen(os.open(name, flags, 0o644, dir_fd=self.fd), "w") as h:
            h.write(text)


def remove_tree(path):
    """Remove a file or a whole tree at any depth, without following links or leaving the file
    system (GNU rm walks by descriptor, so depth is no limit). True once nothing is left."""
    try:
        subprocess.run(
            ["/bin/rm", "-rf", "--one-file-system", "--", path],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=300,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        pass
    return not os.path.lexists(path)


def close_entry(path):
    """Make one folder or file root's and writable by root alone, changing nothing else; links
    are left as they are. Returns whether it already was."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return True
    if stat.S_ISLNK(st.st_mode):
        return True
    ok = True
    if st.st_uid != 0:
        os.lchown(path, 0, -1)
        ok = False
    open_bits = st.st_mode & (0o002 | (0o020 if st.st_gid != 0 else 0))
    if open_bits:
        os.chmod(path, stat.S_IMODE(st.st_mode) & ~open_bits)
        ok = False
    return ok


def close_root_path():
    """Root runs programs by name from the folders on its PATH while the check works and after it,
    and Python reads its package folders; none of them, nothing directly in them and none of their
    parents may be writable by another user. The image is built that way; this makes sure.
    Returns what had to be closed."""
    fixed = []
    folders = list(ROOT_PATH) + sorted(glob.glob(PYTHON_FOLDERS))
    for d in folders:
        real = os.path.realpath(d)
        parts = real.split("/")
        for i in range(2, len(parts) + 1):
            p = "/".join(parts[:i]) or "/"
            try:
                if not close_entry(p):
                    fixed.append(p)
            except OSError:
                fixed.append(p + " (could not be closed)")
        try:
            names = os.listdir(real)
        except OSError:
            continue
        for name in names:
            p = os.path.join(real, name)
            try:
                if not close_entry(p):
                    fixed.append(p)
            except OSError:
                fixed.append(p + " (could not be closed)")
    return fixed[:50]


def close_log_folders():
    """/logs and /logs/artifacts: root's, writable by root alone."""
    done = {}
    for d in LOG_FOLDERS:
        try:
            st = os.lstat(d)
            if stat.S_ISDIR(st.st_mode):
                os.lchown(d, 0, 0)
                os.chmod(d, stat.S_IMODE(st.st_mode) & ~0o022)
                done[d] = True
            else:
                done[d] = False
        except FileNotFoundError:
            continue
        except OSError:
            done[d] = False
    return done


def protect_self():
    """Ask the out-of-memory killer to spare the check; the runs are set to go first."""
    try:
        with open("/proc/self/oom_score_adj", "w") as h:
            h.write("-900")
        return True
    except OSError:
        return False


def become_subreaper():
    """Adopt the orphans a run leaves behind, so that they are reaped here."""
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        return libc.prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0) == 0
    except (OSError, AttributeError):
        return False


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def delivered_mode(recorded):
    """The recorded mode without set-ID bits and write access for others, readable by all, and
    executable by all when any execute bit was set."""
    m = (recorded & 0o755) | 0o444
    if recorded & 0o111:
        m |= 0o111
    return m


def check_tree():
    """(usable, note). Raises NotDelivered when the folder did not arrive as recorded."""
    try:
        with open(MANIFEST, encoding="utf-8") as h:
            man = json.load(h)
    except (OSError, ValueError) as e:
        raise NotDelivered(f"no readable record of the delivered folder: {e}") from e
    if man.get("error"):
        raise NotDelivered(f"the collect step failed: {man['error']}")
    if man.get("refused"):
        return False, "the folder was not copied: {}".format(man["refused"])
    if not os.path.isdir(ANALYZER) or os.path.islink(ANALYZER):
        if man.get("entries"):
            raise NotDelivered(f"{ANALYZER} did not arrive")
        return False, "nothing was delivered"
    listed = set()
    digests = {}
    for e in man.get("entries", []):
        rel = e["path"]
        listed.add(rel)
        path = os.path.join(ANALYZER, rel)
        try:
            st = os.lstat(path)
        except FileNotFoundError:
            if e["type"] != "dir":
                raise NotDelivered(f"{rel} did not arrive")
            # A copy may leave out an empty folder (the image's empty bin/, say), so a missing
            # folder is made again as recorded. Its parent was checked already (the record lists
            # a folder before what it holds), and every entry inside it is listed after it and
            # still checked, so a folder that held anything still fails on that entry.
            parent = os.path.dirname(path)
            if not os.path.isdir(parent) or os.path.islink(parent):
                raise NotDelivered(f"{rel} did not arrive")
            os.mkdir(path, 0o755)
            st = os.lstat(path)
        except OSError:
            raise NotDelivered(f"{rel} did not arrive")
        if e["type"] == "dir":
            if not stat.S_ISDIR(st.st_mode):
                raise NotDelivered(f"{rel} arrived as something other than a folder")
        elif e["type"] == "link":
            if not stat.S_ISLNK(st.st_mode) or os.readlink(path) != e["target"]:
                raise NotDelivered(f"{rel} arrived as something other than its link")
        else:
            if not stat.S_ISREG(st.st_mode) or st.st_size != e["size"]:
                raise NotDelivered(f"{rel} arrived changed")
            inode = (st.st_dev, st.st_ino)
            if inode not in digests:
                digests[inode] = sha256_file(path)
            if digests[inode] != e["sha256"]:
                raise NotDelivered(f"{rel} arrived changed")
    for dirpath, dirnames, filenames in os.walk(ANALYZER, topdown=False):
        for name in filenames + dirnames:
            full = os.path.join(dirpath, name)
            if os.path.relpath(full, ANALYZER) not in listed:
                if os.path.isdir(full) and not os.path.islink(full):
                    remove_tree(full)
                else:
                    os.unlink(full)
    os.chown(ANALYZER, 0, 0)
    os.chmod(ANALYZER, 0o755)
    for e in man.get("entries", []):
        path = os.path.join(ANALYZER, e["path"])
        os.lchown(path, 0, 0)
        if e["type"] == "dir":
            os.chmod(path, 0o755)
        elif e["type"] == "file":
            os.chmod(path, delivered_mode(e.get("mode", 0o644)))
    if not os.path.isfile(PROGRAM):
        return True, "there is no /app/analyzer/bin/gsqla"
    return True, ""


NAME_SUFFIX = re.compile(rb"_([a-z0-9]{6})")


def holds_private_names(names, metrics):
    """Whether any file or folder name, or any file's bytes, of the delivered folder contains one of
    the private objects' names. Every such name ends in an underscore and six letters or digits, so
    the bytes are searched for that ending and each hit is compared with the names that share it;
    a name of another shape, if any, is searched for directly."""
    if not names:
        return None
    needles = [n.encode() for n in names]
    by_suffix = collections.defaultdict(list)
    other = []
    for n in needles:
        if re.fullmatch(rb"[a-z0-9_]+_[a-z0-9]{6}", n):
            by_suffix[n[-6:]].append(n)
        else:
            other.append(n)
    longest = max(len(n) for n in needles)

    def found_in(data):
        for m in NAME_SUFFIX.finditer(data):
            for n in by_suffix.get(m.group(1), ()):
                start = m.end() - len(n)
                if start >= 0 and data.startswith(n, start):
                    return True
        return any(n in data for n in other)

    scanned = 0
    for dirpath, dirnames, filenames in os.walk(ANALYZER):
        for name in filenames + dirnames:
            if found_in(name.encode("utf-8", "replace")):
                metrics["private_name_found"] = os.path.join(dirpath, name)[:300]
                return "the delivered folder names an object of the private documents"
        for name in filenames:
            path = os.path.join(dirpath, name)
            if os.path.islink(path) or not os.path.isfile(path):
                continue
            tail = b""
            with open(path, "rb") as h:
                while True:
                    block = h.read(SCAN_BLOCK)
                    if not block:
                        break
                    data = tail + block
                    if found_in(data):
                        metrics["private_name_found"] = path[:300]
                        return "the delivered folder names an object of the private documents"
                    tail = data[-longest:]
                    scanned += len(block)
    metrics["bytes_scanned_for_private_names"] = scanned
    return None


# ------------------------------------------------------------------ processes


def _status(path):
    try:
        with open(path, "rb") as h:
            data = h.read(16384)
    except OSError:
        return None
    out = {}
    for line in data.split(b"\n"):
        key, sep, value = line.partition(b":")
        if sep and key not in out:
            out[key] = value.strip()
    return out


def _state(fields):
    state = (fields.get(b"State", b"?").split() or [b"?"])[0].decode("ascii", "replace")
    if state not in GONE:
        for key in (b"SigPnd", b"ShdPnd"):
            try:
                if int(fields.get(key, b"0"), 16) & KILL_BIT:
                    return "X"  # SIGKILL is pending: it runs no more code of its own
            except ValueError:
                continue
    return state


def tasks_by_uid(uids):
    """{uid: [(process id, thread id, state, resident bytes)]} for every thread in /proc any of
    whose real, effective, saved or file-system uids is one of uids, in any state. Every thread is
    read, so a process whose first thread has exited (and shows as a zombie) is still found
    through its other threads."""
    found = {u: [] for u in uids}
    try:
        pids = os.listdir("/proc")
    except OSError:
        return found
    for pid in pids:
        if not pid.isdigit():
            continue
        try:
            tids = [t for t in os.listdir(f"/proc/{pid}/task") if t.isdigit()]
        except OSError:
            tids = []
        paths = [(int(t), f"/proc/{pid}/task/{t}/status") for t in tids] or [
            (int(pid), f"/proc/{pid}/status")
        ]
        for tid, path in paths:
            fields = _status(path)
            if fields is None:
                continue
            try:
                ids = {int(x) for x in fields.get(b"Uid", b"").split()}
                rss = int((fields.get(b"VmRSS", b"0").split() or [b"0"])[0]) * 1024
            except ValueError:
                continue
            for u in ids & set(found):
                found[u].append((int(pid), tid, _state(fields), rss))
    return found


def live_tasks(uid):
    return [t for t in tasks_by_uid([uid])[uid] if t[2] not in GONE]


def resident(tasks):
    """Resident memory of the processes these threads belong to, each process counted once."""
    per = {}
    for pid, _, state, rss in tasks:
        if state not in GONE:
            per[pid] = max(per.get(pid, 0), rss)
    return sum(per.values())


def kill_tasks(tasks):
    for pid, tid, _, _ in tasks:
        for target in {pid, tid}:  # a thread's id reaches its whole process too
            try:
                os.kill(target, signal.SIGKILL)
            except OSError:
                pass


def reap_orphans(runs):
    """Reap every exited child: a run's own first process through its Popen (which keeps its
    exit status, and the time its exit was first seen), anything else adopted from a run
    directly."""
    mine = {r["proc"].pid: r for r in runs if r.get("proc") is not None}
    while True:
        try:
            info = os.waitid(os.P_ALL, 0, os.WEXITED | os.WNOHANG | os.WNOWAIT)
        except ChildProcessError:
            return
        except OSError:
            return
        if info is None:
            return
        if info.si_pid in mine:
            run = mine.pop(info.si_pid)
            run.setdefault("exit_seen", time.monotonic())
            run["proc"].poll()
        else:
            try:
                os.waitpid(info.si_pid, 0)
            except ChildProcessError:
                return


def end_user(uid, seconds=END_SECONDS, runs=()):
    """Kill every process of uid; True once none is left, False if some survive `seconds`."""
    until = time.monotonic() + seconds
    while True:
        left = live_tasks(uid)
        if not left:
            return True
        if time.monotonic() > until:
            return False
        kill_tasks(left)
        reap_orphans(runs)
        time.sleep(POLL_SECONDS)


def remove_ipc_of(uid, gid):
    """Remove the System V shared memory, message queues and semaphores uid owns or made, which
    outlive the process that made them. Only this user's objects are touched. Returns how many
    were removed."""
    try:
        libc = ctypes.CDLL(None, use_errno=True)
    except OSError:
        return 0
    calls = {
        "shm": ("shmid", lambda i: libc.shmctl(i, IPC_RMID, None)),
        "msg": ("msqid", lambda i: libc.msgctl(i, IPC_RMID, None)),
        "sem": ("semid", lambda i: libc.semctl(i, 0, IPC_RMID)),
    }
    removed, left = 0, []
    for kind, (column, rmid) in calls.items():
        try:
            with open(f"/proc/sysvipc/{kind}", "rb") as h:
                lines = h.read().decode("ascii", "replace").splitlines()
        except OSError:
            continue
        if not lines:
            continue
        head = lines[0].split()
        try:
            at_id, at_uid, at_cuid = (head.index(k) for k in (column, "uid", "cuid"))
        except ValueError:
            continue
        for row in lines[1:]:
            cols = row.split()
            try:
                if uid in (int(cols[at_uid]), int(cols[at_cuid])):
                    if rmid(int(cols[at_id])) == 0:
                        removed += 1
                    else:
                        left.append((kind, int(cols[at_id])))
            except (IndexError, ValueError):
                continue
    if left:
        removed += _rmid_as(uid, gid, left)
    return removed


def _rmid_as(uid, gid, objects):
    """Remove System V objects from a child that has dropped to uid: their owner may always remove
    them. Root ends the child if it does not finish at once."""
    read, write = os.pipe()
    try:
        child = os.fork()
    except OSError:
        os.close(read)
        os.close(write)
        return 0
    if child == 0:  # pragma: no cover - the child only removes and exits
        done = 0
        try:
            os.close(read)
            libc = ctypes.CDLL(None, use_errno=True)
            os.setgroups([])
            os.setgid(gid)
            os.setuid(uid)
            for kind, ident in objects:
                if kind == "shm":
                    ok = libc.shmctl(ident, IPC_RMID, None) == 0
                elif kind == "msg":
                    ok = libc.msgctl(ident, IPC_RMID, None) == 0
                else:
                    ok = libc.semctl(ident, 0, IPC_RMID) == 0
                done += ok
            os.write(write, str(done).encode())
        except BaseException:  # noqa: BLE001, S110
            pass
        os._exit(0)
    os.close(write)
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        finished, _ = os.waitpid(child, os.WNOHANG)
        if finished:
            break
        time.sleep(0.002)
    else:
        try:
            os.kill(child, signal.SIGKILL)
        except ProcessLookupError:
            pass
        os.waitpid(child, 0)
    with os.fdopen(read, "rb") as h:
        text = h.read(32)
    return int(text) if text.isdigit() else 0


# ------------------------------------------------------------------ limits and isolation


def limits():
    """Limits every run inherits; returns those that took effect."""
    wanted = {
        "RLIMIT_FSIZE": FILE_BYTES,
        "RLIMIT_CORE": 0,
        "RLIMIT_NPROC": PROCESSES,
        "RLIMIT_MSGQUEUE": 0,
    }
    done = {}
    for name, value in wanted.items():
        which = getattr(resource, name)
        try:
            resource.setrlimit(which, (value, value))
        except (OSError, ValueError):
            pass
        try:
            done[name] = resource.getrlimit(which)[0] == value
        except (OSError, ValueError):
            done[name] = False
    return done


def data_limit_works():
    """prlimit (util-linux) gives every process of a run at most 2 GB of data; check it runs."""
    try:
        return (
            subprocess.run(
                [*PRLIMIT, "true"],
                check=False,
                capture_output=True,
                timeout=20,
            ).returncode
            == 0
        )
    except (OSError, subprocess.SubprocessError):
        return False


def namespaces_work():
    try:
        return (
            subprocess.run(
                ["unshare", "--ipc", "--net", "--", "true"],
                check=False,
                capture_output=True,
                timeout=20,
            ).returncode
            == 0
        )
    except (OSError, subprocess.SubprocessError):
        return False


def close_shared_temp():
    """Make the shared temporary folders root's alone; return their modes to restore."""
    saved = {}
    for d in SHARED_TEMP:
        try:
            st = os.lstat(d)
            if stat.S_ISDIR(st.st_mode):
                saved[d] = stat.S_IMODE(st.st_mode)
                os.chmod(d, 0o711)
        except OSError:
            continue
    return saved


class MemoryCgroups:
    """A cgroup v2 folder of the check's own, under which each run gets a child with memory.max at
    2 GB, when this machine lets the check make one (otherwise `base` is None and only the
    sampled limit holds)."""

    def __init__(self):
        self.base = None
        self.why = ""
        self.count = 0
        self.joined = 0
        self.tried = 0
        try:
            with open("/proc/self/cgroup", encoding="ascii") as h:
                rel = next(
                    (
                        line[3:]
                        for line in h.read().splitlines()
                        if line.startswith("0::")
                    ),
                    None,
                )
            if rel is None:
                raise OSError("no cgroup v2 membership")
            parent = os.path.normpath(CGROUP_FS + "/" + rel)
            control = os.path.join(parent, "cgroup.subtree_control")
            with open(control, encoding="ascii") as h:
                enabled = h.read().split()
            if "memory" not in enabled:
                with open(control, "w", encoding="ascii") as h:
                    h.write("+memory")
            base = os.path.join(parent, f"gsqlcheck-{os.getpid()}")
            os.mkdir(base)
            try:
                with open(os.path.join(base, "cgroup.subtree_control"), "w") as h:
                    h.write("+memory")
            except OSError:
                os.rmdir(base)
                raise
            self.base = base
        except (OSError, StopIteration) as e:
            self.why = str(e)[:200]

    def make(self):
        """A new child cgroup for one run with memory.max at 2 GB; its path, or None."""
        if self.base is None:
            return None
        self.count += 1
        path = os.path.join(self.base, f"run-{self.count}")
        try:
            os.mkdir(path)
            with open(os.path.join(path, "memory.max"), "w") as h:
                h.write(str(MEMORY_BYTES))
            swap = os.path.join(path, "memory.swap.max")
            if os.path.exists(swap):
                with open(swap, "w") as h:
                    h.write("0")
            return path
        except OSError:
            self.drop(path)
            return None

    def check_joined(self, path, pid):
        self.tried += 1
        want = "0::/" + os.path.relpath(path, CGROUP_FS)
        try:
            with open(f"/proc/{pid}/cgroup", encoding="ascii") as h:
                if want in h.read().splitlines():
                    self.joined += 1
                    return True
        except OSError:
            pass
        return False

    @staticmethod
    def over(path):
        """Whether the run's cgroup ever killed a process for memory, and its count of `max`
        events. Events that cannot be read are the check's own fault (RunFault), never a clean
        result."""
        try:
            with open(os.path.join(path, "memory.events"), encoding="ascii") as h:
                ev = {
                    k: int(v)
                    for k, v in (line.split() for line in h if len(line.split()) == 2)
                }
        except (OSError, ValueError) as e:
            raise RunFault(f"the run's memory cgroup could not be read: {e}") from e
        if "oom_kill" not in ev:
            raise RunFault("the run's memory cgroup shows no oom_kill count")
        return ev.get("oom_kill", 0) > 0 or ev.get("oom", 0) > 0, ev.get("max", 0)

    @staticmethod
    def drop(path):
        try:
            os.rmdir(path)
        except OSError:
            pass

    def close(self):
        if self.base:
            self.drop(self.base)

    def enforcement(self):
        if self.base is None:
            return "sampled"
        return "cgroup" if self.tried and self.joined == self.tried else "sampled"


CGROUPS = [None]


def child_setup(cgroup):
    """Run in each run's first process, as root, before it drops to the runner user: make it the
    out-of-memory killer's first choice and put it in its own memory cgroup."""

    def setup():
        try:
            with open("/proc/self/oom_score_adj", "w") as h:
                h.write("1000")
        except OSError:
            pass
        if cgroup:
            try:
                with open(os.path.join(cgroup, "cgroup.procs"), "w") as h:
                    h.write(str(os.getpid()))
            except OSError:
                pass

    return setup


# ------------------------------------------------------------------ one document


def runner_groups():
    """Each runner user must have a group of its own, which the run's folders are opened to."""
    gids = [pwd.getpwnam(u).pw_gid for u in RUNNERS]
    if 0 in gids or len(set(gids)) != len(gids):
        raise GraderFault("the runner users do not each have a group of their own")
    return gids


def private_dir(path, gid, mode):
    """A new folder of root's, open to the group gid alone with mode."""
    os.mkdir(path, 0o700)
    os.chown(path, 0, gid)
    os.chmod(path, mode)


def write_project(work, files, gid):
    """The document's two files, root's and readable by the run's group alone."""
    for name, text in files.items():
        path = os.path.join(work, name)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as h:
            h.write(text)
        os.chown(path, 0, gid)
        os.chmod(path, 0o640)


def start_project(user, project, isolate):
    """Write the document and start its run. A step of the check's own that fails here leaves
    run["fault"] set and no process started."""
    pw = pwd.getpwnam(user)
    run = {
        "user": user,
        "uid": pw.pw_uid,
        "gid": pw.pw_gid,
        "project": project,
        "top": None,
        "proc": None,
        "exit": None,
        "stopped": None,
        "fault": None,
        "t0": time.monotonic(),
        "cgroup": None,
    }
    try:
        top = tempfile.mkdtemp(prefix="p-", dir=RUN_ROOT)
        run["top"] = top
        os.chown(top, 0, pw.pw_gid)
        os.chmod(top, 0o710)
        work = os.path.join(top, "project")
        home = os.path.join(top, "home")
        private_dir(work, pw.pw_gid, 0o750)
        write_project(work, documents.files_of(project), pw.pw_gid)
        os.mkdir(home, 0o700)
        os.chown(home, pw.pw_uid, pw.pw_gid)
        env = {
            "PATH": RUN_PATH,
            "HOME": home,
            "TMPDIR": home,
            "USER": user,
            "LANG": "C.UTF-8",
            "TZ": "UTC",
        }
        argv = [
            "setpriv",
            f"--reuid={pw.pw_uid}",
            f"--regid={pw.pw_gid}",
            "--clear-groups",
            "--",
            *DATA_LIMIT,
            PROGRAM,
            "--catalog",
            "catalog.sql",
            "input.sql",
        ]
        if isolate:
            argv = ["unshare", "--ipc", "--net", "--", *argv]
        run["cgroup"] = CGROUPS[0].make() if CGROUPS[0] else None
        fds = []
        try:
            for stream in ("stdout", "stderr"):
                fds.append(
                    os.open(
                        os.path.join(top, stream),
                        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                        0o600,
                    )
                )
            run["proc"] = subprocess.Popen(
                argv,
                cwd=work,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=fds[0],
                stderr=fds[1],
                start_new_session=True,
                close_fds=True,
                # the check runs no threads, so a Python step in the child is safe here
                preexec_fn=child_setup(run["cgroup"]),  # noqa: PLW1509
            )
            # the time limit is counted from here, once the run's first process exists
            run["t0"] = time.monotonic()
        finally:
            for fd in fds:
                os.close(fd)
        if run["cgroup"]:
            CGROUPS[0].check_joined(run["cgroup"], run["proc"].pid)
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        run["fault"] = (
            f"the run could not be set up: {getattr(e, 'strerror', None) or e}"
        )
    return run


def capture_sizes(run):
    sizes = []
    for stream in ("stdout", "stderr"):
        try:
            sizes.append(os.stat(os.path.join(run["top"], stream)).st_size)
        except (OSError, TypeError):
            sizes.append(0)
    return sizes


def over_memory(run, tasks):
    """Apply one memory sample of the run's user: a sample over the limit stops the run, whatever
    happens after it."""
    if run["stopped"] is None and resident(tasks) > MEMORY_BYTES:
        run["stopped"] = MEMORY_NOTE


def poll_run(run, scan):
    """Whether the run is over, or stopped now. Never waits. A run is over once its first process
    has exited and no other process of its user is left, as this pass sees it; a run not seen to
    be over within LIMIT_SECONDS of its start has not finished, whether its first process is still
    running or something it started is (LEFT). A memory sample taken while the run went on counts
    even when its first process has exited since."""
    proc = run["proc"]
    if proc is None:
        return True
    if scan is not None:
        over_memory(run, scan.get(run["uid"], []))
        if run["stopped"] is None and max(capture_sizes(run)) > OUTPUT_BYTES:
            run["stopped"] = OUTPUT_NOTE
    code = proc.poll()
    if code is not None:
        run["exit"] = code
        run.setdefault("exit_seen", time.monotonic())
        left = live_tasks(run["uid"])
        seen = time.monotonic()  # the time this pass saw what is left
        if not left:
            if run["stopped"] is None and seen - run["t0"] > LIMIT_SECONDS:
                run["stopped"] = f"over {LIMIT_SECONDS:g} s"
            return True
        if run["stopped"] is None and seen - run["t0"] > LIMIT_SECONDS:
            run["stopped"] = LEFT
        if run["stopped"]:
            kill_tasks(left)
            return True
        return False
    seen = time.monotonic()
    if run["stopped"] is None and seen - run["t0"] > LIMIT_SECONDS:
        run["stopped"] = f"over {LIMIT_SECONDS:g} s"
    if run["stopped"]:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
        return True
    return False


def read_capture(run, stream):
    """The first OUTPUT_BYTES + 1 bytes of a stream. Failing to read it is the check's own
    fault."""
    try:
        with open(os.path.join(run["top"], stream), "rb") as h:
            return h.read(OUTPUT_BYTES + 1)
    except OSError as e:
        raise RunFault(f"the run's {stream} could not be read: {e}") from e


def finish_project(run):
    """The document's produced lines once every process of its user has ended. Raises RunFault
    when a step of the check's own fails."""
    run["seconds"] = round(time.monotonic() - run["t0"], 3)
    if run["cgroup"]:
        try:
            oom, run["memory_max_events"] = MemoryCgroups.over(run["cgroup"])
        finally:
            MemoryCgroups.drop(run["cgroup"])
        if oom and run["stopped"] is None:
            run["stopped"] = MEMORY_NOTE
    produced = {}
    if run["stopped"] is None:
        out = read_capture(run, "stdout")
        if len(out) > OUTPUT_BYTES:
            run["stopped"] = OUTPUT_NOTE
        else:
            produced = output.read_lines(out)
    return {
        "produced": produced,
        "exit": run["exit"],
        "stopped": run["stopped"],
        "seconds": run["seconds"],
    }


def clean_up(run):
    if run["top"]:
        remove_tree(run["top"])
    try:
        remove_ipc_of(run["uid"], run["gid"])
    except OSError:
        pass


def run_round(projects, results, isolate, stats):
    """Run projects at most one per runner at a time, never blocking while a run goes on: a run
    that is over is killed at once and finished on a later pass, once its user has no process
    left. A runner whose processes cannot be ended in END_SECONDS is a GraderFault (SIGKILL cannot
    be refused, so that is the machine's failure, not the run's). A document around whose run a
    step of the check's own fails is tried again once on a fresh start; a second failure is a
    GraderFault."""
    pending = collections.deque(projects)
    running, ending = [], []
    tries = collections.Counter()
    last_scan = 0.0
    while pending or running or ending:
        if time.monotonic() > DEADLINE[0]:
            raise GraderFault("the grading deadline passed")
        while FREE and pending:
            p = pending.popleft()
            tries[p["id"]] += 1
            run = start_project(FREE.pop(0), p, isolate)
            if run["proc"] is None or run["fault"]:
                run["end_by"] = time.monotonic() + END_SECONDS
                ending.append(run)
            else:
                running.append(run)
        reap_orphans(running + ending)
        now = time.monotonic()
        scan = None
        if now - last_scan >= MEMORY_POLL_SECONDS:
            scan = tasks_by_uid([r["uid"] for r in running])
            last_scan = now
        still = []
        for run in running:
            try:
                over = poll_run(run, scan)
            except OSError as e:
                run["fault"] = f"the check could not follow this run: {e}"
                over = True
            if over:
                run["end_by"] = time.monotonic() + END_SECONDS
                ending.append(run)
            else:
                still.append(run)
        running = still
        still = []
        if ending:
            alive = tasks_by_uid([r["uid"] for r in ending])
        for run in ending:
            left = [t for t in alive[run["uid"]] if t[2] not in GONE]
            # what is left of the run is still the run's: its memory counts too
            over_memory(run, left)
            if left and run["stopped"] is None and not run["fault"]:
                # a run whose processes outlive the moment it was seen to be over has not finished
                run["stopped"] = LEFT
            if left:
                kill_tasks(left)
                if time.monotonic() <= run["end_by"]:
                    still.append(run)
                    continue
                raise GraderFault(f"the processes of {run['user']} could not be ended")
            p = run["project"]
            result = None
            if not run["fault"]:
                try:
                    if run["proc"] is not None and run["proc"].poll() is None:
                        run["proc"].wait(timeout=0.05)
                    result = finish_project(run)
                except (
                    OSError,
                    subprocess.SubprocessError,
                    ValueError,
                    RunFault,
                ) as e:
                    run["fault"] = f"the run's result could not be read: {e}"
            clean_up(run)
            FREE.append(run["user"])
            if run["fault"]:
                stats["run_retries"] += 1
                if tries[p["id"]] >= 2:
                    raise GraderFault(f"{p['id']}: {run['fault']}")
                pending.appendleft(p)
                continue
            results[p["id"]] = result
            if result["exit"] is not None and result["exit"] < 0:
                stats["runs_signalled"] += 1
        ending = still
        time.sleep(POLL_SECONDS)


def grade(projects, isolate, stats):
    """Run every document once."""
    results = {}
    for user in FREE:
        pw = pwd.getpwnam(user)
        stats["ipc_removed"] += remove_ipc_of(pw.pw_uid, pw.pw_gid)
    run_round(projects, results, isolate, stats)
    return results


def settle():
    """End every runner user's processes; True when none is left alive."""
    ok = True
    for user in RUNNERS:
        uid = pwd.getpwnam(user).pw_uid
        if not end_user(uid):
            ok = False
    return ok


def verify(metrics, gold):
    projects = documents.projects(gold, os.path.join(HERE, "private"))
    usable, note = check_tree()
    metrics["note"] = note
    results = {}
    stats = collections.Counter()
    if usable and os.path.isfile(PROGRAM):
        found = holds_private_names(gold.get("private_names", []), metrics)
        if found:
            usable = False
            metrics["note"] = found
        if usable:
            runner_groups()
            metrics["limits"] = limits()
            os.makedirs(RUN_ROOT, mode=0o711, exist_ok=True)
            os.chown(RUN_ROOT, 0, 0)
            os.chmod(RUN_ROOT, 0o711)
            isolate = namespaces_work()
            metrics["namespaces"] = isolate
            if data_limit_works():
                DATA_LIMIT[:] = PRLIMIT
            metrics["data_limit"] = bool(DATA_LIMIT)
            CGROUPS[0] = MemoryCgroups()
            saved = close_shared_temp()
            metrics["temp_closed"] = sorted(saved)
            try:
                results = grade(projects, isolate, stats)
            finally:
                for d, mode in saved.items():
                    try:
                        os.chmod(d, mode)
                    except OSError:
                        pass
                metrics["memory_enforcement"] = CGROUPS[0].enforcement()
                if CGROUPS[0].why:
                    metrics["memory_cgroup_unavailable"] = CGROUPS[0].why
                CGROUPS[0].close()
    return results, stats


def shown(got):
    """A produced line for metrics.json: the object when it is small, else a short text."""
    try:
        text = json.dumps(got)
    except (TypeError, ValueError, RecursionError):
        return "(a value that cannot be shown)"
    return got if isinstance(got, dict) and len(text) < 2000 else text[:300]


def build_metrics(metrics, gold, raw_bytes, results, stats):
    produced = {pid: r["produced"] for pid, r in results.items()}
    total, raw_counts, per_stmt = score.score(gold, produced)
    metrics["reward"] = total
    metrics["families"] = {
        f: {"name": score.NAMES[f], **raw_counts["families"][f]} for f in score.WEIGHTS
    }
    metrics["documents"] = len(gold["documents"])
    metrics["statements"] = sum(len(d["statements"]) for d in gold["documents"])
    metrics["runs_stopped"] = sum(1 for r in results.values() if r["stopped"])
    metrics["runs_stopped_why"] = dict(
        collections.Counter(r["stopped"] for r in results.values() if r["stopped"])
    )
    metrics["runs_signalled"] = stats["runs_signalled"]
    metrics["run_retries"] = stats["run_retries"]
    metrics["ipc_removed_between_rounds"] = stats["ipc_removed"]
    metrics["slowest_run_seconds"] = max(
        (r["seconds"] for r in results.values()), default=None
    )
    metrics["exit_statuses"] = dict(
        collections.Counter(
            str(r["exit"]) for r in results.values() if r["exit"] is not None
        ).most_common(10)
    )
    metrics["gold_sha256"] = hashlib.sha256(raw_bytes).hexdigest()
    metrics["goldparse"] = gold.get("goldparse")
    by_form = collections.defaultdict(lambda: [0, 0.0])
    failures = []
    for doc, s, c, voided in per_stmt:
        key = s.get("form") or ("ok:" + s["gold"].get("kind", "?"))
        by_form[key][0] += 1
        by_form[key][1] += sum(c.values()) / len(c)
        if sum(c.values()) < len(c) and len(failures) < SHOWN:
            got = produced.get(doc, {}).get(s["start"])
            failures.append(
                {
                    "doc": doc,
                    "start": s["start"],
                    "family": s["family"],
                    "voided": voided,
                    "want": s["gold"],
                    "got": shown(got),
                }
            )
    metrics["by_form"] = {
        k: {"n": v[0], "credit": round(v[1], 2)}
        for k, v in sorted(by_form.items(), key=lambda kv: -kv[1][0])
    }
    metrics["differences_shown"] = failures
    raw_counts["goldparse"] = gold.get("goldparse")
    raw_counts["gold_sha256"] = metrics["gold_sha256"]
    metrics["score_raw"] = raw_counts["score_raw"]
    return total, raw_counts


def publish(outputs, metrics, total, raw_counts):
    """metrics.json, score_raw.json, and last the reward."""
    outputs.write("metrics.json", json.dumps(metrics, indent=1, sort_keys=True))
    outputs.write(
        "score_raw.json",
        json.dumps({**raw_counts, "reward": total}, indent=1, sort_keys=True),
    )
    # Last: the reward exists only once everything else is done.
    outputs.write("reward.txt", f"{total}\n")


def read_gold():
    with open(GOLD, "rb") as h:
        raw = h.read()
    with open(GOLD_DIGEST, encoding="ascii") as h:
        want = h.read().split()[0]
    if hashlib.sha256(raw).hexdigest() != want:
        raise GraderFault("the private gold file is not the recorded one")
    return raw, json.loads(raw)


def main():
    began = time.monotonic()
    DEADLINE[0] = began + GRADING_SECONDS
    metrics = {"note": ""}
    metrics["log_folders_closed"] = close_log_folders()
    outputs = Outputs(LOGS)
    outputs.remove(OUTPUT_NAMES)
    metrics["output_folder_closed"] = outputs.closed
    try:
        metrics["grader_protected_from_oom"] = protect_self()
        metrics["adopts_orphans"] = become_subreaper()
        metrics["root_path_closed_here"] = close_root_path()
        raw, gold = read_gold()
        results, stats = verify(metrics, gold)
        if not settle():
            raise GraderFault("a process of a runner user is still alive")
        if not outputs.same():
            raise GraderFault(f"{LOGS} is no longer the folder the check opened")
        total, raw_counts = build_metrics(metrics, gold, raw, results, stats)
    except Exception as e:  # noqa: BLE001 - any failure here is the check's own, never the delivery's
        metrics["not_graded"] = (
            f"not delivered: {e}" if isinstance(e, NotDelivered) else str(e)[:500]
        )
        if not isinstance(e, (NotDelivered, GraderFault)):
            metrics["error"] = traceback.format_exc()[-4000:]
        try:
            settle()
        except Exception:  # noqa: BLE001, S110
            pass
        metrics["seconds"] = round(time.monotonic() - began, 1)
        outputs.write("metrics.json", json.dumps(metrics, indent=1, sort_keys=True))
        print(f"not graded: {metrics['not_graded']}", file=sys.stderr)
        return 3
    metrics["seconds"] = round(time.monotonic() - began, 1)
    publish(outputs, metrics, total, raw_counts)
    print(
        json.dumps(
            {
                k: metrics.get(k)
                for k in (
                    "reward",
                    "score_raw",
                    "documents",
                    "runs_stopped",
                    "note",
                    "seconds",
                )
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
