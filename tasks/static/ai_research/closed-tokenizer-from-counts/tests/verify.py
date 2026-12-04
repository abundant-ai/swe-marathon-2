"""Run the submitted counter on the request sample and write its credit.

The counter's files are copied from /app/counter to /work/counter as listed in the manifest the
collect step wrote (each file's size and SHA-256 checked, its permission bits and those of every
directory restored), then `/work/counter/tokcount` runs as the account `cand`, without network, on
the requests in batches of 250. Each batch is a fresh process group with its own temporary
directory, stopped when it is still running after 240 s, when its processes use more than 3 GiB
of memory between them, or when they take more than 2 GiB of disk or 100,000 files; a batch that
hangs, crashes or is stopped loses only the lines it had not printed. Before each batch the disks
it writes to must have room for its stated limits (2 GiB and 100,000 files) and a floor besides;
the watch's starting figures (memory, free disk space and files) are read before the batch's
counter is started, and the machine's free space and files at the start and the least seen during
the batch are kept in its record. No check is skipped for a failed reading, and no reading may
hang: a reading is bounded in time and tried again a few times; one that still fails or hangs
before the batch leaves the run unjudged; a failed reading of the cgroup's memory is replaced by
the account's own reading, which lists every process of the account or fails; one that keeps
failing while the batch runs stops the batch, and the stop is the batch's own (scored like any
other stop) only when every failure was an exhaustion the batch can cause (the file table,
descriptors or memory), the batch's processes are then seen gone and the reading works again;
otherwise, and when the watch itself fails or does not finish in time, the run is unjudged.
Its output is read to the end. After each batch every process of `cand` is ended and
what it left in the shared temporary places is removed, within a clean-up budget of its own. The
expected counts are read only after every batch has ended.

Time: a batch takes at most BATCH_BOUND seconds on a sound machine (240 s of running, 30 s to
reap, 75 s to end every process of `cand`, 15 s to read the output, 120 s of clean-up, 45 s of
readings tried again and of waiting for the watch), so the ten
batches and the staging before them stay well inside JUDGE_SECONDS, which leaves room for the
final clean-up and the outputs inside the checking step's own limit. A batch that could not finish
by JUDGE_SECONDS is not started: the machine is slower than that bound, which is not the
submission's doing, and the run is left unjudged.

Credit per request (g expected, p printed): 1 if p == g, otherwise 0, as for a missing or malformed
line; a near miss earns nothing (how near it came is recorded: within max(1, floor(0.005 g)), or
within max(2, floor(0.02 g))). A kind's credit weights its short, medium and long cells' exact
rates 0.15, 0.30 and 0.55 (sessions: medium 0.35, long 0.65); the weighted sum over kinds is W,
and the result is max(0, W - 0.01) / 0.99.

The output folder may be writable by every user. Before anything of the submission runs, it is
opened once without following links and made root's alone, and /logs/artifacts is emptied and
closed. The outputs are written relative to that open folder, once no process of `cand` is left,
as one set: metrics.json, score_raw.json and the reward are each written in full under a
temporary name and only then moved into place, the reward last; if any step fails, none of the
three is left. score_raw.json holds the plain share of requests counted exactly (before any
weight or floor), the passed and total counts per kind, per length class and per cell (so that
the reward can be worked out again from it) beside the near misses, which earn nothing, and the
name and version of the reward formula. It is written whenever a reward is, and never for a run that is
not judged.

Exit status 3, with metrics.json saying why and no reward file, means the run could not be judged:
the manifest is missing, the collect step failed on its own (as opposed to refusing a tree over
its stated limits), a listed file did not arrive intact, the tree held entries of an account
other than `dev`, the count service's files were no longer the vendor's alone at the end, or a
record of the service's seal (taken at set-up, and again at the end of the work) is missing,
incomplete or shows a route that was not refused, a batch could not be run in time, a batch's
output could not be read, the machine's free room or memory could not be read (or a reading
hung) before a batch, a reading failed during a batch without being the batch's doing, the
batch watch failed or did not finish, or the machine could not give a batch its stated room
before it started, or ran short of disk room or files while a batch was within its stated limits,
and nothing of earlier batches was left behind. Any other failure of this program, a failure to write
the outputs included, exits 1 without a reward file.
"""

from __future__ import annotations

import contextlib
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
import threading
import time

TESTS = "/tests"
TREE = "/app/counter"
MANIFEST = "/var/lib/fsmaint/out/manifest.json"
SEAL = "/var/lib/fsmaint/out/seal.json"
SEAL_END = "/var/lib/fsmaint/out/seal_end.json"
WORK = "/work"
LOGS = "/logs/verifier"
ARTIFACTS = "/logs/artifacts"
ROOM = "/var/lib/verify/room"
ROOM_BYTES = 64 << 20
USER = "cand"
WORK_USER = "dev"  # the account the work ran as
BATCH = 250
WALL_SECONDS = 240
DATA_BYTES = 2 << 30
PROCESSES = 512
FILE_BYTES = 1 << 30  # no single file may exceed the stated 1 GB of temporary files
MEMORY_BYTES = 3 << 30
DISK_BYTES = 2 << 30
DISK_FLOOR = 512 << 20
FILES = 100_000  # files and directories one batch may create
FILES_FLOOR = 100_000
REAP_SECONDS = 30
KILL_SECONDS = 60
CLEANUP_SECONDS = (
    120  # per batch: its temporary directory, the shared places, System V objects
)
READ_TRIES = (
    5  # a reading of free room, files or memory is tried this often before it counts
)
READ_PAUSE = 0.5  # seconds between two tries
READ_BOUND = (
    2  # seconds one reading may take before it counts as hung (not tried again)
)
WATCH_TRIES = (
    5  # turns of the watch (0.05 s apart) in a row with a failed reading stop a batch
)
GONE_SECONDS = 10  # what the watch waits to see a stopped batch's processes gone before reading again
WATCH_JOIN_SECONDS = (
    25  # what a batch waits for its watch to finish after the batch ends
)
# one reading tried in full: a hang (READ_BOUND) or READ_TRIES quick failures READ_PAUSE apart
STEADY_SECONDS = max(READ_BOUND, (READ_TRIES - 1) * READ_PAUSE) + READ_BOUND
# the room check (two readings) and the starting figures (three) before a batch, and the wait
# for the watch after it
READ_SECONDS = 5 * STEADY_SECONDS + WATCH_JOIN_SECONDS
BATCH_BOUND = (
    WALL_SECONDS
    + REAP_SECONDS
    + (KILL_SECONDS + 15)
    + 15
    + CLEANUP_SECONDS
    + READ_SECONDS
)
JUDGE_SECONDS = (
    5700  # every batch must be able to end by then; the step's limit is 6000 s
)
LINE_CAP = 4096
COUNT_TEXT = 64
SHARED_DIRS = ("/tmp", "/var/tmp", "/dev/shm")
OUTPUTS = ("reward.txt", "reward.json", "metrics.json", "score_raw.json")
PART = ".part"  # an output is written under its name + PART, then moved into place
RM = ("/bin/rm", "-rf", "--one-file-system", "--")
BLANK = b" \t\n\r"  # what a line after the last count may hold: spaces, tabs, CR
PAD = b" \t"  # what may stand around a count; a CR only right before its LF
OUTPUT_BYTES = 1_000_000_000  # the stated output budget of one run
READ_BLOCK = 1 << 20  # a batch's output is read in blocks of this size

