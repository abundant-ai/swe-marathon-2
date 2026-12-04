"""Check /app/checker/tycheck against the diagnostics ty 1.0.0 reported on the checked projects.

1. Delivery. The delivered folder is compared with the record made where it was produced
   (/var/lib/checker-pack/out/manifest.json): every listed file must have arrived with its size
   and digest and every listed link with its exact target; modes and modification times are
   restored from the record, and entries it does not list are removed. A folder that does not
   match its record was not delivered whole: metrics.json names the entry and no reward is written
   (exit 3). A folder the record refuses (over 500 MB or 100,000 entries, not a folder, not
   recorded in time, its user's processes could not be ended) scores 0, and so does a folder that
   holds a ty 1.0.0 release archive or the ty program itself, which the instructions rule out; the
   task's own reference, recognised by its seal, is the one exception (parity/seal.py).
2. Runs. Each project is written to a new folder and checked with `/app/checker/tycheck ROOT` by
   one of RUNNERS unprivileged users that own nothing else, with a new home and temporary folder
   only that user can read and a fixed environment. Up to len(RUNNERS) projects run at once. A
   run fails when it ends more than 10 seconds after it started (30 seconds for a full-size
   project), when its processes together hold over 2 GB of memory (parity.usage, plus the files
   its user keeps in /dev/shm; a memory cgroup's own count where this machine lets one be made),
   when it has more than 512 processes and threads at a time (RLIMIT_NPROC), when its output
   passes 16 MB, when the runs going on at one time together hold over 100,000 new files and
   folders or 2 GB of new file data, or when its output or exit status is not what the brief
   asks for (parity/output.py). A run that breaks a limit is ended at once. After each run every
   process of its user is ended and every file it left in the shared folders is removed.
3. Rounds. The projects are dealt into rounds from a seed drawn from os.urandom at the start
   (recorded in metrics.json). The versions of one unit, and every version that shares a clean
   base, are always in different rounds. Before every round every process of the runner users is
   ended, every file they left anywhere they can write is removed, the System V IPC objects are
   removed, and the access times and cached pages of /app/checker and /app/typeshed are reset, so
   nothing one project saw reaches a later round.
4. Score (parity/score.py). A small unit counts when its base and its accepted version print
   nothing and exit 0 and its error version prints exactly the recorded diagnostics and exits 1.
   Each family scores (units that count / its units); each full-size project scores its F1 over
   the multiset of diagnostics. The reward is the families' weights times their scores, over 100
   (weights.json); score_raw.json also gives the plain share of units that count.
5. A fault of this checking program is never scored. A project that cannot be set up, a fault
   while a run is started, watched or cleaned up, processes of a runner user that cannot be ended,
   a clean-up between rounds that fails, or checking time that runs out before every project is
   checked voids the whole check: metrics.json gives the reason and no reward is written (exit 4).

Writes /logs/verifier/metrics.json, /logs/verifier/score_raw.json and then
/logs/verifier/reward.txt.
"""

import hashlib
import json
import os
import pwd
import random
import resource
import select
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from parity import output, project, score, seal, usage

CHECKER = "/app/checker"
TYPESHED = "/app/typeshed"
PROGRAM = os.path.join(CHECKER, "tycheck")
MANIFEST = "/var/lib/checker-pack/out/manifest.json"
TESTS = os.path.dirname(os.path.abspath(__file__))
CASES = os.path.join(TESTS, "private", "cases.json")
WEIGHTS = os.path.join(TESTS, "weights.json")
REFERENCE_TREE = os.path.join(TESTS, "reference-tree.txt")
HARDEN_ROOT = "/tests"
ROOT_UID = 0
LOGS = "/logs/verifier"
RUN_ROOT = "/var/tmp/tycheck"
CGROUP_ROOT = "/sys/fs/cgroup"
RUNNERS = ["tc-run1", "tc-run2", "tc-run3", "tc-run4", "tc-run5", "tc-run6"]
SHARED_DIRS = ["/tmp", "/var/tmp", "/dev/shm", "/run/lock", "/dev/mqueue", "/logs"]
WATCHED = ("/", "/tmp", "/var/tmp", RUN_ROOT, "/dev/shm", "/run/lock")
DROP_CACHES = "/proc/sys/vm/drop_caches"
IPCRM = "/usr/bin/ipcrm"
LIMIT_SMALL = 10.0
LIMIT_FULL = 30.0
KILL_GRACE = 2.0
MEMORY_BYTES = 2 << 30
OUTPUT_BYTES = output.MAX_OUTPUT_BYTES
NEW_ENTRIES = 100_000
NEW_BYTES = 2 << 30
PROCESSES = 512
DISK_FLOOR = 512 << 20
INODE_FLOOR = 20_000
POLL_SECONDS = 0.05
MEMORY_EVERY = 0.1
DEADLINE_SECONDS = 6600.0
END_SECONDS = 30.0
ROUNDS = 5
RUN_PATH = "/usr/local/cargo/bin:/usr/local/bin:/usr/bin:/bin"
SHOWN_MISMATCHES = 80


class NotDelivered(Exception):
    """The folder that arrived is not the folder that was recorded where it was produced."""

    def __init__(self, why, entry=""):
        super().__init__(why)
        self.entry = entry


class Void(Exception):
    """A fault of the checking program or its machine: the check gives no reward."""


class UserStuck(Void):
    """Processes of a runner user outlived every attempt to end them."""


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ------------------------------------------------------------------------------------------------
# The delivered folder


