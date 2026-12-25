"""Check /app/rebuild/flow against the results Flow 0.343.0's release build gave on the checked pairs.

1. Delivery. The delivered folder is compared with the record made where it was produced
   (/var/lib/rebuild-pack/out/manifest.json), after every process of the working user had been
   ended: every listed file must have arrived with its size and digest and every listed link with
   its exact target; modes and modification times are restored from the record, and entries it
   does not list are removed. A folder whose record is missing or unreadable, or from which a
   listed entry is missing, has a different size, type, digest or link target, did not arrive
   whole: the copy between the machines is what failed (nothing of the submission runs between
   the record and this check), so metrics.json names the entry and no reward is written (exit 3).
   A folder the record refuses
   (over 500,000,000 bytes or 100,000 entries, not a folder, not recorded in time, its user's processes could
   not be ended) scores 0.
2. Runs. Each project is written to a new folder and checked with
   `/app/rebuild/flow full-check --json ROOT` by one of three unprivileged users that own nothing
   else, with a new home and temporary folder only that user can read and a fixed environment. Up
   to three projects run at once. Each run has a supervisor of its own (supervise(): a process of
   root's that starts the program and waits for it), which takes the time just before it starts
   the program and just after the program's main process has ended, and ends the program's
   process group 10 seconds after the start. Limits are in exact bytes. A run is wrong when:
   - its main process ended more than 10 seconds after its start, or the supervisor ended it;
   - a memory sample, taken about every MEMORY_EVERY seconds while it runs, finds its processes
     holding over 2,000,000,000 bytes (flowcheck.usage: the proportional resident memory of all
     of them, plus the files its user keeps in /dev/shm and /dev/mqueue); memory used only
     between two samples is not seen;
   - it has more than 512 processes and threads at a time (RLIMIT_NPROC), or its output passes
     16,000,000 bytes;
   - the runs going on at one time together hold over 100,000 new entries or 2,000,000,000 bytes
     of new file data, counted whenever the disks' use has grown by half a limit since the last
     count: the files and folders the runner users own (not the projects and homes this program
     writes for them) and the regular files their processes hold open with no name left; or one
     run leaves more than that behind when it ends.
   A run that breaks a limit is ended at once. After each run every process of its user is
   ended and every file it left in the shared folders is removed. Runs get no POSIX message
   queue (an allowance of zero bytes).
3. Rounds. The projects are dealt into ROUNDS rounds from a seed drawn from os.urandom at the
   start (recorded in metrics.json). Every round mixes clean projects and counterparts in a random
   order, but a pair's two projects, and the counterparts of pairs that share a clean project, are
   always in different rounds. Before every round every process of the three users is ended,
   every file they left anywhere they can write is removed, the System V IPC objects are removed,
   and the access times and cached pages of /app/rebuild and /app/lib are reset, so nothing one
   project saw reaches a later round.
4. Score. A project matches when its signature (flowcheck.signature) equals the recorded one; a
   pair counts when both of its projects match. Each area scores (pairs that count / its pairs);
   the reward is the sum of the areas' points times their scores, over 100, once at least three
   of the pairs that count are type pairs (flowcheck.rules: the counterpart has an error whose
   code is not one placed without inferring types; the brief lists those codes), and 0 before.
5. A fault of this checking program is never scored. A project that cannot be set up, a fault
   while a run is started, watched or cleaned up, processes of a runner user that cannot be ended,
   a clean-up between rounds that fails, expected results that are not the pinned ones, or
   checking time that runs out before every project is checked voids the whole check:
   metrics.json gives the reason and no reward is written (exit 4).

Writes /logs/verifier/metrics.json, then (with a reward) /logs/verifier/score_raw.json, the raw
score before any weighting or gate (the fraction of pairs that count, with each area's counts, the
type pairs that count and the reward formula), and last /logs/verifier/reward.txt.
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
from flowcheck import project, rules, usage
from flowcheck.signature import MAX_OUTPUT_BYTES, describe, signature

REBUILD = "/app/rebuild"
LIB = "/app/lib"
PROGRAM = os.path.join(REBUILD, "flow")
MANIFEST = "/var/lib/rebuild-pack/out/manifest.json"
TESTS = os.path.dirname(os.path.abspath(__file__))
GOLD = os.path.join(TESTS, "private", "gold.json")
GOLD_PIN = os.path.join(TESTS, "gold-sha256.txt")
HARDEN_ROOT = "/tests"
ROOT_UID = 0
LOGS = "/logs/verifier"
RUN_ROOT = "/var/tmp/flowcheck"
RUNNERS = ["fc-run1", "fc-run2", "fc-run3"]
SHARED_DIRS = ["/tmp", "/var/tmp", "/dev/shm", "/run/lock", "/dev/mqueue", "/logs"]
WATCHED = ("/", "/tmp", "/var/tmp", RUN_ROOT, "/dev/shm", "/run/lock")
DROP_CACHES = "/proc/sys/vm/drop_caches"
IPCRM = "/usr/bin/ipcrm"
LIMIT_SECONDS = 10.0
KILL_GRACE = 2.0
START_SECONDS = 60.0
MEMORY_BYTES = 2_000_000_000
OUTPUT_BYTES = MAX_OUTPUT_BYTES
NEW_ENTRIES = 100_000
NEW_BYTES = 2_000_000_000
PROCESSES = 512
DISK_FLOOR = 512 << 20
INODE_FLOOR = 20_000
POLL_SECONDS = 0.05
MEMORY_EVERY = 0.1
TICK_ENTRIES = 2000
DEADLINE_SECONDS = 5300.0
END_SECONDS = 30.0
ROUNDS = 4
RUN_PATH = "/usr/local/cargo/bin:/usr/local/bin:/usr/bin:/bin"
SHOWN_MISMATCHES = 60
SCORE_RAW = "score_raw.json"
REWARD_FORMULA = "sum(points*pairs_counted/pairs)/100 if type_pairs_counted >= 3 else 0"
REWARD_FORMULA_VERSION = "flow-pairs-v2"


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
    info = {"manifest_sha256": hashlib.sha256(raw).hexdigest()}
    if man.get("refused"):
        return False, "the folder was not copied: {}".format(man["refused"]), info
    entries = man.get("entries", [])
    if not os.path.isdir(REBUILD) or os.path.islink(REBUILD):
        if entries:
            raise NotDelivered(f"{REBUILD} did not arrive", ".")
        return False, "nothing was delivered", info
    listed = set()
    digests = {}
    changed = []
    for e in entries:
        rel = e["path"]
        listed.add(rel)
        path = os.path.join(REBUILD, rel)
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
                    raise NotDelivered(f"{rel} arrived with another size or type", rel)
                key = (st.st_dev, st.st_ino)
                if key not in digests:
                    digests[key] = sha256_file(path)
                if digests[key] != e["sha256"]:
                    changed.append(rel)
        except OSError as err:
            raise NotDelivered(f"{rel} did not arrive: {err}", rel)
    if changed:
        # Same size, other bytes. Nothing of the submission runs between the record and this
        # check, so the bytes changed on the way: like a missing or resized entry, no reward.
        raise NotDelivered(
            "{} arrived with its recorded size but other contents".format(
                ", ".join(changed[:5])
            ),
            changed[0],
        )
    for dirpath, dirnames, filenames in os.walk(REBUILD, topdown=False):
        for name in filenames + dirnames:
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, REBUILD)
            if rel not in listed:
                if os.path.isdir(full) and not os.path.islink(full):
                    shutil.rmtree(full, ignore_errors=True)
                else:
                    os.unlink(full)
    os.chown(REBUILD, 0, 0)
    os.chmod(REBUILD, 0o755)
    for e in entries:
        path = os.path.join(REBUILD, e["path"])
        os.lchown(path, 0, 0)
        if e["type"] == "dir":
            os.chmod(path, 0o755)
        elif e["type"] == "file":
            os.chmod(path, 0o755 if e.get("mode", 0) & 0o111 else 0o644)
            if "mtime_ns" in e:
                os.utime(path, ns=(e["mtime_ns"], e["mtime_ns"]))
    if not os.path.isfile(PROGRAM):
        return True, "there is no /app/rebuild/flow", info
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


def reap_orphans():
    """Reap every ended child: processes a run left behind, and the supervisors of ended runs
    (a supervisor reports through its pipe, so its exit status is not needed)."""
    while True:
        try:
            pid, _status = os.waitpid(-1, os.WNOHANG)
        except (ChildProcessError, OSError):
            return
        if pid == 0:
            return


def as_user(uid, gid, read, limit=1 << 24):
    """read() run by a process that has become uid, its JSON result, or None when nothing came
    back: a process can read the memory maps and the open files of its own user's processes, and
    becoming uid makes it one those processes cannot trace."""
    r, w = os.pipe()
    pid = os.fork()
    if pid == 0:
        try:
            os.close(r)
            os.setgroups([])
            os.setgid(gid)
            os.setuid(uid)
            got = read()
            with os.fdopen(w, "wb") as h:
                h.write(json.dumps(got).encode())
        finally:
            os._exit(0)
    os.close(w)
    with os.fdopen(r, "rb") as h:
        data = h.read(limit)
    os.waitpid(pid, 0)
    try:
        return json.loads(data) if data else None
    except ValueError:
        return None


def pss_as(uid, gid, procs):
    """Pss (kB) of the given processes, read as uid. {} when nothing could be read."""
    if not procs:
        return {}
    got = as_user(
        uid, gid, lambda: {str(k): v for k, v in usage.pss_of(procs).items()}, 1 << 20
    )
    try:
        return {int(k): v for k, v in (got or {}).items()}
    except (ValueError, AttributeError):
        return {}


def unnamed_as(uid, gid, devices):
    """(bytes, files, hidden) of the regular files on the disks `devices` that the processes of
    uid hold open with no name left (usage.open_unnamed), read as uid. hidden counts processes
    whose open files could not be read."""
    if not os.path.isdir(usage.PROC):
        return 0, 0, 0

    def read():
        files, hidden = usage.open_unnamed(usage.tasks(uid=uid), devices)
        return {"bytes": sum(files.values()), "files": len(files), "hidden": hidden}

    got = as_user(uid, gid, read, 1 << 16)
    if not isinstance(got, dict):
        return 0, 0, 1
    return got.get("bytes", 0), got.get("files", 0), got.get("hidden", 0)


def run_memory(run):
    """(bytes, method) the run holds now: the Pss of every process of its user, plus the files
    the user keeps in the shared-memory folders. The same measure on every machine. bytes is
    None when the shared-memory folders hold more entries than the runs may keep at all (the
    walk stops there, and a subtotal is never taken for the whole)."""
    procs = usage.tasks(uid=run["uid"])
    pss = usage.pss_of(procs)
    missing = {p: t for p, t in procs.items() if pss.get(p) is None}
    if missing:
        pss.update(pss_as(run["uid"], run["gid"], missing))
    used, method = usage.memory(procs, pss)
    shm, complete = usage.shm_bytes(run["uid"], limit=NEW_ENTRIES)
    return (used + shm if complete else None), method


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


def disk_roots(extra=()):
    """The folders the runs can write to, each walked once: the shared folders (without the run
    folders inside /var/tmp) and then the run folders, or `extra` in their place."""
    out, seen = [], set()
    run_root = os.path.realpath(RUN_ROOT)
    for base in [*SHARED_DIRS, *(extra or [RUN_ROOT])]:
        real = os.path.realpath(base)
        if real in seen or not os.path.isdir(base) or os.path.islink(base):
            continue
        seen.add(real)
        out.append((base, run_root if real != run_root else None))
    return out


def held(uids, staged=frozenset(), roots=None, tick=None):
    """(entries, bytes) the runner users `uids` hold: files and folders they own in the shared
    folders and the run folders, each inode counted once, leaving out the entries this program
    wrote for the runs (`staged`: (device, inode) pairs). Entries count everywhere; bytes are the
    blocks allocated to them (st_blocks), directories included, on the disks only: what is kept
    in the shared-memory folders counts as memory instead. Counting stops once either passes its
    limit. `tick` is called every TICK_ENTRIES entries looked at."""
    entries = nbytes = looked = 0
    counted = set()
    shm = shm_devices()
    for base, prune in roots if roots is not None else disk_roots():
        for dirpath, dirnames, filenames in os.walk(base):
            if prune and os.path.realpath(dirpath) == prune:
                dirnames[:] = []
                continue
            for name in dirnames + filenames:
                looked += 1
                if tick and looked % TICK_ENTRIES == 0:
                    tick()
                try:
                    st = os.lstat(os.path.join(dirpath, name))
                except OSError:
                    continue
                key = (st.st_dev, st.st_ino)
                if st.st_uid not in uids or key in staged or key in counted:
                    continue
                counted.add(key)
                entries += 1
                if st.st_dev not in shm:
                    nbytes += st.st_blocks * 512
                if entries > NEW_ENTRIES or nbytes > NEW_BYTES:
                    return entries, nbytes
            dirnames[:] = [
                d for d in dirnames if not os.path.islink(os.path.join(dirpath, d))
            ]
    return entries, nbytes


def over_disk(entries, nbytes, who="the runs going on"):
    if entries > NEW_ENTRIES:
        return f"{who} held over {NEW_ENTRIES:,} new files and folders"
    if nbytes > NEW_BYTES:
        return f"{who} held over {NEW_BYTES:,} bytes of new file data"
    return None


def devices_of(paths):
    out = set()
    for p in paths:
        try:
            if os.path.isdir(p) and not os.path.islink(p):
                out.add(os.stat(p).st_dev)
        except OSError:
            continue
    return out


def shm_devices():
    """The devices of the shared-memory folders (what is kept there counts as memory), unless a
    disk folder shares the device: then it is a disk."""
    others = [p for p in (*SHARED_DIRS, RUN_ROOT, "/") if p not in usage.SHM_DIRS]
    return devices_of(usage.SHM_DIRS) - devices_of(others)


def disk_devices():
    """The disks the runs can write to: the devices of the shared folders and the run folders,
    without the shared-memory folders."""
    return devices_of((*SHARED_DIRS, RUN_ROOT)) - shm_devices()


def runner_usage(uids, staged=frozenset(), tick=None, disk=None):
    """The reason the runs going on hold too much on disk, or None. Counted: the files and folders
    the runner users own in the folders they can write (held), and the regular files on those
    disks that their processes hold open with no name left (a deleted temporary file keeps its
    blocks while it is open). When some process's open files cannot be read, the runs are charged
    with the disks' whole growth since the round began instead, bytes and entries each, if that is
    more."""
    entries, nbytes = held(uids, staged, tick=tick)
    why = over_disk(entries, nbytes)
    if why:
        return why
    devices = disk_devices()
    hidden = 0
    for uid in sorted(uids):
        got_bytes, got_files, got_hidden = unnamed_as(
            uid, pwd.getpwuid(uid).pw_gid, devices
        )
        nbytes += got_bytes
        entries += got_files
        hidden += got_hidden
    if hidden and disk is not None:
        grew_bytes, grew_entries = disk.growth(devices)
        nbytes = max(nbytes, grew_bytes)
        entries = max(entries, grew_entries)
    return over_disk(entries, nbytes)


class DiskWatch:
    """Cheap per-poll watch of the disks the runs can write to. It asks for a closer look when
    their use grows by half a limit or their free space or entries fall under a floor. The
    shared-memory folders count for entries only: their bytes are memory."""

    def __init__(self, paths):
        self.paths = {}
        self.shm = shm_devices()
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
        self.round_base = start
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

    def rebase(self, round_start=False):
        self.base = self.snapshot()
        if round_start:
            self.round_base = self.base

    def growth(self, devices):
        """(bytes, entries) the disks `devices` have gained since the round began."""
        now = {dev: s for dev, s in self.snapshot().items() if dev in devices}
        return (
            sum(
                max(0, s[0] - self.round_base.get(dev, s)[0]) for dev, s in now.items()
            ),
            sum(
                max(0, s[1] - self.round_base.get(dev, s)[1]) for dev, s in now.items()
            ),
        )

    def check(self):
        now = self.snapshot()
        grew_bytes = grew_entries = 0
        self.low = False
        for dev, s in now.items():
            b = self.base.get(dev, s)
            grew_entries += max(0, s[1] - b[1])
            if dev in self.shm:
                continue  # its bytes are memory, watched by the memory samples
            grew_bytes += max(0, s[0] - b[0])
            floor_bytes, floor_entries = self.floors.get(dev, (0, 0))
            if s[2] < floor_bytes or s[3] < floor_entries:
                self.low = True
        return (
            self.low or grew_bytes > NEW_BYTES // 2 or grew_entries > NEW_ENTRIES // 2
        )


# ------------------------------------------------------------------------------------------------
# One run


def child_setup(uid, gid):
    """Runs in the checked program's process just before it is started: become the runner user,
    then set the limits. A limit the machine does not support is skipped rather than keeping the
    program from running. POSIX message queues get an allowance of zero bytes, so a run can make
    none (the brief says so): a queue could outlive its run where /dev/mqueue is not mounted. There
    is no limit on the size of one file: it would also limit the size a program may give a
    shared-memory file; the disk watch in grade() bounds what is written."""

    def setup():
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
            except (OSError, ValueError, AttributeError):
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


def staged_entries(top):
    """(device, inode) of the run folder and everything this program wrote into it."""
    out = set()
    for dirpath, dirnames, filenames in os.walk(top):
        for name in [*dirnames, *filenames, None]:
            path = dirpath if name is None else os.path.join(dirpath, name)
            st = os.lstat(path)
            out.add((st.st_dev, st.st_ino))
    return frozenset(out)


def send(fd, message):
    os.write(fd, (json.dumps(message) + "\n").encode())


def arm_deadline(seconds, program, state):
    """End the program's process group `seconds` from now (a real-time timer in the supervisor)."""

    def end(_signum, _frame):
        state["deadline_kill"] = True
        for kill in (os.kill, os.killpg):
            try:
                kill(program, signal.SIGKILL)
            except OSError:
                pass

    signal.signal(signal.SIGALRM, end)
    signal.setitimer(signal.ITIMER_REAL, max(seconds, 0.001))


