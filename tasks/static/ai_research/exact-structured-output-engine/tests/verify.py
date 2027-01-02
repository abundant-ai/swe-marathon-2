#!/usr/bin/python3 -I
"""Build the submitted engine from source and score it on the recorded sessions.

0. The output folder /logs/verifier may arrive writable by every user, and a reward file there is read as
   the result. Before anything of the submission runs, this program opens the folder once without
   following links, makes it root's and closed to everyone else, and removes every output name in it. Every
   output is later created fresh through that open folder (never following a link), the reward last, after
   every process of the build user and of the session users has been ended and checked gone. The build log
   is kept in a root-only folder and copied in at the end. The engine source, the hand-off record and
   /logs/artifacts are made root's too (the last one emptied first), so no user of the submission can leave
   anything there for another.
1. The hand-off manifest (written by the root hook when the session ended) must be there: it lists every
   file of /app/engine with its size, SHA-256 and execute bit. A tree the delivery left unfit to hand over
   (no folder, over the size limits) scores 0 with the hook's reason; any other hook outcome (processes it
   could not stop, out of time, its own failure) is a fault. Every listed file must
   have arrived intact. The listed files, and only those, are copied into a build folder owned by the
   unprivileged user `engine`, with the execute bits the manifest records. A copied file that starts with
   the signature of a native executable or archive (ELF, Mach-O, ar) scores 0. `bin/ssm` is removed
   from the copy, so the build must make it. `build.sh` runs there with bash, as `engine`, offline, with at
   most 256 processes and 256 MiB per file, for at most 15 minutes. Where a `bin/ssm` link leads is read
   first (nothing is written in the tree yet); then every link and special file, and every file the build
   user does not own, is removed and the tree made root-owned and read-only; a `bin/ssm` link to a regular
   file of the tree is then replaced by a new copy of that file. Without a regular `bin/ssm` with an
   execute bit the score is 0. Staging the delivery and starting the build are this program's work: a
   failure there is a fault.
2. A calibration loop runs on every serving core at once, as the sessions will, and gives this machine's
   speed factor c (1 on the reference machine, clamped to [1, 5]); every time limit below is multiplied by c.
3. Sessions run on half the machine's cores (one session per physical core where the topology says so),
   each serving core with its own unprivileged user (`engine1`, `engine2`, ...), in rounds of one session per
   core: a round ends when all of its sessions have ended, every session user's processes are then ended and
   checked gone, and no two sessions of one schema share a round. Every session runs in a fresh engine
   process pinned to its core, with 3 GB of address space, at most 256 processes and 256 MiB per file, in an
   empty working folder with a random name (the schemas and the one vocabulary it is sent are in another,
   which no other session can reach). The clock starts once the process is started. Start, `vocab`,
   `compile` and every request of the response share (SESSION_BASE_S + SESSION_PER_MASK_S per mask
   request) * c seconds, within which start and `vocab` have START_S * c and every `compile` COMPILE_MS * c
   (a later answer counts as none); a session with no response has SESSION_BASE_S plus COMPILE_MS for each
   further compile; the checks
   between the first compile and the response (`free`, or on some sessions a `compile` of another schema
   and then of the session's own in another whitespace mode, each over the one loaded and each with its
   first mask and `accepting` answer, then `free`; then `compile` again and `reset`) have their own
   LIFECYCLE_S * c. The checkpoints are the compile answer, then every mask with its `accepting` answer.
   Between them every `advance` answers `ok` (`no` for a token the mask refuses, a special token
   included), `rollback` answers `ok` (`no` past the start of the response, a reset or a compile), `reset`
   and a `compile` of the same schema answer `ok`, a request the engine cannot serve (after `free`)
   answers `error`, and `quit` ends the process with status 0 and no answer. Only a `compile` answer and
   an `error` answer are read by their first word; every other answer must be exactly the line PROTOCOL.md
   gives (a mask: `mask `, then lowercase hex). The first wrong answer ends the session. An engine process that
   cannot be started is retried; an engine ended by a kill signal this program did not send, before any
   wrong answer, has its session run once more. Every session is run: when the time left before
   GRADE_HARD_STOP_S cannot hold the next round at its limits, the scoring ends as a fault, never with a
   score for part of the sessions.
4. Credit. For a schema with documents, the compile answer alone earns nothing: with k the checkpoints right
   in a row, n the session's checkpoints and w the checkpoint weights (1, but ACCEPT_WEIGHT times the run
   before it for a checkpoint where the response is already a complete document), credit =
   1/2 w(2..k) / w(2..n) + 1/2 [every request of the session answered right]. (The recording leaves out
   any session engine-current answers entirely right; it gets the first mask of every kept one wrong.) A schema that must be refused (unsat, unsupported) has a near-miss twin from the same
   construct that compiles `ok`; each is compiled in a session of its own. After the refusal, `mask`,
   `advance`, `rollback`, `accepting` and `reset` must answer `error` and a compile of the twin `ok`; the
   twin's session compiles the refused schema over its own (`mask` must then answer `error`) and its own
   again. A refusal earns 1/2 when both compile answers are right and 1/2 more when both sessions are
   answered right to the end.
5. E = the family-weighted mean of the mean session credit of each family. For every unit session answered
   entirely right, on any vocabulary, s = 1/2 min(1, COMPILE_MS * c / its compile time) +
   1/2 min(1, MASK_MS * c / the median of its mask times); a family's speed is the sum of s over those
   sessions divided by the number of its unit sessions (so a session that becomes whole never lowers it),
   and T is the family-weighted mean of the families' speeds. Reward = E * (0.4 + 0.6 T).
6. score_raw.json, written with every reward (0 included) and never with a fault: score_raw is the plain
   share of cases passed (unit sessions answered right to the end, and refusals whose two sessions are),
   with no weight, prefix credit, speed term or baseline; with it, per family, passed and total sessions,
   refusals and checkpoints right in a row, and the reward formula's name and version.

An evaluation fault (no hand-off manifest, an artifact lost or changed in transfer, a missing recorded
file, a process of the submission that cannot be ended, sessions the scoring time cannot hold, an engine
process that cannot be started, a fault of this program) ends this program with
an error, writes metrics.json with the reason and no reward; anything the submission does wrong scores.
"""

import errno
import hashlib
import json
import os
import pwd
import secrets
import selectors
import shutil
import signal
import stat
import statistics
import subprocess
import sys
import threading
import time
import traceback

ENGINE_SRC = "/app/engine"
HANDOFF_OUT = "/var/lib/ssm-handoff/out"
MANIFEST = HANDOFF_OUT + "/manifest.json"
ARTIFACTS = "/logs/artifacts"
TRUTH = "/tests/private"
PUBLIC_VOCAB = "/opt/ssm-vocab"
PUBLIC_NAMES = ("qwen3", "o200k", "tekken")
WORK = "/var/lib/ssm-grade"
LOGS = "/logs/verifier"
OUTPUTS = ("reward.txt", "reward.json", "metrics.json", "build.log", "score_raw.json")
# The reward formula, named in score_raw.json so a stored trial says which rule produced its reward.
REWARD_FORMULA = {
    "name": "E x (0.4 + 0.6 T); E: exact-prefix credit after the compile answer, half for a whole session; T: speed of whole sessions over all unit sessions",
    "version": "v3",
}
BUILD_USER = "engine"
SESSION_USER = "engine{}"
MAX_WORKERS = 16