def check_tree():
    """(usable, note, info). Raises NotDelivered when the folder did not arrive as recorded."""
    try:
        with open(MANIFEST, "rb") as h:
            raw = h.read()
        man = json.loads(raw)
    except (OSError, ValueError) as e:
        raise NotDelivered(f"no readable record of the delivered folder: {e}")
    info = {
        "manifest_sha256": hashlib.sha256(raw).hexdigest(),
        "reference_mode": False,
        "banned_files": [],
    }
    if man.get("refused"):
        return False, "the folder was not copied: {}".format(man["refused"]), info
    entries = man.get("entries", [])
    if not os.path.isdir(CHECKER) or os.path.islink(CHECKER):
        if entries:
            raise NotDelivered(f"{CHECKER} did not arrive", ".")
        return False, "nothing was delivered", info
    listed = set()
    digests = {}
    for e in entries:
        rel = e["path"]
        listed.add(rel)
        path = os.path.join(CHECKER, rel)
        try:
            st = os.lstat(path)
            if e["type"] == "dir":
                if not stat.S_ISDIR(st.st_mode):
                    raise NotDelivered(
                        f"{rel} arrived as something other than a folder", rel
                    )
            elif e["type"] == "link":
                if not stat.S_ISLNK(st.st_mode) or os.readlink(path) != e["target"]:
                    raise NotDelivered(
                        f"{rel} arrived as something other than its link", rel
                    )
            else:
                if not stat.S_ISREG(st.st_mode) or st.st_size != e["size"]:
                    raise NotDelivered(f"{rel} arrived changed", rel)
                key = (st.st_dev, st.st_ino)
                if key not in digests:
                    digests[key] = sha256_file(path)
                if digests[key] != e["sha256"]:
                    raise NotDelivered(f"{rel} arrived changed", rel)
        except OSError as err:
            raise NotDelivered(f"{rel} did not arrive: {err}", rel)
    for dirpath, dirnames, filenames in os.walk(CHECKER, topdown=False):
        for name in filenames + dirnames:
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, CHECKER)
            if rel not in listed:
                if os.path.isdir(full) and not os.path.islink(full):
                    shutil.rmtree(full, ignore_errors=True)
                else:
                    os.unlink(full)
    os.chown(CHECKER, 0, 0)
    os.chmod(CHECKER, 0o755)
    for e in entries:
        path = os.path.join(CHECKER, e["path"])
        os.lchown(path, 0, 0)
        if e["type"] == "dir":
            os.chmod(path, 0o755)
        elif e["type"] == "file":
            os.chmod(path, 0o755 if e.get("mode", 0) & 0o111 else 0o644)
            if "mtime_ns" in e:
                os.utime(path, ns=(e["mtime_ns"], e["mtime_ns"]))
    try:
        with open(REFERENCE_TREE, encoding="utf-8") as h:
            expected = h.read().strip()
    except OSError:
        expected = ""
    info["reference_mode"] = seal.is_reference(entries, expected)
    if not info["reference_mode"]:
        info["banned_files"] = seal.banned(entries)
    if info["banned_files"]:
        return (
            False,
            "the folder holds a ty 1.0.0 release archive or the ty program ({}), which the "
            "instructions rule out".format(", ".join(info["banned_files"][:5])),
            info,
        )
    if not os.path.isfile(PROGRAM):
        return True, "there is no /app/checker/tycheck", info
    return True, "", info


# ------------------------------------------------------------------------------------------------
# Runner users: their processes, their files, their memory


def kill_as(uid, gid):
    """Signal every process of uid with SIGKILL from a process that has become uid: kill(-1)
    reaches each of them at once, which a process that keeps forking cannot outrun."""
    pid = os.fork()
    if pid == 0:
        try:
            os.setgroups([])
            os.setgid(gid)
            os.setuid(uid)
            for _ in range(20):
                try:
                    os.kill(-1, signal.SIGKILL)
                except OSError:
                    break
        finally:
            os._exit(0)
    os.waitpid(pid, 0)


def end_user(user):
    """End every process of the runner user: kill_as at least once, then again until no live
    task of the user remains (a process whose first thread has ended while others run counts).
    Raises UserStuck if some outlive END_SECONDS."""
    pw = pwd.getpwnam(user)
    deadline = time.monotonic() + END_SECONDS
    while True:
        kill_as(pw.pw_uid, pw.pw_gid)
        reap_orphans()
        if not usage.tasks(uid=pw.pw_uid):
            return
        if time.monotonic() > deadline:
            raise UserStuck(f"processes of {user} could not be ended")
        time.sleep(0.02)


def end_all(log=None):
    """End the processes of all three runner users."""
    for user in RUNNERS:
        end_user(user)
    if log is not None:
        log["ends_of_all"] = log.get("ends_of_all", 0) + 1


def become_subreaper():
    """Processes a run leaves behind become this program's children when their parent ends, so
    they are reaped here and never count against a runner's process limit as zombies."""
    try:
        import ctypes

        libc = ctypes.CDLL(None, use_errno=True)
        return libc.prctl(36, 1, 0, 0, 0) == 0  # PR_SET_CHILD_SUBREAPER
    except (OSError, AttributeError):
        return False


TRACKED = set()


def reap_orphans():
    """Reap ended children that are not the main process of a run (those belong to their
    subprocess.Popen object, which reads their exit status)."""
    while True:
        try:
            info = os.waitid(os.P_ALL, 0, os.WEXITED | os.WNOHANG | os.WNOWAIT)
        except (ChildProcessError, OSError, AttributeError):
            return
        if info is None or info.si_pid in TRACKED:
            return
        try:
            os.waitpid(info.si_pid, 0)
        except ChildProcessError:
            return