def supervise(report, out_fd, user, uid, gid, root, home):
    """The supervisor of one run: a process of root's, forked from this program, that starts the
    checked program and waits for it, so the end of its main process is seen the moment it comes,
    whatever the checking program is busy with. It reports through `report`, one JSON line each:
    {"pid", "t0"} once the program has started (or {"cannot_run"} / {"fault"}), then {"exit",
    "t_exit", "deadline_kill"}. t0 is taken just before the program is started and t_exit just
    after its main process has ended, both on the monotonic clock every process shares; the
    program's process group is ended LIMIT_SECONDS after t0."""
    keep_only({report, out_fd})
    errs_r, errs_w = os.pipe()
    setup = child_setup(uid, gid)
    t0 = time.monotonic()
    program = os.fork()
    if program == 0:
        try:
            os.close(errs_r)
            os.setsid()
            null = os.open(os.devnull, os.O_RDWR)
            os.dup2(null, 0)
            os.dup2(out_fd, 1)
            os.dup2(null, 2)
            keep_only({0, 1, 2, errs_w})
            for sig in ("SIGPIPE", "SIGXFSZ", "SIGXFZ"):
                if hasattr(signal, sig):
                    signal.signal(getattr(signal, sig), signal.SIG_DFL)
            os.chdir(home)
        except BaseException as e:  # noqa: BLE001 - reported, never raised into the copy
            os.write(errs_w, b"S" + repr(e).encode()[:900])
            os._exit(127)
        try:
            setup()
        except BaseException as e:  # noqa: BLE001
            os.write(errs_w, b"S" + repr(e).encode()[:900])
            os._exit(127)
        try:
            os.execve(
                PROGRAM, [PROGRAM, "full-check", "--json", root], run_env(user, home)
            )
        except OSError as e:
            os.write(errs_w, b"E" + str(e.errno or 0).encode())
        os._exit(127)
    os.close(errs_w)
    failed = b""
    while True:
        chunk = os.read(errs_r, 1024)
        if not chunk:
            break
        failed += chunk
    os.close(errs_r)
    if failed:
        os.waitpid(program, 0)
        if failed[:1] == b"E":
            code = int(failed[1:] or b"0")
            send(report, {"cannot_run": os.strerror(code) if code else "?", "t0": t0})
        else:
            send(report, {"fault": failed[1:].decode("utf-8", "replace"), "t0": t0})
        return
    send(report, {"pid": program, "t0": t0})
    try:
        os.setpriority(os.PRIO_PROCESS, 0, -20)
    except (OSError, AttributeError):
        pass
    state = {"deadline_kill": False}
    arm_deadline(t0 + LIMIT_SECONDS - time.monotonic(), program, state)
    _pid, status = os.waitpid(program, 0)
    t_exit = time.monotonic()
    signal.setitimer(signal.ITIMER_REAL, 0)
    send(
        report,
        {
            "exit": os.waitstatus_to_exitcode(status),
            "t_exit": t_exit,
            "deadline_kill": state["deadline_kill"],
        },
    )


