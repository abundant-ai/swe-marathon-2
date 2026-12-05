"""Run the submitted counter on the request sample and write its credit.

The counter's files are copied from /app/counter to /work/counter as listed in the manifest the
collect step wrote (each file's size and SHA-256 checked). The copy stays root's: every file and
directory gets the read and execute permission its owner had on the working machine, for every
account, and no write permission, so nothing the counter was given can be changed, removed or
added to while it runs. Then `/work/counter/tokcount` runs as the account `cand`, without
network, on the requests in batches of 250. Each batch is a fresh process group with its own
temporary directory ($TMPDIR, made fresh for it) as its working directory (not the counter's),
started by its absolute path. `cand` can write in that directory and in /dev/shm only: the other
shared temporary places are closed to it before the first batch (and are still looked through
for anything of `cand`'s; a place that cannot be shown closed to it, or absent from a folder it
cannot write in, leaves the run unjudged), and nothing else on the disk is writable by it. A
batch lasts until its first process and every process of `cand` have ended; it is stopped when
it is still running 240 s after `tokcount` itself started, when its memory passes 3 GiB, or when
its disk use passes 2 GiB or 100,000 files and directories; a batch that hangs, crashes or is
stopped loses only the lines it had not printed.

What a batch uses is measured from its own processes and files only, never from the machine's
totals, so nothing this program or anything else on the machine does is charged to it:
- memory: the resident memory (VmRSS) of every live process of `cand`, process by process, added
  up, plus the space of every entry of `cand`'s under /dev/shm (each file counted once); a
  process's account and its memory are read from one status record of that very process, every
  record of it through one descriptor of its /proc directory (which the kernel ties to that
  process, so a number given to a new process is never confused with it) and pinned to its start
  time;
- disk: every name under its $TMPDIR, every entry of `cand`'s in the other shared temporary
  places and its output file (each name counted once toward the 100,000, each file's space
  once).
The launch chain (a shell, prlimit, setpriv and a last stage already running as `cand`) holds a
pipe whose write end its last stage marks close-on-exec; it writes its own monotonic clock
reading on it and becomes `tokcount`: the pipe reaches its end when the kernel starts `tokcount`
(the exec boundary), so `tokcount` started between that reading and the moment this program sees
the end, and its 240 s are up between those two moments plus 240 s (`early` and `late`). The
batch is never stopped for time before `late`, so no time this program or the launch chain takes
is charged to the counter, and nothing is read as printed in time unless it was read by `early`
(see below). A chain that ends before its last stage, whose report is not its last stage's or
gives a time outside the launch, or whose end is not seen within LAUNCH_SECONDS (checked again
once the end has been read), leaves the run unjudged; a `tokcount` that cannot be started for a
reason of the submitted files (the file, or the interpreter it names, missing, not executable, not
a program, or a path that cannot be followed) is the submission's failure, scored, while an exec
that fails for a reason of the machine (input/output, memory, descriptors, processes, or /bin/sh
itself, used for a file without #!) leaves the run unjudged.

Before each batch the disk of /work must have room for the batch's stated limits (2 GiB and
100,000 files) and a floor besides; the watch's first figures are read before the batch's
counter is started. No check is skipped for a failed reading, and no reading may hang: a reading
is bounded in time and tried again a few times; one that still fails or hangs before the batch
leaves the run unjudged; one that keeps failing (or hangs) while the batch runs stops the batch
and leaves the run unjudged, since nothing measured shows whose doing the failure was; so does a
batch that ends while a reading is failing, and a watch that fails or does not finish in time.
A process status with a malformed resident memory, or with memory lines but no VmRSS, is a failed
reading, never a zero (one without any memory lines belongs to a process that has no address
space left, as on its way out, and holds none, unless a live thread of it, of the same process
and account, shows its memory); so are records of one process that disagree with one another
(its threads cannot be seen while its status is there, or its start time changed). A batch times
out only when its first process, or a process of `cand` that a complete list begun at or after
the 240 s shows, is still running; a list of `cand`'s processes that keeps failing or hangs
leaves the run unjudged instead. Its output is read within a bound of its own, and only what is
proven printed by its stop counts: whole when every process of the batch is known to have ended
by `early`; as far as its length when the watch stopped it for its use, when that length was read
by `early`; otherwise (its end or its stop came when the 240 s may have been up) as far as the
latest length read by `early` (readings of the length are taken 5 ms apart around the 240 s), and
that reading stands only if the reading of all the batch may have printed by its 240 s (whole
when it ended by itself, else to the first length read at or after `late`, or the watch's)
gives the same counts; when they differ, whether those lines came in time is not known and the
run is unjudged. A line a length cuts has no count. After
each batch every process of `cand` is ended, which a complete list must show (a list that cannot
be completed, or a process that cannot be ended, leaves the run unjudged), and what it left in
the shared temporary places is removed, within a clean-up budget of its own. The expected counts
are read only after every batch has ended.

Time: a batch takes at most BATCH_BOUND seconds on a sound machine, worked out from the bounds
of every step and every reading tried again (the readings before it, the launch, 240 s of
running, the lists of `cand`'s processes at the wall, the kill and the reaping, the wait for the
watch and for the readings around the wall, ending every process of `cand`, reading the output,
the clean-up and the count of what was left), so the ten batches and the staging before them stay inside JUDGE_SECONDS, which leaves
room for the final clean-up and the outputs inside the checking step's own limit. The staging,
the output reads and the clean-ups are each held to their own bound. A batch that could not
finish by JUDGE_SECONDS is not started: the machine is slower than that bound, which is not the
submission's doing, and the run is left unjudged.

Credit per request (g expected, p printed): 1 if p == g, otherwise 0, as for a missing or malformed
line; a near miss earns nothing (how near it came is recorded: within max(1, floor(0.005 g)), or
within max(2, floor(0.02 g))). A kind's credit weights its short, medium and long cells' exact
rates 0.15, 0.30 and 0.55 (sessions: medium 0.35, long 0.65); the weighted sum over kinds is W,
and the result is max(0, W - 0.035) / 0.965, worked out exactly in rationals and written with
every digit, so that any W above the floor gives a reward above 0.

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
the request sample or its expected counts are not the pinned release's bytes (SAMPLE_SHA256, the
order of the requests included), the request sample is not the declared one (CELL_COUNTS, each id
once) or the expected counts are not for exactly its requests, the manifest is missing, the collect step failed on its own (as opposed to refusing a tree over
its stated limits), a listed file did not arrive intact, the tree held entries of an account
other than `dev`, the count service's files were no longer the vendor's alone at the end, or a
record of the service's seal (taken at set-up, and again at the end of the work) is missing,
incomplete or shows a route that was not refused, the staging did not end within its bound, a
batch could not be run in time, the shared temporary places could not be shown closed, the
launch chain did not reach the counter (or the exec failed for a reason of the machine), a
batch's output could not be read (or its reading did not end) or held lines whose time against
its 240 s is not known, the machine's free room or the batch's use could
not be read (or a reading hung) before a batch, a reading failed or hung during a batch, the
account's processes could not be listed to see a batch end or could not all be ended after it,
the batch watch failed or did not finish, a clean-up or the count of what it left did not end
within its bound, or the machine could not give a batch its stated room before it started, or
ran short of disk room or files while a batch was within its stated limits, and nothing of
earlier batches was left behind. Any other failure of this program, a failure to write the
outputs included, exits 1 without a reward file.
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
import select
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time
from fractions import Fraction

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
READ_TRIES = 5  # a reading of free room, memory or the batch's files is tried this often before it counts
READ_PAUSE = 0.5  # seconds between two tries
READ_BOUND = (
    2  # seconds one reading may take before it counts as hung (not tried again)
)
WALK_BOUND = (
    10  # seconds one look through the batch's files may take (it stops past the limits)
)
WATCH_TRIES = (
    5  # turns of the watch (0.05 s apart) in a row with a failed reading stop a batch
)
# one turn of the watch at its worst: the memory reading, the free-room reading and the walk
TURN_BOUND = 2 * READ_BOUND + WALK_BOUND
WATCH_JOIN_SECONDS = (
    TURN_BOUND + 6  # what a batch waits for its watch to finish after the batch ends
)
LAUNCH_SECONDS = 30  # the launch chain must reach `tokcount` itself within this
# one reading tried in full, at its worst: READ_TRIES tries, each failing just inside its bound
# READ_BOUND, READ_PAUSE apart (a hung try is not tried again, so it ends sooner)
STEADY_SECONDS = READ_TRIES * READ_BOUND + (READ_TRIES - 1) * READ_PAUSE
WALK_STEADY_SECONDS = READ_TRIES * WALK_BOUND + (READ_TRIES - 1) * READ_PAUSE
# kill_user at its worst: KILL_SECONDS, then one more round begun just before they are up (a
# complete list and, when it fails, a plain one, the 10 s kill call, a pause) and the two
# bounded lists that end it
KILL_BOUND = KILL_SECONDS + 4 * READ_BOUND + 10 + 1
# the clean-up's last call may begin just before its deadline and take up to 10 s
CLEANUP_BOUND = CLEANUP_SECONDS + 10
# reading a batch's output, both readings of it (each at most the stated output budget)
OUTPUT_READ_SECONDS = 15
# the readings of the output's length around a batch's 240 s: they begin EDGE_LEAD seconds before
# the earliest moment the 240 s can be up and are taken EDGE_STEP apart until one is taken after
# the latest; once the batch has ended they are waited for at most EDGE_JOIN_SECONDS
EDGE_LEAD = 0.5
EDGE_STEP = 0.005
EDGE_JOIN_SECONDS = READ_BOUND + 1
LEFT_SECONDS = 10  # counting what the account left after the clean-up
BATCH_BOUND = (
    STEADY_SECONDS  # before the batch: the room check
    # the watch's first figures: memory, free room, the look through the batch's files
    + 2 * STEADY_SECONDS
    + WALK_STEADY_SECONDS
    + LAUNCH_SECONDS
    + WALL_SECONDS
    # the account's processes listed at the wall: one list begun just before it, one after
    + 2 * STEADY_SECONDS
    + 1
    + READ_BOUND  # the kill at the wall: one bounded list ...
    + REAP_SECONDS  # ... and the first process reaped
    + WATCH_JOIN_SECONDS
    + EDGE_JOIN_SECONDS
    + KILL_BOUND
    + OUTPUT_READ_SECONDS
    + CLEANUP_BOUND
    + LEFT_SECONDS
)
STAGING_SECONDS = (
    300  # copying and hashing 300 MB and setting the modes, on a sound machine
)
FINAL_SECONDS = (
    KILL_BOUND + CLEANUP_BOUND + 60
)  # the last clean-up, the expected counts and the outputs
JUDGE_SECONDS = (
    7200  # every batch must be able to end by then; the step's limit is 7800 s
)
LINE_CAP = 4096
COUNT_TEXT = 64
SHM = "/dev/shm"  # writable by `cand`; what it holds there counts as memory
# shared temporary places closed to `cand` before the first batch, and still looked through for
# anything of its own (which counts as disk)
CLOSED_PLACES = ("/tmp", "/var/tmp", "/run/lock")
SHARED_DIRS = CLOSED_PLACES + (SHM,)
OUTPUTS = ("reward.txt", "reward.json", "metrics.json", "score_raw.json")
PART = ".part"  # an output is written under its name + PART, then moved into place
RM = ("/bin/rm", "-rf", "--one-file-system", "--")
BLANK = b" \t\n\r"  # what a line after the last count may hold: spaces, tabs, CR
PAD = b" \t"  # what may stand around a count; a CR only right before its LF
OUTPUT_BYTES = 1_000_000_000  # the stated output budget of one run
READ_BLOCK = 1 << 20  # a batch's output is read in blocks of this size

KIND_WEIGHTS = {"P": 8, "M": 24, "K": 22, "N": 16, "U": 12, "S": 18}
# the declared sample: requests per kind and length class (2,500 in all, ten batches of 250)
CELL_COUNTS = {
    **{
        (f, c): n
        for f, n in (("P", 100), ("M", 240), ("K", 160), ("N", 120), ("U", 120))
        for c in ("short", "medium", "long")
    },
    ("S", "medium"): 120,
    ("S", "long"): 160,
}
# The release of the request sample this program judges, pinned with its order: the SHA-256 of
# the requests file (the batches are its rows in order, 250 at a time) and of the expected counts.
# Any other bytes, the same requests in another order included, leave the run unjudged.
SAMPLE_RELEASE = "2026-12-05"
SAMPLE_SHA256 = {
    "requests.jsonl": "2b3066f43c52a079a00c124ff1738179a308dc0aab2af3c26a1c26b4c65d91e4",
    "gold.jsonl": "eefde22cfc62bb19e833be30a7bcfbdfd9a0a1ca9b3ed3709fb697ec4dab356a",
}
CLASS_WEIGHTS = {"short": 0.15, "medium": 0.30, "long": 0.55}
SESSION_CLASS_WEIGHTS = {"medium": 0.35, "long": 0.65}
# the reward starts above W = FLOOR
FLOOR = 0.035
FORMULA = f"exact-cellweighted-floor{FLOOR:g}"
FORMULA_VERSION = "v3"
FORMULA_TEXT = (
    "credit per request: 1 if the printed count equals the expected count, else 0 (near misses "
    "earn nothing; their counts are recorded); kind credit = 0.15 short + 0.30 medium + 0.55 "
    "long cell exact rates (sessions 0.35 medium + 0.65 long); W = sum of kind weight / 100 x "
    "kind credit with weights P 8, M 24, K 22, N 16, U 12, S 18; "
    f"reward = max(0, W - {FLOOR:g}) / {1 - FLOOR:g}"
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
    """How close a count that is not exact came, recorded only (it earns nothing): "quarter"
    within max(1, floor(0.005 g)), "twentieth" within max(2, floor(0.02 g)), else None."""
    if p is None or p == g:
        return None
    d = abs(p - g)
    if d <= max(1, g * 5 // 1000):
        return "quarter"
    if d <= max(2, g * 2 // 100):
        return "twentieth"
    return None


def read_counts(path, n, limit=None):
    """The first n lines of a batch's output as integers, or None where a line is missing or bad.

    With `limit` (a batch stopped at its wall or by the watch), only the first `limit` bytes are
    read, the output as it stood when the batch was stopped, and a last line they leave without
    its line end has no count: what the batch printed after it was stopped is not taken.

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
            want = READ_BLOCK if limit is None else min(READ_BLOCK, limit - size)
            block = f.read(want) if want > 0 else b""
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
    if len(out) < n and limit is None:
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
    # W and the reward are worked out exactly, in rationals, so the floor is met or passed
    # exactly as stated and any reward above it stays above 0 when written out
    kinds = {}
    for fam in KIND_WEIGHTS:
        cw = SESSION_CLASS_WEIGHTS if fam == "S" else CLASS_WEIGHTS
        kinds[fam] = sum(
            Fraction(str(v))
            * Fraction(
                sum(1 for x in cells[(fam, c)] if x == 1.0), len(cells[(fam, c)])
            )
            for c, v in cw.items()
        )
    exact_w = sum(Fraction(KIND_WEIGHTS[f], 100) * kinds[f] for f in KIND_WEIGHTS)
    floor = Fraction(str(FLOOR))
    reward = float(max(Fraction(0), exact_w - floor) / (1 - floor))
    weighted = float(exact_w)
    exact = sum(
        1
        for r in rows
        if printed.get(r["id"]) is not None and printed[r["id"]] == gold[r["id"]]
    )
    metrics = {
        "reward": reward,
        "weighted": weighted,
        "exact_requests": exact,
        "requests": len(rows),
        "kinds": {f: round(float(v), 6) for f, v in kinds.items()},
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


SUBREAPER = False  # set once this program is the subreaper of every process it starts


def become_subreaper():
    """Orphaned processes of the counter come back to this program, which reaps them."""
    global SUBREAPER
    try:
        SUBREAPER = ctypes.CDLL(None, use_errno=True).prctl(36, 1, 0, 0, 0) == 0
    except (OSError, AttributeError):
        SUBREAPER = False
    return SUBREAPER


def no_children():
    """Whether this program has no child left, ended or not. Once a batch's first process has
    ended, every process of the batch still running descends from a child of this program (the
    subreaper takes in every orphan), so no child left means every process of the batch has
    ended: the moment of that call is when the batch is known to have ended, whatever a list of
    the account's processes would take."""
    while True:
        try:
            pid, _ = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return True
        if pid == 0:
            return False
        # a child that had ended is reaped now; look again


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

STATUS_BYTES = 1 << 16  # a /proc record is a few kB; one that fills this is not whole
VM_RSS = re.compile(rb"\s*([0-9]{1,15}) kB")
# the memory lines of a process status (VmPeak, VmSize, VmRSS, RssAnon, ...): the kernel writes
# all of them, or none when the process has no address space left
MEMORY_LINES = (b"Vm", b"Rss")
# looks at a process's threads before a reading of them that keeps changing is unknown
THREAD_LOOKS = 3


class Unsure(Exception):
    """The records of one process disagree with one another, so what it is cannot be told from
    them: such a reading is never taken as an ended process, an empty list or a zero."""


def _proc_dir(name):
    """A descriptor of /proc/<name>, or None when that process has ended. Every record of the
    process is read through it: the kernel ties it to that very process, so once the process has
    ended a read through it fails, even if its number has been given to a new process."""
    try:
        return os.open(f"/proc/{name}", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    except ENDED:
        return None


def _proc_read(dir_fd, rel):
    """The record `rel` (status, stat, task/<tid>/stat, ...) of the process of dir_fd, read whole
    in one read, or None when it went away while read (the process, or the thread, ended). A
    record that reads empty is opened again: gone then, it ended; there still, the reading is
    Unsure. A record cut short (no line end, or as long as STATUS_BYTES) is Unsure."""
    for again in (False, True):
        try:
            fd = os.open(rel, os.O_RDONLY | os.O_CLOEXEC, dir_fd=dir_fd)
        except ENDED:
            return None
        try:
            data = os.read(fd, STATUS_BYTES)
        except ENDED:
            return None
        finally:
            os.close(fd)
        if data:
            if len(data) >= STATUS_BYTES or not data.endswith(b"\n"):
                raise Unsure(f"{rel}: an incomplete record ({len(data)} bytes)")
            return data
        if again:
            raise Unsure(f"{rel}: reads empty while it is there")
    return None  # not reached


def _proc_list(dir_fd, rel):
    """The names in the directory `rel` of the process of dir_fd (an error when it is gone)."""
    fd = os.open(rel, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC, dir_fd=dir_fd)
    try:
        return os.listdir(fd)
    finally:
        os.close(fd)


def _fields(data, where, pid, tgid):
    """The fields of a status record, which must be the one of thread pid of process tgid."""
    fields = dict(line.split(b":", 1) for line in data.splitlines() if b":" in line)
    if (
        fields.get(b"Pid", b"").strip() != pid.encode()
        or fields.get(b"Tgid", b"").strip() != tgid.encode()
    ):
        raise Unsure(f"{where}: the record of another process")
    return fields


def _uids(fields, where):
    """The real, effective and saved user ids of a status record."""
    try:
        ids = [int(x) for x in fields[b"Uid"].split()[:3]]
    except (KeyError, ValueError) as exc:
        raise Unsure(f"{where}: no well-formed Uid") from exc
    if len(ids) != 3:
        raise Unsure(f"{where}: no well-formed Uid")
    return ids


def _stat_of(data):
    """(state, start time in clock ticks since boot) from a stat record."""
    after = data.rsplit(b")", 1)[1].split()
    return after[0], int(after[19])


def _live_threads(dir_fd, name):
    """The names of the threads of the process of dir_fd that are not zombies, or None when the
    process has ended. A thread seen to end while it is read is passed over. When the thread
    directory is gone or shows no thread, or every thread it shows ends while read, the process is
    looked at again: its status gone, it has ended; after THREAD_LOOKS looks that keep showing
    that, the reading is Unsure (never an empty list)."""
    for _look in range(THREAD_LOOKS):
        try:
            tasks = _proc_list(dir_fd, "task")
        except ENDED:
            tasks = []
        live, gone = [], 0
        for task in tasks:
            text = _proc_read(dir_fd, f"task/{task}/stat")
            if text is None:
                gone += 1
            elif _stat_of(text)[0] not in (b"Z", b"X"):
                live.append(task)
        if live or (tasks and not gone):
            return live  # every thread shown was read: live ones, or none (all zombies)
        if _proc_read(dir_fd, "status") is None:
            return None
    raise Unsure(f"/proc/{name}: its threads cannot be seen while its status is there")


def _rss(fields, where):
    got = VM_RSS.fullmatch(fields[b"VmRSS"].rstrip())
    if not got:
        raise Unsure(f"{where}: VmRSS {fields[b'VmRSS'][:40]!r}")
    return int(got.group(1)) << 10


def _resident(dir_fd, name, uid, fields, live):
    """The resident memory (VmRSS) in bytes of the process of dir_fd, whose status is `fields`
    and whose live threads are `live`. The kernel writes a status's memory lines only while the
    process has an address space: a status without any (a zombie leader, or a process on its way
    out that has given its memory back) is read through a live thread's own status, which must
    show the same process and account; when no live thread has memory lines either, it holds
    none. A malformed VmRSS, or memory lines without VmRSS, is Unsure, never a zero."""
    where = f"/proc/{name}"
    for task in [None, *live]:
        if task is not None:
            where = f"/proc/{name}/task/{task}"
            data = _proc_read(dir_fd, f"task/{task}/status")
            if data is None:
                continue  # that thread ended while read
            fields = _fields(data, where, task, name)
            if uid not in _uids(fields, where):
                raise Unsure(f"{where}: a thread of another account")
        if b"VmRSS" in fields:
            return _rss(fields, where)
        if any(key.startswith(MEMORY_LINES) for key in fields):
            raise Unsure(f"{where}: memory lines without VmRSS")
    return 0  # no thread has an address space any more: it holds no memory


def _process(name, uid, memory=False):
    """What the process /proc/<name> is, every record read through one descriptor of its /proc
    directory (_proc_dir) and pinned to its start time, read before and after the others: None
    when it has ended or none of its real, effective and saved user ids is uid; otherwise (live,
    resident): live when any of its threads is not a zombie, resident its resident memory in
    bytes when live and `memory` is asked (else 0). The account and the memory come from the
    same status record. Raises Unsure when its records disagree (see _proc_read, _live_threads,
    _resident; a start time that changed), and OSError on any other failure."""
    dir_fd = _proc_dir(name)
    if dir_fd is None:
        return None
    try:
        where = f"/proc/{name}"
        first = _proc_read(dir_fd, "stat")
        if first is None:
            return None
        born = _stat_of(first)[1]
        status = _proc_read(dir_fd, "status")
        if status is None:
            return None
        fields = _fields(status, where, name, name)
        if uid not in _uids(fields, where):
            return None
        live = _live_threads(dir_fd, name)
        if live is None:
            return None
        resident = _resident(dir_fd, name, uid, fields, live) if live and memory else 0
        last = _proc_read(dir_fd, "stat")
        if last is None:
            return None  # it ended while it was read: it holds nothing now
        if _stat_of(last)[1] != born:
            raise Unsure(f"{where}: its start time changed while it was read")
        return bool(live), resident
    finally:
        os.close(dir_fd)


def _census(uid, strict, memory=False):
    """{pid: resident bytes (0 unless `memory`)} of the live processes of uid (real, effective or
    saved), each read by _process. A process that cannot be read (Unsure, or any other failure)
    is passed over, or, with strict, raises Unreadable, so that a strict list is complete or
    fails; a failure to list /proc raises Unreadable either way."""
    try:
        names = os.listdir("/proc")
    except OSError as exc:
        raise Unreadable(f"/proc: {exc!r}"[:200], exc.errno) from exc
    found = {}
    for name in names:
        if not name.isdigit():
            continue
        try:
            got = _process(name, uid, memory)
        except (Unsure, OSError, ValueError, IndexError) as exc:
            if strict:
                raise Unreadable(
                    f"/proc/{name}: {exc!r}"[:200], getattr(exc, "errno", None)
                ) from exc
            continue
        if got is not None and got[0]:
            found[int(name)] = got[1]
    return found


def tasks_of(uid, strict=False):
    """Pids of the live processes of uid (real, effective or saved): a process counts while any
    of its threads is not a zombie. A process whose records go away while it is read (through
    the descriptor of its /proc directory, so never another process given its number) has
    ended. Any other failure to read a process, or records that disagree, is passed over, or,
    with strict, raises Unreadable, so that a strict list is complete or fails; a failure to
    list /proc raises Unreadable either way."""
    return list(_census(uid, strict))


def kill_user(uid, gid, seconds=KILL_SECONDS):
    """End every process of the account, from root and with kill(-1) as the account (which
    signals all of its processes at once). Returns 0 only when a complete list of the account's
    processes (tasks_of with strict) shows none; otherwise, once `seconds` are up, how many the
    last complete list showed, or None when the last list could not be completed: a list that
    fails is never taken as empty. While complete lists fail, the kills go on, aimed at what a
    plain list shows and at the whole account. Each list is bounded in time (READ_BOUND); the
    whole takes at most KILL_BOUND when called with KILL_SECONDS."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            left = bounded(lambda: tasks_of(uid, strict=True))
            complete = True
        except Unreadable:
            complete = False
            try:
                left = bounded(lambda: tasks_of(uid))
            except Unreadable:
                left = []
        if complete and not left:
            reap()
            return 0
        if time.monotonic() > deadline:
            reap()
            return len(left) if complete else None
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


def steady(read, tries=None, pause=None, bound=None):
    """read(), each try bounded in time (`bound`, READ_BOUND by default), tried up to `tries`
    times `pause` seconds apart; a reading that hangs is not tried again; the last failure is
    raised."""
    tries = READ_TRIES if tries is None else tries
    pause = READ_PAUSE if pause is None else pause
    for k in range(tries):
        try:
            return bounded(read, bound)
        except Unreadable as exc:
            if k == tries - 1 or getattr(exc, "hung", False):
                raise
            time.sleep(pause)
    return None  # not reached: tries is at least 1


def _memory_of(uid):
    """The resident memory of every live process of uid, process by process, added up, the
    account and the memory of each read from one status record of that very process: the list
    of its processes is complete or the reading fails (Unreadable)."""
    return sum(_census(uid, strict=True, memory=True).values())


class Tally:
    """Names and the space of distinct files met while looking through a batch's places; it
    stops counting once it is past the batch's limits (names past `names`, space past `space`)."""

    def __init__(self, names=None, space=None):
        self.names_cap, self.space_cap = names, space
        self.names = 0
        self.space = (
            0  # kept as the sum of inodes' values, so each check is constant time
        )
        self.inodes = {}  # (device, inode) -> bytes taken on the disk

    def add(self, st, named=True):
        if named:
            self.names += 1
        key = (st.st_dev, st.st_ino)
        self.space += st.st_blocks * 512 - self.inodes.get(key, 0)
        self.inodes[key] = st.st_blocks * 512

    def full(self):
        return (self.names_cap is not None and self.names > self.names_cap) or (
            self.space_cap is not None and self.space > self.space_cap
        )


def _tally(top, tally, uid=None):
    """Add to tally every entry below top (uid None), or every entry at top's first level that
    belongs to uid together with everything below it. Directories are opened relative to their
    parent without following links, so no path length limits the look; an entry that goes away
    or changes while it is read is passed over (the batch is changing its own files), any other
    failure raises Unreadable. A missing top is empty when uid is given (a shared place that is
    not there holds nothing), and a failure otherwise. The top itself is a place of this
    program's (a shared place, or a batch's temporary directory in a folder of root's), so a
    link there, such as /dev/shm made a link by the system, is followed; nothing below it is.
    Stops once tally is full."""
    try:
        fd = os.open(top, os.O_RDONLY | os.O_DIRECTORY)
    except FileNotFoundError as exc:
        if uid is not None:
            return
        raise Unreadable(f"{top}: {exc!r}"[:200], exc.errno) from exc
    except OSError as exc:
        raise Unreadable(f"{top}: {exc!r}"[:200], exc.errno) from exc
    stack = []
    try:
        stack.append((fd, os.scandir(fd), uid))
        while stack and not tally.full():
            dir_fd, entries, owner = stack[-1]
            entry = next(entries, None)
            if entry is None:
                stack.pop()
                entries.close()
                os.close(dir_fd)
                continue
            try:
                st = entry.stat(follow_symlinks=False)
            except (FileNotFoundError, NotADirectoryError):
                continue
            if owner is not None and st.st_uid != owner:
                continue
            tally.add(st)
            if not stat.S_ISDIR(st.st_mode):
                continue
            try:
                sub = os.open(
                    entry.name,
                    os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                    dir_fd=dir_fd,
                )
            except (FileNotFoundError, NotADirectoryError):
                continue
            except OSError as exc:
                if exc.errno == errno.ELOOP:  # replaced by a link since it was read
                    continue
                raise
            try:
                stack.append((sub, os.scandir(sub), None))
            except BaseException:
                os.close(sub)
                raise
    except OSError as exc:
        raise Unreadable(f"{top}: {exc!r}"[:200], exc.errno) from exc
    finally:
        for dir_fd, entries, _owner in stack:
            with contextlib.suppress(OSError):
                entries.close()
            with contextlib.suppress(OSError):
                os.close(dir_fd)


def _shm_space(uid):
    """The space of everything of uid's under /dev/shm, each file once (it counts as memory)."""
    tally = Tally(space=MEMORY_BYTES)
    _tally(SHM, tally, uid)
    return tally.space


def _batch_files(uid, tmp, out_path):
    """(space, names) of a batch's disk use: every name under its temporary directory and every
    entry of uid's in the closed shared places, and its output file (each name counted, each
    file's space once). Stops counting once past the stated limits."""
    tally = Tally(names=FILES, space=DISK_BYTES)
    _tally(tmp, tally)
    for top in CLOSED_PLACES:
        if tally.full():
            break
        _tally(top, tally, uid)
    try:
        tally.add(os.lstat(out_path))
    except OSError as exc:
        raise Unreadable(f"{out_path}: {exc!r}"[:200], exc.errno) from exc
    return tally.space, tally.names


def _free_room():
    """(free bytes, free files or None where the disk keeps no count) of the disk of /work, which
    holds every batch's temporary directory and output; raises Unreadable."""
    try:
        info = os.statvfs(WORK)
    except OSError as exc:
        raise Unreadable(f"the disk of {WORK}: {exc!r}"[:200], exc.errno) from exc
    return info.f_bavail * info.f_frsize, (info.f_favail if info.f_files > 0 else None)


def short_of_room():
    """Why the machine cannot give a batch its stated room before it starts, or None: free disk
    space of at least DISK_BYTES plus DISK_FLOOR, and (where the disk counts them) free files of
    at least FILES plus FILES_FLOOR, on the disk of /work. A reading that still fails after
    READ_TRIES tries, or hangs, raises Unreadable: the check is never skipped."""
    free, files = steady(_free_room)
    if free < DISK_BYTES + DISK_FLOOR:
        return f"{free} bytes free"
    if files is not None and files < FILES + FILES_FLOOR:
        return f"{files} files free"
    return None


class Watch(threading.Thread):
    """Stop a batch whose processes use too much memory or disk, and keep the evidence: the
    batch's use at the start and the largest seen, the machine's free disk space and files at the
    start and the least seen, the readings that failed and the longest time between two completed
    turns.

    What is measured is the batch's own: the resident memory of every live process of the account
    (each process's VmRSS, added up) plus its files under /dev/shm, and the files under its
    temporary directory and its entries in the closed shared places, with its output file's
    space. Nothing else on the machine, this program included, is counted. The first figures are
    read when the watch is made, before the batch's counter is started (a reading that still fails
    after READ_TRIES tries, or hangs, raises Unreadable, and the batch is not started). While the
    batch runs, every check is made at every turn, each turn's readings bounded in time
    (READ_BOUND, and WALK_BOUND for the look through the files) in a helper that has no effect on
    the batch. A reading that fails WATCH_TRIES turns in a row, or hangs, stops the batch and sets
    `lost` (the run is then not judged): no error number or later recovery shows whose doing the
    failure was, so it is never scored as the batch's. A batch that ends while a run of failed
    readings is still open (fewer than WATCH_TRIES) also sets `lost`: its last turns were not
    measured. A failure of the watch itself also sets `lost`."""

    def __init__(self, uid, tmp, out_path):
        super().__init__(daemon=True)
        self.pgid = None
        self.uid = uid
        self.tmp = tmp
        self.out_path = out_path
        self.reason = None
        self.lost = None
        self.cut = None  # the output's length when the watch stopped the batch
        self.cut_at = None  # the monotonic time by which that length had been read
        self.done = threading.Event()
        memory = steady(self.memory)
        free, files = steady(_free_room)
        space, names = steady(self.files, pause=None, bound=WALK_BOUND)
        self.seen = {
            "memory_at_start": memory,
            "disk_used_at_start": space,
            "files_at_start": names,
            "disk_free_at_start": free,
            "files_free_at_start": files,
            "least_disk_free": free,
            "least_files_free": files,
            "most_memory": memory,
            "most_disk_used": space,
            "most_files_made": names,
            "failed_readings": 0,
            "failed_reading_errors": [],
            "longest_gap_seconds": 0.0,
        }

    def watch(self, pgid):
        """Start watching the batch's process group (the launch chain, started after the first
        figures were read)."""
        self.pgid = pgid
        self.start()

    def memory(self):
        """The batch's memory: its processes' resident memory and its files under /dev/shm."""
        return _memory_of(self.uid) + _shm_space(self.uid)

    def files(self):
        """(space, names) of the batch's disk use."""
        return _batch_files(self.uid, self.tmp, self.out_path)

    def reading(self):
        """The batch's memory with the machine's free room, in one go, with no effect on any
        batch: it runs in a bounded helper, and one that hangs and ends late changes nothing.
        Raises Unreadable when a reading fails."""
        return self.memory(), _free_room()

    def _most(self, key, value):
        if value is not None and value > self.seen[key]:
            self.seen[key] = value

    def _least(self, key, value):
        if value is not None and (self.seen[key] is None or value < self.seen[key]):
            self.seen[key] = value

    def over(self, figures, used):
        """Why the batch must stop, or None: "memory" or "disk" when its own use is past the
        stated limits; "room" when the machine runs short of disk room or files while the batch's
        own use is still within them. figures: reading(); used: files()."""
        memory, (free, files) = figures
        space, names = used
        self._most("most_memory", memory)
        if memory > MEMORY_BYTES:
            return "memory"
        self._most("most_disk_used", space)
        self._most("most_files_made", names)
        if space > DISK_BYTES or names > FILES:
            return "disk"
        self._least("least_disk_free", free)
        if free < DISK_FLOOR and space > DISK_FLOOR // 8:  # the machine nearly full
            return "room"
        self._least("least_files_free", files)
        if files is not None and files < FILES_FLOOR and names > FILES_FLOOR // 8:
            return "room"
        return None

    def stop(self):
        """Note the output's length (what the batch had printed by its stop, the only part that
        is read), then kill the batch's process group, and every process of the account a
        bounded list shows (kill_user ends the rest after the batch with kill(-1) as the
        account). An output whose length cannot be read leaves the run unjudged."""
        if self.cut is None:
            try:
                self.cut = os.lstat(self.out_path).st_size
                self.cut_at = time.monotonic()
            except OSError as exc:
                self.lost = (
                    f"the output's length could not be read at the stop: {exc!r}"[:300]
                )
        try:
            os.killpg(self.pgid, signal.SIGKILL)
        except (OSError, TypeError):
            pass
        try:
            left = bounded(lambda: tasks_of(self.uid))
        except Unreadable:
            left = []
        for pid in left or []:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass

    def unreadable(self, errors):
        """A reading failed WATCH_TRIES turns in a row while the batch ran, or hung: the batch
        is stopped and the run is not judged. Whatever the error, nothing measured ties the
        failure to the submission (a shared resource running out may be any process's doing),
        so it is never scored as the batch's own stop."""
        self.stop()
        self.lost = (
            f"a reading of the machine failed while the batch ran ({'; '.join(errors)}), so the "
            f"batch's use of memory, disk and files could not be measured"
        )[:500]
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
        failed = []
        last = time.monotonic()
        while not self.done.wait(0.05):
            try:
                # bounded: a reading that hangs fails at once and is not tried again
                figures = bounded(self.reading)
                used = bounded(self.files, WALK_BOUND)
                why = self.over(figures, used)
                failed = []
            except Unreadable as exc:
                failed.append(f"{exc}"[:120])
                self.seen["failed_readings"] += 1
                if len(self.seen["failed_reading_errors"]) < 10:
                    self.seen["failed_reading_errors"].append(f"{exc}"[:120])
                if len(failed) < WATCH_TRIES and not getattr(exc, "hung", False):
                    continue
                why = self.unreadable(failed[-3:])
            now = time.monotonic()
            self.seen["longest_gap_seconds"] = round(
                max(self.seen["longest_gap_seconds"], now - last), 3
            )
            last = now
            if why:
                self.reason = why
                self.stop()
                return
        if failed:  # the batch ended during a run of failed readings: its last turns went unmeasured
            self.lost = (
                f"the batch ended while a reading of the machine was failing "
                f"({'; '.join(failed[-3:])}), so its last turns were not measured"
            )[:500]
            self.reason = "lost"


class Edge(threading.Thread):
    """Readings of a batch's output length around its 240 s, whose moment this program knows only
    to lie between `early` and `late` (tokcount started at some moment between the last stage's
    own clock reading just before it became tokcount and this program seeing it start).

    `lo` is the length of the latest reading finished by `early`: every byte of it was printed
    before the 240 s were up. The output is empty when tokcount starts (nothing of the launch
    writes to it), so `lo` is 0 until such a reading is taken. `hi` is the length of the first
    reading begun at or after `late`: it holds everything printed by the 240 s, and perhaps a
    little more. The readings begin EDGE_LEAD seconds before `early` and are taken EDGE_STEP
    apart; they stop at `hi`, or when `done` is set (the batch has ended). An error is kept in
    `error`."""

    def __init__(self, fd, early, late):
        super().__init__(daemon=True)
        self.fd, self.early, self.late = fd, early, late
        self.lo = 0
        self.lo_at = None
        self.hi = None
        self.hi_at = None
        self.error = None
        self.done = threading.Event()

    def run(self):
        try:
            if self.done.wait(max(0.0, self.early - EDGE_LEAD - time.monotonic())):
                return
            while not self.done.is_set():
                before = time.monotonic()
                size = os.fstat(self.fd).st_size
                after = time.monotonic()
                if after <= self.early:
                    self.lo, self.lo_at = size, after
                if before >= self.late:
                    self.hi, self.hi_at = size, before
                    return
                self.done.wait(EDGE_STEP)
        except BaseException as exc:  # noqa: BLE001 - handed to the batch
            self.error = exc


# ---- staging and running -----------------------------------------------------------------


def read_only(mode):
    """The permission bits a copied file or directory gets: its owner's read and execute
    permission, for every account, and no write permission (the copy stays root's)."""
    own = (mode >> 6) & 0o5
    return (own << 6) | (own << 3) | own


def stage_counter(manifest, dest):
    """Copy the manifest's files into dest, checking each; returns None, or why there is no counter.
    Everything is made root's and open here; settle_dirs then gives every directory its read-only
    bits, once everything is copied."""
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
        os.chmod(out, read_only(mode))
    try:  # what arrived stays out of the counter's reach; it runs from the copy
        os.chmod(TREE, 0o700)
    except OSError:
        pass
    prog = os.path.join(dest, "tokcount")
    if not os.path.isfile(prog):
        return "no /app/counter/tokcount"
    return None


def settle_dirs(manifest, dest):
    """Give every directory of the copy, and the copy's top, the read-only bits of the
    permission bits the manifest recorded for it on the working machine, deepest first."""
    for d, mode in sorted(
        manifest["dirs"], key=lambda e: e[0].count("/"), reverse=True
    ):
        os.chmod(os.path.join(dest, d), read_only(mode))
    os.chmod(dest, read_only(manifest["root_mode"]))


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
    directory, and its entries at the top of the shared temporary places. A place that is not
    there holds nothing; any other failure to read one raises Unreadable (never taken as 0)."""
    n = 1 if os.path.lexists(tmp) else 0
    for top in SHARED_DIRS:
        try:
            names = os.listdir(top)
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise Unreadable(f"{top}: {exc!r}"[:200], exc.errno) from exc
        for name in names:
            try:
                if os.lstat(os.path.join(top, name)).st_uid == uid:
                    n += 1
            except FileNotFoundError:
                continue
            except OSError as exc:
                raise Unreadable(f"{top}/{name}: {exc!r}"[:200], exc.errno) from exc
    return n


def kill_batch(proc, uid):
    """Kill the batch's process group and every process of the account a bounded list shows
    (kill_user later ends the rest with kill(-1) as the account); reap the first process."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:  # the group has ended (some kernels say so with EPERM)
        pass
    try:
        left = bounded(lambda: tasks_of(uid))
    except Unreadable:
        left = []
    for pid in left or []:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    try:
        proc.wait(timeout=REAP_SECONDS)
    except subprocess.TimeoutExpired:
        return False
    return True


def finish_batch(proc, uid, started, watch):
    """Wait for a batch to end: its first process and every process of the account have ended,
    or the watch stopped it, or WALL_SECONDS have passed since it started (then every process of
    the batch is killed). `started` is on the monotonic clock.

    Returns (status, lost, seen_end). status is the first process's exit status, or "timeout"
    (or "timeout; not reaped"). A batch times out only when its first process was still running
    at the wall, or when a complete list of the account's processes, begun at or after the wall,
    shows one still running. A list that keeps failing (READ_TRIES tries) or hangs ends the
    batch with status "lost" and lost saying why: a batch whose end could not be seen is not
    judged, and is never taken to have run out of time. seen_end is the monotonic time by which
    every process of the batch is known to have ended (this program, the subreaper, had no child
    left, or a complete list had just shown no process), for a batch that ended by itself; None
    otherwise."""
    try:
        status = proc.wait(timeout=max(0.0, started + WALL_SECONDS - time.monotonic()))
    except subprocess.TimeoutExpired:
        status = None
    while status is not None and watch.reason is None:
        reap()  # processes of the batch that ended under this program are not left as zombies
        if SUBREAPER and no_children():
            return status, None, time.monotonic()
        begun = time.monotonic()
        try:
            alive = bool(steady(lambda: tasks_of(uid, strict=True)))
        except Unreadable as exc:
            kill_batch(proc, uid)
            return (
                "lost",
                (
                    f"the account's processes could not be listed after the batch's first "
                    f"process ended ({exc}), so the batch's end could not be seen"
                )[:500],
                None,
            )
        if not alive:
            return status, None, time.monotonic()
        if begun - started >= WALL_SECONDS:
            status = None
            break
        time.sleep(0.05)
    if status is not None:
        return status, None, None
    if not kill_batch(proc, uid):
        return "timeout; not reaped", None, None
    return "timeout", None, None


# The last stage of the launch chain, already the account's: it marks its report descriptor
# close-on-exec, writes "R" and its own monotonic clock reading (8 bytes, nanoseconds) on it and
# becomes `tokcount`, so the report reaches its end at the very moment the kernel starts the new
# program (the exec boundary), which lies between that reading and the moment this program sees
# the end. A file the kernel cannot run as a program (no #! line) runs under /bin/sh, as execvp
# does. When `tokcount` cannot be started for a reason of the submitted files (the file or the
# interpreter its #! line or ELF header names is missing, not executable, not a program, or its
# path cannot be followed), it writes "E" and exits as a shell would (127 when it is not there,
# 126 otherwise): the submission's failure. Any other error of the exec (input/output, memory,
# descriptors, processes, or /bin/sh itself failing to start) is the checking machine's: it writes
# "I" and the error number, and the run is not judged.
LAUNCH_PYTHON = "/usr/local/bin/python3"
LAUNCH_CODE = """
import errno, os, sys, time
fd, path = int(sys.argv[1]), sys.argv[2]
delivery = {
    getattr(errno, name)
    for name in ("ENOENT", "EACCES", "ENOEXEC", "ENOTDIR", "ELOOP", "ENAMETOOLONG", "EISDIR",
                 "ELIBBAD", "EINVAL")
    if hasattr(errno, name)
}
os.set_inheritable(fd, False)
os.write(fd, b"R" + time.monotonic_ns().to_bytes(8, "big"))
try:
    os.execv(path, [path])
except OSError as e:
    first = e.errno
if first == errno.ENOEXEC:
    try:
        os.execv("/bin/sh", ["/bin/sh", path])
    except OSError as e:
        os.write(fd, b"I" + str(e.errno).encode())
        os._exit(125)
if first in delivery:
    os.write(fd, b"E")
    os._exit(127 if first == errno.ENOENT else 126)
os.write(fd, b"I" + str(first).encode())
os._exit(125)
"""


def exec_stage(fd, path):
    """The chain's last stage: report on fd, then become `path`."""
    return [LAUNCH_PYTHON, "-I", "-S", "-c", LAUNCH_CODE, str(fd), path]


def launch_command(uid, gid, fd):
    """The launch chain of a batch: a shell that offers the chain to the kernel's memory killer
    first, prlimit with the stated per-process limits, setpriv to the account, and the last stage
    (exec_stage), which reports the exec boundary on descriptor fd."""
    return [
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
        *exec_stage(fd, os.path.join(WORK, "counter", "tokcount")),
    ]


def await_start(report, begun_ns, seconds=None):
    """Read the launch chain's report to its end; returns (handed, seen, not_started), monotonic
    times in seconds: `handed` is the last stage's own clock reading just before it became
    `tokcount` (from its report), `seen` the moment this program saw the report end, which comes
    when the kernel starts `tokcount` (its report descriptor closes on exec) or when the last
    stage exits after "E"; `tokcount` started between the two. Raises Lost (nothing of the
    submission has run yet, so it is this program's or the machine's failure) when the chain ends
    without its last stage's report (it failed before it reached the counter), when its report is
    not one the last stage writes, gives a time outside the launch, or says the exec failed for a
    reason of the checking machine ("I"), or when the end is not seen within `seconds`
    (LAUNCH_SECONDS) of `begun_ns` (when the chain was started): that is checked again once the
    end has been read, so an end seen only after the deadline is never taken."""
    seconds = LAUNCH_SECONDS if seconds is None else seconds
    deadline = begun_ns / 1e9 + seconds
    seen = b""
    while True:
        left = deadline - time.monotonic()
        if left <= 0:
            raise Lost(
                f"the launch chain did not reach the counter within {seconds} s ({seen[:64]!r})"
            )
        ready, _w, _x = select.select([report], [], [], left)
        if not ready:
            continue
        part = os.read(report, 64)
        if not part:
            break
        seen += part
        if len(seen) > 64:
            raise Lost(
                f"the launch chain's report is not its last stage's ({seen[:64]!r})"
            )
    at_ns = time.monotonic_ns()
    if at_ns / 1e9 > deadline:
        raise Lost(
            f"the launch chain's report was seen to end {round(at_ns / 1e9 - deadline, 3)} s "
            f"after its {seconds} s"
        )
    if len(seen) < 9 or not seen.startswith(b"R"):
        raise Lost(f"the launch chain ended before it reached the counter ({seen!r})")
    handed_ns = int.from_bytes(seen[1:9], "big")
    if not begun_ns <= handed_ns <= at_ns:
        raise Lost(
            f"the launch chain's report gives a time outside its launch ({seen[:9]!r})"
        )
    tail = seen[9:]
    if tail.startswith(b"I") and tail[1:].isdigit():
        raise Lost(
            f"tokcount could not be started for a reason of the checking machine (error "
            f"{tail[1:].decode()})"
        )
    if tail not in (b"", b"E"):
        raise Lost(f"the launch chain's report is not its last stage's ({seen!r})")
    return handed_ns / 1e9, at_ns / 1e9, tail == b"E"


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
    with open(out_path, "wb"):
        pass  # the output file exists before the first figures are read
    try:  # the first figures, read before the counter is started
        watch = Watch(uid, tmp, out_path)
    except Unreadable as exc:
        raise Lost(
            f"the checking machine's free room or the batch's use could not be read before "
            f"batch {k}: {exc}"[:500]
        ) from exc
    report, chain_end = os.pipe()
    try:
        with open(src, "rb") as fin, open(out_path, "wb") as fout:
            begun_ns = time.monotonic_ns()
            proc = subprocess.Popen(
                launch_command(uid, gid, chain_end),
                stdin=fin,
                stdout=fout,
                stderr=subprocess.DEVNULL,
                pass_fds=(chain_end,),
                env=env,
                cwd=tmp,  # by its absolute path, from a directory that does not hold its data
                start_new_session=True,
            )
            os.close(chain_end)
            chain_end = None
            watch.watch(proc.pid)
            try:
                handed, started, not_started = await_start(report, begun_ns)
            except Lost:
                watch.done.set()
                kill_batch(proc, uid)
                watch.join(WATCH_JOIN_SECONDS)
                kill_user(uid, gid)
                raise
            # tokcount started between `handed` and `started`: its 240 s are up no earlier than
            # `early` and no later than `late`. It is never stopped before `late`, so none of
            # this program's time is taken from it.
            early, late = handed + WALL_SECONDS, started + WALL_SECONDS
            edge = Edge(fout.fileno(), early, late)
            edge.start()
            status, unseen, seen_end = finish_batch(proc, uid, started, watch)
            ended = time.monotonic()
            # a batch over before `late` wants no reading after it; otherwise the readings' next
            # one, begun after `late`, ends them
            if ended < late:
                edge.done.set()
            edge.join(EDGE_JOIN_SECONDS)
            edge.done.set()
            seconds = round((seen_end or ended) - started, 2)
            watch.done.set()
            watch.join(WATCH_JOIN_SECONDS)
    finally:
        for fd in (report, chain_end):
            if fd is not None:
                with contextlib.suppress(OSError):
                    os.close(fd)
    left = kill_user(uid, gid)
    if watch.is_alive():
        raise Lost(
            f"batch {k}: its watch did not finish within {WATCH_JOIN_SECONDS} s of the batch's "
            f"end (a reading hung), so the batch was not fully watched"
        )
    if watch.lost:
        raise Lost(f"batch {k}: {watch.lost}"[:500])
    if unseen:
        raise Lost(f"batch {k}: {unseen}"[:500])
    if left != 0:
        raise Lost(
            f"batch {k}: the account's processes could not all be ended after it "
            f"({'no complete list of them' if left is None else f'{left} left'})"
        )
    if edge.is_alive() or edge.error is not None:
        raise Lost(
            f"batch {k}: the readings of its output's length around its 240 s failed or did not "
            f"finish ({edge.error!r})"[:300]
        )
    # What is read is only what the batch printed by its stop, and every count taken must be
    # proven printed in time:
    # - stopped by the watch for its use, with the output's length read by `early` (before the
    #   240 s can be up): read to that length;
    # - ended by itself, every process known to have ended by `early`: read whole (its last count
    #   may lack a line end);
    # - otherwise its end, or its stop, came when the 240 s may already have been up, and the
    #   moment they were up is known only to lie between `early` and `late`. Read to the latest
    #   length read by `early` (`edge.lo`: printed in time), lines with a line end only; that
    #   reading stands only when the reading of everything the batch may have printed by its 240 s
    #   (whole when it ended by itself, else to the first length read at or after `late`, or the
    #   watch's, whichever is less) gives the same counts. When they differ, whether those lines
    #   came in time is not known, and the run is not judged rather than the counts kept or
    #   dropped on a guess.
    n = len(requests)
    ended_itself = watch.reason is None and seen_end is not None
    if watch.cut is not None and watch.cut_at is not None and watch.cut_at <= early:
        how, limit = "stopped by the watch before its 240 s", watch.cut
    elif ended_itself and seen_end <= early:
        how, limit = "ended by itself before its 240 s", None
    else:
        how, limit = "read to what was printed in time", edge.lo

    def readings():
        got = read_counts(out_path, n, limit)
        if how != "read to what was printed in time":
            return got, got
        if ended_itself:
            return got, read_counts(out_path, n)
        cuts = [c for c in (edge.hi, watch.cut) if c is not None]
        if not cuts:  # taken after the kill, so after `late`
            cuts = [os.lstat(out_path).st_size]
        return got, read_counts(out_path, n, min(cuts))

    try:
        got, upper = bounded(readings, OUTPUT_READ_SECONDS)
    except (OSError, Unreadable) as exc:
        raise Lost(f"the output of batch {k} could not be read: {exc!r}"[:300]) from exc
    if upper != got:
        raise Lost(
            f"batch {k}: lines it printed came when its 240 s may already have been up (the "
            f"moment is known to within {round(late - early, 4)} s; the output's length was read "
            f"in time at {edge.lo} bytes), so whether they count is not known"
        )
    deadline = time.monotonic() + CLEANUP_SECONDS

    def clean():
        remove_within([tmp], deadline)
        return remove_left_files(uid, deadline)

    try:
        removed = bounded(clean, CLEANUP_BOUND + READ_BOUND)
        behind = bounded(lambda: left_behind(uid, tmp), LEFT_SECONDS)
    except Unreadable as exc:
        raise Lost(
            f"batch {k}: the clean-up after it, or the count of what it left, failed or did "
            f"not end within its bound: {exc}"[:500]
        ) from exc
    return got, {
        "batch": k,
        "status": watch.reason or status,
        "counter_not_started": not_started,
        "seconds": seconds,
        "start_known_to_seconds": round(started - handed, 6),
        "read": how,
        "output_read_to": limit,
        "left_after_kill": left,
        "shared_files_removed": removed,
        "left_behind": behind,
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


def _shut(st, uid):
    """Whether a directory's status shows it closed to the account uid: a directory uid does not
    own, with no write permission for its group or for others."""
    return stat.S_ISDIR(st.st_mode) and st.st_uid != uid and not st.st_mode & 0o022


def close_places(uid):
    """Close the shared temporary places other than /dev/shm to the counter's account uid before
    the first batch (no longer writable by other users); what it may still have there is counted
    anyway. Returns, per place, "closed" (its status read again after the change shows it closed,
    the same directory), "absent" (not there, in a parent closed to uid, so uid cannot make it),
    or why neither could be shown; the run is judged only when every place is one of the two."""
    done = {}
    for top in CLOSED_PLACES:
        try:
            st = os.stat(top)  # a place the system made a link is closed where it leads
        except FileNotFoundError:
            try:
                parent = os.stat(os.path.dirname(top))
            except OSError as exc:
                done[top] = f"not there, its parent not readable: {exc!r}"[:200]
                continue
            done[top] = (
                "absent"
                if _shut(parent, uid)
                else "not there, in a parent the account can write in"
            )
            continue
        except OSError as exc:
            done[top] = f"not readable: {exc!r}"[:200]
            continue
        if not stat.S_ISDIR(st.st_mode):
            done[top] = "not a directory"
            continue
        try:
            os.chmod(top, stat.S_IMODE(st.st_mode) & ~0o1022)
            after = os.stat(top)
        except OSError as exc:
            done[top] = f"not closed: {exc!r}"[:200]
            continue
        if (after.st_dev, after.st_ino) == (st.st_dev, st.st_ino) and _shut(after, uid):
            done[top] = "closed"
        else:
            done[top] = (
                f"not shown closed (mode {stat.S_IMODE(after.st_mode):o}, owner "
                f"{after.st_uid})"
            )
    return done


def released(name):
    """The lines of the private file `name` (requests.jsonl or gold.jsonl), read as bytes and
    checked against the release's SHA-256 (SAMPLE_SHA256) before anything is taken from them;
    raises Lost when they are not the release's bytes."""
    with open(os.path.join(TESTS, "private", name), "rb") as f:
        data = f.read()
    digest = hashlib.sha256(data).hexdigest()
    if digest != SAMPLE_SHA256[name]:
        what = (
            "the request sample is not the declared one"
            if name == "requests.jsonl"
            else "the expected counts are not the declared ones"
        )
        raise Lost(
            f"{what}: {name} is not the release {SAMPLE_RELEASE} with its order (SHA-256 "
            f"{digest[:16]}...)"
        )
    lines = data.decode("utf-8").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def sample_problem(rows):
    """None when the request sample is the declared one (CELL_COUNTS: the requests of every kind
    and length class, each id once), else what is wrong; a sample that is not the declared one
    is never judged, so a cut or padded release cannot grade as complete."""
    ids = [r.get("id") for r in rows]
    if len(set(ids)) != len(ids) or not all(isinstance(i, str) for i in ids):
        return "its ids are not each there once"
    cells = {}
    for r in rows:
        if not isinstance(r.get("request"), dict):
            return f"{r.get('id')} holds no request"
        key = (r.get("family"), r.get("cls"))
        cells[key] = cells.get(key, 0) + 1
    if cells != CELL_COUNTS:
        return f"its requests per kind and length class are not the declared ones ({len(rows)} rows)"
    return None


def gold_problem(rows, gold):
    """None when there is exactly one expected count, a positive integer, for every request of
    the sample and for nothing else, else what is wrong."""
    if set(gold) != {r["id"] for r in rows}:
        return "they are not for exactly the sample's requests"
    if not all(type(g) is int and g > 0 for g in gold.values()):
        return "one is not a positive whole number"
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
    rows = [json.loads(line) for line in released("requests.jsonl")]
    problem = sample_problem(rows)
    if problem:
        raise Lost(f"the request sample is not the declared one: {problem}")
    uid, gid = account()
    printed = {}
    runs = []
    why = manifest.get("refused")
    if why is None:

        def staged():
            got = stage_counter(manifest, os.path.join(WORK, "counter"))
            if got is None:
                os.chmod(WORK, 0o711)
                settle_dirs(manifest, os.path.join(WORK, "counter"))
                if os.path.lexists(os.path.join(WORK, "run")):
                    shutil.rmtree(os.path.join(WORK, "run"))
                os.makedirs(os.path.join(WORK, "run"), mode=0o711)
            return got

        try:
            why = bounded(staged, STAGING_SECONDS)
        except Unreadable as exc:
            raise Lost(
                f"the staging of the counter did not end within {STAGING_SECONDS} s: the "
                f"checking machine is slower than its bound"
            ) from exc
    if why is None:
        places = close_places(uid)
        notes["shared_places_closed"] = places
        unshut = {
            top: how for top, how in places.items() if how not in ("closed", "absent")
        }
        if unshut:
            raise Lost(
                f"the shared temporary places could not be shown closed to the counter's account "
                f"before the first batch: {unshut}"[:500]
            )
        left = kill_user(uid, gid)
        if left != 0:
            raise Lost(
                f"the account the counter runs as had processes before the first batch that "
                f"could not be ended ({left})"
            )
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
    if notes["left_at_end"] != 0:
        raise Lost(
            f"the account's processes could not all be ended after the last batch "
            f"({notes['left_at_end']})"
        )
    deadline = time.monotonic() + CLEANUP_SECONDS
    try:
        notes["shared_files_removed_at_end"] = bounded(
            lambda: remove_left_files(uid, deadline), CLEANUP_BOUND + READ_BOUND
        )
    except Unreadable as exc:
        raise Lost(
            f"the last clean-up did not end within its bound: {exc}"[:500]
        ) from exc
    gold, lines = {}, 0
    for line in released("gold.jsonl"):
        g = json.loads(line)
        gold[g["id"]] = g["gold"]
        lines += 1
    problem = gold_problem(rows, gold) or (
        "an id is there twice" if lines != len(gold) else None
    )
    if problem:
        raise Lost(f"the expected counts are not the declared ones: {problem}")
    reward, metrics = aggregate(rows, printed, gold)
    metrics.update(
        batches=runs,
        no_counter=why,
        manifest_changes=manifest.get("changes", [])[:50],
        collect_seconds=manifest.get("seconds"),
        counter_owners=owners,
        counter_foreign_links=manifest.get("foreign_links"),
        units_spent=manifest.get("units_spent"),
        units_problem=manifest.get("units_problem"),
        units_by_hour=manifest.get("units_by_hour"),
        sample_release=SAMPLE_RELEASE,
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
                (
                    "reward.txt",
                    f"{reward!r}\n",
                ),  # every digit: a reward above 0 stays above 0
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