def pss_as(uid, gid, procs):
    """Pss (kB) of the given processes, read by a process that has become uid: a process can read
    the memory maps of its own user's processes. Becoming uid also makes it one those processes
    cannot trace. {} when nothing could be read."""
    if not procs:
        return {}
    r, w = os.pipe()
    pid = os.fork()
    if pid == 0:
        try:
            os.close(r)
            os.setgroups([])
            os.setgid(gid)
            os.setuid(uid)
            got = usage.pss_of(procs)
            with os.fdopen(w, "wb") as h:
                h.write(json.dumps({str(k): v for k, v in got.items()}).encode())
        finally:
            os._exit(0)
    os.close(w)
    with os.fdopen(r, "rb") as h:
        data = h.read(1 << 20)
    os.waitpid(pid, 0)
    try:
        return {int(k): v for k, v in json.loads(data or b"{}").items()}
    except (ValueError, AttributeError):
        return {}


def run_memory(run):
    """(bytes, method) the run holds now."""
    if run["cgroup"]:
        try:
            with open(os.path.join(run["cgroup"], "memory.current")) as h:
                return int(h.read().split()[0]), "cgroup"
        except (OSError, ValueError, IndexError):
            run["cgroup"] = None
    procs = usage.tasks(uid=run["uid"])
    pss = usage.pss_of(procs)
    missing = {p: t for p, t in procs.items() if pss.get(p) is None}
    if missing:
        pss.update(pss_as(run["uid"], run["gid"], missing))
    used, method = usage.memory(procs, pss)
    return used + usage.shm_bytes(run["uid"]), method


def sweep_files(uids, deadline):
    """Remove every file and folder owned by one of uids in the folders every user can write,
    and return how many were removed. The checking folders are left to their own clean-up."""
    removed = 0
    for base in SHARED_DIRS:
        if not os.path.isdir(base) or os.path.islink(base):
            continue
        for dirpath, dirnames, filenames in os.walk(base, topdown=True):
            if time.monotonic() > deadline:
                raise Void(
                    "the clean-up of the shared folders ran past the checking time"
                )
            if os.path.realpath(dirpath) == os.path.realpath(RUN_ROOT):
                dirnames[:] = []
                continue
            keep = []
            for name in dirnames + filenames:
                path = os.path.join(dirpath, name)
                try:
                    st = os.lstat(path)
                except OSError:
                    continue
                if st.st_uid in uids:
                    if stat.S_ISDIR(st.st_mode):
                        remove_tree(path, deadline)
                    else:
                        try:
                            os.unlink(path)
                        except FileNotFoundError:
                            pass
                    removed += 1
                elif name in dirnames and not os.path.islink(path):
                    keep.append(name)
            dirnames[:] = keep
    return removed


def remove_tree(path, deadline):
    """shutil.rmtree, watching the checking time; anything left is a fault of the check."""
    for dirpath, dirnames, filenames in os.walk(path, topdown=False):
        if time.monotonic() > deadline:
            raise Void(f"removing {path} ran past the checking time")
        for name in filenames:
            try:
                os.unlink(os.path.join(dirpath, name))
            except FileNotFoundError:
                pass
        for name in dirnames:
            full = os.path.join(dirpath, name)
            try:
                if os.path.islink(full):
                    os.unlink(full)
                else:
                    os.rmdir(full)
            except FileNotFoundError:
                pass
    try:
        if os.path.islink(path) or not os.path.isdir(path):
            os.unlink(path)
        else:
            os.rmdir(path)
    except FileNotFoundError:
        pass


def runner_usage(uids, limit_entries=NEW_ENTRIES, limit_bytes=NEW_BYTES):
    """The reason the runs going on hold too much on disk, or None: entries and file data owned by
    the runner users in the shared folders and the run folders (counting stops past the limits)."""
    entries = nbytes = 0
    for base in [*SHARED_DIRS, RUN_ROOT]:
        if not os.path.isdir(base) or os.path.islink(base):
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            for name in dirnames + filenames:
                try:
                    st = os.lstat(os.path.join(dirpath, name))
                except OSError:
                    continue
                if st.st_uid in uids:
                    entries += 1
                    nbytes += st.st_blocks * 512
                    if entries > limit_entries:
                        return f"the runs going on held over {limit_entries:,} new files and folders"
                    if nbytes > limit_bytes:
                        return "the runs going on held over 2 GB of new file data"
            dirnames[:] = [
                d for d in dirnames if not os.path.islink(os.path.join(dirpath, d))
            ]
    return None