WEIGHTS = {
    "F1": 6,
    "F2": 8,
    "F3": 7,
    "F4": 7,
    "F5": 12,
    "F6": 9,
    "F7": 12,
    "F8": 8,
    "F9": 12,
    "F10": 8,
    "F11": 11,
    "F12": 10,
}
BUILD_S = 900
# A session's ceiling: SESSION_BASE_S (start and `vocab` 5 s, `compile` 2 s, 1 s for the light requests)
# plus SESSION_PER_MASK_S for every mask request of its response (a mask and its `accepting` answer), times c.
SESSION_BASE_S = 8.0
SESSION_PER_MASK_S = 0.66
LIFECYCLE_S = 10.0
QUIT_S = 2.0
COMPILE_MS = 2000.0
# Start and `vocab`: from starting the process to reading the `vocab` answer.
START_S = 5.0
MASK_MS = 600.0
# Every session is run: a delivery is never scored on part of its sessions. The rounds are planned from the
# limits above (the most a round may take is its longest session's limits, plus the time to end and check
# its processes), and the whole scoring must end within GRADE_HARD_STOP_S of this program's start, which
# task.toml's verifier timeout exceeds by a margin. When the next round could not end in time (only an
# engine near every limit on a slow machine gets there), the scoring stops as a fault, with no reward.
JOB_OVERHEAD_S = 2.0
ROUND_OVERHEAD_S = 1.0
GRADE_HARD_STOP_S = 16800.0
# A checkpoint at which the response is already a complete document (accepting `yes`, eos allowed) weighs
# ACCEPT_WEIGHT times the checkpoints since the previous such one, so ending a document counts for more than
# any single step on the way.
ACCEPT_WEIGHT = 3.0
ADDRESS_SPACE = 3 << 30
NPROC = 256
FSIZE = 256 << 20
TREE_MAX_BYTES = 4 << 30
LOG_HEAD = 256 << 10
LOG_TAIL = 768 << 10
KILL_WAIT_S = 10.0
LAUNCH_TRIES = 3
MAX_RERUNS = 16
RERUN_SIGNALS = (signal.SIGKILL, signal.SIGTERM, signal.SIGHUP, signal.SIGINT)
PRLIMIT = "/usr/bin/prlimit"
TASKSET = "/usr/bin/taskset"
IPCRM = "/usr/bin/ipcrm"
PKILL = "/usr/bin/pkill"
CAL_REF_S = 0.05
CAL_CLAMP = (1.0, 5.0)
# The same work as /app/bin/calibrate: a fixed loop of dictionary, tuple and string work, best of seven.
CAL_SOURCE = """
import time
def loop():
    d = {}
    acc = 0
    for i in range(120000):
        k = (i * 2654435761) & 0xFFFF
        t = (k, i & 7, "x%d" % (k & 255))
        d[t] = d.get(t, 0) + 1
        acc ^= hash(t[2]) & 0xFF
    s = sorted(d.items())[:1000]
    return acc + len(s)
best = None
for _ in range(7):
    t0 = time.perf_counter()
    loop()
    dt = time.perf_counter() - t0
    best = dt if best is None else min(best, dt)
print(best)
"""
# Run as one user: stop, then kill, every process of that user in one system call each, which a process
# that forks cannot outrun.
KILL_ALL_SOURCE = """
import os, signal
for s in (signal.SIGSTOP, signal.SIGKILL):
    try:
        os.kill(-1, s)
    except OSError:
        pass
"""
# Hand-off outcomes the delivery causes (it scores 0); any other one is the hook's own failure (a fault).
HANDOFF_ZERO_STATES = ("no folder", "over the size limits")
LONG_ANSWER = "<an answer longer than 256 bytes>"
NATIVE_MAGIC = (
    b"\x7fELF",
    b"\xfe\xed\xfa\xce",
    b"\xfe\xed\xfa\xcf",
    b"\xce\xfa\xed\xfe",
    b"\xcf\xfa\xed\xfe",
    b"\xca\xfe\xba\xbe",
    b"\xbe\xba\xfe\xca",
    b"!<arch>\n",
)


class EvaluationFault(Exception):
    pass


class Refused(Exception):
    """Something the submission did that scores 0 before any session (the message says what)."""


def is_root():
    return os.geteuid() == 0


# ----------------------------------------------------------------------------------- the output folder
class Outputs:
    """The output folder, opened once without following a link and kept root's alone; every name is
    handled relative to that descriptor, so a link planted under an output name redirects nothing."""

    def __init__(self, path):
        os.makedirs(path, exist_ok=True)
        self.path = path
        self.fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        self.closed = False
        if is_root():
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
            except OSError as e:  # a folder planted under the name
                if e.errno not in (errno.EISDIR, errno.EPERM, errno.ENOTEMPTY):
                    raise
                shutil.rmtree(name, dir_fd=self.fd)

    def write(self, name, data):
        if isinstance(data, str):
            data = data.encode()
        self.remove((name,))
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        fd = os.open(name, flags, 0o644, dir_fd=self.fd)
        with os.fdopen(fd, "wb") as f:
            f.write(data)


def protect_self():
    """Make this process the kernel's last choice when memory runs out."""
    try:
        with open("/proc/self/oom_score_adj", "w") as f:
            f.write("-1000")
        return True
    except OSError:
        return False


def become_subreaper():
    """Adopt orphaned engine processes, so that they can be reaped between rounds (an unreaped process
    still counts against its user's process limit)."""
    try:
        import ctypes

        libc = ctypes.CDLL(None, use_errno=True)
        return libc.prctl(36, 1, 0, 0, 0) == 0  # PR_SET_CHILD_SUBREAPER
    except (OSError, AttributeError):
        return False


def reap_orphans():
    """Collect adopted children that have ended. Called only when no session or build runs."""
    n = 0
    while True:
        try:
            pid, _ = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return n
        if pid == 0:
            return n
        n += 1


def close_path(path, mode=None, empty=False):
    """Make a folder root's and closed to other users (optionally emptied first); returns what was done."""
    if not is_root() or not os.path.isdir(path) or os.path.islink(path):
        return "absent" if not os.path.lexists(path) else "kept"
    removed = 0
    if empty:
        for name in os.listdir(path):
            p = os.path.join(path, name)
            try:
                if os.path.isdir(p) and not os.path.islink(p):
                    shutil.rmtree(p)
                else:
                    os.unlink(p)
                removed += 1
            except OSError:
                pass
    for root, dirs, files in os.walk(path):
        for x in dirs + files:
            try:
                os.lchown(os.path.join(root, x), 0, 0)
            except OSError:
                pass
    os.lchown(path, 0, 0)
    if mode is not None:
        os.chmod(path, mode)
    else:
        os.chmod(path, stat.S_IMODE(os.lstat(path).st_mode) & ~0o022)
    return f"closed, {removed} removed" if empty else "closed"


# ----------------------------------------------------------------------------------- processes of a user
def live_tasks(uid):
    """(pid, tid) of every task, in any thread, whose real, effective or saved uid is `uid` and that has
    not ended (zombies and dead tasks are left out). Empty where /proc is not readable."""
    found = []
    try:
        pids = [p for p in os.listdir("/proc") if p.isdigit()]
    except OSError:
        return found
    want = str(uid).encode()
    for pid in pids:
        try:
            tids = os.listdir(f"/proc/{pid}/task")
        except OSError:
            continue
        for tid in tids:
            try:
                with open(f"/proc/{pid}/task/{tid}/status", "rb") as f:
                    data = f.read(8192)
            except OSError:
                continue
            state = uids = None
            for line in data.split(b"\n"):
                if line.startswith(b"State:"):
                    state = line.split()[1:2]
                elif line.startswith(b"Uid:"):
                    uids = line.split()[1:4]
            if not state or state[0] in (b"Z", b"X"):
                continue
            if uids and want in uids:
                found.append((int(pid), int(tid)))
    return found


def kill_user(uid, gid=None):
    """End every process and remove every System V object of one unprivileged user, and check that no
    process of it is left; raise EvaluationFault when one survives KILL_WAIT_S of repeated removal. Called
    only when nothing of that user should run: after the build, after each session for that session's own
    user, at the end of every round, and before the outputs are written."""
    if uid == os.getuid():
        return
    end = time.monotonic() + KILL_WAIT_S
    proc_readable = os.path.isdir("/proc/self")
    while not proc_readable or live_tasks(uid):
        if is_root() and gid is not None:
            try:
                subprocess.run(
                    [sys.executable, "-I", "-S", "-c", KILL_ALL_SOURCE],
                    user=uid,
                    group=gid,
                    extra_groups=[],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=10,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError):
                pass
        subprocess.run(
            [PKILL, "-KILL", "-U", str(uid)], capture_output=True, check=False
        )
        for pid, tid in live_tasks(uid):
            for target in {pid, tid}:
                try:
                    os.kill(target, signal.SIGKILL)
                except OSError:
                    pass
        left = live_tasks(uid)
        if not left:
            break
        if time.monotonic() > end:
            raise EvaluationFault(
                f"{len(left)} task(s) of uid {uid} could not be ended"
            )
        time.sleep(0.05)
    # /proc/sysvipc rows: key, id, perms, ...; the owner's uid is field 7 for shm and msg, 4 for sem.
    for kind, flag, uid_field in (("shm", "-m", 7), ("msg", "-q", 7), ("sem", "-s", 4)):
        try:
            with open("/proc/sysvipc/" + kind) as f:
                rows = f.read().splitlines()[1:]
        except OSError:
            continue
        for row in rows:
            col = row.split()
            if len(col) > uid_field and col[uid_field] == str(uid):
                subprocess.run([IPCRM, flag, col[1]], capture_output=True, check=False)


# ----------------------------------------------------------------------------------- hand-off and build
def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_manifest():
    """The hook's manifest; without it nothing tells a complete copy from a damaged one."""
    if not os.path.isfile(MANIFEST):
        raise EvaluationFault("no hand-off manifest")
    try:
        with open(MANIFEST) as f:
            man = json.load(f)
        files = man["files"]
        record = man["record"]
        if not isinstance(files, dict) or not isinstance(record, dict):
            raise TypeError("files and record must be objects")
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise EvaluationFault(f"unreadable hand-off manifest: {e}") from None
    return man


