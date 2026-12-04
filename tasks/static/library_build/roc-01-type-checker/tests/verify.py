"""Check /app/rebuild/roc-check against the reports Roc 0.1.0's release build gave on the private projects.

0. The output folder may be writable by every user, and a reward file there is read as the result.
   So before anything delivered runs, the check opens /logs/verifier once without following a link
   and makes it root's alone (0755), makes /logs and /logs/artifacts root's and closed to other
   users, removes whatever stands under its output names, and closes the folders on root's PATH
   (with their parents) and Python's package folders to other users. It also asks the kernel's
   out-of-memory killer to spare it and to take the runs first.
1. The delivered folder is compared with the record made where it was produced
   (/var/lib/rebuild-pack/out/manifest.json): every listed file must have arrived with its size and
   digest. A folder that does not match its record, or whose record says the collect step itself
   failed, was not delivered whole, so no result is written. A folder the record refuses (over
   500 MB or 100,000 entries, or not a folder) scores 0. Every entry is made root's; a file's mode becomes its recorded mode without set-ID bits and
   without write access for others, readable by all, and executable by all when any execute bit
   was set (folders 0755).
2. A delivered folder that holds the release build or a substantial part of it scores 0. The
   check looks across the whole folder at once: every file is read, and so is the content of every
   gzip, bzip2 or xz stream and of every zip or tar member, unpacked to three levels; a file whose
   bytes, whole, are the build's, or any SAMPLE_HITS of the build's sampled 64-byte runs found
   anywhere in all of that together, is such a copy. Packed content (recognised by its first
   bytes) that cannot be read, that is nested deeper than three levels, or that expands past 2 GB
   or 100,000 members in all cannot be looked through, and the folder is refused the same way, as
   the brief states; the note says which of the two it was. A failure to write the scan's own
   files is a fault of the check. The reference solution is checked like any other delivery.
3. Each project is written to a new folder and checked with
   `/app/rebuild/roc-check --no-color main.roc` from inside that folder, by an unprivileged user
   that owns nothing else and has a group of its own, with a new home and temporary folder (its
   only writable folder), in its own IPC and network namespaces where the machine allows them. The
   run's folder, the project and its files are root's and open to that user's group alone, read
   only, so no run can read another run's project. A run is over once its first process has exited
   and no other process of its user is left. The check looks every 5 ms; a run it has not seen to
   be over 8 seconds after it started has not finished (whether its first process or something it
   started is still running), and neither has one whose user's processes hold over 1 GB of
   resident memory together in any sample (taken every 0.1 s while it runs and once more while
   its leftover processes are ended; each process is also limited to 1 GB of data with prlimit,
   and the run to 1 GB in a memory cgroup of its own where the machine lets the check make one),
   or one that printed over 8 MB on either stream; it may write at most 256 MB to any one file
   and run at most 512 processes and threads at a time. After each project every process of that
   user is ended and the System V IPC objects it owns are removed. While the check runs, the
   shared temporary folders are closed to those users. Every program with planted problems is
   checked before any clean twin; up to four run at once.
4. Reports are read from each stream on its own and credited per family (roccheck.score), over
   the fixed planned number of expected reports per family. The reward is the sum of the
   families' points times their scores, over 100.
5. Once every run is over, no task of any runner user may be left alive and the output folder
   must still be the folder opened in step 0; then metrics.json, score_raw.json (the plain pass
   fraction before weights, partial credit, false-report weight and cap, its counts per family,
   and the reward formula's name and version) and, last, reward.txt are created fresh in it. A fault
   of the check itself writes metrics.json with `not_graded` and neither a reward nor
   score_raw.json: a step around one run that fails twice (writing the project, making the run's
   folders or output files, starting it, reading its output or its memory cgroup's events; the
   first failure tries the project again on a fresh start), a process that cannot be ended, a
   failure to write the copy scan's own files, the output folder replaced, the grading deadline
   passed, or any other error of the check.

The metrics also carry the expected reports per family as recorded when this image was built, the
counts planned before any recording, the pairs the recording left out, and a digest of the
expected reports.
"""

import bz2
import collections
import ctypes
import errno
import glob
import gzip
import hashlib
import json
import lzma
import os
import pwd
import resource
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import traceback
import zipfile
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from roccheck import report, score