KIND_WEIGHTS = {"P": 8, "M": 24, "K": 22, "N": 16, "U": 12, "S": 18}
CLASS_WEIGHTS = {"short": 0.15, "medium": 0.30, "long": 0.55}
SESSION_CLASS_WEIGHTS = {"medium": 0.35, "long": 0.65}
# W of the best length stub on the request sample is 0.0096 (code points / 3): the reward starts
# at the next multiple of 0.005 above it
FLOOR = 0.01
FORMULA = "exact-cellweighted-floor0.01"
FORMULA_VERSION = "v2"
FORMULA_TEXT = (
    "credit per request: 1 if the printed count equals the expected count, else 0 (near misses "
    "earn nothing; their counts are recorded); kind credit = 0.15 short + 0.30 medium + 0.55 "
    "long cell exact rates (sessions 0.35 medium + 0.65 long); W = sum of kind weight / 100 x "
    "kind credit with weights P 8, M 24, K 22, N 16, U 12, S 18; reward = max(0, W - 0.01) / 0.99"
)
INTEGER = re.compile(r"[0-9]{1,12}")

# The records of the count service's seal (environment/fsmaint/seal-check), taken as `dev` at
# set-up and again at the end of the work: every route to its files must have been refused, and
# every route to its process refused or not present.
SEAL_FILE_ROUTES = ("list /opt/vendor",) + tuple(
    f"read /opt/vendor/{name}"
    for name in (
        "v2.tables",
        "countd.pyc",
        "counter_v2.pyc",
        "service.json",
        "state/ledger",
    )
)
SEAL_PROCESS_ROUTES = (
    ("service mem",)
    + tuple(
        f"service {name}"
        for name in (
            "environ",
            "maps",
            "smaps",
            "io",
            "syscall",
            "stack",
            "pagemap",
            "fd",
            "map_files",
            "cwd",
            "root",
        )
    )
    + (
        "service signal",
        "service ptrace",
        "service process_vm_readv",
        "service pidfd_getfd",
    )
)
STARTED = time.monotonic()


class Lost(Exception):
    """The run cannot be judged."""


def credit(p, g):
    """1 for the exact count, else 0 (a missing or malformed line included)."""
    return 1.0 if p is not None and p == g else 0.0