def check_arrival(files):
    """Every file the manifest lists must have arrived with its size and digest, through no link."""
    top = os.path.realpath(ENGINE_SRC)
    for rel, entry in files.items():
        size, digest = entry[0], entry[1]
        p = os.path.join(ENGINE_SRC, rel)
        st = os.lstat(p) if os.path.lexists(p) else None
        if (
            st is None
            or not stat.S_ISREG(st.st_mode)
            or os.path.realpath(p) != os.path.join(top, rel)
            or st.st_size != size
            or sha256_file(p) != digest
        ):
            raise EvaluationFault("the engine tree arrived incomplete: " + rel)


def stage(dst, files, dirs, uid, gid):
    """Copy the listed files (regular files only) with the execute bits the manifest records. A native
    executable or archive is refused; bin/ssm is left out, so the build must make it."""
    os.makedirs(dst)
    for rel in dirs:
        os.makedirs(os.path.join(dst, rel), exist_ok=True)
    for rel, entry in sorted(files.items()):
        src = os.path.join(ENGINE_SRC, rel)
        with open(src, "rb") as f:
            head = f.read(8)
        if any(head.startswith(m) for m in NATIVE_MAGIC):
            raise Refused("prebuilt native executable or archive: " + rel[:200])
        if rel == "bin/ssm":
            continue
        out = os.path.join(dst, rel)
        os.makedirs(os.path.dirname(out), exist_ok=True)
        shutil.copyfile(src, out, follow_symlinks=False)
        executable = entry[2] if len(entry) > 2 else 0
        os.chmod(out, 0o755 if executable else 0o644)
    if is_root():
        for root, ds, fs in os.walk(dst):
            os.chown(root, uid, gid)
            for x in fs:
                os.chown(os.path.join(root, x), uid, gid)
    return len(files)


def launcher_target(tree):
    """(where a bin/ssm link the build made leads, relative to the tree, or None; what was found), read
    with lstat and realpath only, before the tree is locked: nothing is written in the tree the build
    left while it may still hold links."""
    top = os.path.realpath(tree)
    exe = os.path.join(tree, "bin", "ssm")
    try:
        if not stat.S_ISDIR(os.lstat(os.path.join(tree, "bin")).st_mode):
            return None, "none"
        st = os.lstat(exe)
    except OSError:
        return None, "none"
    if not stat.S_ISLNK(st.st_mode):
        return None, "file"
    target = os.path.realpath(exe)
    if target.startswith(top + os.sep) and os.path.isfile(target):
        return os.path.relpath(target, top), "link"
    return None, "link out of the tree"


def place_launcher(tree, rel, found):
    """After lock_tree (no links left, every folder root's): a bin/ssm that was a link to a regular file of
    the tree becomes a copy of that file, created anew through the bin folder (never following a link)."""
    if rel is None:
        return found
    src = os.path.join(tree, rel)
    try:
        st = os.lstat(src)
    except OSError:
        return "link target gone"
    if not stat.S_ISREG(st.st_mode):
        return "link target gone"
    bfd = os.open(
        os.path.join(tree, "bin"), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    )
    try:
        sfd = os.open(src, os.O_RDONLY | os.O_NOFOLLOW)
        try:
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
            dfd = os.open("ssm", flags, stat.S_IMODE(st.st_mode) & 0o755, dir_fd=bfd)
            with os.fdopen(dfd, "wb") as out:
                while True:
                    chunk = os.read(sfd, 1 << 20)
                    if not chunk:
                        break
                    out.write(chunk)
        finally:
            os.close(sfd)
    except OSError as e:
        if e.errno in (errno.ENOSPC, errno.EDQUOT):
            raise EvaluationFault(
                f"no room to place the launcher: {e.strerror}"
            ) from None
        raise
    finally:
        os.close(bfd)
    return "link resolved"


def lock_tree(path, build_uid=None):
    """Make the built tree root-owned and read-only: regular files and folders stay, every link (to a file
    or a folder) and special file is removed, and so is a file the build user does not own (a hard link to
    someone else's file)."""
    root_owned = is_root()
    removed = 0
    for root, dirs, files in os.walk(path):
        if root_owned:
            os.chown(root, 0, 0)
        os.chmod(root, 0o755)
        for x in list(dirs):
            p = os.path.join(root, x)
            if os.path.islink(p):
                os.unlink(p)
                dirs.remove(x)
                removed += 1
        for x in files:
            p = os.path.join(root, x)
            st = os.lstat(p)
            foreign = root_owned and build_uid is not None and st.st_uid != build_uid
            if not stat.S_ISREG(st.st_mode) or foreign:
                os.unlink(p)
                removed += 1
                continue
            if root_owned:
                os.chown(p, 0, 0)
            os.chmod(p, 0o755 if st.st_mode & 0o111 else 0o644)
    return removed


def tree_bytes(path):
    total = 0
    for root, dirs, files in os.walk(path):
        for x in files:
            try:
                total += os.lstat(os.path.join(root, x)).st_size
            except OSError:
                pass
    return total


def user_env(home):
    return {
        "PATH": "/usr/local/cargo/bin:/usr/local/bin:/usr/bin:/bin",
        "HOME": home,
        "TMPDIR": home,
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "CARGO_HOME": os.path.join(home, ".cargo"),
        "CARGO_NET_OFFLINE": "true",
        "RUSTUP_HOME": "/usr/local/rustup",
        "PYTHONDONTWRITEBYTECODE": "1",
    }


def user_entry(name):
    return pwd.getpwnam(name)


def as_user(pw):
    """Popen arguments that run a child as an unprivileged user (only root can switch)."""
    if not is_root():
        return {}
    return {"user": pw.pw_uid, "group": pw.pw_gid, "extra_groups": []}


def limited(cmd, address_space=None):
    """`cmd` under util-linux's prlimit, so that nothing but exec runs between fork and exec in this
    threaded program."""
    if not os.path.exists(PRLIMIT):
        return cmd
    lim = [f"--nproc={NPROC}", f"--fsize={FSIZE}", "--core=0"]
    if address_space:
        lim.insert(0, f"--as={address_space}")
    return [PRLIMIT, *lim, "--", *cmd]


class Ring:
    """Reads a pipe to its end, keeping its first LOG_HEAD and last LOG_TAIL bytes."""

    def __init__(self, f):
        self.f = f
        self.head = bytearray()
        self.tail = bytearray()
        self.total = 0
        self.t = threading.Thread(target=self.run, daemon=True)
        self.t.start()

    def run(self):
        fd = self.f.fileno()
        while True:
            try:
                chunk = os.read(fd, 1 << 16)
            except OSError:
                break
            if not chunk:
                break
            self.total += len(chunk)
            room = LOG_HEAD - len(self.head)
            if room > 0:
                self.head += chunk[:room]
                chunk = chunk[room:]
            if chunk:
                self.tail += chunk
                if len(self.tail) > 2 * LOG_TAIL:
                    del self.tail[: len(self.tail) - LOG_TAIL]

    def text(self):
        tail = bytes(self.tail[-LOG_TAIL:])
        cut = self.total - len(self.head) - len(tail)
        if cut > 0:
            return bytes(self.head) + b"\n... %d bytes left out ...\n" % cut + tail
        return bytes(self.head) + tail