def read_reports(run, wait=0.0, want="t_exit"):
    """Take in what the run's supervisor has reported, waiting up to `wait` seconds for run[want]
    to be set ("t0" when the program has started, "t_exit" when it has ended). Returns False once
    the supervisor's pipe is closed."""
    deadline = time.monotonic() + wait
    while run[want] is None:
        fd = run["report"]
        if fd is None:
            return False
        ready, _, _ = select.select([fd], [], [], max(0.0, deadline - time.monotonic()))
        if not ready:
            return True
        chunk = os.read(fd, 65536)
        if not chunk:
            os.close(fd)
            run["report"] = None
            return False
        run["buffer"] += chunk
        while b"\n" in run["buffer"]:
            line, run["buffer"] = run["buffer"].split(b"\n", 1)
            run.update(json.loads(line))
    return True


def keep_only(fds):
    """Close every open file descriptor from 3 up except `fds` (read from the process's own list
    of open descriptors, so the cost does not depend on the descriptor limit)."""
    listing = "/proc/self/fd" if os.path.isdir("/proc/self/fd") else "/dev/fd"
    for name in os.listdir(listing):
        fd = int(name)
        if fd >= 3 and fd not in fds:
            try:
                os.close(fd)
            except OSError:
                pass


def start_project(user, files):
    """Start one run under a supervisor (supervise). A fault before the program could be started
    voids the check; a program that cannot be started (not executable, not a program) makes the
    run wrong."""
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
        staged = staged_entries(top)
    except (OSError, ValueError) as e:
        raise Void(f"a project could not be set up: {e}")
    run = {
        "user": user,
        "uid": pw.pw_uid,
        "gid": pw.pw_gid,
        "top": top,
        "staged": staged,
        "out": out,
        "report": None,
        "buffer": b"",
        "pid": None,
        "exit": None,
        "t0": None,
        "t_exit": None,
        "deadline_kill": False,
        "stopped": None,
        "alive_at": None,
        "peak": 0,
        "method": None,
        "next_memory": 0.0,
    }
    try:
        r, w = os.pipe()
        supervisor = os.fork()
    except OSError as e:
        raise Void(f"a run could not be started: {e}")
    if supervisor == 0:
        code = 0
        try:
            os.close(r)
            supervise(w, out.fileno(), user, pw.pw_uid, pw.pw_gid, root, home)
        except BaseException:  # noqa: BLE001 - the parent sees a closed pipe and voids
            code = 1
        finally:
            os._exit(code)
    os.close(w)
    run["report"] = r
    read_reports(run, START_SECONDS, "t0")
    if run["t0"] is None:
        raise Void("a run could not be started: its supervisor did not report")
    if "fault" in run:
        raise Void(f"a run could not be started: {run['fault']}")
    if "cannot_run" in run:
        run["stopped"] = f"cannot run: {run['cannot_run']}"
        run["t_exit"] = run["t0"]
    return run