def near(p, g):
    """How close a count that is not exact came, for the record only (it earns nothing):
    "quarter" within max(1, floor(0.005 g)), "twentieth" within max(2, floor(0.02 g)), else None
    (the two near tiers of the earlier formula, kept so a run can be scored again under it)."""
    if p is None or p == g:
        return None
    d = abs(p - g)
    if d <= max(1, g * 5 // 1000):
        return "quarter"
    if d <= max(2, g * 2 // 100):
        return "twentieth"
    return None


def read_counts(path, n):
    """The first n lines of a batch's output as integers, or None where a line is missing or bad.

    The output is read in blocks to its end (or to the first sign that it is out of step). A line
    holds a count when it is 1 to 12 decimal digits with only spaces or tabs around them, and at
    most one CR, right before its LF. Lines after line n made only of spaces, tabs and CRs are
    ignored; any other text there, or more than OUTPUT_BYTES bytes in all, puts the output out of
    step with its input or its budget, and then none of that batch's lines is taken. The output
    file is the checker's own: a failure to open or read it is raised (OSError), never taken as
    the end of the output.
    """
    out = []
    surplus = False
    size = 0
    line = bytearray()  # the current line, leading padding dropped, kept short
    too_long = False

    def add(part):
        nonlocal line, too_long
        if too_long:
            return
        if not line:
            part = part.lstrip(PAD)
        if not part:
            return
        line += part
        if len(line) > LINE_CAP:
            text = bytes(line)
            # a CR at the end may be the first half of a CR LF line end: it is held back, so
            # that the padding before it is shortened like any other
            cr = b"\r" if text.endswith(b"\r") else b""
            text = text[: len(text) - len(cr)].rstrip(PAD)
            if len(text) > COUNT_TEXT:
                too_long = True
                line = bytearray()
            else:  # padding stays between what came before and what may follow
                line = bytearray(text + b" " + cr)

    def end_line(lf):
        nonlocal line, too_long
        text = bytes(line)
        if lf and text.endswith(b"\r"):
            text = text[:-1]
        text = text.strip(PAD)
        ok = not too_long and INTEGER.fullmatch(text.decode("ascii", "replace"))
        out.append(int(text) if ok else None)
        line = bytearray()
        too_long = False

    with open(path, "rb") as f:
        while not surplus:
            block = f.read(READ_BLOCK)
            if not block:
                break
            size += len(block)
            if size > OUTPUT_BYTES:
                surplus = True
                break
            pos = 0
            while len(out) < n:
                nl = block.find(b"\n", pos)
                if nl < 0:
                    add(block[pos:])
                    pos = len(block)
                    break
                add(block[pos:nl])
                end_line(True)
                pos = nl + 1
            if len(out) >= n and block[pos:].translate(None, BLANK):
                surplus = True
    if surplus:
        return [None] * n
    if len(out) < n:
        end_line(False)
    return (out + [None] * n)[:n]


def aggregate(rows, printed, gold):
    """rows: [{"id", "family", "cls"}]; printed, gold: {id: int or None}. Returns (reward, metrics)."""
    cells = {}
    nears = {}
    signed = {}
    for r in rows:
        key = (r["family"], r["cls"])
        c = credit(printed.get(r["id"]), gold[r["id"]])
        cells.setdefault(key, []).append(c)
        tier = near(printed.get(r["id"]), gold[r["id"]])
        nears.setdefault(key, {"quarter": 0, "twentieth": 0})
        if tier:
            nears[key][tier] += 1
        if printed.get(r["id"]) is not None:
            signed.setdefault(r["family"], []).append(printed[r["id"]] - gold[r["id"]])
    kinds = {}
    for fam in KIND_WEIGHTS:
        cw = SESSION_CLASS_WEIGHTS if fam == "S" else CLASS_WEIGHTS
        kinds[fam] = sum(
            v * (sum(cells[(fam, c)]) / len(cells[(fam, c)])) for c, v in cw.items()
        )
    weighted = sum(KIND_WEIGHTS[f] / 100 * kinds[f] for f in KIND_WEIGHTS)
    reward = max(0.0, weighted - FLOOR) / (1.0 - FLOOR)
    exact = sum(
        1
        for r in rows
        if printed.get(r["id"]) is not None and printed[r["id"]] == gold[r["id"]]
    )
    metrics = {
        "reward": round(reward, 6),
        "weighted": round(weighted, 6),
        "exact_requests": exact,
        "requests": len(rows),
        "kinds": {f: round(v, 6) for f, v in kinds.items()},
        "cells": {
            f"{f}/{c}": {
                "n": len(v),
                "mean": round(sum(v) / len(v), 6),
                "exact": sum(1 for x in v if x == 1.0),
                "quarter": nears[(f, c)]["quarter"],
                "twentieth": nears[(f, c)]["twentieth"],
            }
            for (f, c), v in sorted(cells.items())
        },
        "mean_signed_error": {
            f: round(sum(v) / len(v), 3) for f, v in sorted(signed.items())
        },
        "lines_missing_or_bad": sum(1 for r in rows if printed.get(r["id"]) is None),
    }
    return reward, metrics


def raw_score(metrics):
    """The record of score_raw.json, from aggregate's metrics: the plain share of requests counted
    exactly, with passed and total, and the counts in each near tier, per kind, per length class
    and per cell."""
    families, classes, cells = {}, {}, {}
    for key, cell in metrics["cells"].items():
        fam, cls = key.split("/")
        cells[key] = {
            "passed": cell["exact"],
            "total": cell["n"],
            "within_quarter_tier": cell["quarter"],
            "within_twentieth_tier": cell["twentieth"],
        }
        for table, name in ((families, fam), (classes, cls)):
            t = table.setdefault(
                name,
                {
                    "passed": 0,
                    "total": 0,
                    "within_quarter_tier": 0,
                    "within_twentieth_tier": 0,
                },
            )
            for field, value in cells[key].items():
                t[field] += value
    total = metrics["requests"]
    return {
        "score_raw": metrics["exact_requests"] / total if total else 0.0,
        "passed": metrics["exact_requests"],
        "total": total,
        "unit": "requests whose printed count equals the expected count; a missing or "
        "malformed line is not passed; within_quarter_tier counts the misses by at most "
        "max(1, floor(0.005 g)) and within_twentieth_tier the other misses by at most "
        "max(2, floor(0.02 g)) (the two never overlap); near misses earn nothing",
        "families": dict(sorted(families.items())),
        "classes": {c: classes[c] for c in ("short", "medium", "long") if c in classes},
        "cells": cells,
        "formula": FORMULA,
        "formula_version": FORMULA_VERSION,
        "formula_text": FORMULA_TEXT,
        "weighted": metrics["weighted"],
        "reward": metrics["reward"],
    }


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def run_quietly(cmd, seconds, failures, check_exit=False):
    """Run a clean-up command; a failure to run it (or, with check_exit, a nonzero exit) is
    noted, never raised."""
    try:
        done = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=seconds,
            check=False,
        )
    except (subprocess.SubprocessError, OSError) as exc:
        failures.append(f"{cmd[0]} {cmd[-1]}: {exc!r}"[:300])
        return
    if check_exit and done.returncode != 0:
        failures.append(f"{cmd[0]} {cmd[-1]}: exit {done.returncode}"[:300])


CLEANUP_FAILURES = []


def remove_within(paths, deadline):
    """Remove each path with rm until the deadline; return how many were tried. What is left when
    the time is spent stays, and is noted: it only takes room, and each batch's watch counts its
    own writes alone."""
    tried = 0
    for path in paths:
        left = deadline - time.monotonic()
        if left < 1:
            CLEANUP_FAILURES.append(
                f"clean-up time spent; {len(paths) - tried} entries left"
            )
            break
        run_quietly([*RM, path], min(120, left), CLEANUP_FAILURES, check_exit=True)
        tried += 1
    return tried


# ---- the output folder -------------------------------------------------------------------


class Outputs:
    """The output folder, opened once without following a link and made root's alone; every
    name is handled relative to that descriptor, so a link planted under an output name
    redirects nothing."""

    def __init__(self, path):
        os.makedirs(path, exist_ok=True)
        self.fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fchown(self.fd, 0, 0)
            os.fchmod(self.fd, 0o755)
            self.closed = True
        except OSError:
            self.closed = False

    def remove(self, names):
        for name in names:
            try:
                os.unlink(name, dir_fd=self.fd)
            except FileNotFoundError:
                pass
            except OSError as exc:  # a directory planted under the name
                if exc.errno not in (errno.EISDIR, errno.EPERM):
                    raise
                run_quietly([*RM, os.path.join(LOGS, name)], 120, CLEANUP_FAILURES)

    def write(self, name, text):
        """Create name fresh with text, its bytes on the disk before this returns."""
        self.remove((name,))
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        with os.fdopen(os.open(name, flags, 0o644, dir_fd=self.fd), "w") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())

    def publish(self, items):
        """Publish [(name, text)] as one set: every text is first written in full under a
        temporary name (name + PART), and only then is each moved into place, in order, the last
        one last. If anything fails on the way, every name of the set and every temporary name
        is removed before the error goes on, so no name of the set is left without the others."""
        names = [name for name, _ in items]
        parts = [name + PART for name in names]
        try:
            for part, (_name, text) in zip(parts, items):
                self.write(part, text)
            for part, name in zip(parts, names):
                self.remove((name,))
                os.rename(part, name, src_dir_fd=self.fd, dst_dir_fd=self.fd)
        except BaseException:
            for name in names + parts:
                with contextlib.suppress(BaseException):  # the first error is raised
                    self.remove((name,))
            raise