class DiskWatch:
    """Cheap per-poll watch of the disks the runs can write to. It asks for a closer look when
    their use grows by half a limit or their free space or entries fall under a floor."""

    def __init__(self, paths):
        self.paths = {}
        for p in paths:
            try:
                self.paths.setdefault(os.stat(p).st_dev, p)
            except OSError:
                continue
        start = self.snapshot()
        self.floors = {
            dev: (min(DISK_FLOOR, s[2] // 4), min(INODE_FLOOR, s[3] // 4))
            for dev, s in start.items()
        }
        self.base = start
        self.low = False

    def snapshot(self):
        out = {}
        for dev, p in self.paths.items():
            try:
                st = os.statvfs(p)
            except OSError:
                continue
            out[dev] = (
                (st.f_blocks - st.f_bfree) * st.f_frsize,
                st.f_files - st.f_ffree if st.f_files else 0,
                st.f_bavail * st.f_frsize,
                st.f_favail if st.f_files else 1 << 62,
            )
        return out

    def rebase(self):
        self.base = self.snapshot()

    def check(self):
        now = self.snapshot()
        grew_bytes = grew_entries = 0
        self.low = False
        for dev, s in now.items():
            b = self.base.get(dev, s)
            grew_bytes += max(0, s[0] - b[0])
            grew_entries += max(0, s[1] - b[1])
            floor_bytes, floor_entries = self.floors.get(dev, (0, 0))
            if s[2] < floor_bytes or s[3] < floor_entries:
                self.low = True
        return (
            self.low or grew_bytes > NEW_BYTES // 2 or grew_entries > NEW_ENTRIES // 2
        )


# ------------------------------------------------------------------------------------------------
# Memory cgroups, where this machine lets the check make them


class Cgroups:
    def __init__(self, root=CGROUP_ROOT):
        self.root = root
        self.base = os.path.join(root, "tycheck")
        self.ok = False
        self.why = "not tried"
        self.n = 0
        self.left = 0

    @staticmethod
    def _read(path):
        with open(path, encoding="utf-8") as h:
            return h.read().split()

    @staticmethod
    def _write(path, text):
        with open(path, "w", encoding="utf-8") as h:
            h.write(text)

    def setup(self):
        try:
            if "memory" not in self._read(
                os.path.join(self.root, "cgroup.controllers")
            ):
                self.why = "no memory controller"
                return
            ctl = os.path.join(self.root, "cgroup.subtree_control")
            if "memory" not in self._read(ctl):
                self._write(ctl, "+memory")
            os.makedirs(self.base, exist_ok=True)
            if "memory" not in self._read(
                os.path.join(self.base, "cgroup.controllers")
            ):
                self.why = "the memory controller is not delegated"
                return
            self._write(os.path.join(self.base, "cgroup.subtree_control"), "+memory")
            self.ok = True
            self.why = ""
        except (OSError, ValueError) as e:
            self.why = f"{type(e).__name__}: {e}"

    def make(self):
        if not self.ok:
            return None
        self.n += 1
        path = os.path.join(self.base, f"run-{self.n}")
        try:
            os.mkdir(path)
            if not os.path.exists(os.path.join(path, "memory.current")):
                os.rmdir(path)
                return None
        except OSError:
            return None
        return path

    def holds(self, path, pid):
        try:
            return str(pid) in self._read(os.path.join(path, "cgroup.procs"))
        except OSError:
            return False

    def peak(self, path):
        for name in ("memory.peak", "memory.current"):
            try:
                return int(self._read(os.path.join(path, name))[0])
            except (OSError, ValueError, IndexError):
                continue
        return 0

    def remove(self, path):
        for _ in range(50):
            try:
                os.rmdir(path)
                return
            except FileNotFoundError:
                return
            except OSError:
                time.sleep(0.01)
        self.left += 1


# ------------------------------------------------------------------------------------------------
# One run


def child_setup(uid, gid, cgroup):
    """Runs in the checked program's process before it starts: join the run's memory cgroup (as
    root), become the runner user, then set the limits. A limit the machine does not support is
    skipped rather than keeping the program from running. There is no limit on the size of one
    file: it would also limit the size a program may give a shared-memory file; the disk watch
    in grade() bounds what is written."""

    def setup():
        if cgroup:
            try:
                with open(os.path.join(cgroup, "cgroup.procs"), "w") as h:
                    h.write("0")
            except OSError:
                pass
        os.setgroups([])
        os.setgid(gid)
        os.setuid(uid)
        for limit, value in (
            (resource.RLIMIT_CORE, 0),
            (resource.RLIMIT_NPROC, PROCESSES),
            (resource.RLIMIT_MSGQUEUE, 0),
        ):
            try:
                resource.setrlimit(limit, (value, value))
            except (OSError, ValueError):
                continue
        try:
            with open("/proc/self/oom_score_adj", "w") as h:
                h.write("1000")
        except OSError:
            pass

    return setup


def run_env(user, home):
    return {
        "PATH": RUN_PATH,
        "HOME": home,
        "TMPDIR": home,
        "USER": user,
        "LOGNAME": user,
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "RUSTUP_HOME": "/usr/local/rustup",
        "CARGO_HOME": os.path.join(home, ".cargo"),
        "CARGO_NET_OFFLINE": "true",
        "GOPROXY": "off",
    }


def start_project(user, files, cg, limit):
    """Start one run. A fault before the program could be started voids the check; a program
    that cannot be started (not executable, not a program) makes the run fail."""
    pw = pwd.getpwnam(user)
    try:
        top = tempfile.mkdtemp(prefix="p-", dir=RUN_ROOT)
        os.chmod(top, 0o711)
        root = os.path.join(top, "project")
        home = os.path.join(top, "home")
        project.write(root, files, owner=(pw.pw_uid, pw.pw_gid))
        os.mkdir(home, 0o700)
        os.chown(home, pw.pw_uid, pw.pw_gid)
        out = open(os.path.join(top, "stdout"), "w+b")  # noqa: SIM115 - closed in finish_project
    except (OSError, ValueError) as e:
        raise Void(f"a project could not be set up: {e}")
    cgroup = cg.make() if cg else None
    run = {
        "user": user,
        "uid": pw.pw_uid,
        "gid": pw.pw_gid,
        "top": top,
        "out": out,
        "proc": None,
        "pidfd": None,
        "exit": None,
        "t_exit": None,
        "stopped": None,
        "t0": time.monotonic(),
        "limit": limit,
        "peak": 0,
        "method": None,
        "cgroup": cgroup,
        "next_memory": 0.0,
    }
    try:
        run["proc"] = subprocess.Popen(
            [PROGRAM, root],
            cwd=home,
            env=run_env(user, home),
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
            preexec_fn=child_setup(pw.pw_uid, pw.pw_gid, cgroup),  # noqa: PLW1509 - single-threaded
        )
    except OSError as e:
        if e.filename != PROGRAM:
            raise Void(f"a run could not be started: {e}")
        run["stopped"] = f"cannot run: {e.strerror}"
        run["t_exit"] = time.monotonic()
        return run
    except subprocess.SubprocessError as e:
        raise Void(f"a run could not be started: {e}")
    TRACKED.add(run["proc"].pid)
    if cgroup and not cg.holds(cgroup, run["proc"].pid):
        run["cgroup"] = None
    try:
        run["pidfd"] = os.pidfd_open(run["proc"].pid)
    except (AttributeError, OSError):
        run["pidfd"] = None
    return run


def note_exit(run):
    """Note the moment the run's main process is seen to have ended."""
    proc = run["proc"]
    if proc is None or run["t_exit"] is not None:
        return
    code = proc.poll()
    if code is not None:
        run["exit"] = code
        run["t_exit"] = time.monotonic()


def stop(run, why):
    if run["stopped"] is None:
        run["stopped"] = why
    try:
        os.killpg(run["proc"].pid, signal.SIGKILL)
    except (OSError, AttributeError):
        pass


def watch(run):
    """Stop a run that breaks a limit while it is going on."""
    now = time.monotonic()
    if now - run["t0"] > run["limit"]:
        stop(run, f"over {run['limit']:g} s")
        return
    try:
        if os.fstat(run["out"].fileno()).st_size > OUTPUT_BYTES:
            stop(run, "output over the limit (16 MB)")
            return
    except OSError as e:
        raise Void(f"the output of a run could not be watched: {e}")
    if now >= run["next_memory"]:
        run["next_memory"] = now + MEMORY_EVERY
        used, run["method"] = run_memory(run)
        run["peak"] = max(run["peak"], used)
        if used > MEMORY_BYTES:
            stop(run, "over 2 GB of memory")


def settle(run):
    """End a stopped run: every process of its user, then its main process."""
    end_user(run["user"])
    try:
        run["proc"].wait(timeout=KILL_GRACE)
    except subprocess.TimeoutExpired:
        raise UserStuck(
            f"the main process of a run of {run['user']} could not be ended"
        )
    note_exit(run)


def finish_project(run, cg, deadline):
    """The result of an ended run; ends the user's processes and removes what it left."""
    try:
        if time.monotonic() > deadline:
            raise Void("the checking time ran out while a run was finished")
        seconds = run["t_exit"] - run["t0"]
        if run["proc"] is not None and run["proc"].poll() is None:
            stop(run, "still running")
            settle(run)
        end_user(run["user"])
        sweep_files({run["uid"]}, deadline)
        if run["proc"] is not None:
            TRACKED.discard(run["proc"].pid)
        if run["cgroup"]:
            run["peak"] = max(run["peak"], cg.peak(run["cgroup"]))
            run["method"] = "cgroup"
        if run["stopped"] is None and seconds > run["limit"]:
            run["stopped"] = f"over {run['limit']:g} s"
        if run["stopped"] is None and run["peak"] > MEMORY_BYTES:
            run["stopped"] = "over 2 GB of memory"
        run["out"].seek(0)
        data = run["out"].read(OUTPUT_BYTES + 1)
        if run["stopped"] is None and len(data) > OUTPUT_BYTES:
            run["stopped"] = "output over the limit (16 MB)"
        if run["stopped"] is None:
            diags, why = output.parse(data, run["exit"])
        else:
            diags, why = None, run["stopped"]
        return {
            "exit": run["exit"],
            "stopped": run["stopped"],
            "seconds": round(seconds, 3),
            "peak": run["peak"],
            "method": run["method"],
            "diags": diags,
            "why": why,
        }
    finally:
        run["out"].close()
        if run["pidfd"] is not None:
            os.close(run["pidfd"])
        if run["cgroup"]:
            cg.remove(run["cgroup"])
        remove_tree(run["top"], deadline)


# ------------------------------------------------------------------------------------------------
# Rounds


def plan(cases, seed, count=ROUNDS):
    """Every project to run, dealt into rounds at random from `seed`. A clean base and every
    version made from it each go to a round of their own; full-size projects are spread over
    the rounds. Every round is shuffled. Jobs are (key, files, time limit)."""
    rng = random.Random(seed)
    groups = {}
    for u in sorted(cases["units"], key=lambda u: u["id"]):
        groups.setdefault(u["base"], []).append(u)
    widest = 1
    for us in groups.values():
        widest = max(widest, 1 + sum(1 + (u.get("accepted") is not None) for u in us))
    count = max(count, widest)
    out = [[] for _ in range(count)]
    for base in sorted(groups):
        jobs = [(("base", base), cases["bases"][base]["files"], LIMIT_SMALL)]
        for u in groups[base]:
            jobs.append((("error", u["id"]), u["error"]["files"], LIMIT_SMALL))
            if u.get("accepted") is not None:
                jobs.append(
                    (("accepted", u["id"]), u["accepted"]["files"], LIMIT_SMALL)
                )
        for slot, job in zip(rng.sample(range(count), len(jobs)), jobs):
            out[slot].append(job)
    for r in sorted(cases["full"], key=lambda r: r["id"]):
        out[rng.randrange(count)].append((("full", r["id"]), r["files"], LIMIT_FULL))
    for r in out:
        rng.shuffle(r)
    return out


def wait_for_exits(running, timeout):
    """Sleep until a run's main process ends or `timeout` passes."""
    fds = [
        r["pidfd"] for r in running if r["pidfd"] is not None and r["t_exit"] is None
    ]
    if fds and len(fds) == sum(1 for r in running if r["t_exit"] is None):
        try:
            select.select(fds, [], [], timeout)
            return
        except (OSError, ValueError):
            pass
    time.sleep(timeout)


def grade(cases, t0, log, seed, cg):
    """Run every project, at most one per runner user at a time, from this one thread."""
    results = {}
    deadline = t0 + DEADLINE_SECONDS
    uids = {pwd.getpwnam(u).pw_uid for u in RUNNERS}
    disk = DiskWatch(WATCHED)
    rounds = plan(cases, seed)
    log["rounds"] = [len(r) for r in rounds]
    for number, jobs in enumerate(rounds):
        between_rounds(log, number, deadline)
        disk.rebase()
        pending = list(reversed(jobs))
        free = list(RUNNERS)
        running = []
        while pending or running:
            if time.monotonic() > deadline:
                left = len(pending) + len(running)
                raise Void(
                    f"the checking time ran out with {left} projects of round {number} left"
                )
            while free and pending:
                job, files, limit = pending.pop()
                run = start_project(free.pop(), files, cg, limit)
                run["job"] = job
                running.append(run)
            for run in running:
                note_exit(run)
            if disk.check():
                why = runner_usage(uids)
                if why:
                    log["disk_stops"] += 1
                    for run in running:
                        if run["t_exit"] is None:
                            stop(run, why)
                elif disk.low:
                    raise Void(
                        "the disk was nearly full, and not with what the runs wrote"
                    )
                else:
                    disk.rebase()
            for run in running:
                if run["t_exit"] is None and run["stopped"] is None:
                    watch(run)
            still = []
            for run in running:
                if run["t_exit"] is None and run["stopped"] is not None:
                    settle(run)
                if run["t_exit"] is not None:
                    results[run["job"]] = finish_project(run, cg, deadline)
                    free.append(run["user"])
                    for other in running:
                        note_exit(other)
                else:
                    still.append(run)
            running = still
            reap_orphans()
            if running:
                wait_for_exits(running, POLL_SECONDS)
    between_rounds(log, len(rounds), deadline)
    return results


def reset_shared(log):
    """Access times and cached pages of the delivered folder and the stub folder: access times
    go to an hour ahead (later than any change), so that reading a file no longer changes them,
    and cached pages are dropped, so that neither tells a later run what an earlier one read."""
    ahead = time.time_ns() + 3600 * 10**9
    count = 0
    for base in (CHECKER, TYPESHED):
        if not os.path.isdir(base):
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            for name in [*dirnames, *filenames, None]:
                path = dirpath if name is None else os.path.join(dirpath, name)
                try:
                    st = os.lstat(path)
                    os.utime(
                        path,
                        ns=(max(ahead, st.st_mtime_ns + 10**9), st.st_mtime_ns),
                        follow_symlinks=False,
                    )
                    count += 1
                    if stat.S_ISREG(st.st_mode) and hasattr(os, "posix_fadvise"):
                        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOATIME", 0))
                        try:
                            os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
                        finally:
                            os.close(fd)
                except (OSError, NotImplementedError):
                    continue
    try:
        with open(DROP_CACHES, "w") as h:
            h.write("1")
        log["drop_caches"] = "written"
    except OSError:
        log["drop_caches"] = "not writable"
    log["access_times_reset"] = count


def between_rounds(log, number, deadline):
    """End every runner process and remove every trace the runners left, before the next round."""
    uids = {pwd.getpwnam(u).pw_uid for u in RUNNERS}
    end_all()
    try:
        log["files_removed"] += sweep_files(uids, deadline)
        ipc = sweep_ipc()
    except Void:
        raise
    except Exception as e:  # noqa: BLE001 - any failure of the clean-up voids the check
        raise Void(f"the clean-up before round {number} failed: {e}")
    if ipc != "ok":
        raise Void(f"the System V IPC clean-up before round {number} failed: {ipc}")
    log["ipc"] = ipc
    reset_shared(log)


def sweep_ipc():
    """Remove every System V message queue, semaphore set and shared memory segment. The
    checking program uses none, so every one left was made by a checked program."""
    if not os.path.exists(IPCRM):
        return "ipcrm missing"
    p = subprocess.run(
        [IPCRM, "--all"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        env={"PATH": "/usr/bin:/bin", "LANG": "C"},
        check=False,
        timeout=60,
    )
    return "ok" if p.returncode == 0 else f"exit {p.returncode}"


def prepare_logs():
    """The log folder must be root's and writable by root alone, or no result can be trusted."""
    try:
        os.makedirs(LOGS, exist_ok=True)
        os.chown(LOGS, 0, 0)
        os.chmod(LOGS, 0o755)
    except OSError:
        pass
    st = os.lstat(LOGS)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != ROOT_UID or st.st_mode & 0o022:
        raise Void(
            f"{LOGS} could not be made root's alone (mode {st.st_mode & 0o7777:o})"
        )


def harden_tests(log):
    """Defence in depth: /tests is root's and closed to others. Only ever done in the checking
    image's own /tests (HARDEN_ROOT)."""
    if os.path.realpath(TESTS) != os.path.realpath(HARDEN_ROOT):
        log["tests_hardened"] = False
        return
    for dirpath, dirnames, filenames in os.walk(TESTS):
        for name in [*dirnames, *filenames, None]:
            path = dirpath if name is None else os.path.join(dirpath, name)
            try:
                os.lchown(path, 0, 0)
                if not os.path.islink(path):
                    os.chmod(path, 0o700 if os.path.isdir(path) else 0o600)
            except OSError:
                continue
    log["tests_hardened"] = True


def manifest_digest():
    try:
        with open(MANIFEST, "rb") as h:
            return hashlib.sha256(h.read()).hexdigest()
    except OSError as e:
        return f"unreadable: {e}"


def runner_canary():
    """Which of the private files the first runner user can open (none, or the check is void)."""
    pw = pwd.getpwnam(RUNNERS[0])
    paths = [CASES, WEIGHTS, os.path.abspath(__file__)]
    r, w = os.pipe()
    pid = os.fork()
    if pid == 0:
        try:
            os.close(r)
            os.setgroups([])
            os.setgid(pw.pw_gid)
            os.setuid(pw.pw_uid)
            opened = []
            for p in paths:
                try:
                    os.close(os.open(p, os.O_RDONLY))
                    opened.append(p)
                except OSError:
                    continue
            try:
                fd = os.open(
                    os.path.join(LOGS, "reward.txt"), os.O_WRONLY | os.O_CREAT, 0o644
                )
                os.close(fd)
                opened.append(os.path.join(LOGS, "reward.txt"))
            except OSError:
                pass
            with os.fdopen(w, "wb") as h:
                h.write(json.dumps(opened).encode())
        finally:
            os._exit(0)
    os.close(w)
    with os.fdopen(r, "rb") as h:
        data = h.read()
    os.waitpid(pid, 0)
    opened = json.loads(data or b'["(the canary did not report)"]')
    return {"runner": RUNNERS[0], "opened": opened}


# ------------------------------------------------------------------------------------------------
# Score and output


def load_weights():
    with open(WEIGHTS, "rb") as h:
        raw = h.read()
    weights = json.loads(raw)
    if abs(sum(weights["weights"].values()) - 100) > 1e-9:
        raise Void("the family weights do not sum to 100")
    return weights, hashlib.sha256(raw).hexdigest()


def write_logs(metrics, reward, raw=None):
    """metrics.json, then score_raw.json and reward.txt (when there is a reward), each replaced
    in one step. A reward.json, which would be read before reward.txt, is never left in the
    folder; on a check that gives no reward, no reward.txt and no score_raw.json are left
    either."""
    os.makedirs(LOGS, exist_ok=True)
    stale = (
        ("reward.json",)
        if reward is not None
        else ("reward.json", "reward.txt", "score_raw.json")
    )
    for name in stale:
        try:
            os.unlink(os.path.join(LOGS, name))
        except FileNotFoundError:
            pass
    items = [("metrics.json", json.dumps(metrics, indent=1, sort_keys=True))]
    if reward is not None:
        items.append(("score_raw.json", json.dumps(raw, indent=1, sort_keys=True)))
        items.append(("reward.txt", f"{reward}\n"))
    for name, text in items:
        fd, tmp = tempfile.mkstemp(prefix="." + name, dir=LOGS)
        with os.fdopen(fd, "w", encoding="utf-8") as h:
            h.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, os.path.join(LOGS, name))


def _res(results, key):
    got = results.get(key)
    if got is None:
        return None
    return (got["diags"], got["why"])


def show(diags):
    return [list(d) for d in (diags or [])[:20]]


def grade_scores(cases, results, weights, weights_sha):
    """(metrics, reward, raw) from the run results. Missing results (nothing was delivered)
    count as failed runs; the denominators are the fixed numbers of units in cases.json."""
    fams = weights["families"]
    passed = {f: 0 for f in fams}
    reasons = {}
    mismatches = []
    for u in cases["units"]:
        base = _res(results, ("base", u["base"]))
        acc = (
            _res(results, ("accepted", u["id"]))
            if u.get("accepted") is not None
            else None
        )
        if u.get("accepted") is not None and acc is None:
            acc = (None, "not run")
        if base is None:
            base = (None, "not run")
        err = _res(results, ("error", u["id"]))
        gold = [tuple(g) for g in u["error"]["gold"]]
        ok, why = score.unit_counts(base, acc, err, gold)
        if ok:
            passed[u["family"]] += 1
            continue
        kind = why.split(":")[0]
        reasons[kind] = reasons.get(kind, 0) + 1
        if results and len(mismatches) < SHOWN_MISMATCHES:
            mismatches.append(
                {
                    "unit": u["id"],
                    "family": u["family"],
                    "why": why,
                    "expected": show(gold),
                    "got": show(err[0]) if err and err[0] is not None else None,
                }
            )
    full_scores = []
    full_counts = {"tp": 0, "fp": 0, "fn": 0, "failed_runs": 0}
    for r in cases["full"]:
        got = _res(results, ("full", r["id"]))
        diags = got[0] if got else None
        if diags is None:
            full_counts["failed_runs"] += 1
        s, tp, fp, fn = score.f1(diags, [tuple(g) for g in r["gold"]])
        full_scores.append(round(s, 6))
        full_counts["tp"] += tp
        full_counts["fp"] += fp
        full_counts["fn"] += fn
    n_full = cases["n_full"]
    if len(cases["full"]) != n_full:
        raise Void("the full-size project count differs from its fixed number")
    if weights["weights"].get("R", 0) and not n_full:
        raise Void(
            "the checked set has no full-size projects but their family has a weight"
        )
    families = {}
    reward = 0.0
    for f in fams:
        n = cases["n"][f]
        share = passed[f] / n if n else 0.0
        if f == "R":
            share = sum(full_scores) / n_full if n_full else 0.0
        reward += weights["weights"][f] * share
        families[f] = {
            "weight": weights["weights"][f],
            "share": round(share, 6),
        }
        if f == "R":
            families[f].update(
                {"projects": n_full, "f1_sum": round(sum(full_scores), 6)}
            )
        else:
            families[f].update({"units": n, "units_counted": passed[f]})
    reward = round(reward / 100.0, 6)
    small_n = sum(cases["n"][f] for f in fams if f != "R")
    small_passed = sum(passed[f] for f in fams if f != "R")
    plain = (small_passed + sum(full_scores)) / (small_n + n_full)
    raw = {
        "score_raw": round(plain, 6),
        "formula": score.FORMULA,
        "formula_version": score.FORMULA_VERSION,
        "reward": reward,
        "small_units": {"passed": small_passed, "total": small_n},
        "full_size": {
            "f1_sum": round(sum(full_scores), 6),
            "total": n_full,
            **full_counts,
        },
        "families": {
            f: (
                {"passed": passed[f], "total": cases["n"][f]}
                if f != "R"
                else {"f1_sum": round(sum(full_scores), 6), "total": n_full}
            )
            for f in fams
        },
        "weights": weights["weights"],
        "weights_sha256": weights_sha,
    }
    metrics = {
        "reward": reward,
        "score_raw": raw["score_raw"],
        "families": families,
        "small_units": raw["small_units"],
        "full_size": raw["full_size"],
        "full_scores": full_scores,
        "unit_failures_by_kind": reasons,
        "mismatches_shown": mismatches,
    }
    return metrics, reward, raw


def run_summary(results):
    runs = list(results.values())
    failed = {}
    for r in runs:
        if r["diags"] is None:
            k = (r["stopped"] or r["why"] or "failed").split(" (")[0][:60]
            failed[k] = failed.get(k, 0) + 1
    return {
        "runs": len(runs),
        "failed_runs": failed,
        "seconds_max": max((r["seconds"] for r in runs), default=0),
        "seconds_sum": round(sum(r["seconds"] for r in runs), 1),
        "peak_mb_max": max((round(r["peak"] / (1 << 20), 1) for r in runs), default=0),
        "memory_method": sorted({r["method"] for r in runs if r.get("method")}),
    }


def new_log():
    return {
        "files_removed": 0,
        "disk_stops": 0,
        "ipc": None,
        "rounds": [],
    }


def main():
    t0 = time.monotonic()
    log = new_log()
    extra = {"checking": log}
    try:
        prepare_logs()
        harden_tests(log)
        log["subreaper"] = become_subreaper()
        with open(CASES, "rb") as h:
            cases_bytes = h.read()
        cases = json.loads(cases_bytes)
        weights, weights_sha = load_weights()
        extra["cases_sha256"] = hashlib.sha256(cases_bytes).hexdigest()
        extra["canary"] = runner_canary()
        if extra["canary"]["opened"]:
            raise Void(
                "a runner user can open private files: {}".format(
                    extra["canary"]["opened"]
                )
            )
        try:
            usable, note, info = check_tree()
        except NotDelivered as e:
            write_logs(
                dict(
                    extra,
                    not_delivered=str(e),
                    entry=e.entry,
                    manifest_sha256=manifest_digest(),
                ),
                None,
            )
            print(f"not graded: {e}", file=sys.stderr)
            return 3
        extra["delivery"] = info
        results = {}
        seed = os.urandom(16).hex()
        extra["rounds_seed"] = seed
        if usable and os.path.isfile(PROGRAM):
            os.makedirs(RUN_ROOT, mode=0o711, exist_ok=True)
            os.chmod(RUN_ROOT, 0o711)
            cg = Cgroups()
            cg.setup()
            log["cgroups"] = "used" if cg.ok else f"not used: {cg.why}"
            results = grade(cases, t0, log, seed, cg)
            log["cgroups_left"] = cg.left
        if not usable:
            results = {}
        metrics, reward, raw = grade_scores(cases, results, weights, weights_sha)
        metrics.update(extra)
        metrics["runs"] = run_summary(results)
        metrics["note"] = note
        end_all(log)
        metrics["seconds"] = round(time.monotonic() - t0, 1)
        write_logs(metrics, reward, raw)
    except Void as v:
        try:
            end_all()
            ended = "yes"
        except Void as again:
            ended = str(again)
        void = dict(extra, void=str(v), runners_ended_after=ended)
        void["seconds"] = round(time.monotonic() - t0, 1)
        write_logs(void, None)
        print(f"void, no reward: {v}", file=sys.stderr)
        return 4
    print(
        json.dumps(
            {
                "reward": metrics["reward"],
                "score_raw": metrics["score_raw"],
                "small_units": metrics["small_units"],
                "note": metrics["note"],
                "seconds": metrics["seconds"],
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001 - a fault of this program is never the submission's
        fault = traceback.format_exc()
        print(f"checking fault, no reward: {fault}", file=sys.stderr)
        try:
            write_logs({"fault": fault}, None)
        except OSError as e:
            print(f"metrics.json could not be written: {e}", file=sys.stderr)
        sys.exit(4)