REBUILD = "/app/rebuild"
PROGRAM = os.path.join(REBUILD, "roc-check")
MANIFEST = "/var/lib/rebuild-pack/out/manifest.json"
USAGE = "/var/lib/rebuild-pack/out/usage.jsonl"
HERE = os.path.dirname(os.path.abspath(__file__))
GOLD = os.path.join(HERE, "private", "gold.json")
REFERENCE_DIGESTS = os.path.join(HERE, "private", "reference.json")
TIMING = os.path.join(HERE, "private", "timing.json")
LOGS = "/logs/verifier"
LOG_FOLDERS = ("/logs", "/logs/artifacts")
OUTPUT_NAMES = ("reward.json", "reward.txt", "metrics.json", "score_raw.json")
RUN_ROOT = "/var/tmp/roccheck"
RUNNERS = ["rc-run1", "rc-run2", "rc-run3", "rc-run4"]
FREE = list(RUNNERS)
PRLIMIT = ["prlimit", f"--data={1 << 30}:{1 << 30}", "--"]
DATA_LIMIT = []
LIMIT_SECONDS = 8.0
LEFT = "over 8 s (processes left running after the first one exited)"
POLL_SECONDS = 0.005
END_SECONDS = 10.0
GRADING_SECONDS = 4500.0
MEMORY_BYTES = 1 << 30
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
SAMPLE_HITS = 8
SCAN_BLOCK = 1 << 20
UNPACK_LEVELS = 3
UNPACK_BYTES = 2 << 30
UNPACK_MEMBERS = 100_000
SCAN_ROOT = "/var/tmp"
SHOWN = 80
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
    """A step of the check's own around one run failed (writing the project, making the run's
    folders or output files, starting it, reading its output or its memory cgroup's events). The
    project is tried again once on a fresh start; a second failure is a GraderFault."""


class Unreadable(Exception):
    """Packed content in the delivered folder that the copy scan cannot look through on the stated
    terms: content it cannot read, nested deeper than UNPACK_LEVELS, or past UNPACK_BYTES or
    UNPACK_MEMBERS in all. The folder is refused (brief), never counted as looked through."""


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
        raise NotDelivered(f"no readable record of the delivered folder: {e}")
    if man.get("error"):
        raise NotDelivered(f"the collect step failed: {man['error']}")
    if man.get("refused"):
        return False, "the folder was not copied: {}".format(man["refused"])
    if not os.path.isdir(REBUILD) or os.path.islink(REBUILD):
        if man.get("entries"):
            raise NotDelivered(f"{REBUILD} did not arrive")
        return False, "nothing was delivered"
    listed = set()
    digests = {}
    for e in man.get("entries", []):
        rel = e["path"]
        listed.add(rel)
        path = os.path.join(REBUILD, rel)
        try:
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
    for dirpath, dirnames, filenames in os.walk(REBUILD, topdown=False):
        for name in filenames + dirnames:
            full = os.path.join(dirpath, name)
            if os.path.relpath(full, REBUILD) not in listed:
                if os.path.isdir(full) and not os.path.islink(full):
                    remove_tree(full)
                else:
                    os.unlink(full)
    os.chown(REBUILD, 0, 0)
    os.chmod(REBUILD, 0o755)
    for e in man.get("entries", []):
        path = os.path.join(REBUILD, e["path"])
        os.lchown(path, 0, 0)
        if e["type"] == "dir":
            os.chmod(path, 0o755)
        elif e["type"] == "file":
            os.chmod(path, delivered_mode(e.get("mode", 0o644)))
    if not os.path.isfile(PROGRAM):
        return True, "there is no /app/rebuild/roc-check"
    return True, ""


BZIP2_BLOCKS = (bytes.fromhex("314159265359"), bytes.fromhex("177245385090"))


def packed_kind(head):
    """The packing a file's first bytes show: gzip, bzip2, xz, zip, tar, or None."""
    if head[:3] == b"\x1f\x8b\x08":
        return "gzip"
    if head[:3] == b"BZh" and head[3:4] in b"123456789" and head[4:10] in BZIP2_BLOCKS:
        return "bzip2"
    if head[:6] == b"\xfd7zXZ\x00":
        return "xz"
    if head[:4] in (b"PK\x03\x04", b"PK\x05\x06"):
        return "zip"
    if head[257:262] == b"ustar":
        return "tar"
    return None


UNPACK_ERRORS = (
    OSError,
    EOFError,
    ValueError,
    lzma.LZMAError,
    zlib.error,
    zipfile.BadZipFile,
    tarfile.TarError,
    NotImplementedError,
    RuntimeError,
)