def note_exit(run):
    """Take in the end of the run's main process when its supervisor has reported it. A closed
    report without that is a fault of the check."""
    if run["t_exit"] is not None:
        return
    if not read_reports(run) and run["t_exit"] is None:
        raise Void("the supervisor of a run ended without reporting it")


def stop(run, why):
    if run["stopped"] is None:
        run["stopped"] = why
    if run["pid"] is not None and run["t_exit"] is None:
        for kill in (os.killpg, os.kill):
            try:
                kill(run["pid"], signal.SIGKILL)
            except OSError:
                pass


def check_time(run):
    """The supervisor ends a run's program at LIMIT_SECONDS. As a second guard, a run whose end
    has not been reported KILL_GRACE later is ended here; it is late either way."""
    if run["t_exit"] is not None or run["stopped"] is not None:
        return
    note_exit(run)
    if run["t_exit"] is not None:
        return
    now = time.monotonic()
    run["alive_at"] = now
    if now - run["t0"] > LIMIT_SECONDS + KILL_GRACE:
        stop(run, f"over {LIMIT_SECONDS:g} s")


def watch(run):
    """Stop a run that breaks a limit while it is going on: its output size every poll, and its
    memory every MEMORY_EVERY seconds (sampled; what is used only between two samples is not
    seen)."""
    check_time(run)
    if run["t_exit"] is not None or run["stopped"] is not None:
        return
    try:
        if os.fstat(run["out"].fileno()).st_size > OUTPUT_BYTES:
            stop(run, f"output over the limit ({OUTPUT_BYTES:,} bytes)")
            return
    except OSError as e:
        raise Void(f"the output of a run could not be watched: {e}")
    now = time.monotonic()
    if now >= run["next_memory"]:
        run["next_memory"] = now + MEMORY_EVERY
        used, run["method"] = run_memory(run)
        if used is None:
            stop(
                run,
                f"the runs going on held over {NEW_ENTRIES:,} new files and folders",
            )
            return
        run["peak"] = max(run["peak"], used)
        if used > MEMORY_BYTES:
            stop(run, f"over {MEMORY_BYTES:,} bytes of memory")