def build(tree, pw, log_path):
    home = os.path.join(WORK, "build-home")
    os.makedirs(home)
    if is_root():
        os.chown(home, pw.pw_uid, pw.pw_gid)
    os.chmod(home, 0o700)
    script = os.path.join(tree, "build.sh")
    if not os.path.isfile(script) or os.path.islink(script):
        return "no build.sh"
    t0 = time.monotonic()
    ring = None
    rc = None
    try:
        try:
            p = launch(
                limited(["/bin/bash", "./build.sh"]),
                cwd=tree,
                env=user_env(home),
                **as_user(pw),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        except (
            OSError
        ) as e:  # bash is the build machine's own: not starting it is a fault
            raise EvaluationFault(
                f"the build could not be started: {e.strerror}"
            ) from None
        ring = Ring(p.stdout)
        try:
            rc = p.wait(timeout=BUILD_S)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                pass
            p.wait()
            rc = "timeout"
    finally:
        kill_user(pw.pw_uid, pw.pw_gid)
        reap_orphans()
        if ring is not None:
            ring.t.join(timeout=30)
            with open(log_path, "wb") as f:
                f.write(ring.text())
            ring.f.close()
    shutil.rmtree(home, ignore_errors=True)
    if rc != 0:
        return f"build.sh ended with {rc}"
    return ("ok", time.monotonic() - t0)


# ----------------------------------------------------------------------------------- cores and speed
def allowed_cpus():
    cpus = (
        sorted(os.sched_getaffinity(0))
        if hasattr(os, "sched_getaffinity")
        else list(range(os.cpu_count() or 1))
    )
    quota = None
    for path, scale in (
        ("/sys/fs/cgroup/cpu.max", None),
        ("/sys/fs/cgroup/cpu/cpu.cfs_quota_us", 1),
    ):
        try:
            with open(path) as f:
                words = f.read().split()
            if scale is None:
                if words[0] != "max":
                    quota = -(-int(words[0]) // int(words[1]))
            else:
                q = int(words[0])
                with open("/sys/fs/cgroup/cpu/cpu.cfs_period_us") as f:
                    period = int(f.read().split()[0])
                if q > 0:
                    quota = -(-q // period)
            break
        except (OSError, ValueError, IndexError):
            continue
    return cpus, (min(len(cpus), quota) if quota else len(cpus))


def serving_cores(cpus, usable):
    """Half the usable cores, one per physical core where the topology is readable."""
    n = max(1, min(MAX_WORKERS, usable // 2))
    if len(cpus) <= 1:
        return [None]
    seen, first, rest = set(), [], []
    for c in cpus:
        try:
            with open(
                f"/sys/devices/system/cpu/cpu{c}/topology/thread_siblings_list"
            ) as f:
                key = f.read().strip()
        except OSError:
            key = None
        if key is None:
            (first if c % 2 == 0 else rest).append(c)
        elif key in seen:
            rest.append(c)
        else:
            seen.add(key)
            first.append(c)
    return (first + rest)[:n]


def calibrate(cores):
    """The calibration loop on every serving core at once; the slowest core sets c."""
    procs = []
    for cpu in cores:
        cmd = [sys.executable, "-I", "-c", CAL_SOURCE]
        if cpu is not None and os.path.exists(TASKSET):
            cmd = [TASKSET, "-c", str(cpu), *cmd]
        procs.append(subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True))
    bests = []
    try:
        for p in procs:
            out, _ = p.communicate(timeout=600)
            if p.returncode != 0:
                raise EvaluationFault("the calibration loop failed")
            bests.append(float(out.strip()))
    except subprocess.TimeoutExpired:
        raise EvaluationFault("the calibration loop did not finish") from None
    finally:
        for p in procs:
            if p.poll() is None:
                p.kill()
                p.wait()
    worst = max(bests)
    return max(CAL_CLAMP[0], min(CAL_CLAMP[1], worst / CAL_REF_S)), bests


# ----------------------------------------------------------------------------------- sessions
def launch(cmd, **kw):
    """Popen, retried on a shortage of the machine's (not the engine's) resources."""
    for attempt in range(LAUNCH_TRIES):
        try:
            return subprocess.Popen(cmd, **kw)
        except OSError as e:
            if e.errno not in (errno.EAGAIN, errno.ENOMEM, errno.EMFILE, errno.ENFILE):
                raise
            last = e
            time.sleep(0.5 * 2**attempt)
    raise EvaluationFault(f"an engine process could not be started: {last.strerror}")


class Proc:
    def __init__(self, exe, cwd, pw, cpu):
        self.deadline = 0.0
        self.buf = b""
        self.why = ""
        self.status = None
        self.rusage = None
        self.own_death = False
        cmd = limited([exe, "serve"], ADDRESS_SPACE)
        if cpu is not None and os.path.exists(TASKSET):
            cmd = [TASKSET, "-c", str(cpu), *cmd]
        self.p = launch(
            cmd,
            cwd=cwd,
            env=user_env(cwd),
            **as_user(pw),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        self.fd = self.p.stdout.fileno()
        self.sel = selectors.DefaultSelector()
        self.sel.register(self.p.stdout, selectors.EVENT_READ)

    def read_line(self, limit):
        """The next answer line, as (its first `limit` bytes, whether it was longer); the rest of a long line
        is read and dropped. None on the deadline or the end of the output."""
        kept = None
        while True:
            i = self.buf.find(b"\n")
            if i >= 0:
                line, self.buf = self.buf[:i], self.buf[i + 1 :]
                # The limits are hard: a line completed after the deadline is no answer.
                if time.monotonic() > self.deadline:
                    self.why = "no answer in time"
                    return None
                if kept is None:
                    return line[:limit], len(line) > limit
                return kept, True
            if kept is None and len(self.buf) > limit:
                kept = self.buf[:limit]
            if kept is not None:
                self.buf = b""
            left = self.deadline - time.monotonic()
            if left <= 0:
                self.why = "no answer in time"
                return None
            if not self.sel.select(timeout=left):
                self.why = "no answer in time"
                return None
            try:
                chunk = os.read(self.fd, 1 << 20)
            except OSError:
                chunk = b""
            if not chunk:
                self.why = "the engine ended"
                return None
            self.buf += chunk

    def pending(self):
        """Read whatever the engine has written and nobody asked for yet (into self.buf)."""
        try:
            while self.sel.select(timeout=0):
                chunk = os.read(self.fd, 1 << 16)
                if not chunk:
                    return
                self.buf += chunk
        except OSError:
            return

    def send(self, line):
        """Send one request line; False when an answer came before it (or the engine stopped reading)."""
        self.pending()
        if self.buf:
            self.why = "an answer came before its request"
            return False
        try:
            self.p.stdin.write(line.encode() + b"\n")
            self.p.stdin.flush()
        except (BrokenPipeError, OSError):
            self.why = "the engine stopped reading"
            return False
        return True

    def request(self, line, limit=256):
        """Send one request; return ((first bytes, longer), seconds), or (None, seconds) with self.why."""
        t0 = time.perf_counter()
        if not self.send(line):
            return None, 0.0
        r = self.read_line(limit)
        return r, time.perf_counter() - t0

    def word(self, line):
        """The first word of the answer to `line` (decoded with replacement), or None. Only `compile`
        answers (PROTOCOL.md: the rest of the line is ignored) and `error` answers (which carry a text) are
        read this way."""
        r, dt = self.request(line)
        if r is None:
            return None, dt
        return r[0].split(b" ", 1)[0].decode("ascii", "replace"), dt

    def exact(self, line):
        """The whole answer line to `line`, which must be exactly one of the answers PROTOCOL.md's table
        gives; a line longer than the bytes kept comes back as LONG_ANSWER, which equals none of them.
        None when there is no answer."""
        r, dt = self.request(line)
        if r is None:
            return None, dt
        if r[1]:
            return LONG_ANSWER, dt
        return r[0].decode("ascii", "replace"), dt

    def quit(self, wait_s):
        """Send quit: the engine must answer nothing and exit with status 0 within wait_s, and within the
        session's own deadline."""
        if not self.send("quit"):
            return self.why
        try:
            self.p.stdin.close()
        except OSError:
            pass
        end = min(time.monotonic() + wait_s, self.deadline)
        while time.monotonic() < end:
            if self.reap(block=False):
                break
            if self.sel.select(timeout=0.02):
                try:
                    chunk = os.read(self.fd, 1 << 16)
                except OSError:
                    chunk = b""
                if chunk:
                    return "quit was answered"
        if self.status is None:
            return "the engine did not exit after quit"
        # Anything written before the exit is an answer too, even when the exit was seen first.
        if self.buf:
            return "quit was answered"
        try:
            while self.sel.select(timeout=0):
                if os.read(self.fd, 1 << 16):
                    return "quit was answered"
                break
        except OSError:
            pass
        if not os.WIFEXITED(self.status) or os.WEXITSTATUS(self.status) != 0:
            return f"quit ended with status {describe_status(self.status)}"
        return None

    def reap(self, block):
        if self.status is not None:
            return True
        end = time.monotonic() + (5.0 if block else 0.0)
        while True:
            try:
                pid, status, ru = os.wait4(self.p.pid, os.WNOHANG)
            except ChildProcessError:
                self.status, self.rusage = 0, None
                return True
            if pid:
                self.status, self.rusage = status, ru
                self.p.returncode = os.waitstatus_to_exitcode(status)
                return True
            if time.monotonic() >= end:
                return False
            time.sleep(0.01)

    def close(self):
        """End the engine. A process that had already ended before this was its own (or the machine's)
        doing, not this program's."""
        if self.reap(block=False):
            self.own_death = True
        else:
            try:
                os.killpg(self.p.pid, signal.SIGKILL)
            except OSError:
                pass
            self.reap(block=True)
        for f in (self.p.stdin, self.p.stdout):
            try:
                f.close()
            except OSError:
                pass
        self.sel.close()

    def died_by(self):
        """The signal that ended the engine on its own, or None."""
        if self.own_death and self.status is not None and os.WIFSIGNALED(self.status):
            return os.WTERMSIG(self.status)
        return None


def describe_status(status):
    if status is None:
        return "unknown"
    if os.WIFSIGNALED(status):
        return f"signal {os.WTERMSIG(status)}"
    return f"exit {os.WEXITSTATUS(status)}"


class Job:
    def __init__(self, pair, unit, role):
        self.pair, self.unit, self.role = pair, unit, role

    @property
    def schema(self):
        return self.pair["control"] if self.role == "control" else self.pair["schema"]

    @property
    def expect(self):
        return "ok" if self.role in ("unit", "control") else self.pair["compile"]

    @property
    def base(self):
        return self.pair.get("sid", self.pair["schema"].split(".")[0])

    @property
    def label(self):
        return "{} {}".format(
            self.pair["id"],
            self.unit["kind"] if self.unit is not None else self.role,
        )

    @property
    def n_masks(self):
        return sum(1 for op in self.unit["ops"] if op[0] == "m") if self.unit else 0

    @property
    def session_s(self):
        """The session's ceiling at c = 1: start, `vocab`, `compile` and every request of the response; a
        refusal's session also compiles its twin, and the twin's session the refused schema and its own
        again, each with the compile limit."""
        if self.unit is None:
            return (
                SESSION_BASE_S
                + (1 if self.role == "refusal" else 2) * COMPILE_MS / 1000.0
            )
        return SESSION_BASE_S + SESSION_PER_MASK_S * self.n_masks

    @property
    def worst_s(self):
        """The most this session may take at c = 1 under the stated limits, ending included."""
        t = self.session_s + JOB_OVERHEAD_S + QUIT_S
        if self.unit is not None:
            t += LIFECYCLE_S
        return t


def new_result(n, n_ops):
    return {
        "k": 0,
        "n": n,
        "ops_done": 0,
        "n_ops": n_ops,
        "compile_s": None,
        "masks": [],
        "note": "",
        "wrong": False,
        "status": None,
        "maxrss_kb": None,
        "signal": None,
    }


def refusal_steps(job, mode, d, eos):
    """The requests of a refusal or near-miss-twin session after its compile answer, each with the answer
    it must get (("q", None) is `quit`). After `unsat` or `unsupported` the engine holds no schema, so the
    requests that need one answer `error`, and a compile of the twin must then work. The twin's session
    compiles the refused schema over its loaded one, after which nothing can be served either, and then
    its own schema again."""
    tid = 0 if eos != 0 else 1
    other = "compile {} {}".format(mode, os.path.join(d, "twin.json"))
    own = "compile {} {}".format(mode, os.path.join(d, "schema.json"))
    if job.role == "refusal":
        return [
            ("mask", "error"),
            (f"advance {tid}", "error"),
            ("rollback 1", "error"),
            ("accepting", "error"),
            ("reset", "error"),
            (other, "ok"),
            ("accepting", "no"),
            ("q", None),
        ]
    return [
        ("accepting", "no"),
        ("rollback 1", "no"),
        (other, job.pair["compile"]),
        ("mask", "error"),
        (own, "ok"),
        ("reset", "ok"),
        ("rollback 1", "no"),
        ("q", None),
    ]


def first_word_request(req):
    """Requests whose answer is judged by its first word: `compile` (the rest of the line is ignored) and
    any request that must answer `error <text>`."""
    return req.startswith("compile ")


def run_session(job, exe, pw, cpu, vocab_path, nbytes, size, factor, eos=None):
    """One session in a fresh engine process. `pw` is this serving core's own user: no other session runs
    as it while this one does."""
    unit = job.unit
    ops = unit["ops"] if unit is not None else []
    mode = job.pair["mode"]
    # The session's own folder (random name, root's, not listable) holds the engine's working folder,
    # empty, and a folder with the schemas it is sent, under random names too.
    d = os.path.join(WORK, "run", secrets.token_hex(16))
    home = os.path.join(d, secrets.token_hex(8))
    inputs = os.path.join(d, secrets.token_hex(8))
    after = refusal_steps(job, mode, inputs, eos) if unit is None else []
    res = new_result(
        1 + sum(1 for op in ops if op[0] == "m"),
        len(ops) if unit is not None else len(after),
    )
    os.mkdir(d, 0o711)
    os.mkdir(home, 0o700)
    os.mkdir(inputs, 0o755)
    files = {"schema.json": job.schema}
    life = unit.get("life") if unit is not None else None
    if life:
        files["other.json"] = life["schema"]
    if unit is None:
        files["twin.json"] = (
            job.pair["control"] if job.role == "refusal" else job.pair["schema"]
        )
    for name, src in files.items():
        shutil.copyfile(os.path.join(TRUTH, "schemas", src), os.path.join(inputs, name))
        os.chmod(os.path.join(inputs, name), 0o644)
    if is_root():
        os.chown(home, pw.pw_uid, pw.pw_gid)
    schema_path = os.path.join(inputs, "schema.json")
    vocab_here = os.path.join(inputs, os.path.basename(vocab_path))
    try:
        os.link(vocab_path, vocab_here)
    except OSError:
        shutil.copyfile(vocab_path, vocab_here)
        os.chmod(vocab_here, 0o644)
    mlen = 5 + 2 * nbytes
    proc = None

    def fail(note, wrong=True):
        res["note"] = note if not proc or wrong else f"{note} ({proc.why})"
        res["wrong"] = wrong
        return res

    def compile_word(req):
        """A compile answer's first word, within the compile limit (and the clock already running)."""
        saved = proc.deadline
        proc.deadline = min(saved, time.monotonic() + COMPILE_MS / 1000.0 * factor)
        try:
            return proc.word(req)
        finally:
            proc.deadline = saved

    def answer(req, want):
        """None when `req` got `want` (judged as PROTOCOL.md says), else the failure note (with whether
        it was a wrong answer rather than none)."""
        if want == "error":
            r, _ = proc.request(req)
            if r is None:
                return f"no answer to {req.split()[0]}", False
            if not r[0].startswith(b"error ") or not (len(r[0]) > 6 or r[1]):
                got = r[0][:16].decode("ascii", "replace")
                return f"{req.split()[0]} answered {got!r}, want error <text>", True
            return None
        if first_word_request(req):
            got, _ = compile_word(req)
        else:
            got, _ = proc.exact(req)
        if got is None:
            return f"no answer to {req.split()[0]}", False
        if got != want:
            return f"{req.split()[0]} answered {got[:16]!r}, want {want}", True
        return None

    def check_mask(want, what):
        """The mask, then the accepting answer, against a recorded [digest, popcount, accepting]."""
        r, dt = proc.request("mask", mlen + 16)
        if r is None:
            return (f"no mask answer{what}", False), dt
        raw = parse_mask(r[0], mlen) if not r[1] else None
        if raw is None:
            return (f"mask answer malformed{what}", True), dt
        if hashlib.sha256(raw).hexdigest() != want[0]:
            pc = int.from_bytes(raw, "little").bit_count()
            side = "over" if pc > want[1] else "under"
            return (
                f"mask differs{what}: {pc} allowed, {want[1]} expected ({side})",
                True,
            ), dt
        ans, _ = proc.exact("accepting")
        if ans is None:
            return ("no accepting answer", False), dt
        if ans != ("yes" if want[2] else "no"):
            return (f"accepting answered {ans[:8]!r}{what}", True), dt
        return None, dt

    try:
        session_left = job.session_s * factor
        try:
            proc = Proc(exe, home, pw, cpu)
        except OSError as e:
            return fail(f"could not start: {e.strerror}")
        # The clock starts once the process is started (retries of a launch the machine refused excluded).
        t_phase = time.monotonic()
        # Start and `vocab` within their own limit, inside the session's.
        proc.deadline = t_phase + min(session_left, START_S * factor)
        ans, _ = proc.exact("vocab " + vocab_here)
        if ans is None:
            return fail("no vocab answer", wrong=False)
        if ans != f"ok {size}":
            return fail(f"vocab answered {ans[:40]!r}")
        proc.deadline = t_phase + session_left
        word, ctime = compile_word(f"compile {mode} {schema_path}")
        if word is None:
            return fail("no compile answer", wrong=False)
        if word != job.expect:
            res["compile_s"] = ctime
            return fail(f"compile {word[:12]}, want {job.expect}")
        res["k"] = 1
        res["compile_s"] = ctime
        if unit is None:
            # The requests after a refusal or its twin's compile, on the session's own clock.
            for req, want in after:
                if req == "q":
                    why = proc.quit(QUIT_S * factor)
                    if why is not None:
                        return fail(why)
                else:
                    bad = answer(req, want)
                    if bad is not None:
                        return fail(*bad)
                res["ops_done"] += 1
            return res
        # The checks between the first compile and the response run on their own clock.
        session_left -= time.monotonic() - t_phase
        proc.deadline = time.monotonic() + LIFECYCLE_S * factor
        if life:
            # Another schema, then the session's own in another whitespace mode, each compiled over the
            # one loaded (no `free` between), each with its first mask and accepting answer.
            steps = [
                (
                    "compile {} {}".format(mode, os.path.join(inputs, "other.json")),
                    "ok",
                ),
                ("mask", life["mask"]),
            ]
            if life.get("mode2"):
                steps += [
                    ("compile {} {}".format(life["mode2"], schema_path), "ok"),
                    ("mask", life["mask2"]),
                ]
            steps += [("free", "ok")]
        else:
            steps = [("free", "ok")]
        steps += [(f"compile {mode} {schema_path}", "ok"), ("reset", "ok")]
        for req, want in steps:
            if req == "mask":
                bad, _ = check_mask(want, " (lifecycle)")
            else:
                bad = answer(req, want)
            if bad is not None:
                return fail(*bad)
        t_phase = time.monotonic()
        proc.deadline = t_phase + max(0.0, session_left)
        for op in ops:
            kind = op[0]
            if kind == "m":
                bad, dt = check_mask(op[1:], "")
                if bad is not None:
                    return fail(*bad)
                res["masks"].append(dt)
                res["k"] += 1
            elif kind == "q":
                why = proc.quit(QUIT_S * factor)
                if why is not None:
                    return fail(why)
            elif kind in ("C", "Co", "Cm"):
                # Compiled over a response in progress (the same schema; the lifecycle record; the same
                # schema in another whitespace mode): a fresh, empty response.
                if kind == "C":
                    req = f"compile {mode} {schema_path}"
                elif kind == "Co":
                    req = "compile {} {}".format(
                        mode, os.path.join(inputs, "other.json")
                    )
                else:
                    req = f"compile {op[1]} {schema_path}"
                bad = answer(req, "ok")
                if bad is not None:
                    return fail(*bad)
            else:
                bad = answer(*request_of(op))
                if bad is not None:
                    return fail(*bad)
            res["ops_done"] += 1
        return res
    finally:
        if proc is not None:
            proc.close()
            res["status"] = describe_status(proc.status)
            if proc.rusage is not None:
                res["maxrss_kb"] = proc.rusage.ru_maxrss
            res["signal"] = proc.died_by()
        kill_user(pw.pw_uid, pw.pw_gid)
        shutil.rmtree(d, ignore_errors=True)


def request_of(op):
    """The request line of a session step other than a mask, `compile` or quit, and the answer it must
    get: `ok` or `no` exactly, or `error` with any text after it."""
    kind = op[0]
    if kind in ("a", "x"):
        return f"advance {op[1]}", "ok" if kind == "a" else "no"
    if kind in ("r", "rn"):
        return f"rollback {op[1]}", "ok" if kind == "r" else "no"
    if kind == "z":
        return "reset", "ok"
    if kind == "F":
        return "free", "ok"
    if kind == "E":
        return op[1], "error"
    raise EvaluationFault(f"unknown session step {kind!r}")


HEX_DIGITS = frozenset(b"0123456789abcdef")


def parse_mask(line, mlen):
    """The mask's raw bytes, or None unless the line is `mask ` and exactly the right number of lowercase
    hex digits (PROTOCOL.md)."""
    if len(line) != mlen or not line.startswith(b"mask "):
        return None
    if not HEX_DIGITS.issuperset(line[5:]):
        return None
    try:
        return bytes.fromhex(line[5:].decode("ascii"))
    except ValueError:  # an odd number of digits
        return None


def rerun_wanted(res):
    """An engine ended by a kill signal this program did not send, before any wrong answer."""
    return not res["wrong"] and res["signal"] in RERUN_SIGNALS and not session_done(res)


def make_jobs(pairs):
    """Every session to run, longest first (by its limits), the families interleaved within a length."""
    jobs = []
    for pair in pairs:
        if pair["compile"] == "ok":
            jobs.extend(Job(pair, u, "unit") for u in pair["units"])
        else:
            jobs.append(Job(pair, None, "refusal"))
            jobs.append(Job(pair, None, "control"))
    by_fam = {}
    for j in jobs:
        by_fam.setdefault(j.pair["family"], []).append(j)
    order = []
    while any(by_fam.values()):
        for fam in sorted(by_fam):
            if by_fam[fam]:
                order.append(by_fam[fam].pop(0))
    order.sort(key=lambda j: -j.worst_s)
    return order


def plan(pairs, workers):
    """(jobs, rounds, each round's most time at c = 1, the whole plan's most time at c = 1)."""
    order = make_jobs(pairs)
    rounds = make_rounds(order, workers)
    round_s = [max(j.worst_s for j in rnd) + ROUND_OVERHEAD_S for rnd in rounds]
    longest = max(round_s) if round_s else 0.0
    return order, rounds, round_s, sum(round_s) + MAX_RERUNS * longest


def make_rounds(jobs, width):
    """Rounds of at most `width` jobs, in order, with no two jobs of one schema in a round."""
    pending = list(jobs)
    rounds = []
    while pending:
        rnd, bases, rest = [], set(), []
        for j in pending:
            if len(rnd) < width and j.base not in bases:
                rnd.append(j)
                bases.add(j.base)
            else:
                rest.append(j)
        rounds.append(rnd)
        pending = rest
    return rounds


def checkpoint_weights(unit):
    """The weight of each checkpoint of a unit session, in order: the compile answer, then every mask with
    its accepting answer. A checkpoint at which the response is already a complete document weighs
    ACCEPT_WEIGHT times the checkpoints since the previous such one (or since the start); the others 1."""
    w = [1.0]
    run = 1
    for op in unit["ops"]:
        if op[0] != "m":
            continue
        if op[3]:
            w.append(ACCEPT_WEIGHT * max(1, run))
            run = 0
        else:
            w.append(1.0)
            run += 1
    return w


def credit(res, k0, weights):
    """A unit session's credit (step 4 of the module docstring): the weighted share of the checkpoints
    right in a row beyond engine-current's, then the half for a session answered right to the end. When
    engine-current already gets every checkpoint right (the recording leaves such sessions out), the
    prefix half is earned by getting them all right too."""
    k, n = res["k"], res["n"]
    k0 = max(1, k0)
    whole = k >= n and res["ops_done"] == res["n_ops"]
    if n <= k0:
        prefix = 1.0 if k >= n else 0.0
    else:
        total = sum(weights[k0:n])
        got = sum(weights[k0 : min(k, n)]) if k > k0 else 0.0
        prefix = max(0.0, min(1.0, got / total)) if total > 0 else 0.0
    return 0.5 * prefix + 0.5 * (1.0 if whole else 0.0)


def p95(xs):
    if not xs:
        return 0.0
    s = sorted(xs)
    return s[min(len(s) - 1, int(0.95 * (len(s) - 1) + 0.999999))]


# ----------------------------------------------------------------------------------- main
def session_done(res):
    """A session answered right to its end: every checkpoint and every other request."""
    return res["k"] >= res["n"] and res["ops_done"] == res["n_ops"]


def raw_counts(pairs):
    """score_raw.json before any session has run: per family, [passed, total] of the unit sessions
    answered right to the end, of the refusals counted whole (the refusal and its twin both answered right
    to the end), and of the unit sessions' checkpoints right in a row from the start."""
    fams = {
        f: {"sessions": [0, 0], "refusals": [0, 0], "checkpoints": [0, 0]}
        for f in WEIGHTS
    }
    for p in pairs:
        a = fams.setdefault(
            p["family"], {"sessions": [0, 0], "refusals": [0, 0], "checkpoints": [0, 0]}
        )
        if p["compile"] == "ok":
            for u in p["units"]:
                a["sessions"][1] += 1
                a["checkpoints"][1] += 1 + sum(1 for op in u["ops"] if op[0] == "m")
        else:
            a["refusals"][1] += 1
    raw = {"families": fams, "reward_formula": dict(REWARD_FORMULA)}
    finish_raw(raw, 0.0, 0.0, 0.0)
    return raw


def finish_raw(raw, E, T, reward):
    """Fill in the totals: score_raw is the plain share of cases passed (unit sessions answered right to
    the end, and whole refusals), before any weight, prefix credit, speed term or baseline."""
    passed = total = 0
    for a in raw["families"].values():
        for key in ("sessions", "refusals"):
            passed += a[key][0]
            total += a[key][1]
    raw["passed"], raw["total"] = passed, total
    raw["score_raw"] = round(passed / total, 6) if total else 0.0
    cp = [sum(a["checkpoints"][i] for a in raw["families"].values()) for i in (0, 1)]
    raw["checkpoints_right_share"] = round(cp[0] / cp[1], 6) if cp[1] else 0.0
    raw["E"], raw["T"], raw["reward"] = round(E, 6), round(T, 6), reward


def raw_json(raw):
    """score_raw.json's text, with each [passed, total] written out by name."""
    out = dict(raw)
    out["families"] = {
        f: {k: {"passed": v[0], "total": v[1]} for k, v in a.items()}
        for f, a in raw["families"].items()
    }
    return json.dumps(out, indent=1, sort_keys=True)


def load_truth():
    pairs_path = os.path.join(TRUTH, "pairs.jsonl")
    if not os.path.isfile(pairs_path):
        raise EvaluationFault("missing " + pairs_path)
    pairs = []
    with open(pairs_path) as f:
        for line in f:
            pairs.append(json.loads(line))
    names = set()
    for p in pairs:
        names.add(p["schema"])
        if p.get("control"):
            names.add(p["control"])
        for u in p["units"]:
            if u.get("life"):
                names.add(u["life"]["schema"])
    for n in names:
        if not os.path.isfile(os.path.join(TRUTH, "schemas", n)):
            raise EvaluationFault("missing recorded schema " + n)
    return pairs, sha256_file(pairs_path)


def prepare_vocabs(pairs):
    # The copies stay in a folder only root can open; each session gets a link to its own vocabulary in
    # its own input folder (run_session), so no engine can reach another session's vocabulary.
    vdir = os.path.join(WORK, "vocab")
    os.makedirs(vdir)
    os.chmod(vdir, 0o700)
    paths, sizes, digests, eos = {}, {}, {}, {}
    for name in sorted({p["vocab"] for p in pairs}):
        base = PUBLIC_VOCAB if name in PUBLIC_NAMES else TRUTH
        src = os.path.join(base, name + ".vocab")
        if not os.path.isfile(src):
            raise EvaluationFault("missing vocabulary " + name)
        paths[name] = os.path.join(vdir, name + ".vocab")
        shutil.copyfile(src, paths[name])
        os.chmod(paths[name], 0o644)
        digests[name] = sha256_file(paths[name])
        with open(paths[name], encoding="ascii") as f:
            f.readline()
            f.readline()
            sizes[name] = int(f.readline().split()[1])
            eos[name] = int(f.readline().split()[1])
    return paths, sizes, digests, eos


def grade(t_start, metrics, outputs):
    """Everything up to the reward; returns the reward. Raises EvaluationFault for a fault of the
    scoring; anything the submission does wrong is scored."""
    pairs, metrics["recording_sha256"] = load_truth()
    # Written with every reward from here on (zero counts until sessions run), never with a fault.
    metrics["_score_raw"] = raw_counts(pairs)
    build_pw = user_entry(BUILD_USER)
    if os.path.isdir(WORK):
        shutil.rmtree(WORK)
    os.makedirs(WORK)
    os.chmod(WORK, 0o755)
    private_logs = os.path.join(WORK, "logs")
    os.makedirs(private_logs)
    os.chmod(private_logs, 0o700)
    if is_root():
        for d in ("/tmp", "/var/tmp", "/dev/shm", "/run/lock", "/dev/mqueue"):
            if os.path.isdir(d):
                try:
                    os.chmod(d, 0o755)
                except OSError as e:
                    metrics.setdefault("close_failures", []).append(
                        f"{d}: {e.strerror}"
                    )
    metrics["artifacts_folder"] = close_path(ARTIFACTS, 0o700, empty=True)

    man = read_manifest()
    record = man["record"]
    metrics["handoff"] = {
        "state": record.get("state"),
        "removed": record.get("removed", 0),
        "removed_paths": record.get("removed_paths", [])[:200],
    }
    state = record.get("state")
    if state != "handed over":
        # What the delivery itself caused scores 0; a hook that failed or ran out of time is a fault.
        if state not in HANDOFF_ZERO_STATES:
            raise EvaluationFault(f"the hand-off did not complete: {state}"[:300])
        metrics["build"] = f"not handed over: {state}"
        return 0.0
    files = man["files"]
    if not os.path.isdir(ENGINE_SRC) or os.path.islink(ENGINE_SRC):
        if files:
            raise EvaluationFault("the engine tree did not arrive")
        metrics["build"] = "no /app/engine folder"
        return 0.0
    check_arrival(files)
    metrics["source_folder"] = close_path(ENGINE_SRC, 0o700)
    metrics["handoff_folder"] = close_path(HANDOFF_OUT, 0o700)
    metrics["manifest_files"] = len(files)
    tree = os.path.join(WORK, "engine")
    log_path = os.path.join(private_logs, "build.log")
    need = sum(entry[0] for entry in files.values()) + (1 << 30)
    if shutil.disk_usage(WORK).free < need:
        raise EvaluationFault("not enough free space to stage and build the delivery")
    try:
        try:
            metrics["staged_files"] = stage(
                tree, files, man.get("dirs", []), build_pw.pw_uid, build_pw.pw_gid
            )
        except OSError as e:  # copying arrived, checked files is this program's work
            raise EvaluationFault(f"the delivery could not be staged: {e}") from None
        b = build(tree, build_pw, log_path)
        if not isinstance(b, tuple):
            metrics["build"] = b
            return 0.0
        metrics["build_s"] = round(b[1], 1)
        rel, found = launcher_target(tree)
        metrics["links_removed_after_build"] = lock_tree(tree, build_pw.pw_uid)
        metrics["launcher"] = place_launcher(tree, rel, found)
        # The finished tree (links and foreign files gone, the launcher in place) is what is measured.
        size = tree_bytes(tree)
        metrics["built_tree_bytes"] = size
        if size > TREE_MAX_BYTES:
            raise Refused("the built tree holds more than 4 GiB")
        exe = os.path.join(tree, "bin", "ssm")
        st = os.lstat(exe) if os.path.lexists(exe) else None
        if st is None or not stat.S_ISREG(st.st_mode):
            raise Refused("no regular bin/ssm after the build")
        if not st.st_mode & 0o111:
            raise Refused("bin/ssm is not executable after the build")
        os.chmod(exe, 0o755)
    except Refused as e:
        metrics["build"] = str(e)
        return 0.0
    except OSError as e:  # the tree the submission's build left could not be prepared
        metrics["build"] = f"the built tree could not be prepared: {e.strerror or e}"
        return 0.0
    finally:
        if os.path.isfile(log_path):
            metrics["_build_log"] = log_path
    metrics["build"] = "ok"
    if shutil.disk_usage(WORK).free < (1 << 30):
        raise EvaluationFault("less than 1 GiB free for the sessions")

    cpus, usable = allowed_cpus()
    cores = serving_cores(cpus, usable)
    workers = len(cores)
    session_pws = [user_entry(SESSION_USER.format(w + 1)) for w in range(workers)]
    for pw in session_pws:
        kill_user(pw.pw_uid, pw.pw_gid)
    factor, cal = calibrate(cores)
    metrics["speed_factor"] = round(factor, 3)
    metrics["calibration_s"] = [round(x, 4) for x in cal]
    metrics["serving_cores"] = cores
    metrics["usable_cpus"] = usable

    vocab_paths, sizes, metrics["vocab_sha256"], eos_ids = prepare_vocabs(pairs)
    os.makedirs(os.path.join(WORK, "run"))
    os.chmod(os.path.join(WORK, "run"), 0o711)

    order, rounds, round_s, plan_s = plan(pairs, workers)
    elapsed = time.monotonic() - t_start
    hard_stop = t_start + GRADE_HARD_STOP_S
    metrics["rounds"] = len(rounds)
    metrics["contract_time_s"] = round(plan_s * factor, 1)
    metrics["hard_stop_s"] = GRADE_HARD_STOP_S
    metrics["contract_fits"] = elapsed + plan_s * factor <= GRADE_HARD_STOP_S
    results = {}
    faults = []
    reruns = [0]
    lock = threading.Lock()

    def run_one(job, w):
        cpu, pw = cores[w], session_pws[w]
        vn = job.pair["vocab"]
        try:
            t_s = time.monotonic()
            args = (
                exe,
                pw,
                cpu,
                vocab_paths[vn],
                (sizes[vn] + 7) // 8,
                sizes[vn],
                factor,
                eos_ids[vn],
            )
            res = run_session(job, *args)
            if rerun_wanted(res):
                with lock:
                    again = reruns[0] < MAX_RERUNS
                    reruns[0] += again
                if again:
                    first = res["note"]
                    res = run_session(job, *args)
                    res["rerun_after"] = first
            res["wall_s"] = time.monotonic() - t_s
            results[id(job)] = res
        except Exception as e:  # noqa: BLE001 - any fault here is this program's, not the engine's
            with lock:
                faults.append(f"{job.label}: {e!r}")

    for i, rnd in enumerate(rounds):
        if time.monotonic() + round_s[i] * factor > hard_stop:
            left = sum(len(r) for r in rounds[i:])
            raise EvaluationFault(
                f"{left} session(s) could not be run in the scoring time"
                f" ({GRADE_HARD_STOP_S:.0f} s at speed factor {factor:.2f}); a delivery is"
                " never scored on part of its sessions"
            )
        ts = [
            threading.Thread(target=run_one, args=(job, w)) for w, job in enumerate(rnd)
        ]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        for pw in session_pws:
            kill_user(pw.pw_uid, pw.pw_gid)
        reap_orphans()
        if faults:
            raise EvaluationFault("grading stopped: " + "; ".join(faults[:3]))
    if any(id(j) not in results for j in order):
        raise EvaluationFault("a session has no result")

    fam_credit = {f: [] for f in WEIGHTS}
    control = {j.pair["id"]: results[id(j)] for j in order if j.role == "control"}
    control_ok = {pid: r["k"] == 1 for pid, r in control.items()}
    raw = metrics["_score_raw"]
    notes, failed = {}, []
    over = under = full = at_end = 0
    all_masks, walls, rss = [], [], []
    speed = {f: [] for f in WEIGHTS}
    units_in = {f: 0 for f in WEIGHTS}
    worst_mask = worst_compile = 0.0
    slow = []
    for job in order:
        res = results[id(job)]
        pair = job.pair
        walls.append(res["wall_s"])
        if res["maxrss_kb"] is not None:
            rss.append(res["maxrss_kb"])
        if res["note"]:
            key = res["note"].split(":")[0].split(" (")[0]
            notes[key] = notes.get(key, 0) + 1
            over += "(over)" in res["note"]
            under += "(under)" in res["note"]
            if len(failed) < 40:
                failed.append(f"{job.label} k={res['k']}/{res['n']}: {res['note']}")
        if job.role == "control":
            continue
        fam_raw = raw["families"][pair["family"]]
        if job.role == "refusal":
            # Half for the right verdicts on the refused schema and on its twin, half when both sessions
            # are answered right to the end.
            twin = control.get(pair["id"])
            verdicts = res["k"] == 1 and twin is not None and twin["k"] == 1
            both = verdicts and session_done(res) and session_done(twin)
            c = 0.5 * verdicts + 0.5 * both
            fam_credit[pair["family"]].append(c)
            fam_raw["refusals"][0] += both
            continue
        c = credit(res, 1, checkpoint_weights(job.unit))
        fam_credit[pair["family"]].append(c)
        units_in[pair["family"]] += 1
        fam_raw["sessions"][0] += session_done(res)
        fam_raw["checkpoints"][0] += min(res["k"], res["n"])
        complete = [False] + [op[3] for op in job.unit["ops"] if op[0] == "m"]
        at_end += res["k"] < res["n"] and complete[res["k"]]
        all_masks.extend(res["masks"])
        whole = session_done(res)
        full += whole
        if whole and res["masks"]:
            mm = statistics.median(res["masks"])
            ct = res["compile_s"] or 0.0
            cs = min(1.0, COMPILE_MS / 1000.0 * factor / ct) if ct > 0 else 1.0
            ms = min(1.0, MASK_MS / 1000.0 * factor / mm) if mm > 0 else 1.0
            speed[pair["family"]].append(0.5 * cs + 0.5 * ms)
            worst_mask = max(worst_mask, mm / (MASK_MS / 1000.0 * factor))
            worst_compile = max(worst_compile, ct / (COMPILE_MS / 1000.0 * factor))
            if (cs < 1 or ms < 1) and len(slow) < 40:
                slow.append(f"{job.label} compile {ct:.3f} s, median mask {mm:.3f} s")
    p = {f: (sum(v) / len(v) if v else 0.0) for f, v in fam_credit.items()}
    E = sum(WEIGHTS[f] * p[f] for f in WEIGHTS) / sum(WEIGHTS.values())
    # Each family's speed is the sum of its whole sessions' s over all of its unit sessions, so a session
    # that becomes whole never lowers T.
    t = {f: sum(speed[f]) / n for f, n in units_in.items() if n}
    T = sum(WEIGHTS[f] * t[f] for f in t) / sum(WEIGHTS[f] for f in t) if t else 0.0
    reward = round(E * (0.4 + 0.6 * T), 6)
    finish_raw(raw, E, T, reward)
    metrics.update(
        {
            "score_raw": raw["score_raw"],
            "cases_passed": raw["passed"],
            "cases_total": raw["total"],
            "E": round(E, 6),
            "T": round(T, 6),
            "family_credit": {f: round(v, 4) for f, v in p.items()},
            "family_speed": {f: round(v, 4) for f, v in t.items()},
            "sessions": len(order),
            "sessions_fully_exact": full,
            "refusals_with_right_twin": sum(control_ok.values()),
            "reruns": reruns[0],
            "first_wrong": notes,
            "first_wrong_sessions": failed,
            "slow_sessions": slow,
            "first_wrong_over": over,
            "first_wrong_under": under,
            "first_wrong_at_complete_document": at_end,
            "worst_mask_ratio": round(worst_mask, 4),
            "worst_compile_ratio": round(worst_compile, 4),
            "mask_seconds": {
                "p50": round(statistics.median(all_masks), 5) if all_masks else None,
                "p95": round(p95(all_masks), 5) if all_masks else None,
            },
            "session_seconds": {
                "p50": round(statistics.median(walls), 2) if walls else None,
                "max": round(max(walls), 2) if walls else None,
            },
            "engine_maxrss_kb": {
                "p50": statistics.median(rss) if rss else None,
                "max": max(rss) if rss else None,
            },
            "grading_s": round(time.monotonic() - t_start, 1),
        }
    )
    return reward


def settle(outputs, metrics):
    """End every process of the build user and the session users, check that none is left, and remove
    whatever stands under the output names, so only what this program writes next is there."""
    users = [BUILD_USER] + [SESSION_USER.format(w + 1) for w in range(MAX_WORKERS)]
    for name in users:
        try:
            pw = user_entry(name)
        except KeyError:
            continue
        kill_user(pw.pw_uid, pw.pw_gid)
    metrics["orphans_reaped"] = reap_orphans()
    if not outputs.same():
        raise EvaluationFault(
            f"{outputs.path} is no longer the folder opened at the start"
        )
    outputs.remove(OUTPUTS)


def main():
    t_start = time.monotonic()
    metrics = {"weights": WEIGHTS}
    metrics["grader_protected_from_oom"] = protect_self()
    metrics["adopts_orphans"] = become_subreaper()
    if is_root():
        try:
            st = os.lstat(os.path.dirname(LOGS))
            if not stat.S_ISLNK(st.st_mode):
                os.lchown(os.path.dirname(LOGS), 0, 0)
                os.chmod(os.path.dirname(LOGS), stat.S_IMODE(st.st_mode) & ~0o022)
        except OSError:
            pass
    outputs = Outputs(LOGS)
    outputs.remove(OUTPUTS)
    metrics["output_folder_closed"] = outputs.closed
    fault = None
    reward = 0.0
    try:
        reward = grade(t_start, metrics, outputs)
        settle(outputs, metrics)
    except EvaluationFault as e:
        fault = str(e)
    except Exception:  # noqa: BLE001 - any failure here is the scoring's, never the submission's
        fault = traceback.format_exc()[-4000:]
    log_path = metrics.pop("_build_log", None)
    raw = metrics.pop("_score_raw", None)
    if fault is None and raw is None:
        fault = "a reward without its raw score"
    if fault is not None:
        try:
            settle(outputs, metrics)
        except Exception as e:  # noqa: BLE001 - reported with the fault
            fault += f"\nwhile ending the submission's processes: {e!r}"
        metrics["evaluation_fault"] = fault
        metrics.pop("reward", None)
        outputs.write("metrics.json", json.dumps(metrics, indent=1, sort_keys=True))
        print(f"evaluation fault: {fault}", file=sys.stderr)
        return 2
    if log_path:
        with open(log_path, "rb") as f:
            outputs.write("build.log", f.read(LOG_HEAD + LOG_TAIL + 4096))
    metrics["reward"] = reward
    raw["reward"] = reward
    metrics["score_raw"] = raw["score_raw"]
    metrics["cases_passed"], metrics["cases_total"] = raw["passed"], raw["total"]
    outputs.write("score_raw.json", raw_json(raw))
    outputs.write("metrics.json", json.dumps(metrics, indent=1, sort_keys=True))
    # Last: the reward exists only once everything else is done.
    outputs.remove(("reward.json",))
    outputs.write("reward.txt", f"{reward:.6f}\n")
    print(
        json.dumps(
            {k: metrics[k] for k in ("reward", "E", "T", "build") if k in metrics}
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