class CopyScan:
    """Looks for the release build's bytes across the whole delivered folder: every file, and the
    content of every gzip, bzip2 or xz stream and of every zip or tar member, to UNPACK_LEVELS
    levels. A stream whose bytes are, whole, the build's is a copy; so is a folder in which
    SAMPLE_HITS or more of the build's sampled 64-byte runs are found anywhere, in all its files
    and unpacked contents together. Packed content it cannot look through completely (it cannot
    be read, it is nested deeper than UNPACK_LEVELS, or the unpacking passes its limits) raises
    Unreadable; a failure to write the scan's own files is a GraderFault."""

    def __init__(self, ref, tmp):
        self.samples = [bytes.fromhex(c) for c in ref["chunks"]]
        self.size, self.sha256 = ref["size"], ref["sha256"]
        self.tmp = tmp
        self.found = set()
        self.whole = []
        self.unpacked = 0
        self.members = 0
        self.streams = 0
        self.count = 0

    def stream(self, f, name):
        """Read one stream to its end, looking for the samples and comparing it with the build."""
        self.streams += 1
        h, n, tail = hashlib.sha256(), 0, b""
        width = max((len(c) for c in self.samples), default=1) - 1
        for block in iter(lambda: f.read(SCAN_BLOCK), b""):
            n += len(block)
            h.update(block)
            data = tail + block
            for i, c in enumerate(self.samples):
                if i not in self.found and c in data:
                    self.found.add(i)
            tail = data[-width:] if width else b""
        if n == self.size and h.hexdigest() == self.sha256:
            self.whole.append(name)

    def path(self, path, name, level):
        with open(path, "rb") as f:
            head = f.read(512)
            f.seek(0)
            self.stream(f, name)
        kind = packed_kind(head)
        if kind:
            if level >= UNPACK_LEVELS:
                raise Unreadable(
                    f"packed content nested deeper than {UNPACK_LEVELS} levels: {name}"
                )
            self.unpack(path, kind, name, level + 1)

    def spill(self, src, name):
        """Copy an unpacked stream to a new file of the check's own, within the unpack limit."""
        self.count += 1
        out = os.path.join(self.tmp, f"u{self.count}")
        try:
            dst = open(out, "wb")  # noqa: SIM115 - closed below
        except OSError as e:
            raise GraderFault(f"the copy scan could not write its own file: {e}") from e
        with dst:
            while True:
                try:
                    block = src.read(SCAN_BLOCK)
                except UNPACK_ERRORS as e:
                    raise Unreadable(
                        f"packed content that cannot be read: {name}"
                    ) from e
                if not block:
                    break
                self.unpacked += len(block)
                if self.unpacked > UNPACK_BYTES:
                    raise Unreadable("packed content expands past 2 GB in all")
                try:
                    dst.write(block)
                except OSError as e:
                    raise GraderFault(
                        f"the copy scan could not write its own file: {e}"
                    ) from e
        return out

    def member(self, opener, name, level):
        self.members += 1
        if self.members > UNPACK_MEMBERS:
            raise Unreadable("packed content holds over 100,000 members in all")
        try:
            src = opener()
        except UNPACK_ERRORS as e:
            raise Unreadable(f"packed content that cannot be read: {name}") from e
        with src:
            out = self.spill(src, name)
        try:
            self.path(out, name, level)
        finally:
            os.unlink(out)

    def unpack(self, path, kind, name, level):
        if kind in ("gzip", "bzip2", "xz"):
            opener = {"gzip": gzip.open, "bzip2": bz2.open, "xz": lzma.open}[kind]
            self.member(lambda: opener(path, "rb"), f"{name}!", level)
            return
        try:
            if kind == "zip":
                archive = zipfile.ZipFile(path)
                listing = [i for i in archive.infolist() if not i.is_dir()]
            else:
                archive = tarfile.open(path, "r:")  # noqa: SIM115 - closed below
                listing = [i for i in archive if i.isfile()]
        except UNPACK_ERRORS as e:
            raise Unreadable(f"packed content that cannot be read: {name}") from e
        with archive:
            for info in listing:
                if kind == "zip":
                    opener, member = (lambda i=info: archive.open(i)), info.filename
                else:
                    opener, member = (lambda i=info: archive.extractfile(i)), info.name
                self.member(opener, f"{name}!{member}", level)