def settle(run):
    """End a stopped run: every process of its user, then wait for its supervisor's report."""
    end_user(run["user"])
    if run["t_exit"] is None:
        read_reports(run, KILL_GRACE)
    if run["t_exit"] is None:
        raise UserStuck(
            f"the main process of a run of {run['user']} could not be ended"
        )


def late(run):
    """The reason the run ended too late, or None: its main process ended more than
    LIMIT_SECONDS after it was started, or the supervisor had to end it."""
    if run["deadline_kill"] or run["t_exit"] - run["t0"] > LIMIT_SECONDS:
        return f"over {LIMIT_SECONDS:g} s"
    return None


def finish_project(run, deadline):
    """The result of an ended run; ends the user's processes, checks what it left on disk and
    removes it."""
    try:
        if time.monotonic() > deadline:
            raise Void("the checking time ran out while a run was finished")
        if run["t_exit"] is None:
            stop(run, "still running")
            settle(run)
        seconds = run["t_exit"] - run["t0"]
        if run["stopped"] is None:
            run["stopped"] = late(run)
        end_user(run["user"])
        if run["stopped"] is None:
            left = over_disk(
                *held({run["uid"]}, run["staged"], disk_roots([run["top"]])),
                "the run",
            )
            if left:
                run["stopped"] = left + " when it ended"
        sweep_files({run["uid"]}, deadline)
        if run["stopped"] is None and run["peak"] > MEMORY_BYTES:
            run["stopped"] = f"over {MEMORY_BYTES:,} bytes of memory"
        run["out"].seek(0)
        data = run["out"].read(OUTPUT_BYTES + 1)
        if run["stopped"] is None and len(data) > OUTPUT_BYTES:
            run["stopped"] = f"output over the limit ({OUTPUT_BYTES:,} bytes)"
        sig = signature(data, run["exit"]) if run["stopped"] is None else None
        return {
            "exit": run["exit"],
            "stopped": run["stopped"],
            "seconds": round(seconds, 3),
            "seen_running": round(run["alive_at"] - run["t0"], 3)
            if run["alive_at"] is not None
            else 0.0,
            "peak": run["peak"],
            "method": run["method"],
            "sig": sig,
        }
    finally:
        run["out"].close()
        if run["report"] is not None:
            os.close(run["report"])
            run["report"] = None
        remove_tree(run["top"], deadline)