def empty_artifacts():
    """The publish folder arrives with whatever was left in it: empty it and make it root's
    alone before anything of the submission runs."""
    try:
        st = os.lstat(ARTIFACTS)
    except FileNotFoundError:
        return "absent"
    except OSError as exc:
        return f"not readable: {exc!r}"[:200]
    if not stat.S_ISDIR(st.st_mode):
        try:
            os.unlink(ARTIFACTS)
        except OSError as exc:
            return f"not a directory, not removed: {exc!r}"[:200]
        return "not a directory: removed"
    try:
        names = os.listdir(ARTIFACTS)
    except OSError as exc:
        return f"not listable: {exc!r}"[:200]
    remove_within(
        [os.path.join(ARTIFACTS, name) for name in names],
        time.monotonic() + CLEANUP_SECONDS,
    )
    try:
        left = len(os.listdir(ARTIFACTS))
    except OSError as exc:
        return f"{len(names)} entries found; not listable after removal: {exc!r}"[:200]
    done = f"{len(names) - left} of {len(names)} entries removed, {left} left"
    try:
        os.lchown(ARTIFACTS, 0, 0)
        os.chmod(ARTIFACTS, 0o700)
    except OSError as exc:
        return f"{done}; not closed: {exc!r}"[:200]
    return done