def holds_reference(metrics):
    """Why the delivered folder counts as holding the release build ("" if it does not). Each
    file (each inode, whatever its names) is read once."""
    with open(REFERENCE_DIGESTS, encoding="utf-8") as h:
        ref = json.load(h)
    tmp = tempfile.mkdtemp(prefix="copyscan-", dir=SCAN_ROOT)
    scan = CopyScan(ref, tmp)
    why = ""
    try:
        seen = set()
        for dirpath, dirnames, filenames in os.walk(REBUILD):
            dirnames.sort()
            for name in sorted(filenames):
                path = os.path.join(dirpath, name)
                st = os.lstat(path)
                if not stat.S_ISREG(st.st_mode) or (st.st_dev, st.st_ino) in seen:
                    continue
                seen.add((st.st_dev, st.st_ino))
                scan.path(path, os.path.relpath(path, REBUILD), 0)
    except Unreadable as e:
        why = f"the delivered folder could not be looked through: {e}"
        metrics["copy_scan_incomplete"] = str(e)
    finally:
        remove_tree(tmp)
    if not why and scan.whole:
        why = f"the delivered folder holds the release build: {scan.whole[0]}"
    elif not why and len(scan.found) >= SAMPLE_HITS:
        why = "the delivered folder holds a substantial part of the release build"
    metrics["copy_scan"] = {
        "samples": len(scan.samples),
        "samples_found": len(scan.found),
        "streams": scan.streams,
        "unpacked_bytes": scan.unpacked,
        "members": scan.members,
    }
    return why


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
    """prlimit (util-linux) gives every process of a run at most 1 GB of data; check it runs."""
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
    1 GB, when this machine lets the check make one (otherwise `base` is None and only the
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
            base = os.path.join(parent, f"roccheck-{os.getpid()}")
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
        """A new child cgroup for one run with memory.max at 1 GB; its path, or None."""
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


# ------------------------------------------------------------------ one project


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
    """The project's files, root's and readable by the run's group alone; folders searchable by
    it alone."""
    for rel, text in files.items():
        parts = rel.split("/")
        here = work
        for part in parts[:-1]:
            here = os.path.join(here, part)
            if not os.path.isdir(here):
                private_dir(here, gid, 0o750)
        path = os.path.join(here, parts[-1])
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as h:
            h.write(text)
        os.chown(path, 0, gid)
        os.chmod(path, 0o640)


def start_project(user, project, isolate):
    """Write the project and start its run. A step of the check's own that fails here leaves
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
        write_project(work, project["files"], pw.pw_gid)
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
            "--no-color",
            "main.roc",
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
            # the 8 s are counted from here, once the run's first process exists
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
        run["stopped"] = "over 1 GB of memory"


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
            run["stopped"] = "over 8 MB of output"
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
    """The project's result once every process of its user has ended. Raises RunFault when a
    step of the check's own fails."""
    project = run["project"]
    expected = project["expected"]
    run["seconds"] = round(time.monotonic() - run["t0"], 3)
    if run["cgroup"]:
        try:
            oom, run["memory_max_events"] = MemoryCgroups.over(run["cgroup"])
        finally:
            MemoryCgroups.drop(run["cgroup"])
        if oom and run["stopped"] is None:
            run["stopped"] = "over 1 GB of memory"
    produced = None
    if run["stopped"] is None:
        err = read_capture(run, "stderr")
        out = read_capture(run, "stdout")
        if len(err) > OUTPUT_BYTES or len(out) > OUTPUT_BYTES:
            run["stopped"] = "over 8 MB of output"
        else:
            produced = report.reports_of(
                err.decode("utf-8", "replace"), out.decode("utf-8", "replace")
            )
    c, fp, m, exact, extra = score.match(expected, produced)
    shown = None
    if produced is None or fp or m < len(expected) or c < m:
        keep = len(expected) + score.false_cap(len(expected))
        shown = {
            "project": project["id"],
            "family": project["family"],
            "expected": [e["key"] for e in expected],
            "got": None if produced is None else [g["key"] for g in produced[:keep]],
            "stopped": run["stopped"],
        }
    return {
        "credit": (c, fp, m, produced is not None),
        "raw": (exact, m, extra, produced is not None),
        "exit": run["exit"],
        "stopped": run["stopped"],
        "seconds": run["seconds"],
        "shown": shown,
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
    be refused, so that is the machine's failure, not the run's). A project around whose run a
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
    """Run every project with planted problems, then every clean twin."""
    results = {}
    for round_ in (
        [p for p in projects if p["expected"]],
        [p for p in projects if not p["expected"]],
    ):
        for user in FREE:
            pw = pwd.getpwnam(user)
            stats["ipc_removed"] += remove_ipc_of(pw.pw_uid, pw.pw_gid)
        run_round(round_, results, isolate, stats)
    return results


def recorded_timing():
    try:
        with open(TIMING, encoding="utf-8") as h:
            return json.load(h).get("slowest_run_seconds")
    except (OSError, ValueError, AttributeError):
        return None


def usage_summary():
    try:
        with open(USAGE, encoding="utf-8") as h:
            rows = []
            for line in h:
                if len(rows) >= 100000:
                    break
                if line.strip():
                    rows.append(json.loads(line))
    except (OSError, ValueError):
        return None
    return {
        "runs": len(rows),
        "units": sum(r.get("units", 0) for r in rows),
        "runs_on_examples": sum(1 for r in rows if r.get("examples")),
        "refused": sum(1 for r in rows if r.get("refused")),
    }


def settle():
    """End every runner user's processes; True when none is left alive."""
    ok = True
    for user in RUNNERS:
        uid = pwd.getpwnam(user).pw_uid
        if not end_user(uid):
            ok = False
    return ok


def verify(metrics, gold):
    projects = gold["projects"]
    usable, note = check_tree()
    metrics["note"] = note
    results = {}
    stats = collections.Counter()
    if usable and os.path.isfile(PROGRAM):
        copy = holds_reference(metrics)
        if copy:
            usable = False
            metrics["note"] = copy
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


def build_metrics(metrics, gold, raw, results, stats):
    projects = gold["projects"]
    planned = gold.get("planned_per_family") or {}
    credits = {pid: r["credit"] for pid, r in results.items()}
    fam = score.family_scores(projects, credits, planned)
    total = round(score.reward(fam), 6)
    shown = [
        results[p["id"]]["shown"]
        for p in projects
        if p["id"] in results and results[p["id"]]["shown"]
    ][:SHOWN]
    metrics["families"] = {
        f: {
            "name": score.NAMES[f],
            "points": score.POINTS[f],
            "expected_reports": a["expected"],
            "planned_reports": a["denominator"],
            "matched_reports": a["matched"],
            "credit": round(a["credit"], 4),
            "false_reports": a["false"],
            "projects": a["projects"],
            "runs_not_finished": a["failed"],
            "score": round(a["score"], 6),
        }
        for f, a in fam.items()
    }
    metrics["reward"] = total
    metrics["projects"] = len(projects)
    metrics["runs_stopped"] = sum(1 for r in results.values() if r["stopped"])
    metrics["runs_signalled"] = stats["runs_signalled"]
    metrics["run_retries"] = stats["run_retries"]
    metrics["ipc_removed_between_rounds"] = stats["ipc_removed"]
    metrics["exit_statuses"] = dict(
        collections.Counter(
            str(r["exit"]) for r in results.values() if r["exit"] is not None
        ).most_common(10)
    )
    as_planned = gold.get("expected_per_family") == planned
    metrics["expected_reports"] = {
        "recorded": gold.get("expected_per_family"),
        "planned": planned,
        "as_planned": as_planned,
        "pairs_left_out": gold.get("dropped"),
        "slowest_run_seconds": recorded_timing(),
        "gold_sha256": hashlib.sha256(raw).hexdigest(),
    }
    if not as_planned:
        metrics["note"] = (
            (metrics["note"] + "; " if metrics["note"] else "")
            + "the recorded expected reports differ from the planned ones; families are scored over the planned counts"
        )
    metrics["licence_use"] = usage_summary()
    metrics["differences_shown"] = shown
    raw_counts = score.raw_score(
        projects, {pid: r["raw"] for pid, r in results.items()}, planned
    )
    metrics["score_raw"] = raw_counts["score_raw"]
    return total, raw_counts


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
        with open(GOLD, "rb") as h:
            raw = h.read()
        gold = json.loads(raw)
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
    outputs.write("metrics.json", json.dumps(metrics, indent=1, sort_keys=True))
    outputs.write(
        "score_raw.json",
        json.dumps(
            {**raw_counts, "reward": total, "reward_formula": score.FORMULA},
            indent=1,
            sort_keys=True,
        ),
    )
    # Last: the reward exists only once everything else is done.
    outputs.write("reward.txt", f"{total}\n")
    print(
        json.dumps(
            {
                k: metrics[k]
                for k in (
                    "reward",
                    "projects",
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