# ------------------------------------------------------------------------------------------------
# Rounds


def rounds(gold, seed, count=ROUNDS):
    """The projects dealt into rounds at random from `seed`: the clean projects of pairs that share
    a clean project go to one round, each of their counterparts to another round of its own, and
    every round is shuffled."""
    rng = random.Random(seed)
    groups = {}
    for p in sorted(gold["pairs"], key=lambda p: p["id"]):
        groups.setdefault(p.get("base") or p["id"], []).append(p)
    count = max(count, 1 + max((len(g) for g in groups.values()), default=1))
    out = [[] for _ in range(count)]
    for base in sorted(groups):
        ps = groups[base]
        slots = rng.sample(range(count), len(ps) + 1)
        for k, p in enumerate(ps):
            out[slots[0]].append(((p["id"], "clean"), p["clean"]["files"]))
            out[slots[k + 1]].append(((p["id"], "broken"), p["broken"]["files"]))
    for r in out:
        rng.shuffle(r)
    return out


def wait_for_exits(running, timeout):
    """Sleep until a run's supervisor reports or `timeout` passes."""
    fds = [
        r["report"] for r in running if r["report"] is not None and r["t_exit"] is None
    ]
    if fds:
        select.select(fds, [], [], timeout)
    else:
        time.sleep(timeout)