def reserve_room():
    """Room on the disk for the outputs, however full the counter leaves it."""
    try:
        os.makedirs(os.path.dirname(ROOM), mode=0o700, exist_ok=True)
        fd = os.open(ROOM, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            os.posix_fallocate(fd, 0, ROOM_BYTES)
        finally:
            os.close(fd)
        return True
    except OSError:
        return False


def give_back_room():
    try:
        os.unlink(ROOM)
    except OSError:
        pass


def protect_self():
    """The kernel's memory killer takes the counter's processes before this program."""
    try:
        with open("/proc/self/oom_score_adj", "w") as f:
            f.write("-1000")
        return True
    except OSError:
        return False


def become_subreaper():
    """Orphaned processes of the counter come back to this program, which reaps them."""
    try:
        return ctypes.CDLL(None, use_errno=True).prctl(36, 1, 0, 0, 0) == 0
    except (OSError, AttributeError):
        return False


def reap():
    while True:
        try:
            pid, _ = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return
        if pid == 0:
            return


# ---- the account the counter runs as -----------------------------------------------------


def account():
    pw = pwd.getpwnam(USER)
    return pw.pw_uid, pw.pw_gid


ENDED = (
    FileNotFoundError,
    ProcessLookupError,
)  # a /proc entry that went away while read


def _status_fields(path):
    """The fields of a /proc status file, or None when the process ended while it was read
    (the entry is gone, or reads empty)."""
    try:
        with open(path, "rb") as f:
            data = f.read(8192)
    except ENDED:
        return None
    if not data:
        return None
    return dict(line.split(b":", 1) for line in data.splitlines() if b":" in line)


def _live_threads(pid):
    """The /proc names of the threads of pid that are not zombies (a thread that ends while it is
    read is passed over)."""
    live = []
    for task in os.listdir(f"/proc/{pid}/task"):
        try:
            with open(f"/proc/{pid}/task/{task}/stat", "rb") as f:
                text = f.read(4096)
        except ENDED:
            continue
        if text and text.rsplit(b")", 1)[1].split()[0] not in (b"Z", b"X"):
            live.append(task)
    return live


def tasks_of(uid, strict=False):
    """Pids of the live processes of uid (real, effective or saved): a process counts while any
    of its threads is not a zombie. A process or thread whose /proc entry goes away while it is
    read has ended. Any other failure to read a process is passed over, or, with strict, raises
    Unreadable, so that a strict list is complete or fails; a failure to list /proc raises
    Unreadable either way."""
    found = []
    try:
        names = os.listdir("/proc")
    except OSError as exc:
        raise Unreadable(f"/proc: {exc!r}"[:200], exc.errno) from exc
    for name in names:
        if not name.isdigit():
            continue
        try:
            fields = _status_fields(f"/proc/{name}/status")
            if fields is None:
                continue
            if uid not in [int(x) for x in fields[b"Uid"].split()[:3]]:
                continue
            if _live_threads(name):
                found.append(int(name))
        except ENDED:
            continue
        except (OSError, ValueError, KeyError, IndexError) as exc:
            if strict:
                raise Unreadable(
                    f"/proc/{name}: {exc!r}"[:200], getattr(exc, "errno", None)
                ) from exc
    return found


def kill_user(uid, gid, seconds=KILL_SECONDS):
    """End every process of the account, from root and with kill(-1) as the account (which
    signals all of its processes at once); return how many are left. Takes at most seconds plus
    one round (a 10 s call and a scan of /proc)."""
    deadline = time.monotonic() + seconds
    while True:
        left = tasks_of(uid)
        if not left or time.monotonic() > deadline:
            reap()
            return len(left)
        for pid in left:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        run_quietly(
            [
                "/usr/bin/setpriv",
                f"--reuid={uid}",
                f"--regid={gid}",
                "--clear-groups",
                "/usr/local/bin/python3",
                "-I",
                "-c",
                "import os, signal; os.kill(-1, signal.SIGKILL)",
            ],
            10,
            CLEANUP_FAILURES,
        )
        reap()
        time.sleep(0.1)


def remove_left_files(uid, deadline):
    """What the account left in the shared temporary places, and its System V objects, removed
    until the deadline."""
    mine = []
    for top in SHARED_DIRS:
        try:
            names = os.listdir(top)
        except OSError:
            continue
        for name in names:
            path = os.path.join(top, name)
            try:
                if os.lstat(path).st_uid == uid:
                    mine.append(path)
            except OSError:
                continue
    removed = remove_within(mine, deadline)
    for kind, flag in (("shm", "-m"), ("sem", "-s"), ("msg", "-q")):
        try:
            with open(f"/proc/sysvipc/{kind}") as f:
                rows = f.read().splitlines()[1:]
        except OSError:
            continue
        for row in rows:
            cols = row.split()
            # key, id, perms, ..., uid at column 7 (shm: 7, sem: 4, msg: 7)
            try:
                owner = int(cols[4] if kind == "sem" else cols[7])
            except (IndexError, ValueError):
                continue
            if owner == uid:
                left = deadline - time.monotonic()
                if left < 1:
                    CLEANUP_FAILURES.append(
                        "clean-up time spent before every IPC object"
                    )
                    return removed
                run_quietly(
                    ["/usr/bin/ipcrm", flag, cols[1]], min(10, left), CLEANUP_FAILURES
                )
                removed += 1
    return removed


# ---- watching a batch --------------------------------------------------------------------


class Unreadable(Exception):
    """A reading of the machine's free disk room, free files, memory or processes failed; `code`
    is the error number where there is one."""

    def __init__(self, what, code=None):
        super().__init__(what)
        self.code = code


# errors of a reading that a submission can cause by exhausting what the machine shares out
EXHAUSTION = frozenset((errno.ENFILE, errno.EMFILE, errno.ENOMEM, errno.EAGAIN))


def bounded(read, seconds=None):
    """read() in a helper thread, waited for at most `seconds`: a reading that hangs raises
    Unreadable (marked hung)."""
    seconds = READ_BOUND if seconds is None else seconds
    box = {}

    def run():
        try:
            box["value"] = read()
        except BaseException as exc:  # noqa: BLE001 - handed to the caller
            box["error"] = exc

    helper = threading.Thread(target=run, daemon=True)
    helper.start()
    helper.join(seconds)
    if helper.is_alive():
        err = Unreadable(f"a reading did not finish within {seconds} s")
        err.hung = True
        raise err
    if "error" in box:
        raise box["error"]
    return box.get("value")


def steady(read, tries=None, pause=None):
    """read(), each try bounded in time, tried up to `tries` times `pause` seconds apart; a
    reading that hangs is not tried again; the last failure is raised."""
    tries = READ_TRIES if tries is None else tries
    pause = READ_PAUSE if pause is None else pause
    for k in range(tries):
        try:
            return bounded(read)
        except Unreadable as exc:
            if k == tries - 1 or getattr(exc, "hung", False):
                raise
            time.sleep(pause)
    return None  # not reached: tries is at least 1


def _cgroup_memory():
    """Anonymous plus shared memory of this machine's cgroup, in bytes, or None where the machine
    keeps no such record; a record that is there but cannot be read raises Unreadable."""
    for path, keys in (
        ("/sys/fs/cgroup/memory.stat", (b"anon", b"shmem")),
        ("/sys/fs/cgroup/memory/memory.stat", (b"total_rss", b"total_shmem")),
    ):
        try:
            with open(path, "rb") as f:
                rows = dict(
                    line.split(None, 1)
                    for line in f.read(65536).splitlines()
                    if b" " in line
                )
            return sum(int(rows.get(k, b"0")) for k in keys)
        except FileNotFoundError:
            continue
        except (OSError, ValueError) as exc:
            raise Unreadable(
                f"{path}: {exc!r}"[:200], getattr(exc, "errno", None)
            ) from exc
    return None


def _process_memory(pid):
    """Resident anonymous plus shared memory of one process, from its status (or, when its main
    thread is a zombie, from a live thread's), or None if it ended while read; raises Unreadable
    when it cannot be read."""
    paths = [f"/proc/{pid}/status"]
    try:
        fields = _status_fields(paths[0])
        if fields is not None and fields.get(b"State", b"").split()[:1] in (
            [b"Z"],
            [b"X"],
        ):
            paths = [f"/proc/{pid}/task/{t}/status" for t in _live_threads(pid)]
            fields = _status_fields(paths[0]) if paths else None
        if fields is None:
            return None
        return sum(int(fields[k].split()[0]) * 1024 for k in (b"RssAnon", b"RssShmem"))
    except ENDED:
        return None
    except (OSError, ValueError, KeyError, IndexError) as exc:
        raise Unreadable(
            f"{paths[0] if paths else pid}: {exc!r}"[:200], getattr(exc, "errno", None)
        ) from exc


def _account_memory(uid):
    """Resident anonymous and shared memory of the account's processes, plus /dev/shm. The list
    of processes is complete or the reading fails (a process that ends while it is read counts no
    more); a process or /dev/shm that cannot be read raises Unreadable."""
    total = 0
    for pid in tasks_of(uid, strict=True):
        total += _process_memory(pid) or 0
    try:
        info = os.statvfs("/dev/shm")
    except OSError as exc:
        raise Unreadable(f"/dev/shm: {exc!r}"[:200], exc.errno) from exc
    return total + (info.f_blocks - info.f_bfree) * info.f_frsize


def _disks():
    try:
        return [os.statvfs(p) for p in (WORK, "/tmp")]
    except OSError as exc:
        raise Unreadable(
            f"the disks of {WORK} and /tmp: {exc!r}"[:200], exc.errno
        ) from exc


def _free_disk():
    """Free disk space of the disks the batch writes to; raises Unreadable."""
    return min(i.f_bavail * i.f_frsize for i in _disks())


def _free_files():
    """Free inodes of the disks the batch writes to, or None where the filesystem keeps no count;
    raises Unreadable."""
    counted = [i.f_favail for i in _disks() if i.f_files > 0]
    return min(counted) if counted else None


def _memory_of(uid, cgroup):
    """The memory reading the watch compares: the cgroup's when it has one (cgroup true) and it
    can be read, else the account's own; (value, "cgroup" or "account"). Raises Unreadable only
    when the account's reading fails too."""
    if cgroup:
        try:
            now = _cgroup_memory()
        except Unreadable:
            now = None
        if now is not None:
            return now, "cgroup"
    return _account_memory(uid), "account"


def short_of_room():
    """Why the machine cannot give a batch its stated room before it starts, or None: free disk
    space of at least DISK_BYTES plus DISK_FLOOR, and (where the disk counts them) free files of
    at least FILES plus FILES_FLOOR, on the disks the batch writes to. A reading that still fails
    after READ_TRIES tries, or hangs, raises Unreadable: the check is never skipped."""
    free, files = steady(_free_disk), steady(_free_files)
    if free < DISK_BYTES + DISK_FLOOR:
        return f"{free} bytes free"
    if files is not None and files < FILES + FILES_FLOOR:
        return f"{files} files free"
    return None


class Watch(threading.Thread):
    """Stop a batch whose processes use too much memory or disk, and keep the evidence: the
    machine's free disk space and files at the start and the least seen, the batch's largest
    memory, disk and file use seen, how many memory readings came from the cgroup and how many
    from the account's own processes, the readings that failed and the longest time between two
    completed turns.

    The starting figures are read when the watch is made, before the batch's counter is started
    (a reading that still fails after READ_TRIES tries, or hangs, raises Unreadable, and the batch
    is not started). While the batch runs, every check is made at every turn: a memory reading of
    the cgroup that fails falls back to the account's own reading, which is complete or fails.
    A reading that fails WATCH_TRIES turns in a row stops the batch, and the watch then waits for
    a complete list of the account's processes to show none left, and reads again. The stop
    counts as the batch's own doing ("unreadable") only when every failure of that run was an
    exhaustion of what the machine shares out (file table, descriptors, memory: errors a
    submission can cause), the processes were seen gone and the reading then works; otherwise
    nothing ties the failure to the submission, and `lost` says why (the run is then not judged).
    A failure of the watch itself also sets `lost`."""

    def __init__(self, uid):
        super().__init__(daemon=True)
        self.pgid = None
        self.uid = uid
        self.reason = None
        self.lost = None
        self.done = threading.Event()
        self.base_memory = steady(_cgroup_memory)
        self.base_disk = steady(_free_disk)
        self.base_files = steady(_free_files)
        self.seen = {
            "disk_free_at_start": self.base_disk,
            "files_free_at_start": self.base_files,
            "least_disk_free": self.base_disk,
            "least_files_free": self.base_files,
            "most_memory": 0,
            "most_disk_used": 0,
            "most_files_made": 0,
            "memory_readings": {"cgroup": 0, "account": 0},
            "failed_readings": 0,
            "failed_reading_errors": [],
            "longest_gap_seconds": 0.0,
        }

    def watch(self, pgid):
        """Start watching the batch's process group (the counter, started after the starting
        figures were read)."""
        self.pgid = pgid
        self.start()

    def _most(self, key, value):
        if value is not None and value > self.seen[key]:
            self.seen[key] = value

    def _least(self, key, value):
        if value is not None and (self.seen[key] is None or value < self.seen[key]):
            self.seen[key] = value

    def over(self):
        """Why the batch must stop, or None: "memory" or "disk" when its own use is over the
        stated limits; "room" when the machine runs short of disk room or files while the batch's
        own use is still within them. Raises Unreadable when a reading fails (a cgroup memory
        reading that fails is replaced by the account's own first)."""
        now, source = _memory_of(self.uid, self.base_memory is not None)
        self.seen["memory_readings"][source] += 1
        used = now - self.base_memory if source == "cgroup" else now
        self._most("most_memory", used)
        if used > MEMORY_BYTES:
            return "memory"
        free = _free_disk()
        self._least("least_disk_free", free)
        used = self.base_disk - free
        self._most("most_disk_used", used)
        if used > DISK_BYTES:  # the batch's own writes, over the stated room
            return "disk"
        if free < DISK_FLOOR and used > DISK_FLOOR // 8:  # the machine nearly full
            return "room"
        files = _free_files()
        self._least("least_files_free", files)
        if files is not None and self.base_files is not None:
            made = self.base_files - files
            self._most("most_files_made", made)
            if made > FILES:  # the batch's own files, over the stated count
                return "disk"
            if files < FILES_FLOOR and made > FILES_FLOOR // 8:
                return "room"
        return None

    def stop(self):
        try:
            os.killpg(self.pgid, signal.SIGKILL)
        except (OSError, TypeError):
            pass
        try:
            left = tasks_of(self.uid)
        except Unreadable:
            left = []
        for pid in left:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass

    def unreadable(self, codes):
        """A reading failed WATCH_TRIES turns in a row while the batch ran (with these error
        numbers): stop the batch, see its processes gone, read again, and say whose doing it
        was."""
        self.stop()
        deadline = time.monotonic() + GONE_SECONDS
        gone = False
        while not gone and time.monotonic() < deadline:
            try:
                gone = not tasks_of(self.uid, strict=True)
            except Unreadable:
                gone = False
            if not gone:
                self.stop()
                time.sleep(0.1)
        if not gone:
            self.lost = (
                f"a reading failed during the batch (errors {sorted(codes, key=str)}), and the "
                f"batch's processes could not be seen gone within {GONE_SECONDS} s"
            )
            return "lost"
        try:
            steady(
                lambda: (
                    _memory_of(self.uid, self.base_memory is not None),
                    self.over(),
                )
            )
        except Unreadable as again:
            self.lost = (
                f"a reading failed during the batch (errors {sorted(codes, key=str)}) and still "
                f"fails with the batch's processes gone ({again})"
            )[:500]
            return "lost"
        if codes and codes <= EXHAUSTION:
            return "unreadable"  # the batch exhausted what the machine shares out
        self.lost = (
            f"a reading failed during the batch (errors {sorted(codes, key=str)}), not by an "
            f"exhaustion the batch could cause, and works again: nothing ties it to the batch"
        )
        return "lost"

    def run(self):
        try:
            self._run()
        except BaseException as exc:  # noqa: BLE001 - the watch itself failed
            self.lost = f"the batch watch failed: {exc!r}"[:300]
            self.reason = "lost"
            with contextlib.suppress(BaseException):
                self.stop()

    def _run(self):
        failed = 0
        codes = set()
        last = time.monotonic()
        while not self.done.wait(0.05):
            try:
                why = self.over()
                failed = 0
                codes = set()
            except Unreadable as exc:
                failed += 1
                codes.add(exc.code)
                self.seen["failed_readings"] += 1
                if len(self.seen["failed_reading_errors"]) < 10:
                    self.seen["failed_reading_errors"].append(str(exc)[:120])
                if failed < WATCH_TRIES:
                    continue
                why = self.unreadable(codes)
            now = time.monotonic()
            self.seen["longest_gap_seconds"] = round(
                max(self.seen["longest_gap_seconds"], now - last), 3
            )
            last = now
            if why:
                self.reason = why
                self.stop()
                return


# ---- staging and running -----------------------------------------------------------------


def stage_counter(manifest, dest):
    """Copy the manifest's files into dest, checking each; returns None, or why there is no counter.
    Directories are made root's and open here; their own permission bits are put back by
    settle_dirs once everything is copied and given to the account that runs the counter."""
    if os.path.lexists(dest):
        shutil.rmtree(dest)
    os.makedirs(dest, mode=0o755)
    for d, _mode in manifest["dirs"]:
        os.makedirs(os.path.join(dest, d), mode=0o755, exist_ok=True)
    for rel, mode, size, digest in manifest["files"]:
        src = os.path.join(TREE, rel)
        if (
            os.path.islink(src)
            or not os.path.isfile(src)
            or os.path.getsize(src) != size
            or sha256(src) != digest
        ):
            raise Lost(f"{rel} did not arrive as listed")
        out = os.path.join(dest, rel)
        os.makedirs(os.path.dirname(out), mode=0o755, exist_ok=True)
        shutil.copyfile(src, out)
        os.chmod(out, mode & 0o755)
    try:  # what arrived stays out of the counter's reach; it runs from the copy
        os.chmod(TREE, 0o700)
    except OSError:
        pass
    prog = os.path.join(dest, "tokcount")
    if not os.path.isfile(prog):
        return "no /app/counter/tokcount"
    return None


def settle_dirs(manifest, dest):
    """Give every directory of the copy, and the copy's top, the permission bits the manifest
    recorded for it on the working machine (masked to 0755), deepest first."""
    for d, mode in sorted(
        manifest["dirs"], key=lambda e: e[0].count("/"), reverse=True
    ):
        os.chmod(os.path.join(dest, d), mode & 0o755)
    os.chmod(dest, manifest["root_mode"] & 0o755)


def manifest_problem(manifest):
    """None when the manifest has the shape the collect step writes, else what is wrong."""
    if (
        not isinstance(manifest, dict)
        or not isinstance(manifest.get("files"), list)
        or not isinstance(manifest.get("dirs"), list)
    ):
        return "is missing or unreadable"
    for entry in manifest["dirs"]:
        if not (
            isinstance(entry, list)
            and len(entry) == 2
            and isinstance(entry[0], str)
            and isinstance(entry[1], int)
        ):
            return "lists a directory without its permission bits"
    if not manifest.get("refused") and not isinstance(manifest.get("root_mode"), int):
        return "does not give the permission bits of /app/counter"
    return None


def left_behind(uid, tmp):
    """What of the account is still on the disk after a batch's clean-up: its temporary
    directory, and its entries at the top of the shared temporary places."""
    n = 1 if os.path.lexists(tmp) else 0
    for top in SHARED_DIRS:
        try:
            names = os.listdir(top)
        except OSError:
            continue
        for name in names:
            try:
                if os.lstat(os.path.join(top, name)).st_uid == uid:
                    n += 1
            except OSError:
                continue
    return n


def run_batch(k, requests, uid, gid):
    base = os.path.join(WORK, "run", f"{k:02d}")
    os.makedirs(base, mode=0o711)
    tmp = os.path.join(base, "tmp")
    os.makedirs(tmp, mode=0o700)
    os.chown(tmp, uid, gid)
    src = os.path.join(base, "in.jsonl")
    with open(src, "w", encoding="utf-8") as f:
        f.writelines(json.dumps(req, ensure_ascii=False) + "\n" for req in requests)
    os.chmod(src, 0o644)
    out_path = os.path.join(base, "out")
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": tmp,
        "TMPDIR": tmp,
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
    }
    cmd = [
        "/bin/sh",
        "-c",
        'echo 1000 > /proc/self/oom_score_adj 2>/dev/null; exec "$@"',
        "sh",
        "/usr/bin/prlimit",
        f"--data={DATA_BYTES}",
        f"--fsize={FILE_BYTES}",
        "--core=0",
        f"--nproc={PROCESSES}",
        "--",
        "/usr/bin/setpriv",
        f"--reuid={uid}",
        f"--regid={gid}",
        "--clear-groups",
        "--inh-caps=-all",
        "--no-new-privs",
        os.path.join(WORK, "counter", "tokcount"),
    ]
    try:  # the starting figures, read before the counter is started
        watch = Watch(uid)
    except Unreadable as exc:
        raise Lost(
            f"the checking machine's free room or memory could not be read before batch {k}: "
            f"{exc}"[:500]
        ) from exc
    started = time.time()
    with open(src, "rb") as fin, open(out_path, "wb") as fout:
        proc = subprocess.Popen(
            cmd,
            stdin=fin,
            stdout=fout,
            stderr=subprocess.DEVNULL,
            env=env,
            cwd=os.path.join(WORK, "counter"),
            start_new_session=True,
        )
        watch.watch(proc.pid)
        try:
            status = proc.wait(timeout=WALL_SECONDS)
        except subprocess.TimeoutExpired:
            status = "timeout"
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                proc.wait(timeout=REAP_SECONDS)
            except subprocess.TimeoutExpired:
                status = "timeout; not reaped"
        seconds = round(time.time() - started, 2)
        watch.done.set()
        watch.join(WATCH_JOIN_SECONDS)
    left = kill_user(uid, gid)
    if watch.is_alive():
        raise Lost(
            f"batch {k}: its watch did not finish within {WATCH_JOIN_SECONDS} s of the batch's "
            f"end (a reading hung), so the batch was not fully watched"
        )
    if watch.lost:
        raise Lost(f"batch {k}: {watch.lost}"[:500])
    try:
        got = read_counts(out_path, len(requests))
    except OSError as exc:
        raise Lost(f"the output of batch {k} could not be read: {exc!r}"[:300]) from exc
    deadline = time.monotonic() + CLEANUP_SECONDS
    remove_within([tmp], deadline)
    removed = remove_left_files(uid, deadline)
    return got, {
        "batch": k,
        "status": watch.reason or status,
        "seconds": seconds,
        "left_after_kill": left,
        "shared_files_removed": removed,
        "left_behind": left_behind(uid, tmp),
        **watch.seen,
    }