def grade(gold, t0, log, seed):
    """Run every project, at most one per runner user at a time, from this one thread."""
    results = {}
    deadline = t0 + DEADLINE_SECONDS
    uids = {pwd.getpwnam(u).pw_uid for u in RUNNERS}
    disk = DiskWatch(WATCHED)
    plan = rounds(gold, seed)
    log["rounds"] = [len(r) for r in plan]
    for number, jobs in enumerate(plan):
        between_rounds(log, number, deadline)
        disk.rebase(round_start=True)
        pending = list(reversed(jobs))
        free = list(RUNNERS)
        running = []

        def tick(running=running):
            for run in running:
                check_time(run)

        while pending or running:
            if time.monotonic() > deadline:
                left = len(pending) + len(running)
                raise Void(
                    f"the checking time ran out with {left} projects of round {number} left"
                )
            while free and pending:
                job, files = pending.pop()
                run = start_project(free.pop(), files)
                run["job"] = job
                running.append(run)
            for run in running:
                note_exit(run)
            if disk.check():
                staged = frozenset().union(*(r["staged"] for r in running))
                why = runner_usage(uids, staged, tick, disk)
                if why:
                    log["disk_stops"] += 1
                    # every run of this moment shares the blame, the ones that have just
                    # ended included: their files are still there
                    for run in running:
                        if run["t_exit"] is None:
                            stop(run, why)
                        elif run["stopped"] is None:
                            run["stopped"] = why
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
                    results[run["job"]] = finish_project(run, deadline)
                    free.append(run["user"])
                    for other in running:
                        check_time(other)
                else:
                    still.append(run)
            running[:] = still
            reap_orphans()
            if running:
                wait_for_exits(running, POLL_SECONDS)
    between_rounds(log, len(plan), deadline)
    return results


def reset_shared(log):
    """Access times and cached pages of the delivered folder and the library folder: access times
    go to an hour ahead (later than any change), so that reading a file no longer changes them,
    and cached pages are dropped, so that neither tells a later run what an earlier one read."""
    ahead = time.time_ns() + 3600 * 10**9
    count = 0
    for base in (REBUILD, LIB):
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


# ------------------------------------------------------------------------------------------------
# The checking machine itself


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
    """Defence in depth: /tests is root's and closed to others, and its private folder holds the
    expected results (gold.json) and nothing else. Only ever done in the checking image's own
    /tests (HARDEN_ROOT)."""
    if os.path.realpath(TESTS) != os.path.realpath(HARDEN_ROOT):
        log["tests_hardened"] = False
        return
    removed = []
    private = os.path.join(TESTS, "private")
    keep = os.path.basename(GOLD)
    for name in sorted(os.listdir(private)) if os.path.isdir(private) else []:
        if name == keep:
            continue
        path = os.path.join(private, name)
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path, ignore_errors=True)
        else:
            os.unlink(path)
        removed.append(name)
    for dirpath, dirnames, filenames in os.walk(TESTS):
        for name in [*dirnames, *filenames, None]:
            path = dirpath if name is None else os.path.join(dirpath, name)
            try:
                os.lchown(path, 0, 0)
                if not os.path.islink(path):
                    os.chmod(path, 0o700 if os.path.isdir(path) else 0o600)
            except OSError:
                continue
    log["tests_leftovers_removed"] = removed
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
    paths = [GOLD, GOLD_PIN, os.path.join(TESTS, "private"), os.path.abspath(__file__)]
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


def digests(gold_bytes):
    """The digest of the expected results, and whether it is the pinned one (gold-sha256.txt,
    made when the task was packaged). Expected results that are not the pinned ones void the
    check."""
    got = hashlib.sha256(gold_bytes).hexdigest()
    try:
        with open(GOLD_PIN, encoding="utf-8") as h:
            pinned = h.read().strip()
    except OSError as e:
        raise Void(f"the pinned digest of the expected results cannot be read: {e}")
    if got != pinned:
        raise Void(f"the expected results have digest {got}, not the pinned {pinned}")
    return {"gold_sha256": got, "gold_pinned": True}


# ------------------------------------------------------------------------------------------------
# Score and output


def summary(sig):
    if sig is None:
        return None
    return {
        "passed": sig["passed"],
        "exit": sig["exit"],
        "errors": [describe(e) for e in sig["errors"]],
    }


def raw_score(metrics):
    """score_raw.json: the plain fraction of the checked pairs that count (before the areas'
    points weight them), each area's counts, and the formula that turns them into the reward."""
    areas = metrics["areas"]
    total = sum(a["pairs"] for a in areas.values())
    counted = sum(a["pairs_counted"] for a in areas.values())
    return {
        "score_raw": round(counted / total, 6) if total else 0.0,
        "unit": "a pair: a clean project and its counterpart, counted when both are exactly right",
        "components": {
            f: {
                "passed": a["pairs_counted"],
                "total": a["pairs"],
                "points": a["points"],
            }
            for f, a in areas.items()
        },
        "projects": {
            "passed": metrics["projects_matched"],
            "total": metrics["projects"],
        },
        "type_pairs_counted": metrics["gate"]["type_pairs_counted"],
        "reward": metrics["reward"],
        "reward_formula": REWARD_FORMULA,
        "reward_formula_version": REWARD_FORMULA_VERSION,
    }


def write_logs(metrics, reward, raw=None):
    """metrics.json, then score_raw.json and reward.txt (when there is a reward), each replaced in
    one step. A reward.json, which Harbor would read first, is never left in the folder, and a
    check with no reward leaves no score_raw.json or reward.txt behind."""
    os.makedirs(LOGS, exist_ok=True)
    stale = ["reward.json"]
    if reward is None:
        stale += [SCORE_RAW, "reward.txt"]
    for name in stale:
        try:
            os.unlink(os.path.join(LOGS, name))
        except FileNotFoundError:
            pass
    items = [("metrics.json", json.dumps(metrics, indent=1, sort_keys=True))]
    if reward is not None:
        items.append(
            (SCORE_RAW, json.dumps(raw or raw_score(metrics), indent=1, sort_keys=True))
        )
        items.append(("reward.txt", f"{reward}\n"))
    for name, text in items:
        fd, tmp = tempfile.mkstemp(prefix="." + name, dir=LOGS)
        with os.fdopen(fd, "w", encoding="utf-8") as h:
            h.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, os.path.join(LOGS, name))


def score(gold, results):
    metrics = {"areas": {}}
    reward = 0.0
    mismatches = []
    counts = {"projects": 0, "projects_matched": 0, "stopped": 0, "not_json": 0}
    passed = {f: 0 for f in rules.FAMILIES}
    type_pairs = 0
    runs = []
    for p in gold["pairs"]:
        ok = True
        for twin in ("clean", "broken"):
            counts["projects"] += 1
            got = results.get((p["id"], twin))
            want = p[twin]["sig"]
            if got is not None:
                runs.append(
                    {
                        "pair": p["id"],
                        "project": twin,
                        "exit": got["exit"],
                        "stopped": got["stopped"],
                        "seconds": got["seconds"],
                        "peak_mb": round(got["peak"] / (1 << 20), 1),
                    }
                )
            match = got is not None and got["sig"] == want
            if match:
                counts["projects_matched"] += 1
                continue
            ok = False
            if got is not None and got["stopped"]:
                counts["stopped"] += 1
            elif got is not None and got["sig"] is None:
                counts["not_json"] += 1
            if got is not None and len(mismatches) < SHOWN_MISMATCHES:
                mismatches.append(
                    {
                        "pair": p["id"],
                        "area": p["area"],
                        "project": twin,
                        "expected": summary(want),
                        "got": summary(got["sig"]),
                        "stopped": got["stopped"],
                    }
                )
        if ok:
            passed[p["area"]] += 1
            if rules.is_type_pair(p["broken"]["sig"]):
                type_pairs += 1
    for f in rules.FAMILIES:
        n = gold["pairs_per_area"][f]
        share = passed[f] / n if n else 0.0
        reward += rules.POINTS[f] * share
        metrics["areas"][f] = {
            "name": rules.AREA_NAMES[f],
            "points": rules.POINTS[f],
            "pairs": n,
            "pairs_counted": passed[f],
            "share": round(share, 6),
        }
    before_gate = round(reward / 100.0, 6)
    reward = before_gate if type_pairs >= rules.GATE_PAIRS else 0.0
    metrics["gate"] = {
        "type_pairs_counted": type_pairs,
        "needed": rules.GATE_PAIRS,
        "met": type_pairs >= rules.GATE_PAIRS,
        "reward_before_gate": before_gate,
    }
    metrics.update(counts)
    metrics["pairs"] = len(gold["pairs"])
    metrics["pairs_counted"] = sum(passed.values())
    metrics["reward"] = reward
    metrics["mismatches_shown"] = mismatches
    metrics["runs"] = runs
    metrics["seconds_max"] = max((r["seconds"] for r in runs), default=0)
    metrics["peak_mb_max"] = max((r["peak_mb"] for r in runs), default=0)
    metrics["memory_method"] = sorted(
        {g["method"] for g in results.values() if g.get("method")}
    )
    return metrics, reward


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
        with open(GOLD, "rb") as h:
            gold_bytes = h.read()
        gold = json.loads(gold_bytes)
        extra["digests"] = digests(gold_bytes)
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
            results = grade(gold, t0, log, seed)
        metrics, reward = score(gold, results)
        metrics.update(extra)
        metrics["note"] = note
        end_all(log)
        metrics["seconds"] = round(time.monotonic() - t0, 1)
        write_logs(metrics, reward, raw_score(metrics))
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
                k: metrics[k]
                for k in (
                    "reward",
                    "pairs",
                    "pairs_counted",
                    "projects",
                    "projects_matched",
                    "stopped",
                    "not_json",
                    "note",
                    "seconds",
                    "seconds_max",
                    "peak_mb_max",
                )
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