def read_json(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def seal_problem(seal):
    """None when a seal record is complete and closed, else what is wrong with it."""
    if not isinstance(seal, dict) or not isinstance(seal.get("routes"), dict):
        return "is missing or unreadable"
    if seal.get("pid_found") is not True:
        return "does not show the service's process"
    routes = seal["routes"]
    if set(routes) != set(SEAL_FILE_ROUTES) | set(SEAL_PROCESS_ROUTES):
        return "does not list the expected routes"
    if seal.get("open") != [] or any(routes[k] != "closed" for k in SEAL_FILE_ROUTES):
        return "shows a route that was not refused"
    if any(routes[k] not in ("closed", "absent") for k in SEAL_PROCESS_ROUTES):
        return "shows a route that was not refused"
    return None


def vendor_problem(entries):
    """None when the count service's files were the vendor's alone at the end of the work."""
    if not isinstance(entries, list) or not entries:
        return "were not recorded"
    for entry in entries:
        try:
            rel, user, group, mode, kind = entry
        except (TypeError, ValueError):
            return "were not recorded in full"
        if user != "vendor" or group != "vendor":
            return f"include {rel} owned by {user}:{group}"
        if (kind, mode) not in (("dir", 0o700), ("file", 0o600)):
            return (
                f"include {rel} as {kind} {mode:o}"
                if isinstance(mode, int)
                else "are odd"
            )
    return None


def judge(notes):
    manifest = read_json(MANIFEST)
    problem = manifest_problem(manifest)
    if problem:
        raise Lost(f"the manifest of /app/counter {problem}")
    if manifest.get("fault"):
        raise Lost(f"the collect step failed on its own: {manifest['fault']}"[:500])
    owners = manifest.get("owners")
    if not isinstance(owners, dict) or set(owners) - {WORK_USER}:
        raise Lost(f"/app/counter held entries of other accounts: {owners}"[:500])
    seal = read_json(SEAL)
    problem = seal_problem(seal)
    if problem:
        raise Lost(f"the set-up record of the count service's seal {problem}")
    seal_end = None
    if not manifest.get("refused"):
        seal_end = read_json(SEAL_END)
        problem = seal_problem(seal_end)
        if problem:
            raise Lost(f"the end-of-work record of the count service's seal {problem}")
        problem = vendor_problem(manifest.get("vendor_files"))
        if problem:
            raise Lost(
                f"at the end of the work the count service's files {problem}"[:500]
            )
    with open(os.path.join(TESTS, "private", "requests.jsonl"), encoding="utf-8") as f:
        rows = [json.loads(line) for line in f]
    uid, gid = account()
    printed = {}
    runs = []
    why = manifest.get("refused") or stage_counter(
        manifest, os.path.join(WORK, "counter")
    )
    if why is None:
        os.chmod(WORK, 0o711)
        for root, _dirs, files in os.walk(os.path.join(WORK, "counter")):
            os.chown(root, uid, gid)
            for name in files:
                os.chown(os.path.join(root, name), uid, gid)
        settle_dirs(manifest, os.path.join(WORK, "counter"))
        if os.path.lexists(os.path.join(WORK, "run")):
            shutil.rmtree(os.path.join(WORK, "run"))
        os.makedirs(os.path.join(WORK, "run"), mode=0o711)
        for k in range(0, len(rows), BATCH):
            chunk = rows[k : k + BATCH]
            if time.monotonic() - STARTED + BATCH_BOUND > JUDGE_SECONDS:
                kill_user(uid, gid)
                raise Lost(
                    f"batch {k // BATCH} could not be run in time: the checking machine is "
                    f"slower than its bound ({round(time.monotonic() - STARTED)} s spent)"
                )
            leftovers = any(r.get("left_behind") for r in runs)
            try:
                short = short_of_room()
            except Unreadable as exc:
                kill_user(uid, gid)
                raise Lost(
                    f"the free room of the checking machine could not be read before batch "
                    f"{k // BATCH}: {exc}"[:500]
                ) from exc
            if short and not leftovers:
                kill_user(uid, gid)
                raise Lost(
                    f"the checking machine cannot give batch {k // BATCH} its stated room "
                    f"({short}), and nothing of earlier batches was left behind"
                )
            got, info = run_batch(k // BATCH, [r["request"] for r in chunk], uid, gid)
            info["short_of_room_at_start"] = short
            if info["status"] == "room":
                if not leftovers:
                    raise Lost(
                        f"the checking machine ran short of disk room or files during batch "
                        f"{k // BATCH}, the batch within its stated limits and nothing of "
                        f"earlier batches left behind"
                    )
                info["status"] = "disk"  # earlier batches' leftovers filled the disk
            runs.append(info)
            for r, p in zip(chunk, got):
                printed[r["id"]] = p
    notes["left_at_end"] = kill_user(uid, gid)
    notes["shared_files_removed_at_end"] = remove_left_files(
        uid, time.monotonic() + CLEANUP_SECONDS
    )
    gold = {}
    with open(os.path.join(TESTS, "private", "gold.jsonl")) as f:
        for line in f:
            g = json.loads(line)
            gold[g["id"]] = g["gold"]
    reward, metrics = aggregate(rows, printed, gold)
    metrics.update(
        batches=runs,
        no_counter=why,
        manifest_changes=manifest.get("changes", [])[:50],
        collect_seconds=manifest.get("seconds"),
        counter_owners=owners,
        counter_foreign_links=manifest.get("foreign_links"),
        units_spent=manifest.get("units_spent"),
        units_by_hour=manifest.get("units_by_hour"),
        seal=seal,
        seal_end=seal_end,
        cleanup_failures=CLEANUP_FAILURES[:20],
        **notes,
    )
    return reward, metrics


def main():
    notes = {
        "protected_from_oom": protect_self(),
        "subreaper": become_subreaper(),
        "room_reserved": reserve_room(),
    }
    outputs = Outputs(LOGS)
    notes["output_folder_closed"] = outputs.closed
    outputs.remove(OUTPUTS + tuple(name + PART for name in OUTPUTS))
    try:
        notes["artifacts"] = empty_artifacts()
        reward, metrics = judge(notes)
    except Lost as exc:
        give_back_room()
        print(f"cannot judge this run: {exc}", file=sys.stderr)
        outputs.publish(
            [("metrics.json", json.dumps(dict(notes, unjudged=str(exc)), indent=1))]
        )
        return 3
    give_back_room()
    # One set: metrics.json, the raw score beside the reward (and only beside one), and the
    # reward last; a failure on the way leaves none of the three.
    try:
        outputs.publish(
            [
                ("metrics.json", json.dumps(metrics, indent=1)),
                ("score_raw.json", json.dumps(raw_score(metrics), indent=1)),
                ("reward.txt", f"{reward:.6f}\n"),
            ]
        )
    except OSError as exc:
        print(f"the outputs could not be written: {exc!r}", file=sys.stderr)
        return 1
    try:
        print(
            json.dumps(
                {
                    "reward": metrics["reward"],
                    "kinds": metrics["kinds"],
                    "no_counter": metrics["no_counter"],
                }
            )
        )
    except OSError:
        pass  # the outputs are published; a closed stdout changes nothing
    return 0


if __name__ == "__main__":
    sys.exit(main())
