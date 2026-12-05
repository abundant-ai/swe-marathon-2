"""Dry run of the checking logic and the collect step on small fixtures, without Docker.

Usage: python3 checks/dry_run.py

The fixtures are made here from the stated rules (credit tiers, weights, the floor, the
manifest format), not from any counter's output: expected values are worked out by hand in each
check. When the private material is staged (tests/private, solution/counter), the reference
counter is also copied through the checking program's own staging step and run on the whole
request sample, batch by batch, which must give 1.0, and an empty tree must give 0; and the
sample gates run (`sample_gates`): length stubs score 0, every count off by one or two scores 0,
and the published v1 counter with a framing a few endpoint calls show scores above 0.

The collect step runs here as the account running the dry run, which cannot change owners. Its
calls go through `Owners`, which keeps each file's owner per inode as the kernel does (making one
name root's makes every name of that file root's) and can give chosen files another owner, so the
hard-link rules are tried against the ownership changes the collect step really makes.
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import pwd
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import types
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
FAILS = []
# rm without --one-file-system where the host's rm lacks it (the images use GNU rm)
PORTABLE_RM = ("/bin/rm", "-rf", "--")


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def check(cond, what):
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        FAILS.append(what)


def close(a, b):
    return abs(a - b) < 1e-9


def credit_tiers(v):
    """Only the exact count earns credit; how near a miss came is recorded, for nothing."""
    check(v.credit(200, 200) == 1.0, "exact count earns 1")
    check(
        v.credit(201, 200) == 0.0
        and v.credit(199, 200) == 0.0
        and v.credit(8001, 8000) == 0.0
        and v.credit(5, 4) == 0.0,
        "a count off by one earns nothing, short or long",
    )
    check(
        v.credit(202, 200) == 0.0 and v.credit(1020, 1000) == 0.0,
        "a count within 2% earns nothing",
    )
    check(v.credit(None, 50) == 0.0, "a missing line earns nothing")
    check(
        v.near(200, 200) is None
        and v.near(None, 200) is None
        and v.near(201, 200) == "quarter"
        and v.near(199, 200) == "quarter"
        and v.near(202, 200) == "twentieth"
        and v.near(204, 200) == "twentieth"
        and v.near(205, 200) is None
        and v.near(1005, 1000) == "quarter"
        and v.near(1006, 1000) == "twentieth"
        and v.near(1021, 1000) is None
        and v.near(5, 4) == "quarter"
        and v.near(6, 4) == "twentieth"
        and v.near(7, 4) is None
        and v.near(8040, 8000) == "quarter"
        and v.near(8160, 8000) == "twentieth"
        and v.near(8161, 8000) is None,
        "near misses are recorded by the earlier tiers (within max(1, 0.5%), within max(2, 2%)); "
        "an exact count and a missing line are not near misses",
    )


def parsing(v):
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "out"

        def read(data, n):
            path.write_bytes(data)
            return v.read_counts(str(path), n)

        check(
            read(b"12\n 7 \n-3\nabc\n1e3\n\n4", 8)
            == [12, 7, None, None, None, None, 4, None],
            "lines: integers kept, signs, junk, blanks and absences are None",
        )
        check(read(b"", 2) == [None, None], "no output at all")
        check(read(b"5\r\n6\r\n", 2) == [5, 6], "CR LF line ends")
        check(read(b"5\n6", 2) == [5, 6], "no line end after the last count")
        check(
            read(b"5\n6\n\n\n", 2) == [5, 6],
            "blank lines after the last count are ignored",
        )
        check(
            read(b"5\n6\n \t\r\n\n", 2) == [5, 6],
            "blank lines of spaces, tabs and CR LF after the last count are ignored",
        )
        check(
            read(b"5\n6\n7\n", 2) == [None, None],
            "a surplus count puts the batch out of step: none of its lines is taken",
        )
        check(
            read(b"5\n6\ntotal 11\n", 2) == [None, None],
            "a footer after the counts is a surplus line",
        )
        big = b"5\n6\n" + b"\n" * (20 << 20)
        check(
            read(big, 2) == [5, 6],
            "20 MiB of blank lines after the counts: read to the end",
        )
        check(
            read(big + b"x\n", 2) == [None, None],
            "text after 20 MiB of blank lines is still seen: the output is read to its end",
        )
        check(
            read(b" " * 5000 + b"42" + b" " * 5000 + b"\n", 1) == [42],
            "a count padded by long runs of spaces is still a count",
        )
        check(
            read(b"1234567890123\n" + b"9" * 100000 + b"\n", 2) == [None, None],
            "13 digits, or a line of 100,000 digits, is not a count",
        )
        check(
            read(b"7\n" + b"x" * (3 << 20), 1) == [None],
            "a long unended line after the last count puts the batch out of step",
        )
        check(
            read(b"\x0b21\n22\x0c\n", 2) == [None, None],
            "a vertical tab or form feed around a count is not padding: not a count",
        )
        check(
            read(b"5\n6\n\x0c\n", 2) == [None, None],
            "a form feed after the last count is not a blank line: the batch is out of step",
        )
        check(
            read(b"\r21\n21\r \n21 \r\n", 3) == [None, None, 21],
            "a CR counts only right before its LF: not before the digits, not before padding",
        )
        check(
            read(b"5\n21\r", 2) == [5, None],
            "a last line ending in a lone CR is no count",
        )
        long_pad = (
            b"21"
            + b" " * 4094
            + b"\r\n"
            + b"22"
            + b" " * 5000
            + b"\r\n"
            + b"\t" * 6000
            + b"23"
            + b" \t" * 3000
            + b"\r\n"
            + b"24"
            + b" " * 5000
            + b"\n"
        )
        bad_pad = (
            b"31"
            + b" " * 5000
            + b"\r"
            + b" " * 5000
            + b"\n"
            + b"32"
            + b" " * 5000
            + b"\r\r\n"
            + b"33"
            + b" " * 5000
            + b"4\r\n"
        )
        block = v.READ_BLOCK
        try:
            for size in (1 << 20, 7, 4093, 4096, 4097, 4099, 5003):
                v.READ_BLOCK = size
                check(
                    read(long_pad, 4) == [21, 22, 23, 24]
                    and read(bad_pad, 3) == [None, None, None],
                    f"long padding before a CR LF or an LF is still a count, a CR not right "
                    f"before its LF still is not (blocks of {size} bytes)",
                )
        finally:
            v.READ_BLOCK = block
        cap = v.OUTPUT_BYTES
        v.OUTPUT_BYTES = 12
        try:
            check(
                read(b"5\n6\n" + b"\n" * 8, 2) == [5, 6]
                and read(b"5\n6\n" + b"\n" * 9, 2) == [None, None],
                "output over the stated byte budget (counted to the end, blank lines included) "
                "puts the batch out of its budget; output at the budget is read",
            )
        finally:
            v.OUTPUT_BYTES = cap
        try:
            v.read_counts(str(Path(d) / "missing"), 2)
            raised = False
        except OSError:
            raised = True
        check(
            raised,
            "an output file that cannot be opened is an error raised, not an empty output",
        )
        try:
            v.read_counts(d, 2)  # a directory: opening or reading it fails
            raised = False
        except OSError:
            raised = True
        check(raised, "an output that cannot be read is an error raised, not its end")


CELLS = (
    [("P", c) for c in ("short", "medium", "long")]
    + [("M", c) for c in ("short", "medium", "long")]
    + [("K", c) for c in ("short", "medium", "long")]
    + [("N", c) for c in ("short", "medium", "long")]
    + [("U", c) for c in ("short", "medium", "long")]
    + [("S", "medium"), ("S", "long")]
)


def floor(w):
    return max(0.0, w - 0.035) / 0.965


def weighting(v):
    rows = [{"id": f"r{k}", "family": f, "cls": c} for k, (f, c) in enumerate(CELLS)]
    gold = {r["id"]: 100 for r in rows}
    check(close(v.aggregate(rows, dict(gold), gold)[0], 1.0), "every count exact: 1")
    off = v.aggregate(rows, {i: 101 for i in gold}, gold)
    check(
        off[0] == 0.0
        and off[1]["weighted"] == 0.0
        and sum(c["quarter"] for c in off[1]["cells"].values()) == len(rows),
        "every count off by 1 of 100: nothing (each recorded as a near miss)",
    )
    check(
        v.aggregate(rows, {i: 102 for i in gold}, gold)[0] == 0.0
        and v.aggregate(rows, {i: 99 for i in gold}, gold)[0] == 0.0,
        "every count off by 2, or 1 under: nothing",
    )
    check(close(v.aggregate(rows, {}, gold)[0], 0.0), "nothing printed: 0")

    def only(pred):
        return {r["id"]: (100 if pred(r) else None) for r in rows}

    m = v.aggregate(
        rows, only(lambda r: (r["family"], r["cls"]) == ("P", "long")), gold
    )
    check(
        close(m[0], floor(0.08 * 0.55)) and close(m[1]["weighted"], 0.08 * 0.55),
        "only English prose, long: W is 8% of 55%, the reward (W - 0.035) / 0.965",
    )
    m = v.aggregate(
        rows, only(lambda r: (r["family"], r["cls"]) == ("S", "long")), gold
    )
    check(close(m[1]["weighted"], 0.18 * 0.65), "only sessions, long: W is 18% of 65%")
    m = v.aggregate(
        rows, only(lambda r: (r["family"], r["cls"]) == ("S", "medium")), gold
    )
    check(
        close(m[1]["weighted"], 0.18 * 0.35), "only sessions, medium: W is 18% of 35%"
    )
    five = 0.08 + 0.24 + 0.22 + 0.16 + 0.12
    m = v.aggregate(rows, only(lambda r: r["cls"] == "short"), gold)
    check(
        close(m[1]["weighted"], 0.15 * five),
        "every short request exact: W is 15% of five kinds",
    )
    m = v.aggregate(
        rows, only(lambda r: r["cls"] == "medium" and r["family"] != "S"), gold
    )
    check(
        close(m[1]["weighted"], 0.30 * five),
        "every medium request of five kinds: W is 30% of them",
    )
    m = v.aggregate(rows, only(lambda r: r["cls"] == "long"), gold)
    check(
        close(m[1]["weighted"], 0.55 * five + 0.65 * 0.18)
        and abs(m[1]["weighted"] - 0.568) < 1e-9,
        "long requests carry 56.8% of the weight",
    )
    two = rows + [{"id": "extra", "family": "M", "cls": "long"}]
    g2 = dict(gold, extra=100)
    check(
        close(
            v.aggregate(two, {r["id"]: 100 for r in rows}, g2)[1]["weighted"],
            1.0 - 0.24 * 0.55 / 2,
        ),
        "a cell's credit is the mean over its requests",
    )
    floor_is_smooth(v)


def floor_is_smooth(v):
    """No cliff: below the floor the reward is 0, above it every further exact count raises it."""
    rows = [{"id": f"x{k}", "family": "M", "cls": "long"} for k in range(240)] + [
        {"id": f"r{k}", "family": f, "cls": c} for k, (f, c) in enumerate(CELLS)
    ]
    gold = {r["id"]: 1000 for r in rows}
    last = -1.0
    rising = True
    zero_below = True
    for k in range(241):
        printed = {f"x{j}": 1000 for j in range(k)}
        reward, metrics = v.aggregate(rows, printed, gold)
        if metrics["weighted"] <= 0.035 and reward != 0.0:
            zero_below = False
        if metrics["weighted"] > 0.035 and reward <= last:
            rising = False
        last = reward
    check(zero_below, "at or under W = 0.035 the reward is 0")
    check(rising, "past the floor each further exact long request raises the reward")


KIND_WEIGHTS = {"P": 8, "M": 24, "K": 22, "N": 16, "U": 12, "S": 18}
CLASS_WEIGHTS = {"short": 0.15, "medium": 0.30, "long": 0.55}
SESSION_WEIGHTS = {"medium": 0.35, "long": 0.65}


def reward_from_raw(raw):
    """The reward worked out again from score_raw.json alone, by the stated formula."""
    w = 0.0
    for fam, kw in KIND_WEIGHTS.items():
        cw = SESSION_WEIGHTS if fam == "S" else CLASS_WEIGHTS
        for cls, weight in cw.items():
            c = raw["cells"][f"{fam}/{cls}"]
            w += kw / 100 * weight * c["passed"] / c["total"]
    return max(0.0, w - 0.035) / 0.965


def publish(judged, name):
    """Run the checking program's main() with judge() replaced by `judged` (a function of the
    notes that returns (reward, metrics) or raises Lost), in a temporary output folder with a
    stale score_raw.json and reward.txt planted; return (status, {output name: text})."""
    v = load(
        f"verify_publish_{name}_{time.monotonic_ns()}", TASK / "tests" / "verify.py"
    )
    with tempfile.TemporaryDirectory() as d:
        logs = Path(d) / "logs"
        logs.mkdir()
        for stale in ("score_raw.json", "reward.txt"):
            (logs / stale).write_text("stale")
        v.LOGS = str(logs)
        v.ARTIFACTS = str(Path(d) / "artifacts")
        v.ROOM = str(Path(d) / "room")
        v.RM = PORTABLE_RM
        v.protect_self = lambda: False
        v.become_subreaper = lambda: False
        v.reserve_room = lambda: False
        v.judge = lambda notes: judged(v, notes)
        status = v.main()
        return status, {f.name: f.read_text() for f in logs.iterdir()}


def raw_matches(status, files, rows, want_raw, want_reward, what):
    ok = status == 0 and {"metrics.json", "score_raw.json", "reward.txt"} <= set(files)
    if ok:
        raw = json.loads(files["score_raw.json"])
        metrics = json.loads(files["metrics.json"])
        reward = float(files["reward.txt"])
        fams = raw["families"]
        ok = (
            raw["score_raw"] == want_raw
            and raw["score_raw"] == metrics["exact_requests"] / len(rows)
            and raw["passed"] == metrics["exact_requests"]
            and raw["total"] == len(rows)
            and sum(f["total"] for f in fams.values()) == len(rows)
            and sum(f["passed"] for f in fams.values()) == raw["passed"]
            and sum(c["passed"] for c in raw["classes"].values()) == raw["passed"]
            and all(
                sum(c[k] for c in raw["cells"].values())
                == sum(f[k] for f in fams.values())
                == sum(c[k] for c in raw["classes"].values())
                for k in (
                    "passed",
                    "total",
                    "within_quarter_tier",
                    "within_twentieth_tier",
                )
            )
            and raw["formula"] == "exact-cellweighted-floor0.035"
            and raw["formula_version"] == "v3"
            and abs(reward - want_reward) < 1e-6  # reward.txt has six decimals
            and abs(raw["reward"] - reward) < 1e-6
            and abs(reward_from_raw(raw) - reward) < 1e-6
        )
    check(
        ok,
        f"{what}: score_raw.json is written beside the reward, score_raw {want_raw} matches "
        f"the exact requests, the kind and class rollups carry the cells' exact and near-miss "
        f"counts, and the reward ({want_reward}) follows from its exact counts alone",
    )


def score_raw_file():
    """score_raw.json for a counter that is always exact, an empty run, a partial one, and none
    for a run that is not judged."""
    rows = [{"id": f"r{k}", "family": f, "cls": c} for k, (f, c) in enumerate(CELLS)]
    rows += [{"id": f"s{k}", "family": f, "cls": c} for k, (f, c) in enumerate(CELLS)]
    gold = {r["id"]: 100 for r in rows}

    def judged_by(printed, no_counter=None):
        def judged(v, notes):
            reward, metrics = v.aggregate(rows, printed, gold)
            metrics.update(no_counter=no_counter, **notes)
            return reward, metrics

        return judged

    status, files = publish(judged_by(dict(gold)), "oracle")
    raw_matches(status, files, rows, 1.0, 1.0, "every count exact")
    status, files = publish(judged_by({}, "no /app/counter/tokcount"), "nop")
    raw_matches(status, files, rows, 0.0, 0.0, "no counter")
    partial = {r["id"]: 100 for r in rows if r["id"].startswith("r")}
    partial.update({r["id"]: 101 for r in rows if r["id"].startswith("s")})
    status, files = publish(judged_by(partial), "partial")
    raw_matches(status, files, rows, 0.5, floor(0.5), "half exact, half off by one")
    if status == 0:
        raw = json.loads(files["score_raw.json"])
        check(
            raw["passed"] == len(rows) // 2
            and sum(c["within_quarter_tier"] for c in raw["cells"].values())
            == len(rows) // 2,
            "the off-by-one half is recorded as near misses and earns nothing",
        )

    def lost(v, notes):
        raise v.Lost("the manifest of /app/counter is missing or unreadable")

    status, files = publish(lost, "lost")
    check(
        status == 3
        and "metrics.json" in files
        and "score_raw.json" not in files
        and "reward.txt" not in files,
        "a run that is not judged has neither a reward nor score_raw.json (stale ones removed)",
    )


class FaultyOs:
    """`os` for the checking program, failing one step of writing its outputs with EIO:
    ("sync", name) when the bytes of `name` are made durable (where a late write or close error
    shows), or ("rename", name) when `name` is moved into place."""

    def __init__(self, step, name):
        self.step, self.name = step, name
        self.names = {}  # descriptor: the output name it was opened for

    def __getattr__(self, attr):
        return getattr(os, attr)

    def open(self, path, flags, *a, **k):
        fd = os.open(path, flags, *a, **k)
        if isinstance(path, str):
            self.names[fd] = path
        return fd

    def fsync(self, fd):
        if self.step == "sync" and self.names.get(fd) == self.name:
            raise OSError(5, "Input/output error (injected)")
        return os.fsync(fd)

    def rename(self, src, dst, *a, **k):
        if self.step == "rename" and src == self.name:
            raise OSError(5, "Input/output error (injected)")
        return os.rename(src, dst, *a, **k)


def publication_faults():
    """The outputs are one set: a failure while any of them is written or moved into place leaves
    none of metrics.json, score_raw.json and the reward (and no temporary name), and the program
    exits 1; a failure after the set is in place changes nothing."""
    rows = [{"id": f"r{k}", "family": f, "cls": c} for k, (f, c) in enumerate(CELLS)]
    gold = {r["id"]: 100 for r in rows}

    def judged(v, notes):
        reward, metrics = v.aggregate(rows, dict(gold), gold)
        metrics.update(no_counter=None, **notes)
        return reward, metrics

    published = {"metrics.json", "score_raw.json", "reward.txt"}
    for step, name in (
        (None, None),
        ("sync", "metrics.json.part"),
        ("sync", "score_raw.json.part"),
        ("sync", "reward.txt.part"),
        ("rename", "score_raw.json.part"),
        ("rename", "reward.txt.part"),
    ):
        v = load(f"verify_fault_{time.monotonic_ns()}", TASK / "tests" / "verify.py")
        with tempfile.TemporaryDirectory() as d:
            logs = Path(d) / "logs"
            logs.mkdir()
            for stale in ("score_raw.json", "reward.txt", "reward.txt.part"):
                (logs / stale).write_text("stale")
            v.LOGS = str(logs)
            v.ARTIFACTS = str(Path(d) / "artifacts")
            v.ROOM = str(Path(d) / "room")
            v.RM = PORTABLE_RM
            v.protect_self = lambda: False
            v.become_subreaper = lambda: False
            v.reserve_room = lambda: False
            v.judge = lambda notes, v=v: judged(v, notes)
            if step:
                v.os = FaultyOs(step, name)
            try:
                status = v.main()
            finally:
                v.os = os
            left = set(os.listdir(logs))
        if step is None:
            check(
                status == 0 and left == published,
                "clean control: metrics.json, score_raw.json and the reward are published, "
                "stale and temporary names gone",
            )
        else:
            check(
                status == 1 and not left,
                f"an I/O error when {name} is {'made durable' if step == 'sync' else 'moved into place'}: "
                f"no output is left (exit 1, no reward and no score_raw.json)",
            )
    v = load(f"verify_fault_{time.monotonic_ns()}", TASK / "tests" / "verify.py")
    with tempfile.TemporaryDirectory() as d:
        logs = Path(d) / "logs"
        logs.mkdir()
        v.LOGS = str(logs)
        v.ARTIFACTS = str(Path(d) / "artifacts")
        v.ROOM = str(Path(d) / "room")
        v.RM = PORTABLE_RM
        v.protect_self = lambda: False
        v.become_subreaper = lambda: False
        v.reserve_room = lambda: False
        v.judge = lambda notes: judged(v, notes)

        def closed_stdout(*_a, **_k):
            raise BrokenPipeError(32, "Broken pipe (injected)")

        v.print = closed_stdout
        status = v.main()
        check(
            status == 0 and set(os.listdir(logs)) == published,
            "a failure after the set is in place (a closed stdout) leaves the set whole",
        )


def staging(v):
    table = {
        0o755: 0o555,
        0o644: 0o444,
        0o700: 0o555,
        0o600: 0o444,
        0o711: 0o555,
        0o744: 0o555,
        0o300: 0o111,
        0o000: 0o000,
    }
    check(
        all(v.read_only(m) == want for m, want in table.items()),
        "the copy's bits: the owner's read and execute bits for every account, no write bit "
        "(0755 -> 0555, 0644 -> 0444, 0700 -> 0555, 0600 -> 0444)",
    )
    with tempfile.TemporaryDirectory() as d:
        tree = Path(d) / "counter"
        (tree / "lib").mkdir(parents=True)
        (tree / "tokcount").write_bytes(b"#!/bin/sh\necho 1\n")
        (tree / "lib" / "data.bin").write_bytes(b"\x00\x01")
        files = []
        for rel, mode in (("lib/data.bin", 0o644), ("tokcount", 0o755)):
            data = (tree / rel).read_bytes()
            files.append([rel, mode, len(data), hashlib.sha256(data).hexdigest()])
        v.TREE = str(tree)
        dest = Path(d) / "work" / "counter"
        manifest = {"dirs": [["lib", 0o755]], "files": files, "root_mode": 0o700}
        why = v.stage_counter(manifest, str(dest))
        check(
            why is None and (dest / "lib" / "data.bin").read_bytes() == b"\x00\x01",
            "listed files are copied",
        )
        v.settle_dirs(manifest, str(dest))
        modes = {
            rel: stat.S_IMODE((dest / rel).stat().st_mode)
            for rel in ("tokcount", "lib/data.bin", "lib", ".")
        }
        check(
            modes
            == {"tokcount": 0o555, "lib/data.bin": 0o444, "lib": 0o555, ".": 0o555},
            f"the staged copy is read-only to the counter's account: files and directories keep "
            f"their owner's read and execute bits and lose every write bit ({modes})",
        )
        for p in (dest, dest / "lib"):
            p.chmod(0o755)
        bad = [files[0], ["tokcount", 0o755, 3, files[1][3]]]
        try:
            v.stage_counter({"dirs": [["lib", 0o755]], "files": bad}, str(dest))
            lost = False
        except v.Lost:
            lost = True
        check(
            lost,
            "a file that differs from its manifest line means the run cannot be judged",
        )
        (tree / "tokcount").unlink()
        why = v.stage_counter(
            {"dirs": [["lib", 0o755]], "files": [files[0]]}, str(dest)
        )
        check(why == "no /app/counter/tokcount", "no program: no counter")
    src = (TASK / "tests" / "verify.py").read_text()
    judge_src = src[src.index("def judge(") : src.index("def main(")]
    check(
        "os.chown" not in judge_src and "settle_dirs" in judge_src,
        "judge never gives the copy to the counter's account (it stays root's)",
    )


def outputs(v):
    with tempfile.TemporaryDirectory() as d:
        logs = Path(d) / "logs"
        logs.mkdir()
        target = Path(d) / "elsewhere"
        target.write_text("keep")
        os.symlink(target, logs / "reward.txt")
        (logs / "metrics.json").mkdir()
        (logs / "metrics.json" / "x").write_text("planted")
        v.LOGS = str(logs)
        v.RM = PORTABLE_RM
        out = v.Outputs(logs)
        out.remove(v.OUTPUTS)
        check(
            not os.path.lexists(logs / "reward.txt")
            and not os.path.lexists(logs / "metrics.json"),
            "whatever stands under an output name is removed first",
        )
        os.symlink(target, logs / "reward.txt")
        out.write("reward.txt", "0.5\n")
        check(
            target.read_text() == "keep"
            and not (logs / "reward.txt").is_symlink()
            and (logs / "reward.txt").read_text() == "0.5\n",
            "an output is created fresh: a link planted under its name redirects nothing",
        )


def readings(v, memory=100 << 20, free=10 << 30, files=3_000_000, used=(4096, 1)):
    """Stand-ins for the checking program's readings (no pauses between tries): the batch's
    memory, the machine's free room and the batch's files."""
    v.READ_PAUSE = 0.0
    v._memory_of = lambda uid: memory
    v._shm_space = lambda uid: 0
    v._free_room = lambda: (free, files)
    v._batch_files = lambda uid, tmp, out: used


def failing(v):
    def read(*_a):
        raise v.Unreadable("injected")

    return read


def stat_rec(pid, state="R", start=100):
    """A /proc stat record: state as field 3, start time as field 22."""
    middle = " ".join(str(i) for i in range(4, 22))
    return f"{pid} (x) {state} {middle} {start} 0 0\n".encode()


def status_rec(pid, uid, state="R (running)", rss=None, tgid=None, size=None):
    """A /proc status record of thread pid of process tgid (pid by default) for account uid,
    with memory lines VmSize and VmRSS (rss, a text in kB) when given."""
    text = (
        f"Name:\tx\nUmask:\t0022\nState:\t{state}\nTgid:\t{tgid or pid}\nPid:\t{pid}\n"
        f"Uid:\t{uid}\t{uid}\t{uid}\t{uid}\n"
    )
    if size is not None:
        text += f"VmSize:\t{size:>8} kB\n"
    if rss is not None:
        text += f"VmRSS:\t{rss}\n"
    return (text + "Threads:\t1\n").encode()


def one_thread(pid, uid, rss=None, state="R", start=100):
    """The records of a live one-thread process."""
    long_state = {"R": "R (running)", "Z": "Z (zombie)", "S": "S (sleeping)"}[state]
    return {
        "stat": stat_rec(pid, state, start),
        "status": status_rec(pid, uid, long_state, rss),
        "tasks": {
            str(pid): {
                "stat": stat_rec(pid, state, start),
                "status": status_rec(pid, uid, long_state, rss),
            }
        },
    }


class FakeProc:
    """A /proc made of records, read by the checking program through its own os calls (open with
    dir_fd, read, listdir, close), so its own record readers run unchanged. `procs` maps a pid to
    its records: "stat", "status", "tasks" ({tid: {"stat", "status"}}) and, optionally,
    "task_error" (raised when its thread directory is listed). A record is bytes, None (gone), an
    exception (raised when it is opened) or a callable giving one of those. A descriptor of a
    process's directory is tied to the records it was opened on, as the kernel ties it to the
    process: once that process is marked "ended", every read through it fails, even if its
    number now holds another process."""

    def __init__(self, procs):
        self.procs = procs
        self.handles = {}
        self.next = 1 << 20
        self.list_error = None

    @staticmethod
    def value(x):
        x = x() if callable(x) else x
        if isinstance(x, BaseException):
            raise x
        return x

    def _handle(self, what):
        self.next += 1
        self.handles[self.next] = what
        return self.next

    def __getattr__(self, attr):
        return getattr(os, attr)

    def listdir(self, path):
        if path == "/proc":
            if self.list_error is not None:
                raise self.list_error
            return [str(pid) for pid in self.procs] + ["self"]
        _kind, spec = self.handles[path]
        if spec.get("ended"):
            raise FileNotFoundError(2, "gone")
        if spec.get("task_error") is not None:
            raise self.value(spec["task_error"])
        spec["listed"] = self.value(
            spec.get("tasks", {})
        )  # the threads this look shows
        return list(spec["listed"])

    def open(self, path, flags, mode=0o777, *, dir_fd=None):
        if dir_fd is None:
            pid = int(path.rsplit("/", 1)[1])
            spec = self.procs.get(pid)
            if spec is None:
                raise FileNotFoundError(2, path)
            return self._handle(("dir", spec))
        _kind, spec = self.handles[dir_fd]
        if spec.get("ended"):
            raise FileNotFoundError(2, path)
        parts = path.split("/")
        if parts[0] == "task" and len(parts) == 1:
            if spec.get("task_error") is not None:
                raise self.value(spec["task_error"])
            return self._handle(("dir", spec))
        if parts[0] == "task":
            threads = spec.get("listed")
            if threads is None:
                threads = self.value(spec.get("tasks", {}))
            thread = threads.get(parts[1])
            data = None if thread is None else self.value(thread.get(parts[2]))
        else:
            data = self.value(spec.get(path))
        if data is None:
            raise FileNotFoundError(2, path)
        return self._handle(("file", data))

    def read(self, fd, n):
        _kind, data = self.handles[fd]
        return data[:n]

    def close(self, fd):
        if fd in self.handles:
            del self.handles[fd]
        else:
            os.close(fd)


def resident_records(v):
    """A process's resident memory is its status's VmRSS, the account and the memory read from
    the same record of that very process (through one descriptor of its /proc directory, pinned
    to its start time): a process that ended, a zombie with no live thread, or one on its way out
    whose status has no memory lines (seen on the platform at a batch's end) holds nothing; a main
    thread that ended while other threads run is read through a live thread of the same process
    and account; a malformed VmRSS, memory lines without VmRSS, a record cut short, a status that
    cannot be read, a thread of another account or process, or a start time that changed is a
    failed reading, never a zero; a process whose number is given to another account's process
    while it is read is never charged with that process's memory."""
    import errno as _errno

    gib = 4 << 20  # 4 GiB in kB

    def replaced(fake):
        def status():
            # the process ends as its status is read, and its number goes to root's 4 GiB process
            fake.procs[11]["ended"] = True
            fake.procs[11] = one_thread(11, 0, f"{gib} kB", start=500)
            return status_rec(11, 5, "R (running)", "    2048 kB")

        return status

    starts = iter([100, 101])

    def moving_start():
        return stat_rec(11, "R", next(starts, 101))

    def zombie_leader(thread):
        return {
            "stat": stat_rec(11, "Z"),
            "status": status_rec(11, 5, "Z (zombie)"),
            "tasks": {
                "11": {"stat": stat_rec(11, "Z"), "status": status_rec(11, 5, "Z")},
                "12": thread,
            },
        }

    cases = {
        "whole record": (one_thread(11, 5, "    2048 kB"), 2048 << 10),
        "main thread ended, a thread runs": (
            zombie_leader(
                {
                    "stat": stat_rec(12, "R"),
                    "status": status_rec(12, 5, "R (running)", "4096 kB", tgid=11),
                }
            ),
            4096 << 10,
        ),
        "ended": ({"ended": True}, 0),
        "zombie, no thread left": (one_thread(11, 5, None, "Z"), 0),
        "on its way out, memory already given back": (one_thread(11, 5, None), 0),
        "malformed VmRSS": (one_thread(11, 5, " 12x kB"), "raise"),
        "cut short": (
            dict(
                one_thread(11, 5, "2048 kB"),
                status=status_rec(11, 5, rss="2048 kB").rstrip(b"\n"),
            ),
            "raise",
        ),
        "unreadable": (
            dict(
                one_thread(11, 5, "2048 kB"),
                status=PermissionError(_errno.EACCES, "injected"),
            ),
            "raise",
        ),
        "memory lines without VmRSS": (
            dict(
                one_thread(11, 5, None),
                status=status_rec(11, 5, size=1024),
            ),
            "raise",
        ),
        "the live thread's record is another account's": (
            zombie_leader(
                {
                    "stat": stat_rec(12, "R"),
                    "status": status_rec(12, 0, rss=f"{gib} kB", tgid=11),
                }
            ),
            "raise",
        ),
        "the live thread's record is another process's": (
            zombie_leader(
                {
                    "stat": stat_rec(12, "R"),
                    "status": status_rec(12, 5, rss="4096 kB", tgid=99),
                }
            ),
            "raise",
        ),
        "a status of another account (the number given to root's 4 GiB process)": (
            one_thread(11, 0, f"{gib} kB"),
            0,
        ),
        "start time changed while read": (
            dict(one_thread(11, 5, "2048 kB"), stat=moving_start),
            "raise",
        ),
    }
    for name, (spec, want) in cases.items():
        fake = FakeProc({11: spec})
        v.os = fake
        try:
            got = v._memory_of(5)
        except v.Unreadable:
            got = "raise"
        check(got == want, f"resident memory, {name}: {want!r} (got {got!r})")
    fake = FakeProc({11: one_thread(11, 5, "2048 kB")})
    fake.procs[11]["status"] = replaced(fake)
    v.os = fake
    try:
        got = (v._memory_of(5), v.tasks_of(5, strict=True))
    except v.Unreadable as exc:
        got = f"raise {exc}"
    check(
        got == (0, []),
        "a process that ends while it is read, its number given at once to root's 4 GiB "
        f"process: nothing is charged and nothing listed (got {got!r})",
    )
    v.os = os


def fake_proc(v, procs):
    """Make v read a /proc of procs {pid: (uid, VmRSS in kB)}, each a live one-thread process,
    the records made from procs as they stand when read."""

    class Live(dict):
        def __init__(self, procs):
            super().__init__()
            self.source = procs

        def get(self, pid, default=None):
            if pid not in self.source:
                return default
            uid, rss = self.source[pid]
            return one_thread(pid, uid, f"{rss:>9} kB")

        def __iter__(self):
            return iter(list(self.source))

        def __contains__(self, pid):
            return pid in self.source

    v.os = FakeProc(Live(procs))


def memory_boundary():
    """The batch's memory is its own processes' resident memory added up (and its /dev/shm
    files): exactly 3 GiB is within the limit and 1 kB more is stopped, whatever the checking
    program's own memory does meanwhile (its process is never counted)."""
    v = load(f"verify_mem_{time.monotonic_ns()}", TASK / "tests" / "verify.py")
    gib = 1 << 20  # kB
    procs = {1: (0, 0), 11: (5, 2 * gib), 12: (5, gib)}
    fake_proc(v, procs)
    v._shm_space = lambda uid: 0
    v._free_room = lambda: (10 << 30, 3_000_000)
    v._batch_files = lambda uid, tmp, out: (0, 0)
    v.READ_PAUSE = 0.0
    exact = v._memory_of(5) == 3 << 30
    w = v.Watch(5, "x", "y")
    at_limit = []
    for verifier in (0, 1, 5 * gib, 64):
        procs[1] = (0, verifier)
        at_limit.append(w.over(w.reading(), (0, 0)))
    procs[12] = (5, gib + 1)
    past = []
    for verifier in (5 * gib, 0):
        procs[1] = (0, verifier)
        past.append(w.over(w.reading(), (0, 0)))
    check(
        exact and at_limit == [None] * 4 and past == ["memory"] * 2,
        "memory is the batch's processes' own (VmRSS added up): exactly 3 GiB passes and 3 GiB "
        "+ 1 kB is stopped while the checking program's own process goes from 0 to 5 GiB and back",
    )
    procs.clear()
    procs.update({11: (5, gib), 12: (5, gib)})
    v._shm_space = lambda uid: (1 << 30) if uid == 5 else 0
    w = v.Watch(5, "x", "y")
    at = w.over(w.reading(), (0, 0))
    v._shm_space = lambda uid: (1 << 30) + 4096 if uid == 5 else 0
    check(
        at is None and w.over(w.reading(), (0, 0)) == "memory",
        "files under /dev/shm count with the processes: 2 GiB resident + 1 GiB there passes, "
        "one more page is stopped",
    )
    v.os = os
    v = load(f"verify_shm_{time.monotonic_ns()}", TASK / "tests" / "verify.py")
    with tempfile.TemporaryDirectory() as d:
        shm = Path(d) / "shm"
        (shm / "sub").mkdir(parents=True)
        (shm / "a").write_bytes(b"x" * 8192)
        os.link(shm / "a", shm / "b")
        (shm / "sub" / "c").write_bytes(b"y" * 4096)
        v.SHM = str(shm)
        me = os.getuid()
        seen, want = set(), 0
        for top, dirs, names in os.walk(shm):
            for name in dirs + names:
                st = os.lstat(os.path.join(top, name))
                if (st.st_dev, st.st_ino) not in seen:
                    seen.add((st.st_dev, st.st_ino))
                    want += st.st_blocks * 512
        check(
            v._shm_space(me) == want and v._shm_space(me + 1) == 0,
            f"/dev/shm: the account's entries, each file once ({want} bytes; another "
            f"account's reading 0)",
        )


def storage_boundaries():
    """The batch's disk use is the names and space under its temporary directory, its entries in
    the closed shared places and its output's space; the byte limit and the name limit each hold
    exactly at their figure and stop one past it, independently of each other."""
    v = load(f"verify_disk_{time.monotonic_ns()}", TASK / "tests" / "verify.py")
    me = os.getuid()
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        tmp = root / "run" / "tmp"
        tmp.mkdir(parents=True)
        out = root / "run" / "out"
        out.write_bytes(b"7\n" * 3000)
        places = [root / "tmpA", root / "vartmp"]
        for p in places:
            p.mkdir()
        v.CLOSED_PLACES = tuple(str(p) for p in places)
        for k in range(12):
            (tmp / f"f{k}").write_bytes(b"z" * 4096)
        os.link(tmp / "f0", tmp / "f0-again")
        fd = os.open(tmp, os.O_RDONLY)
        for k in range(
            12
        ):  # past the macOS PATH_MAX of 1,024 bytes, made level by level
            name = "d" * 120 + str(k)
            os.mkdir(name, dir_fd=fd)
            sub = os.open(name, os.O_RDONLY, dir_fd=fd)
            os.close(fd)
            fd = sub
        os.close(fd)
        (places[0] / "mine.bin").write_bytes(b"m" * 4096)

        def independent():
            """The same figures by os.fwalk (descriptor-based, so past PATH_MAX too)."""
            seen, space, names = set(), 0, 0
            for top, owner in ((tmp, None), (places[0], me), (places[1], me)):
                for dirpath, dirnames, filenames, dirfd in os.fwalk(top):
                    at_top = dirpath == str(top)
                    keep_dirs = []
                    for name in dirnames + filenames:
                        st = os.stat(name, dir_fd=dirfd, follow_symlinks=False)
                        if at_top and owner is not None and st.st_uid != owner:
                            continue
                        names += 1
                        if (st.st_dev, st.st_ino) not in seen:
                            seen.add((st.st_dev, st.st_ino))
                            space += st.st_blocks * 512
                        if name in dirnames:
                            keep_dirs.append(name)
                    dirnames[:] = keep_dirs
            st = os.lstat(out)
            names += 1  # the output is a name of its own
            if (st.st_dev, st.st_ino) not in seen:
                space += st.st_blocks * 512
            return space, names

        space, names = independent()
        got = v._batch_files(me, str(tmp), str(out))
        check(
            got == (space, names) and names == 12 + 1 + 12 + 1 + 1,
            f"the batch's disk use: every name under its temporary directory (a hard link a "
            f"name of its own, its space once; names deeper than PATH_MAX included), its "
            f"entries in the closed shared places, and its output, a name too ({got})",
        )
        check(
            v._batch_files(me + 1, str(tmp), str(out))[1] == names - 1,
            "another account's entries in the closed shared places are not the batch's",
        )
        room = (10 << 30, 3_000_000)
        results = {}
        for label, files_cap, bytes_cap in (
            ("names at the limit", names, 1 << 40),
            ("names one past", names - 1, 1 << 40),
            ("bytes at the limit", 1 << 30, space),
            ("bytes one past", 1 << 30, space - 1),
        ):
            real = load(
                f"verify_disk_{time.monotonic_ns()}", TASK / "tests" / "verify.py"
            )
            real.CLOSED_PLACES = v.CLOSED_PLACES
            real.FILES, real.DISK_BYTES = files_cap, bytes_cap
            used = real._batch_files(me, str(tmp), str(out))
            readings(real)  # stand-ins for the watch's first figures only
            w = real.Watch(me, str(tmp), str(out))
            results[label] = w.over((0, room), used)
        check(
            results
            == {
                "names at the limit": None,
                "names one past": "disk",
                "bytes at the limit": None,
                "bytes one past": "disk",
            },
            f"the name limit and the byte limit each pass at their figure and stop one past it, "
            f"each with the other far off ({results})",
        )
        many = root / "many"
        many.mkdir()
        for k in range(30):
            sub = many / f"d{k}"
            sub.mkdir()
            for j in range(999):
                (sub / f"f{j}").write_bytes(b"")
        link = root / "shm-link"
        os.symlink(places[1], link)
        (places[1] / "via-link").write_bytes(b"l" * 4096)
        real = load(f"verify_disk_{time.monotonic_ns()}", TASK / "tests" / "verify.py")
        real.CLOSED_PLACES = (str(link),)
        t0 = time.monotonic()
        _space_many, names_many = real._batch_files(me, str(many), str(out))
        took = time.monotonic() - t0
        check(
            names_many == 30 * 1000 + 1 + 1 and took < 3.0,
            f"30,000 names under the batch's directory (and a closed place reached through a "
            f"link the system made) are counted in {took:.2f} s, far inside one look's bound "
            f"({real.WALK_BOUND} s): the count grows with the names, not their square",
        )
        t = real.Tally()
        st = os.lstat(out)
        t.add(st)
        t.add(st)
        check(
            t.space == st.st_blocks * 512 and t.names == 2,
            "a file met twice counts its space once and each of its names",
        )
        shutil.rmtree(tmp)
        try:
            v._batch_files(me, str(tmp), str(out))
            raised = False
        except v.Unreadable:
            raised = True
        check(
            raised, "a batch directory that cannot be read is a failed reading, never 0"
        )


def watch(v):
    """The batch watch stops a batch for its own memory or disk use (read from its own processes
    and files, never the machine's totals), and for the machine's shortage of room only as the
    machine's; a failed reading never passes a check."""
    resident_records(
        load(f"verify_rss_{time.monotonic_ns()}", TASK / "tests" / "verify.py")
    )
    memory_boundary()
    storage_boundaries()
    readings(v)
    w = v.Watch(99999, "x", "y")
    room = (10 << 30, 3_000_000)
    check(
        w.over((v.MEMORY_BYTES, room), (0, 0)) is None
        and w.over((v.MEMORY_BYTES + 1024, room), (0, 0)) == "memory",
        "exactly 3 GiB of memory is within the limit; 1 kB more is stopped",
    )
    check(
        w.over((0, room), (v.DISK_BYTES, v.FILES)) is None
        and w.over((0, room), (v.DISK_BYTES + 512, 1)) == "disk"
        and w.over((0, room), (4096, v.FILES + 1)) == "disk",
        "exactly 2 GiB in exactly 100,000 names is within the limits; one block more, or one "
        "name more, is stopped",
    )
    check(
        w.over((0, (400 << 20, 3_000_000)), (600 << 20, 10)) == "room"
        and w.over((0, (400 << 20, 3_000_000)), (10 << 20, 10)) is None,
        "a batch within its own disk limit on a machine nearly out of room is stopped as the "
        "machine's shortage (once it has written enough to be hit by it), not as the batch's",
    )
    check(
        w.over((0, (10 << 30, 50_000)), (4096, 50_000)) == "room"
        and w.over((0, (10 << 30, 50_000)), (4096, 10)) is None
        and w.over((0, (10 << 30, None)), (4096, 10)) is None,
        "the same for files; a disk that keeps no count of files only gives the batch's own count",
    )
    for name in ("_memory_of", "_shm_space", "_free_room"):
        keep = getattr(v, name)
        setattr(v, name, failing(v))
        try:
            w.reading()
            raised = False
        except v.Unreadable:
            raised = True
        setattr(v, name, keep)
        check(raised, f"a failed reading ({name}) is never taken as a pass")
    keep = v._batch_files
    v._batch_files = failing(v)
    try:
        w.files()
        raised = False
    except v.Unreadable:
        raised = True
    v._batch_files = keep
    check(raised, "a failed look through the batch's files is never taken as a pass")


def make_tree(base):
    tree = base / "app" / "counter"
    (tree / "sub").mkdir(parents=True)
    (tree / "tokcount").write_text("#!/bin/sh\n")
    (tree / "tokcount").chmod(0o4755)
    (tree / "sub" / "rules.txt").write_text("x" * 10)
    return tree


def sweep_module(base):
    sw = load(
        f"sweep{time.monotonic_ns()}",
        TASK / "environment" / "fsmaint" / "fsmaint-sweep",
    )
    sw.TREE = os.fsencode(base / "app" / "counter")
    sw.APP = os.fsencode(base / "app")
    sw.OUT = str(base / "out")
    sw.ROOM = str(base / "room")
    sw.ARTIFACTS = os.fsencode(base / "artifacts")
    sw.LEDGER = str(base / "ledger")
    sw.BEGAN = str(base / "began")
    sw.VENDOR = str(base / "vendor")
    (base / "vendor").mkdir(exist_ok=True)
    (base / "vendor" / "v2.tables").write_bytes(b"t")
    sw.PACK_DIR = str(base)
    sw.RM = PORTABLE_RM
    sw.LEFT_DIRS = (os.fsencode(base / "left"),)  # never the host's own /tmp
    (base / "scan").mkdir()
    sw.SCAN_ROOT = os.fsencode(base / "scan")  # never the host's own disk
    sw.SCAN_SKIP = ()
    sw.USER = pwd.getpwuid(os.getuid()).pw_name
    (base / "left").mkdir()
    (base / "left" / "leftover").write_text("x")
    sw.end_user = lambda: 0
    sw.seal_at_end = lambda: {
        "routes": {"list /opt/vendor": "closed"},
        "pid_found": True,
    }
    return sw


class _Listing:
    def __init__(self, entries):
        self.entries = entries

    def __enter__(self):
        return iter(self.entries)

    def __exit__(self, *exc):
        return False


class Owners:
    """`os` for the collect step, with owners kept per inode as the kernel keeps them: lchown on
    one name changes the owner every name of that file shows. `start` maps (device, inode) to an
    owner other than the one on disk; `reverse` lists every directory in reverse name order
    (otherwise in name order), so that a rule cannot depend on the order names are listed in."""

    FIELDS = (
        "st_mode",
        "st_ino",
        "st_dev",
        "st_nlink",
        "st_uid",
        "st_gid",
        "st_size",
        "st_atime",
        "st_mtime",
        "st_ctime",
    )

    def __init__(self, start=None, reverse=False):
        self.uid = dict(start or {})
        self.reverse = reverse
        self.chowned = []

    def __getattr__(self, name):
        return getattr(os, name)

    def _owned(self, st):
        key = (st.st_dev, st.st_ino)
        if key not in self.uid:
            return st
        fields = {k: getattr(st, k) for k in self.FIELDS}
        fields["st_uid"] = self.uid[key]
        return types.SimpleNamespace(**fields)

    def lstat(self, path, *a, **k):
        return self._owned(os.lstat(path, *a, **k))

    def stat(self, path, *a, **k):
        return self._owned(os.stat(path, *a, **k))

    def lchown(self, path, uid, gid):
        st = os.lstat(path)
        self.uid[(st.st_dev, st.st_ino)] = uid
        self.chowned.append(path)

    def scandir(self, path):
        with os.scandir(path) as it:
            entries = sorted(it, key=lambda e: e.name, reverse=self.reverse)
        return _Listing(entries)


def inode(path):
    st = os.lstat(path)
    return (st.st_dev, st.st_ino)


def run_sweep(sw, base, chowned=None, owners=None):
    sw.os = owners if owners is not None else Owners()
    sw.main()
    if chowned is not None:
        chowned.extend(sw.os.chowned)
    return json.loads((base / "out" / "manifest.json").read_text())


def sweep_rules():
    with tempfile.TemporaryDirectory() as d:
        base = Path(d)
        tree = make_tree(base)
        os.symlink("sub/rules.txt", tree / "inside-link")
        prev = "sub/rules.txt"
        for k in range(20):  # a chain of links, each through the one before
            os.symlink(prev, tree / f"chain{k}")
            prev = f"chain{k}"
        os.symlink("loop-b", tree / "loop-a")
        os.symlink("loop-a", tree / "loop-b")
        os.symlink("/etc/hosts", tree / "outside-link")
        os.symlink(str(tree / "sub"), tree / "dir-link")
        os.mkfifo(tree / "pipe")
        (base / "artifacts").mkdir()
        (base / "artifacts" / "planted").write_text("x")
        (base / "room").write_bytes(b"\0" * 1024)
        (base / "ledger").write_text("1000 30\n4700 54\n")
        (base / "began").write_text("1000\n")
        sw = sweep_module(base)
        chowned = []
        m = run_sweep(sw, base, chowned)
        check(
            m["units_spent"] == 84 and m["units_by_hour"] == [30, 54],
            "the units the service charged are summed from its ledger, and per hour of the work",
        )
        check(
            set(chowned)
            >= {sw.TREE + b"/tokcount", sw.TREE + b"/sub", sw.TREE + b"/sub/rules.txt"},
            "every kept file and directory is made root's",
        )
        check(
            json.loads((base / "out" / "seal_end.json").read_text())["pid_found"]
            is True,
            "the seal check is run again at the end of the work and its record kept",
        )
        check(
            [row[0] for row in m["vendor_files"]]
            == [str(base / "vendor"), str(base / "vendor" / "v2.tables")]
            and m["vendor_files"][1][4] == "file",
            "the owner, group, mode and type of the service's files are recorded",
        )
        check(
            list(m["owners"]) == [sw.USER] and m["owners"][sw.USER] == 29,
            "the account that owned the counter's entries is recorded",
        )
        names = [f[0] for f in m["files"]]
        check(
            names
            == sorted(
                ["inside-link", "sub/rules.txt", "tokcount"]
                + [f"chain{k}" for k in range(20)]
            ),
            "links to a file of the tree, a chain of 20 included, become copies",
        )
        check(
            not any(
                os.path.lexists(tree / n)
                for n in ("outside-link", "dir-link", "loop-a", "loop-b", "pipe")
            ),
            "links out of the tree, to directories and in a loop are removed, and so are pipes",
        )
        check(
            not os.path.exists(base / "room"),
            "the room set aside at set-up is given back",
        )
        check(os.listdir(base / "artifacts") == [], "the publish folder is emptied")
        mode = {f[0]: f[1] for f in m["files"]}
        check(mode["tokcount"] == 0o755, "set-id bits are not kept")
        sha = {f[0]: f[3] for f in m["files"]}
        check(
            sha["chain19"] == hashlib.sha256(b"x" * 10).hexdigest(),
            "files are listed with their SHA-256",
        )
        check(
            m["dirs"] == [["sub", 0o755]] and m["refused"] is None,
            "directories listed with their permission bits, nothing refused",
        )


def sweep_accounts_and_links():
    with tempfile.TemporaryDirectory() as d:
        base = Path(d)
        tree = make_tree(base)
        os.link(tree / "sub" / "rules.txt", base / "second-name")
        sw = sweep_module(base)
        # the work's account; the fixture's files belong to someone else
        sw.USER = "nobody"
        m = run_sweep(sw, base)
        mine = pwd.getpwuid(os.getuid()).pw_name
        check(
            m["files"] == []
            and not (tree / "tokcount").exists()
            and m["owners"].get(mine) == 2,
            "files of another account are dropped, and the accounts found are recorded",
        )
        check(
            m["change_counts"].get(sw.FOREIGN_LINK) == 1
            and m["foreign_links"] == {mine: 1},
            "a name of another account's file that has a name outside the tree is dropped and "
            "recorded as a foreign link, not as an entry of that account",
        )
    with tempfile.TemporaryDirectory() as d:
        base = Path(d)
        tree = make_tree(base)
        for k in range(4):
            os.mkfifo(tree / f"pipe{k}")
        sw = sweep_module(base)
        sw.ENTRIES = 5
        m = run_sweep(sw, base)
        check(
            "more than 5 entries" in (m["refused"] or "") and not m["fault"],
            "every entry counts toward the entry limit, also those the rules remove",
        )
    with tempfile.TemporaryDirectory() as d:
        base = Path(d)
        tree = make_tree(base)
        deep = tree
        for _ in range(70):
            deep = deep / "d"
        deep.mkdir(parents=True)
        (deep / "f").write_text("deep")
        os.symlink(os.path.relpath(deep / "f", tree), tree / "to-deep")
        os.symlink("sub/rules.txt", tree / "to-kept")
        sw = sweep_module(base)
        needs = []
        real = sw.make_room
        sw.make_room = lambda sweep, need: needs.append(need) or real(sweep, need)
        m = run_sweep(sw, base)
        names = {f[0] for f in m["files"]}
        check(
            "to-kept" in names and "to-deep" not in names and not m["fault"],
            "a link to a file that is left out is dropped; a link to a kept file is copied",
        )
        entries = len(m["dirs"]) + len(names)
        size = 10 + 10 + len("#!/bin/sh\n")
        check(
            bool(needs)
            and needs[0]
            == (size + 1024 * entries + sw.PACK_MARGIN, entries + sw.PACK_FILES),
            "the room asked for (bytes and inodes) counts the link copies",
        )
    with tempfile.TemporaryDirectory() as d:
        sw = sweep_module(Path(d))
        try:
            sw.write_copies(sw.Sweep(), [(b"x", b"/nonexistent/file", 0o644, 1)], [])
            fault = False
        except sw.Fault:
            fault = True
        check(
            fault, "a valid link whose file cannot be copied is a fault of the copying"
        )


def sweep_room_anywhere():
    """When room is short, what the user left anywhere on the disk goes, not only in the usual
    places; a disk that stays full after that is the machine's fault."""
    with tempfile.TemporaryDirectory() as d:
        base = Path(d)
        make_tree(base)
        sw = sweep_module(base)
        junk = base / "scan" / "run-lock" / "fill"
        junk.parent.mkdir(parents=True)
        junk.write_bytes(b"x" * 1000)
        sw.room_left = lambda: 10**12 if not junk.exists() else 0
        m = run_sweep(sw, base)
        check(
            not junk.exists() and not m["fault"] and m["refused"] is None,
            "the user's leftovers outside the usual places are removed to make room",
        )
    with tempfile.TemporaryDirectory() as d:
        base = Path(d)
        make_tree(base)
        sw = sweep_module(base)
        sw.room_left = lambda: 0
        m = run_sweep(sw, base)
        check(
            "too little room" in (m["fault"] or ""),
            "a disk still full after every leftover of the user is gone is a fault, not a 0",
        )


def sweep_room_in_time():
    """Leftovers too many to remove in time are the user's doing (a refusal, scored 0), as is
    running out of time while removing them; inodes count as room too."""
    with tempfile.TemporaryDirectory() as d:
        base = Path(d)
        make_tree(base)
        sw = sweep_module(base)
        sw.room_left = lambda: 0
        sw.rm = lambda paths, seconds: False
        m = run_sweep(sw, base)
        check(
            "could not be removed in time" in (m["refused"] or "") and not m["fault"],
            "leftovers that cannot be removed in time refuse the tree (a 0), not a fault",
        )
    with tempfile.TemporaryDirectory() as d:
        base = Path(d)
        make_tree(base)
        sw = sweep_module(base)
        sw.SECONDS = 1
        sw.room_left = lambda: 0

        def slow_room(sweep, need):
            time.sleep(3)
            return False

        sw.make_room = slow_room
        m = run_sweep(sw, base)
        check(
            "could not be removed in time" in (m["refused"] or "") and not m["fault"],
            "the alarm while making room is a refusal, not a fault",
        )
    with tempfile.TemporaryDirectory() as d:
        base = Path(d)
        make_tree(base)
        sw = sweep_module(base)
        junk = base / "scan" / "many"
        junk.mkdir(parents=True)
        sw.files_left = lambda: 10**9 if not junk.exists() else 0
        m = run_sweep(sw, base)
        check(
            not junk.exists() and not m["fault"] and m["refused"] is None,
            "too few free inodes: the user's leftovers are removed to make room",
        )
    with tempfile.TemporaryDirectory() as d:
        base = Path(d)
        tree = make_tree(base)
        os.link(tree / "sub" / "rules.txt", tree / "second")
        sw = sweep_module(base)
        sw.USER = "nobody"
        m = run_sweep(sw, base)
        mine = pwd.getpwuid(os.getuid()).pw_name
        check(
            m["owners"] == {mine: 4}
            and m["foreign_links"] == {}
            and m["change_counts"].get("removed: a file not owned by nobody") == 3,
            "both names of another account's file that has every name in the tree are entries "
            "of that account (recorded, so the checker does not judge the tree), and removed",
        )


def sweep_hard_links():
    """Every name of a file of the work's account is kept, whatever order the names are listed
    in: making the file root's (which changes all of its names at once) must not make a later
    name look like another account's. Names of a file shared with the entry point included."""
    mine = pwd.getpwuid(os.getuid()).pw_name
    for reverse in (False, True):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            tree = make_tree(base)
            (tree / "data").mkdir()
            (tree / "data" / "a").write_bytes(b"ranks")
            os.link(tree / "data" / "a", tree / "data" / "b")
            (tree / "bin").mkdir()
            os.link(tree / "tokcount", tree / "bin" / "run")
            sw = sweep_module(base)
            owners = Owners(reverse=reverse)
            m = run_sweep(sw, base, owners=owners)
            names = sorted(f[0] for f in m["files"])
            order = "reverse" if reverse else "name"
            check(
                names == ["bin/run", "data/a", "data/b", "sub/rules.txt", "tokcount"]
                and all(
                    (tree / n).is_file()
                    for n in ("data/a", "data/b", "tokcount", "bin/run")
                )
                and not m["refused"]
                and not m["fault"],
                f"both names of a file of the work's account are kept, the entry point's "
                f"too ({order} order)",
            )
            check(
                m["owners"] == {mine: 8}
                and m["foreign_links"] == {}
                and owners.uid[inode(tree / "data" / "a")] == 0,
                f"each name is recorded under the account that owned the file as found, "
                f"and the file ends root's ({order} order)",
            )
    with tempfile.TemporaryDirectory() as d:
        base = Path(d)
        tree = make_tree(base)
        for k in range(3):
            os.link(tree / "sub" / "rules.txt", tree / f"same{k}")
        sw = sweep_module(base)
        sw.SHARED = 3
        m = run_sweep(sw, base)
        check(
            "another name" in (m["refused"] or ""),
            "every name of a file that has another name counts toward the limit (4 names > 3)",
        )


def sweep_shared_left_out():
    """Names of files that have another name count toward the 1,000 wherever they are in the
    tree, inside a directory moved out for its depth too, before anything is pruned: 1,000 names
    are copied and 1,001 refused, with or without one of them below a 65-level directory."""
    results = {}
    for label, total, aside in (
        ("1,000 at ordinary paths", 1000, False),
        ("1,001 at ordinary paths", 1001, False),
        ("1,000, one below 65 levels", 1000, True),
        ("1,001, one below 65 levels", 1001, True),
    ):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            tree = make_tree(base)
            (tree / "data").mkdir()
            (tree / "data" / "n0").write_bytes(b"x")
            for k in range(1, total - (1 if aside else 0)):
                os.link(tree / "data" / "n0", tree / "data" / f"n{k}")
            if aside:
                fd = nest(tree, [f"d{k}" for k in range(65)])
                os.link(tree / "data" / "n0", "alias", dst_dir_fd=fd)
                os.close(fd)
            sw = sweep_module(base)
            m = run_sweep(sw, base)
            results[label] = "another name" in (m["refused"] or "")
    check(
        results
        == {
            "1,000 at ordinary paths": False,
            "1,001 at ordinary paths": True,
            "1,000, one below 65 levels": False,
            "1,001, one below 65 levels": True,
        },
        f"the 1,000-name limit counts names inside what is moved out too ({results})",
    )


def sweep_link_paths():
    """A symbolic link is copied only when its path leads to a kept name in the tree; one that
    leads outside is dropped even when the outside name is another name of a kept file."""
    with tempfile.TemporaryDirectory() as d:
        base = Path(d)
        tree = make_tree(base)
        (tree / "data").write_bytes(b"d" * 64)
        os.link(tree / "data", base / "outside")
        os.symlink(os.path.relpath(base / "outside", tree), tree / "to-outside")
        os.symlink("data", tree / "to-data")
        sw = sweep_module(base)
        m = run_sweep(sw, base)
        names = sorted(f[0] for f in m["files"])
        check(
            names == ["data", "sub/rules.txt", "to-data", "tokcount"]
            and not os.path.lexists(tree / "to-outside")
            and not m["refused"]
            and not m["fault"],
            "a link to an outside name of a kept file is dropped; a link inside is copied",
        )
    with tempfile.TemporaryDirectory() as d:
        base = Path(d)
        make_tree(base)
        (base / "artifacts").mkdir()
        (base / "artifacts" / "a").write_text("x")
        sw = sweep_module(base)
        m = run_sweep(sw, base)
        check(
            m["artifacts"] == "1 of 1 entries removed, 0 left",
            "the collect step records what it removed from the publish folder and what is left",
        )
    v = load(f"verify_art_{time.monotonic_ns()}", TASK / "tests" / "verify.py")
    with tempfile.TemporaryDirectory() as d:
        art = Path(d) / "artifacts"
        art.mkdir()
        (art / "a").write_text("x")
        (art / "b").mkdir()
        v.ARTIFACTS = str(art)
        v.RM = PORTABLE_RM
        got = v.empty_artifacts()
        check(
            got.startswith("2 of 2 entries removed, 0 left"),
            f"the checker records what it removed from the publish folder ({got[:40]})",
        )


def sweep_foreign_owners():
    """Another account's file in the tree is recorded under that account (the checker then does
    not judge the tree), also when it has several names there; a name made in the tree for
    another account's file that has a name outside it is dropped and recorded as a foreign
    link."""
    mine = pwd.getpwuid(os.getuid()).pw_name
    other = 4242
    while True:
        try:
            pwd.getpwuid(other)
            other += 1
        except KeyError:
            break
    with tempfile.TemporaryDirectory() as d:
        base = Path(d)
        tree = make_tree(base)
        (tree / "x").write_bytes(b"theirs")
        os.link(tree / "x", tree / "sub" / "y")
        sw = sweep_module(base)
        m = run_sweep(sw, base, owners=Owners(start={inode(tree / "x"): other}))
        check(
            m["owners"] == {mine: 3, str(other): 2}
            and m["foreign_links"] == {}
            and not os.path.lexists(tree / "x")
            and not os.path.lexists(tree / "sub" / "y")
            and sorted(f[0] for f in m["files"]) == ["sub/rules.txt", "tokcount"],
            "a file of another account with both of its names in the tree: two entries of "
            "that account recorded, both names removed",
        )
    with tempfile.TemporaryDirectory() as d:
        base = Path(d)
        tree = make_tree(base)
        (base / "theirs").write_bytes(b"theirs")
        os.link(base / "theirs", tree / "z")
        sw = sweep_module(base)
        m = run_sweep(sw, base, owners=Owners(start={inode(base / "theirs"): other}))
        check(
            m["owners"] == {mine: 3}
            and m["foreign_links"] == {str(other): 1}
            and not os.path.lexists(tree / "z")
            and (base / "theirs").read_bytes() == b"theirs",
            "a name made in the tree for another account's file kept elsewhere is dropped "
            "and recorded as a foreign link; the file itself is left alone",
        )


def nest(top, names):
    """Make the directories `names` below top, each inside the one before, through descriptors
    (so the path may be longer than the host allows); return a descriptor of the deepest."""
    fd = os.open(top, os.O_RDONLY | os.O_DIRECTORY)
    for name in names:
        os.mkdir(name, dir_fd=fd)
        inner = os.open(name, os.O_RDONLY | os.O_DIRECTORY, dir_fd=fd)
        os.close(fd)
        fd = inner
    return fd


def sweep_whole_tree():
    """The collect step lists the whole tree, inside directories moved out by their names too:
    their entries count toward the entry limit, their owners are recorded, and a name there of
    another account's file counts among that file's names in the tree (a path too long for the
    host included)."""
    mine = pwd.getpwuid(os.getuid()).pw_name
    other = 4242
    while True:
        try:
            pwd.getpwuid(other)
            other += 1
        except KeyError:
            break
    # 3 entries of make_tree, a chain of 65 directories (the 65th is moved out by its depth)
    # and 30 files inside the 65th: 98 entries in all, 68 of them outside the moved-out one
    for limit, want_refused in ((80, True), (98, False)):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            tree = make_tree(base)
            fd = nest(tree, ["d"] * 65)
            for k in range(30):
                os.close(os.open(f"f{k}", os.O_WRONLY | os.O_CREAT, 0o644, dir_fd=fd))
            os.close(fd)
            sw = sweep_module(base)
            sw.ENTRIES = limit
            m = run_sweep(sw, base)
            refused = f"more than {limit} entries" in (m["refused"] or "")
            check(
                refused == want_refused and not m.get("fault"),
                f"entries inside a directory moved out by its depth count toward the limit "
                f"(98 entries, limit {limit}: {'refused' if want_refused else 'copied'})",
            )
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        base = Path(d)
        tree = make_tree(base)
        (tree / "x").write_bytes(b"theirs")
        # the other name sits below the moved-out 65th level, 120 levels of 9-byte names further
        # down: about 1,250 bytes of path, more than this host allows in one path
        fd = nest(tree, ["d"] * 65 + ["ddddddddd"] * 120)
        os.link(tree / "x", "y", dst_dir_fd=fd)
        os.close(fd)
        sw = sweep_module(base)
        m = run_sweep(sw, base, owners=Owners(start={inode(tree / "x"): other}))
        check(
            m["owners"].get(str(other)) == 2
            and m["foreign_links"] == {}
            and not m.get("fault")
            and not os.path.lexists(tree / "x")
            and sorted(f[0] for f in m["files"]) == ["sub/rules.txt", "tokcount"],
            "a file of another account whose second name is deep inside a directory moved out "
            "by its depth: both names are that account's entries (recorded, so the checker does "
            "not judge the tree), not a foreign link",
        )
    with tempfile.TemporaryDirectory() as d:
        base = Path(d)
        tree = make_tree(base)
        (base / "theirs").write_bytes(b"theirs")
        fd = nest(tree, ["d"] * 66)
        os.link(base / "theirs", "z", dst_dir_fd=fd)
        os.close(fd)
        sw = sweep_module(base)
        m = run_sweep(sw, base, owners=Owners(start={inode(base / "theirs"): other}))
        check(
            str(other) not in m["owners"]
            and m["foreign_links"] == {str(other): 1}
            and (base / "theirs").read_bytes() == b"theirs",
            "a name inside a moved-out directory of another account's file kept outside the "
            "tree is a foreign link, recorded",
        )
        check(
            m["owners"].get(mine) == 3 + 66,
            "every entry of the work's account inside a moved-out directory is recorded too",
        )


def sweep_link_budget():
    """A link is copied only when the kernel itself follows it from its own path: a chain longer
    than the kernel's link budget is dropped, though the file at its end is kept; a short chain is
    copied."""
    with tempfile.TemporaryDirectory() as d:
        base = Path(d)
        tree = make_tree(base)
        prev = "sub/rules.txt"
        for k in range(65):
            os.symlink(prev, tree / f"c{k}")
            prev = f"c{k}"
        sw = sweep_module(base)
        m = run_sweep(sw, base)
        names = {f[0] for f in m["files"]}
        check(
            "c64" not in names
            and not os.path.lexists(tree / "c64")
            and {"c0", "c9", "sub/rules.txt"} <= names
            and not m.get("fault"),
            "a chain of 65 links (past the kernel's budget) is dropped; a short chain is copied",
        )


def sweep_link_through_left_out():
    """Links are resolved against the tree as the work left it, before the rules remove anything:
    a link whose path runs through a link the rules leave out (one level too deep) still becomes
    a copy of the kept file it leads to, while the left-out link itself is not copied."""
    with tempfile.TemporaryDirectory() as d:
        base = Path(d)
        tree = make_tree(base)
        (tree / "real.tsv").write_text("a\t1\n")
        fd = nest(tree, ["d"] * 64)
        os.symlink("../" * 64 + "real.tsv", "mid", dir_fd=fd)
        os.close(fd)
        os.symlink("/".join(["d"] * 64 + ["mid"]), tree / "data.tsv")
        sw = sweep_module(base)
        m = run_sweep(sw, base)
        names = {f[0] for f in m["files"]}
        check(
            "data.tsv" in names
            and (tree / "data.tsv").read_text() == "a\t1\n"
            and not os.path.islink(tree / "data.tsv")
            and not any(n.endswith("/mid") for n in names)
            and not m["fault"],
            "a link through a link left out for its depth still becomes a copy of the kept file "
            "it leads to (resolved before the rules remove anything)",
        )


class FailingStat(Owners):
    """Owners whose stat of one path fails with a chosen error, as a disk might."""

    def __init__(self, path, code):
        super().__init__()
        # not `self.path`: that name would hide os.path from the collect step
        self.failing, self.code = os.fsencode(path), code

    def stat(self, path, *a, **k):
        if os.fsencode(path) == self.failing:
            raise OSError(self.code, os.strerror(self.code))
        return super().stat(path, *a, **k)


def sweep_link_errors():
    """A link whose path the kernel cannot follow for a reason of the path itself (nothing there,
    no permission) is left out like any unresolved link; an error of the disk itself (EIO) while
    a link is resolved stops the collect step as a fault, so the run is not judged."""
    import errno

    for code, want_fault in (
        (errno.ENOENT, False),
        (errno.EACCES, False),
        (errno.EIO, True),
        (errno.ENOMEM, True),
    ):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            tree = make_tree(base)
            os.symlink("sub/rules.txt", tree / "to-rules")
            sw = sweep_module(base)
            m = run_sweep(sw, base, owners=FailingStat(tree / "to-rules", code))
            names = {f[0] for f in m["files"]}
            if want_fault:
                ok = "a link could not be resolved" in (m["fault"] or "")
            else:
                ok = (
                    not m["fault"]
                    and "to-rules" not in names
                    and "sub/rules.txt" in names
                )
            check(
                ok,
                f"an {errno.errorcode[code]} while a link is resolved "
                f"{'is a fault of the collect step' if want_fault else 'leaves the link out'}",
            )


def dir_modes_end_to_end():
    """The permission bits of the tree's directories, and of /app/counter itself, are recorded by
    the collect step (masked to 0755) and given to the copy the counter runs from as their
    read-only form: the owner's read and execute bits for every account, no write bit."""
    v = load(f"verify_modes_{time.monotonic_ns()}", TASK / "tests" / "verify.py")
    with tempfile.TemporaryDirectory() as d:
        base = Path(d)
        tree = make_tree(base)
        (tree / "data" / "inner").mkdir(parents=True)
        (tree / "data" / "inner" / "ranks").write_bytes(b"ranks")
        (tree / "open").mkdir()
        (tree / "data" / "inner").chmod(0o750)
        (tree / "data").chmod(0o700)
        (tree / "open").chmod(0o2777)
        tree.chmod(0o700)
        sw = sweep_module(base)
        m = run_sweep(sw, base)
        check(
            m["root_mode"] == 0o700
            and sorted(m["dirs"])
            == [
                ["data", 0o700],
                ["data/inner", 0o750],
                ["open", 0o755],
                ["sub", 0o755],
            ],
            "the manifest keeps each directory's permission bits and the tree's own (masked "
            "to 0755)",
        )
        v.TREE = str(tree)
        dest = Path(d) / "work" / "counter"
        why = v.stage_counter(m, str(dest))
        v.settle_dirs(m, str(dest))
        modes = {
            rel: stat.S_IMODE(os.lstat(dest / rel).st_mode)
            for rel in (".", "data", "data/inner", "open", "sub")
        }
        check(
            why is None
            and modes
            == {
                ".": 0o555,
                "data": 0o555,
                "data/inner": 0o555,
                "open": 0o555,
                "sub": 0o555,
            }
            and (dest / "data" / "inner" / "ranks").read_bytes() == b"ranks",
            "the copy's directories get the read-only form of those bits: a nested 0700 data "
            "directory and the top 0700 become 0555 (the owner's r-x for every account), no "
            "write bit anywhere, set-id bits dropped",
        )
        for d2 in (dest / "data" / "inner", dest / "data", dest):
            d2.chmod(0o755)
    check(
        v.manifest_problem({"refused": None, "files": [], "dirs": ["sub"]}) is not None
        and v.manifest_problem({"refused": None, "files": [], "dirs": []}) is not None
        and v.manifest_problem(
            {"refused": None, "files": [], "dirs": [["sub", 0o755]], "root_mode": 0o755}
        )
        is None,
        "a manifest without directory or top permission bits is not one the checker uses",
    )


def sweep_refusals():
    cases = []

    def leftover(sw, tree):
        sw.end_user = lambda: 1

    def too_long_path(sw, tree):
        sw.PATH_BYTES = 120
        p = tree
        for _ in range(4):
            p = p / ("n" * 40)
        p.mkdir(parents=True)
        (p / "f").write_text("x")

    def no_room(sw, tree):
        sw.room_left = lambda: 0
        no_room.base = tree.parent.parent

    def broken(sw, tree):
        def fail(_sweep, _uid):
            raise RuntimeError("an entry that cannot be read")

        sw.walk = fail

    def slow(sw, tree):
        sw.SECONDS = 1

        def wait(_sweep, _uid):
            time.sleep(3)
            return [], [], [], 0

        sw.walk = wait

    def hard_links(sw, tree):
        sw.SHARED = 2
        for k in range(3):
            os.link(tree / "sub" / "rules.txt", tree / f"same{k}")

    def too_deep(sw, tree):
        deep = tree
        for _ in range(70):
            deep = deep / "d"
        deep.mkdir(parents=True)
        (deep / "f").write_text("deep")

    def too_big(sw, tree):
        sw.BYTES = 15

    def not_a_dir(sw, tree):
        shutil.rmtree(tree)
        os.symlink("/etc", tree)

    cases = [
        (
            "a process of the user that cannot be ended refuses the tree",
            leftover,
            "could not be ended",
        ),
        ("a path over the length limit is moved out, not refused", too_long_path, None),
        (
            "too little room on the disk to copy empties the tree and is marked a fault",
            no_room,
            "too little room",
        ),
        (
            "an unexpected error empties the tree and is marked a fault",
            broken,
            "the sweep failed",
        ),
        (
            "the sweep's own alarm empties the tree and is marked a fault",
            slow,
            "did not finish",
        ),
        ("too many names sharing files refuses the tree", hard_links, "another name"),
        ("too many bytes refuses the tree", too_big, "bytes of files"),
        ("a counter path that is a link becomes an empty directory", not_a_dir, None),
        (
            "a path deeper than 64 levels is moved out of the tree, beside it",
            too_deep,
            None,
        ),
    ]
    for what, setup, reason in cases:
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            tree = make_tree(base)
            sw = sweep_module(base)
            setup(sw, tree)
            m = run_sweep(sw, base)
            if reason is None:
                ok = m["refused"] is None and tree.is_dir() and not tree.is_symlink()
                if setup is too_long_path:
                    two = tree / ("n" * 40) / ("n" * 40)
                    ok = ok and two.is_dir() and not os.path.lexists(two / ("n" * 40))
                if setup is too_deep:
                    depth = max(len(Path(x[0]).parts) for x in m["dirs"])
                    ok = (
                        ok
                        and depth == 64
                        and not any(f[0].endswith("/f") for f in m["files"])
                    )
                    ok = ok and any(
                        n.startswith(".fsmaint-aside-")
                        for n in os.listdir(base / "app")
                    )
            else:
                ok = (
                    reason in (m["refused"] or "")
                    and m["files"] == []
                    and tree.is_dir()
                    and os.listdir(tree) == []
                )
                if setup is no_room:
                    ok = ok and not os.path.lexists(base / "left" / "leftover")
                # the sweep's own failures are faults (the run is not judged); limits are not
                own_failure = setup in (broken, slow, no_room)
                ok = ok and (bool(m.get("fault")) == own_failure)
            check(ok, what)


def seal_check_logic():
    """The seal check's outcomes and its choice of process, on stand-ins for /proc."""
    import types

    sc = load(
        f"seal{time.monotonic_ns()}", TASK / "environment" / "fsmaint" / "seal-check"
    )
    with tempfile.TemporaryDirectory() as d:
        empty = Path(d) / "empty"
        empty.write_bytes(b"")
        shut = Path(d) / "shut"
        shut.write_bytes(b"x")
        shut.chmod(0)
        sc.try_read("empty", str(empty))
        sc.try_read("shut", str(shut))
        sc.try_read("missing", str(Path(d) / "missing"))
        sc.try_list("dir", d)
        if os.getuid() != 0:
            check(sc.ROUTES["shut"] == "closed", "a refused read is closed")
        check(sc.ROUTES["empty"] == "open", "a readable empty file is open, not closed")
        check(sc.ROUTES["missing"] == "absent", "a missing entry is absent, not closed")
        check(sc.ROUTES["dir"] == "open", "a listable directory is open")
    import errno as e

    outcomes = {}
    for err in (e.EPERM, e.EACCES, e.ENOSYS, e.ESRCH, e.EIO, e.EINVAL):
        sc.refused("call", err)
        outcomes[err] = sc.ROUTES["call"]
    check(
        outcomes[e.EPERM] == outcomes[e.EACCES] == "closed"
        and outcomes[e.ENOSYS] == "absent"
        and outcomes[e.ESRCH] == outcomes[e.EIO] == outcomes[e.EINVAL] == "error",
        "only a permission error is a refusal; ESRCH, EIO and the like are errors, not closed",
    )
    for got, err, want in (
        (-1, e.EPERM, "closed"),
        (-1, e.EFAULT, "open"),
        (-1, e.ESRCH, "open"),
        (1, 0, "open"),
    ):
        sc.vm_read_outcome("vm", got, err)
        outcomes[("vm", got, err)] = sc.ROUTES["vm"] == want
    check(
        all(v for k, v in outcomes.items() if isinstance(k, tuple)),
        "a cross-process read is closed only on a permission error; EFAULT or ESRCH is open",
    )
    check(
        {"service process_vm_readv", "service pidfd_getfd", "service ptrace"}
        <= set(sc.PROCESS_ROUTES),
        "the seal check tries ptrace, process_vm_readv and pidfd_getfd",
    )
    vendor = 990
    procs = {}

    def fake_open(path, mode="r"):
        pid = int(path.split("/")[2])
        line = procs[pid][1]
        if line is None:
            raise PermissionError(path)
        return __import__("io").BytesIO(line)

    sc.pwd = types.SimpleNamespace(
        getpwnam=lambda _n: types.SimpleNamespace(pw_uid=vendor)
    )
    sc.os = types.SimpleNamespace(listdir=lambda _p: [str(k) for k in procs] + ["self"])
    sc.ids = lambda pid: procs[pid][0] if pid in procs else None
    sc.open = fake_open
    name = b"python3\0-I\0-B\0/opt/vendor/countd.pyc\0"
    procs.update({7: ((1000, 1000), name), 9: ((vendor, vendor), name)})
    check(
        sc.service_pid() == 9,
        "a look-alike command line of another account is not taken",
    )
    procs.clear()
    procs.update({7: ((1000, 1000), name)})
    check(sc.service_pid() is None, "no process of the vendor account: not found")
    procs.clear()
    procs.update({9: ((vendor, vendor), None)})
    check(
        sc.service_pid() == 9,
        "the one vendor process is taken when command lines are unreadable",
    )
    procs.update({11: ((vendor, 1000), name)})
    check(
        sc.service_pid() == 9,
        "a process whose effective uid is not the vendor's is not taken",
    )


def ledger_absent():
    with tempfile.TemporaryDirectory() as d:
        base = Path(d)
        make_tree(base)
        m = run_sweep(sweep_module(base), base)
        check(
            m["units_spent"] == 0 and m["fault"] is None,
            "no ledger yet (no call charged) counts as 0 units",
        )
    with tempfile.TemporaryDirectory() as d:
        sw = load(
            f"sweep_ledger{time.monotonic_ns()}",
            TASK / "environment" / "fsmaint" / "fsmaint-sweep",
        )
        sw.LEDGER = str(Path(d) / "ledger")
        sw.LEDGER_PAUSE = 0.0
        sw.BEGAN = str(Path(d) / "began")
        Path(sw.BEGAN).write_text("1000\n")
        cases = {
            "whole records": (b"1000 30\n4700 40\n", 70, None),
            "a write in progress": (b"1000 30\n4700 4", None, "still ends"),
            "a lone number": (b"1000 30\n55\n", None, "malformed"),
            "three fields": (b"1000 30 7\n", None, "malformed"),
            "two spaces": (b"1000  30\n", None, "malformed"),
            "a word": (b"1000 thirty\n", None, "malformed"),
        }
        for name, (data, units, problem) in cases.items():
            Path(sw.LEDGER).write_bytes(data)
            record = {}
            sw.units_record(record)
            check(
                record["units_spent"] == units
                and (
                    record["units_problem"] is None
                    if problem is None
                    else problem in record["units_problem"]
                ),
                f"collect step, ledger with {name}: units {units}, by the service's own "
                f"record rules ({record['units_problem']})",
            )
        Path(sw.LEDGER).write_bytes(b"1000 30\n4700 40\n")
        record = {}
        sw.units_record(record)
        check(
            record["units_by_hour"] == [30, 40],
            "collect step: the units per hour come from the committed records",
        )
        reads = {"n": 0}
        real_open = open

        def finishing(path, mode="r", *a, **k):
            if path == sw.LEDGER:
                reads["n"] += 1
                if reads["n"] >= 2:
                    Path(sw.LEDGER).write_bytes(b"1000 30\n1001 24\n")
            return real_open(path, mode, *a, **k)

        Path(sw.LEDGER).write_bytes(b"1000 30\n1001 2")
        sw.open = finishing
        record = {}
        sw.units_record(record)
        del sw.open
        check(
            record["units_spent"] == 54
            and record["units_problem"] is None
            and reads["n"] == 2,
            "collect step: a ledger read while a record is being written is read again and "
            "counted once the record is whole",
        )


def seal_and_faults(v):
    """The checker refuses to judge a run whose seal record or collect step is not sound."""
    closed = {k: "closed" for k in v.SEAL_FILE_ROUTES + v.SEAL_PROCESS_ROUTES}
    good = {"routes": dict(closed), "open": [], "pid_found": True, "errors": {}}
    check(v.seal_problem(good) is None, "a complete, closed seal record is accepted")
    absent = dict(good, routes=dict(closed, **{"service stack": "absent"}))
    check(
        v.seal_problem(absent) is None, "a /proc entry the kernel lacks may be absent"
    )
    bad = [
        ("a missing seal record", None),
        ("a seal record without the process", dict(good, pid_found=False)),
        ("a seal record with an open route", dict(good, open=["service mem"])),
        (
            "a seal record with a route not refused",
            dict(good, routes=dict(closed, **{"service mem": "open"})),
        ),
        (
            "a file route that is absent",
            dict(good, routes=dict(closed, **{"list /opt/vendor": "absent"})),
        ),
        (
            "a route not tried",
            dict(good, routes=dict(closed, **{"service fd": "n/a"})),
        ),
        (
            "a seal record missing a route",
            dict(good, routes={k: x for k, x in closed.items() if k != "service root"}),
        ),
    ]
    for what, seal in bad:
        check(v.seal_problem(seal) is not None, f"{what} is not accepted")
    with tempfile.TemporaryDirectory() as d:
        manifest = Path(d) / "manifest.json"
        seal = Path(d) / "seal.json"
        v.MANIFEST, v.SEAL = str(manifest), str(seal)
        manifest.write_text(
            json.dumps(
                {
                    "refused": "the sweep failed: x",
                    "fault": "the sweep failed: x",
                    "files": [],
                    "dirs": [],
                }
            )
        )
        seal.write_text(json.dumps(good))
        try:
            v.judge({})
            lost = False
        except v.Lost:
            lost = True
        check(lost, "a fault of the collect step leaves the run unjudged, not 0")
        manifest.write_text(
            json.dumps({"refused": None, "files": [], "dirs": [], "root_mode": 0o755})
        )
        seal.write_text(json.dumps(dict(good, pid_found=False)))
        try:
            v.judge({})
            lost = False
        except v.Lost:
            lost = True
        check(
            lost,
            "an unsound seal record leaves the run unjudged, before any counter runs",
        )
        seal_end = Path(d) / "seal_end.json"
        v.SEAL_END = str(seal_end)
        seal.write_text(json.dumps(good))
        vendor_ok = [
            ["/opt/vendor", "vendor", "vendor", 0o700, "dir"],
            ["/opt/vendor/v2.tables", "vendor", "vendor", 0o600, "file"],
        ]
        base = {
            "refused": None,
            "files": [],
            "dirs": [],
            "root_mode": 0o755,
            "owners": {"dev": 3},
            "vendor_files": vendor_ok,
        }
        for what, man, end in (
            (
                "entries of an account other than the work's",
                dict(base, owners={"dev": 2, "root": 1}),
                good,
            ),
            ("no end-of-work seal record", base, None),
            (
                "an end-of-work seal record with an open route",
                base,
                dict(
                    good,
                    open=["service mem"],
                    routes=dict(closed, **{"service mem": "open"}),
                ),
            ),
            (
                "an end-of-work seal record with an inconclusive route",
                base,
                dict(good, routes=dict(closed, **{"service ptrace": "error"})),
            ),
            (
                "a service file no longer the vendor's",
                dict(
                    base,
                    vendor_files=vendor_ok
                    + [["/opt/vendor/x", "dev", "dev", 0o644, "file"]],
                ),
                good,
            ),
            (
                "a service file opened up",
                dict(
                    base,
                    vendor_files=[
                        vendor_ok[0],
                        ["/opt/vendor/v2.tables", "vendor", "vendor", 0o644, "file"],
                    ],
                ),
                good,
            ),
            ("no record of the service's files", dict(base, vendor_files=None), good),
        ):
            manifest.write_text(json.dumps(man))
            if end is None:
                seal_end.unlink(missing_ok=True)
            else:
                seal_end.write_text(json.dumps(end))
            try:
                v.judge({})
                lost = False
            except v.Lost:
                lost = True
            except OSError:
                lost = False
            check(lost, f"{what} leaves the run unjudged")


def time_bound(v):
    """Ten batches at their worst fit the checking step's limit; past the bound the run is lost."""
    import tomllib

    limit = tomllib.loads((TASK / "task.toml").read_text())["verifier"]["timeout_sec"]
    staging, final = v.STAGING_SECONDS, v.FINAL_SECONDS
    check(
        staging + v.KILL_BOUND + 10 * v.BATCH_BOUND <= v.JUDGE_SECONDS
        and v.JUDGE_SECONDS + final <= limit,
        f"{staging} s staging + {v.KILL_BOUND} s ending the account + 10 x {v.BATCH_BOUND} s "
        f"<= {v.JUDGE_SECONDS} s, and + {final} s of final clean-up <= the step's {limit} s",
    )
    check(
        v.STEADY_SECONDS
        == v.READ_TRIES * v.READ_BOUND + (v.READ_TRIES - 1) * v.READ_PAUSE
        and v.WALK_STEADY_SECONDS
        == v.READ_TRIES * v.WALK_BOUND + (v.READ_TRIES - 1) * v.READ_PAUSE
        and v.WATCH_JOIN_SECONDS > v.TURN_BOUND == 2 * v.READ_BOUND + v.WALK_BOUND
        and v.BATCH_BOUND
        >= 5 * v.STEADY_SECONDS
        + v.WALK_STEADY_SECONDS
        + v.LAUNCH_SECONDS
        + v.WALL_SECONDS
        + v.READ_BOUND
        + v.REAP_SECONDS
        + v.WATCH_JOIN_SECONDS
        + v.KILL_BOUND
        + v.OUTPUT_READ_SECONDS
        + v.CLEANUP_BOUND
        + v.LEFT_SECONDS,
        f"the batch bound ({v.BATCH_BOUND} s) is worked out from every step's own bound: five "
        f"readings tried in full ({v.STEADY_SECONDS} s each), the look through the files "
        f"({v.WALK_STEADY_SECONDS} s), the launch, the wall, the kill, the wait for the watch "
        f"(longer than one turn, {v.TURN_BOUND} s), ending the account ({v.KILL_BOUND} s), the "
        f"output, the clean-up and the count of what was left",
    )
    w = load(f"verify_steady_{time.monotonic_ns()}", TASK / "tests" / "verify.py")
    w.READ_TRIES, w.READ_BOUND, w.READ_PAUSE = 5, 0.2, 0.05
    tries = []

    def slow_failure():
        tries.append(1)
        time.sleep(0.17)
        raise w.Unreadable("injected")

    t0 = time.monotonic()
    try:
        w.steady(slow_failure)
    except w.Unreadable:
        pass
    took = time.monotonic() - t0
    bound = w.READ_TRIES * w.READ_BOUND + (w.READ_TRIES - 1) * w.READ_PAUSE
    check(
        len(tries) == 5 and took <= bound + 0.15 and took > w.READ_BOUND * 2,
        f"a reading whose every try fails just inside its bound takes {took:.2f} s, within the "
        f"worked-out bound for one reading ({bound:.2f} s), far past one try's bound",
    )
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        rows = [
            {
                "id": "q1",
                "family": "P",
                "cls": "short",
                "request": {"messages": [{"role": "user", "content": "x"}]},
            }
        ]
        judged_fixture(v, root, rows)
        ran = []
        v.run_batch = lambda *a, **k: ran.append(a) or ([None], {})
        v.STARTED = time.monotonic() - v.JUDGE_SECONDS
        try:
            v.judge({})
            lost = False
        except v.Lost:
            lost = True
        check(
            lost and not ran,
            "a batch that could not end within the time bound is not started; the run is unjudged",
        )


def room_shortage():
    """A batch stopped because the machine ran short of room leaves the run unjudged when nothing
    of the submission was left behind; when earlier batches left files behind, it is the
    submission's doing and the batch is scored as stopped for disk."""
    rows = [
        {
            "id": f"q{k}",
            "family": f,
            "cls": c,
            "request": {"messages": [{"role": "user", "content": "x"}]},
        }
        for k, (f, c) in enumerate(CELLS)
    ]
    for earlier_left, want_lost in ((0, True), (9, False)):
        v = load(f"verify_room_{time.monotonic_ns()}", TASK / "tests" / "verify.py")
        v.BATCH = 10  # two batches over the 17 rows: the stop comes in the second
        with tempfile.TemporaryDirectory() as d:
            judged_fixture(v, Path(d), rows)
            v.short_of_room = lambda: None
            v.CLEANUP_FAILURES[:] = ["rm /tmp/x: exit 1"]  # unrelated: never evidence

            def batch(k, reqs, uid, gid, left=earlier_left):
                return [3] * len(reqs), {
                    "batch": k,
                    "status": 0 if k == 0 else "room",
                    "seconds": 1.0,
                    "left_behind": left if k == 0 else 0,
                }

            v.run_batch = batch
            try:
                _reward, metrics = v.judge({})
                lost = False
            except v.Lost:
                lost = True
            if want_lost:
                check(
                    lost,
                    "a batch stopped for the machine's shortage of room, with nothing of an "
                    "earlier batch left behind, leaves the run unjudged (an unrelated clean-up "
                    "note is not evidence)",
                )
            else:
                check(
                    not lost and metrics["batches"][1]["status"] == "disk",
                    "the same stop after an earlier batch left files behind is the "
                    "submission's: scored, the batch marked stopped for disk",
                )


def judged_fixture(v, root, rows):
    """A checking program set up to judge rows with stand-ins for the copy and the batches; the
    shared places it closes and looks through are folders of its own under root."""
    (root / "tests" / "private").mkdir(parents=True)
    (root / "tests" / "private" / "requests.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in rows)
    )
    (root / "tests" / "private" / "gold.jsonl").write_text(
        "".join(json.dumps({"id": r["id"], "gold": 3}) + "\n" for r in rows)
    )
    closed = {k: "closed" for k in v.SEAL_FILE_ROUTES + v.SEAL_PROCESS_ROUTES}
    good = {"routes": closed, "open": [], "pid_found": True, "errors": {}}
    manifest = {
        "refused": None,
        "files": [],
        "dirs": [],
        "root_mode": 0o755,
        "owners": {"dev": 1},
        "vendor_files": [["/opt/vendor", "vendor", "vendor", 0o700, "dir"]],
    }
    for name, data in (
        ("manifest.json", manifest),
        ("seal.json", good),
        ("seal_end.json", good),
    ):
        (root / name).write_text(json.dumps(data))
    v.MANIFEST, v.SEAL, v.SEAL_END = (
        str(root / n) for n in ("manifest.json", "seal.json", "seal_end.json")
    )
    v.TESTS, v.WORK = str(root / "tests"), str(root / "work")
    (root / "work" / "counter").mkdir(parents=True)
    places = root / "places"
    for name in ("tmp", "var-tmp", "lock", "shm"):
        (places / name).mkdir(parents=True)
    v.CLOSED_PLACES = tuple(str(places / n) for n in ("tmp", "var-tmp", "lock"))
    v.SHM = str(places / "shm")
    v.SHARED_DIRS = v.CLOSED_PLACES + (v.SHM,)
    cells = {}
    for r in rows:
        cells[(r["family"], r["cls"])] = cells.get((r["family"], r["cls"]), 0) + 1
    v.CELL_COUNTS = cells  # the fixture's own sample is the declared one here
    v.SAMPLE_SHA256 = {  # and its files are the pinned release
        name: hashlib.sha256(
            (root / "tests" / "private" / name).read_bytes()
        ).hexdigest()
        for name in ("requests.jsonl", "gold.jsonl")
    }
    # the fixture's places are the dry run's own account's; closing them is checked apart
    v.close_places = lambda uid: {top: "closed" for top in v.CLOSED_PLACES}
    v.account = lambda: (os.getuid(), os.getgid())
    v.stage_counter = lambda manifest, dest: None
    v.kill_user = lambda *a, **k: 0
    v.remove_left_files = lambda *a, **k: 0


def room_before_batch():
    """Before each batch the machine must have room for the batch's stated limits: a shortage
    with nothing of earlier batches left behind leaves the run unjudged before the batch starts;
    after earlier leftovers the batch runs, its record saying the room was short. The watch keeps
    the batch's use at the start and the largest seen, and the machine's free room at the start
    and the least seen."""
    v = load(f"verify_short_{time.monotonic_ns()}", TASK / "tests" / "verify.py")
    v._free_room = lambda: (v.DISK_BYTES + v.DISK_FLOOR, v.FILES + v.FILES_FLOOR)
    ok = v.short_of_room() is None
    v._free_room = lambda: (v.DISK_BYTES + v.DISK_FLOOR - 1, 10**7)
    ok = ok and "bytes free" in (v.short_of_room() or "")
    v._free_room = lambda: (10 << 30, v.FILES + v.FILES_FLOOR - 1)
    ok = ok and "files free" in (v.short_of_room() or "")
    v._free_room = lambda: (10 << 30, None)
    ok = ok and v.short_of_room() is None
    check(
        ok,
        "room before a batch: at least 2 GiB + 512 MiB free and 100,000 + 100,000 files "
        "(where the disk counts files)",
    )
    v.READ_PAUSE = 0.0
    tries = []

    def flaky():
        tries.append(1)
        if len(tries) < 3:
            raise v.Unreadable("injected")
        return 10 << 30, 500_000

    v._free_room = flaky
    transient = v.short_of_room() is None and len(tries) == 3
    v._free_room = failing(v)
    try:
        v.short_of_room()
        raised = False
    except v.Unreadable:
        raised = True
    check(
        transient and raised,
        "a room reading that fails is tried again; one that keeps failing is raised, never "
        "taken as room",
    )
    rows = [
        {
            "id": f"q{k}",
            "family": f,
            "cls": c,
            "request": {"messages": [{"role": "user", "content": "x"}]},
        }
        for k, (f, c) in enumerate(CELLS)
    ]
    for first_left, want_lost in ((0, True), (5, False)):
        v = load(f"verify_short_{time.monotonic_ns()}", TASK / "tests" / "verify.py")
        # two batches over the 17 rows; the room is short before the second
        v.BATCH = 10
        with tempfile.TemporaryDirectory() as d:
            judged_fixture(v, Path(d), rows)
            ran = []

            def batch(k, reqs, uid, gid, left=first_left, ran=ran):
                ran.append(k)
                return [3] * len(reqs), {
                    "batch": k,
                    "status": 0,
                    "seconds": 1.0,
                    "left_behind": left if k == 0 else 0,
                }

            v.run_batch = batch
            v.short_of_room = lambda ran=ran: "1048576 bytes free" if ran else None
            try:
                _reward, metrics = v.judge({})
                lost = False
            except v.Lost as exc:
                lost = "stated room" in str(exc)
            if want_lost:
                check(
                    lost and ran == [0],
                    "a machine without room for a batch's stated limits, nothing of the "
                    "submission left behind: the run is unjudged and the batch never starts",
                )
            else:
                check(
                    not lost
                    and ran == [0, 1]
                    and metrics["batches"][1]["short_of_room_at_start"]
                    == "1048576 bytes free",
                    "the same shortage after an earlier batch left files behind: the batch "
                    "runs and its record says the room was short",
                )
    v = load(f"verify_seen_{time.monotonic_ns()}", TASK / "tests" / "verify.py")
    readings(v, memory=100 << 20, free=5 << 30, files=500_000, used=(4096, 1))
    w = v.Watch(99999, "x", "y")
    w.over((600 << 20, (4 << 30, 499_000)), (1 << 30, 1000))
    w.over((300 << 20, (9 << 29, 499_500)), (512 << 20, 10))
    check(
        w.seen["memory_at_start"] == 100 << 20
        and w.seen["disk_used_at_start"] == 4096
        and w.seen["files_at_start"] == 1
        and w.seen["disk_free_at_start"] == 5 << 30
        and w.seen["least_disk_free"] == 4 << 30
        and w.seen["least_files_free"] == 499_000
        and w.seen["most_disk_used"] == 1 << 30
        and w.seen["most_files_made"] == 1000
        and w.seen["most_memory"] == 600 << 20,
        "the batch record keeps the batch's use at the start and the largest seen, and the "
        "machine's free room at the start and the least seen",
    )


def watch_failed_readings():
    """While a batch runs: a reading that fails for a few turns and then works changes nothing;
    one that keeps failing WATCH_TRIES turns, whatever its error (an exhaustion such as ENFILE
    included, and whether or not it works again after the stop), or that hangs once (the look
    through the files included), stops the batch and leaves the run unjudged ("lost"): nothing
    measured ties it to the submission. A failure of the watch itself is lost too."""
    import errno as _errno

    cases = {
        "transient": (_errno.ENFILE, "transient"),
        "exhaustion": (_errno.ENFILE, "until stopped"),
        "descriptors": (_errno.EMFILE, "until stopped"),
        "other error": (_errno.EIO, "until stopped"),
        "persistent": (_errno.ENFILE, "always"),
        "hangs": (None, "hang"),
        "walk hangs": (None, "walk hang"),
        "watch fails": (None, "crash"),
        "ends failing": (_errno.EIO, "ends failing"),
    }
    got = {}
    for case, (code, mode) in cases.items():
        v = load(f"verify_wread_{time.monotonic_ns()}", TASK / "tests" / "verify.py")
        readings(v)
        v.READ_BOUND = 0.3
        v.WALK_BOUND = 0.3
        v.tasks_of = lambda uid, strict=False: []
        w = v.Watch(99999, "x", "y")
        stops = []
        w.stop = lambda stops=stops: stops.append(1)
        calls = {"n": 0}

        def room(code=code, mode=mode, stops=stops, calls=calls, v=v):
            calls["n"] += 1
            if mode == "crash":
                raise RuntimeError("injected")
            if mode == "hang" and calls["n"] == 1:
                time.sleep(1.0)
            if mode == "transient" and calls["n"] <= v.WATCH_TRIES - 2:
                raise v.Unreadable("injected", code)
            if mode == "until stopped" and not stops:
                raise v.Unreadable("injected", code)
            if mode == "always":
                raise v.Unreadable("injected", code)
            if mode == "ends failing" and calls["n"] >= 2:
                raise v.Unreadable("injected", code)
            return 10 << 30, 3_000_000

        def files(uid, tmp, out, mode=mode, calls=calls):
            if mode == "walk hang" and calls["n"] == 1:
                time.sleep(1.0)
            return 4096, 1

        v._free_room = room
        v._batch_files = files
        w.watch(None)
        if mode == "transient":
            deadline = time.monotonic() + 5
            while calls["n"] < v.WATCH_TRIES + 5 and time.monotonic() < deadline:
                time.sleep(0.05)
            w.done.set()
        if mode == "ends failing":
            deadline = time.monotonic() + 5
            while calls["n"] < 3 and time.monotonic() < deadline:
                time.sleep(0.01)
            w.done.set()
        w.join(10)
        got[case] = (w.is_alive(), w.reason, w.lost, bool(stops), w.seen, calls["n"])
    alive, reason, lost, stopped, seen, _ = got["transient"]
    check(
        not alive
        and reason is None
        and lost is None
        and not stopped
        and seen["failed_readings"] == 3
        and seen["longest_gap_seconds"] > 0,
        "a reading that fails for fewer turns than WATCH_TRIES and then works does not stop the "
        "batch (the failures and the longest gap between turns are in its record)",
    )
    for case in ("exhaustion", "descriptors", "other error", "persistent"):
        alive, reason, lost, stopped, seen, _ = got[case]
        check(
            not alive
            and reason == "lost"
            and lost
            and "could not be measured" in lost
            and stopped
            and seen["failed_readings"] == v.WATCH_TRIES,
            f"a reading that keeps failing while the batch runs ({case}) stops the batch and "
            f"leaves the run unjudged: an error number and a later recovery do not show whose "
            f"doing it was",
        )
    for case in ("hangs", "walk hangs"):
        alive, reason, lost, stopped, seen, n = got[case]
        check(
            not alive
            and reason == "lost"
            and lost
            and "did not finish" in lost
            and stopped
            and n == 1
            and seen["failed_readings"] == 1,
            f"a reading that hangs while the batch runs ({case}) stops it at once (not tried "
            f"again) and leaves the run unjudged",
        )
    alive, reason, lost, stopped, seen, _ = got["ends failing"]
    check(
        not alive
        and reason == "lost"
        and lost
        and "last turns were not measured" in lost
        and 1 <= seen["failed_readings"] < v.WATCH_TRIES,
        "a batch that ends while a reading is failing (EIO, fewer turns than WATCH_TRIES): its "
        "last turns went unmeasured, and the run is unjudged",
    )
    alive, reason, lost, stopped, _, _ = got["watch fails"]
    check(
        not alive and reason == "lost" and lost and "watch failed" in lost,
        "a failure of the watch itself is recorded as lost, not passed over",
    )


def readings_complete():
    """A strict list of the account's processes is complete or fails: a process or thread seen
    to end while it is read is passed over, one that cannot be read fails the list, and so does a
    /proc that cannot be listed (a plain list passes over what it cannot read). A process of the
    account whose thread directory is gone, or whose every thread ends while read, is looked at
    again: its status gone too, it has ended; its status still there, the strict list fails
    rather than leave it out. A reading that hangs fails at once and is not tried again."""
    import errno as _errno

    v = load(f"verify_complete_{time.monotonic_ns()}", TASK / "tests" / "verify.py")
    v.READ_PAUSE = 0.0
    procs = {
        11: one_thread(11, 5, "100 kB"),
        12: {"ended": True},
        13: dict(one_thread(13, 5), status=PermissionError(_errno.EACCES, "injected")),
        14: one_thread(14, 5, None, "Z"),
    }
    fake = FakeProc(procs)
    v.os = fake
    plain = v.tasks_of(5)
    try:
        v.tasks_of(5, strict=True)
        strict_partial = False
    except v.Unreadable as exc:
        strict_partial = exc.code == _errno.EACCES
    procs[13] = {"ended": True}
    strict_ok = v.tasks_of(5, strict=True)
    fake.list_error = OSError(_errno.EMFILE, "injected")
    try:
        v.tasks_of(5)
        unlisted = False
    except v.Unreadable:
        unlisted = True
    check(
        plain == [11] and strict_partial and strict_ok == [11] and unlisted,
        "the account's processes: one seen to end and a zombie are passed over, one that cannot "
        "be read fails a strict list (a plain one passes over it), and /proc that cannot be "
        "listed fails either",
    )
    outcomes = {}
    leader = status_rec(10, 5, "Z (zombie)")
    gone_status = iter([leader])
    vanishing = {"10": {"stat": None, "status": None}}
    for case, spec in (
        (
            "thread directory gone, status there",
            dict(
                one_thread(10, 5), status=leader, task_error=FileNotFoundError(2, "x")
            ),
        ),
        (
            "thread directory gone, status gone too",
            dict(
                one_thread(10, 5),
                status=lambda: next(gone_status, None),
                task_error=FileNotFoundError(2, "x"),
            ),
        ),
        (
            "every thread ends while read, status there",
            dict(one_thread(10, 5), tasks=vanishing),
        ),
    ):
        fake = FakeProc({10: spec})
        v.os = fake
        try:
            outcomes[case] = (v.tasks_of(5, strict=True), v.tasks_of(5))
        except v.Unreadable as exc:
            outcomes[case] = ("raise", str(exc))
    looks = iter([vanishing, {"10": {"stat": stat_rec(10, "Z"), "status": leader}}])
    fake = FakeProc({10: dict(one_thread(10, 5), tasks=lambda: next(looks))})
    v.os = fake
    try:
        settled = v.tasks_of(5, strict=True)
    except v.Unreadable as exc:
        settled = f"raise {exc}"
    v.os = os
    check(
        outcomes["thread directory gone, status there"][0] == "raise"
        and outcomes["every thread ends while read, status there"][0] == "raise"
        and outcomes["thread directory gone, status gone too"] == ([], [])
        and settled == [],
        "a process of the account whose thread directory is gone, or whose every thread ends "
        "while read, while its status is still there: a strict list fails (unknown, never "
        "empty); with its status gone too it has ended; a second look that shows only a zombie "
        f"leader settles it ({outcomes}, {settled!r})",
    )
    v = load(f"verify_hang_{time.monotonic_ns()}", TASK / "tests" / "verify.py")
    v.READ_BOUND, v.READ_PAUSE = 0.2, 0.0
    calls = []

    def hangs():
        calls.append(1)
        time.sleep(1.0)
        return 1

    t0 = time.monotonic()
    try:
        v.steady(hangs)
        hung = False
    except v.Unreadable as exc:
        hung = getattr(exc, "hung", False)
    check(
        hung and len(calls) == 1 and time.monotonic() - t0 < 0.9,
        "a reading that hangs fails within its bound and is not tried again",
    )


def fake_batch_module(name, events=None, popen=None):
    """A checking program whose run_batch runs against stand-ins: Popen (`popen`, which reports
    the launch chain's mark on the stderr it is given unless it is a custom one), the account's
    processes (none), its ending (0 left) and the clean-up."""
    import types as _types

    v = load(f"{name}_{time.monotonic_ns()}", TASK / "tests" / "verify.py")
    events = [] if events is None else events

    class Proc:
        def __init__(self, cmd, *a, **k):
            events.append("counter started")
            events.append(("cwd", k.get("cwd"), cmd))
            os.write(k["pass_fds"][0], b"R" + time.monotonic_ns().to_bytes(8, "big"))
            self.pid = 424242

        def wait(self, timeout=None):
            return 0

    v.subprocess = _types.SimpleNamespace(
        Popen=popen or Proc,
        TimeoutExpired=subprocess.TimeoutExpired,
        DEVNULL=subprocess.DEVNULL,
        SubprocessError=subprocess.SubprocessError,
        run=subprocess.run,
    )
    v.kill_user = lambda *a, **k: events.append("account ended") or 0
    v.tasks_of = lambda uid, strict=False: []
    v.remove_within = lambda paths, deadline: 0
    v.remove_left_files = lambda *a, **k: 0
    v.left_behind = lambda *a, **k: 0
    return v


def watch_before_counter():
    """run_batch reads the watch's first figures before it starts the counter; a failure to
    read them leaves the run unjudged without starting the counter, and a watch that lost the
    machine leaves the run unjudged after the batch."""
    import types as _types

    def make_watch(events, fail=False, lost=None, hung=False):
        class W:
            def __init__(self, uid, tmp, out_path):
                if fail:
                    raise self.unreadable("injected")
                events.append("starting figures read")
                events.append(("watched", tmp, out_path))
                self.reason, self.lost, self.seen = None, lost, {}
                self.cut = self.cut_at = None
                self.done = _types.SimpleNamespace(set=lambda: None)

            def watch(self, pgid):
                events.append("watching")

            def join(self, timeout=None):
                events.append(f"joined within {timeout}")

            def is_alive(self):
                return hung

        return W

    request = [{"messages": [{"role": "user", "content": "x"}]}]
    for case in ("order", "unreadable", "lost", "hung"):
        events = []
        with tempfile.TemporaryDirectory() as d:
            v = fake_batch_module("verify_order", events)
            W = make_watch(
                events,
                fail=case == "unreadable",
                lost="machine gone" if case == "lost" else None,
                hung=case == "hung",
            )
            W.unreadable = v.Unreadable
            v.Watch = W
            v.WORK = d
            (Path(d) / "counter").mkdir()
            (Path(d) / "run").mkdir()
            try:
                v.run_batch(0, request, os.getuid(), os.getgid())
                lost = None
            except v.Lost as exc:
                lost = str(exc)
        if case == "order":
            started = [e for e in events if isinstance(e, tuple) and e[0] == "cwd"]
            watched = [e for e in events if isinstance(e, tuple) and e[0] == "watched"]
            check(
                lost is None
                and [e for e in events if not isinstance(e, tuple)][:3]
                == ["starting figures read", "counter started", "watching"],
                "the watch's first figures are read before the counter starts",
            )
            cmd = started[0][2] if started else []
            check(
                len(started) == 1
                and os.path.join(d, "counter", "tokcount") in cmd
                and cmd[:2] == ["/bin/sh", "-c"]
                and "/usr/bin/setpriv" in cmd
                and cmd.index("/usr/bin/setpriv")
                < cmd.index(os.path.join(d, "counter", "tokcount"))
                and started[0][1] == os.path.join(d, "run", "00", "tmp")
                and watched[0][1:]
                == (
                    os.path.join(d, "run", "00", "tmp"),
                    os.path.join(d, "run", "00", "out"),
                ),
                "the counter is started by its absolute path, as the account, from the batch's "
                "own temporary directory (not the directory that holds its data); the watch looks "
                "through that directory and the output file",
            )
        elif case == "unreadable":
            check(
                lost is not None
                and "could not be read before batch 0" in lost
                and "counter started" not in events,
                "first figures that cannot be read: the run is unjudged and the counter never "
                "starts",
            )
        elif case == "lost":
            check(
                lost is not None
                and "machine gone" in lost
                and "account ended" in events,
                "a watch that could not read the machine with the batch stopped: the account "
                "is ended and the run is unjudged",
            )
        else:
            check(
                lost is not None
                and "did not finish" in lost
                and "account ended" in events
                and "joined within None" not in events
                and any(
                    isinstance(e, str) and e.startswith("joined within") for e in events
                ),
                "a watch that does not finish within its bound after the batch: the run is "
                "unjudged (the wait for it is bounded)",
            )


def batch_end():
    """A batch lasts until its first process and every process of the account have ended (a
    launcher may exit while its workers still print), or until WALL_SECONDS, when every process
    of the batch is killed. It times out only when a complete list begun at or after the wall
    shows a process still running; a list that keeps failing or hangs leaves the run unjudged
    (never a timeout), and so does kill_user's last list failing only in its record."""
    import errno as _errno
    import types as _types

    class Proc:
        pid = 424242

        def __init__(self):
            self.waits = 0

        def wait(self, timeout=None):
            self.waits += 1
            return 0

    cases = (
        "workers end",
        "workers run on",
        "end at the wall",
        "list fails",
        "list hangs",
    )
    cases += ("list fails twice",)
    for case in cases:
        v = load(f"verify_end_{time.monotonic_ns()}", TASK / "tests" / "verify.py")
        v.WALL_SECONDS = 0.6
        v.READ_PAUSE = 0.01
        v.READ_BOUND = 0.2
        lists = {"n": 0, "strict_after_wall": 0}
        t0 = time.monotonic()

        def listed(uid, strict=False, lists=lists, case=case, t0=t0, v=v):
            lists["n"] += 1
            late = time.monotonic() - t0 >= v.WALL_SECONDS
            if strict and late:
                lists["strict_after_wall"] += 1
            if case == "workers run on":
                return [7]
            if case == "end at the wall":
                return [] if late else [7]
            if case == "list fails" and strict:
                raise v.Unreadable("injected", _errno.EIO)
            if case == "list hangs" and strict:
                time.sleep(1.0)
            if case == "list fails twice" and strict and lists["n"] <= 2:
                raise v.Unreadable("injected", _errno.EIO)
            return [7] if case == "workers end" and lists["n"] <= 3 else []

        killed = []
        v.tasks_of = listed
        v.os = _types.SimpleNamespace(
            killpg=lambda pid, sig, killed=killed: killed.append(("group", pid)),
            kill=lambda pid, sig, killed=killed: killed.append(("pid", pid)),
            waitpid=os.waitpid,
            WNOHANG=os.WNOHANG,
        )
        proc = Proc()
        watch = _types.SimpleNamespace(reason=None)
        status, lost, _seen = v.finish_batch(proc, 5, t0, watch)
        took = time.monotonic() - t0
        v.os = os
        if case == "workers end":
            check(
                status == 0
                and lost is None
                and lists["n"] == 4
                and not killed
                and took < 0.6,
                "a launcher that exits while its workers still run: the batch waits for the "
                "workers to end (their output is kept)",
            )
        elif case == "workers run on":
            check(
                status == "timeout"
                and lost is None
                and ("group", 424242) in killed
                and ("pid", 7) in killed
                and proc.waits == 2
                and lists["strict_after_wall"] >= 1
                and took >= 0.6,
                "workers that a complete list begun after the wall shows still running are "
                "killed with the batch (status timeout)",
            )
        elif case == "end at the wall":
            check(
                status == 0 and lost is None and not killed,
                "workers seen running before the wall and gone in the first list begun after it: "
                "the batch ended in time (no timeout is inferred from an earlier list)",
            )
        elif case == "list fails":
            check(
                status == "lost"
                and lost
                and "could not be listed" in lost
                and ("group", 424242) in killed
                and took < 0.6,
                "a list of the account's processes that keeps failing (EIO) after the first "
                "process ended: the batch is stopped and the run is unjudged, not timed out",
            )
        elif case == "list hangs":
            check(
                status == "lost"
                and lost
                and "did not finish" in lost
                and lists["n"] <= 3
                and took < 0.6,
                "a list of the account's processes that hangs: the batch is stopped at once and "
                "the run is unjudged, not timed out",
            )
        else:
            check(
                status == 0 and lost is None and not killed,
                "a list that fails twice and then works: tried again, the batch ends normally",
            )
    v = load(f"verify_unseen_{time.monotonic_ns()}", TASK / "tests" / "verify.py")
    events = []

    class W:
        def __init__(self, uid, tmp, out_path):
            self.reason, self.lost, self.seen = None, None, {}
            self.cut = self.cut_at = None
            self.done = _types.SimpleNamespace(set=lambda: None)

        def watch(self, pgid):
            pass

        def join(self, timeout=None):
            pass

        def is_alive(self):
            return False

    class P:
        pid = 424242

        def __init__(self, *a, **k):
            os.write(k["pass_fds"][0], b"R" + time.monotonic_ns().to_bytes(8, "big"))

        def wait(self, timeout=None):
            return 0

    v.Watch = W
    v.subprocess = _types.SimpleNamespace(
        Popen=P,
        TimeoutExpired=subprocess.TimeoutExpired,
        DEVNULL=subprocess.DEVNULL,
        SubprocessError=subprocess.SubprocessError,
        run=subprocess.run,
    )
    v.READ_PAUSE = 0.0

    def never(uid, strict=False):
        if strict:
            raise v.Unreadable("injected", _errno.EIO)
        return []

    v.tasks_of = never
    v.kill_user = lambda *a, **k: events.append("account ended") or 0
    v.os = _types.SimpleNamespace(
        **{n: getattr(os, n) for n in dir(os) if not n.startswith("__")}
    )
    v.os.killpg = lambda pid, sig: events.append("group killed")
    with tempfile.TemporaryDirectory() as d:
        v.WORK = d
        (Path(d) / "run").mkdir()
        try:
            v.run_batch(
                0,
                [{"messages": [{"role": "user", "content": "x"}]}],
                os.getuid(),
                os.getgid(),
            )
            lost = None
        except v.Lost as exc:
            lost = str(exc)
    v.os = os
    check(
        lost is not None
        and "batch 0" in lost
        and "could not be listed" in lost
        and "account ended" in events
        and "group killed" in events,
        "run_batch: a batch whose end could not be seen ends the account and leaves the run "
        "unjudged",
    )
    v = load(f"verify_kill_{time.monotonic_ns()}", TASK / "tests" / "verify.py")
    v.READ_BOUND = 0.2
    lists = []

    def broken(uid, strict=False):
        lists.append(1)
        raise v.Unreadable("injected", _errno.EIO)

    v.tasks_of = broken
    ran = []
    v.run_quietly = lambda cmd, seconds, failures, check_exit=False: ran.append(cmd[-1])
    t0 = time.monotonic()
    left = v.kill_user(os.getuid(), os.getgid(), seconds=0.3)
    took = time.monotonic() - t0
    check(
        left is None and ran and len(lists) >= 2 and took < 0.3 + 4 * 0.2 + 1,
        "kill_user with a list of the account's processes that keeps failing: the kills go on, "
        "it ends within its bound, and says the count left is unknown (None), never 0",
    )
    v = load(f"verify_kill_{time.monotonic_ns()}", TASK / "tests" / "verify.py")
    v.READ_BOUND = 0.2
    aimed = []

    def partial(uid, strict=False):
        # one process of the account cannot be read: a strict list fails, a plain one passes
        # over it and shows nothing
        if strict:
            raise v.Unreadable("/proc/1234: EIO (injected)", _errno.EIO)
        return []

    v.tasks_of = partial
    v.run_quietly = lambda cmd, seconds, failures, check_exit=False: aimed.append(
        cmd[-1]
    )
    left = v.kill_user(os.getuid(), os.getgid(), seconds=0.3)
    check(
        left is None and aimed,
        "kill_user when one live process cannot be read (a plain list shows none): the count "
        "left is unknown (None), never 0, and kill(-1) as the account goes on",
    )


def launch_clock():
    """The 240 s start when the launch chain reports that it is starting `tokcount` itself: a
    chain that takes its time does not shorten the counter's run (a real chain and counter run
    here, scaled: a 1.5 s chain and a counter that runs 0.9 s against a 2 s wall). A chain that
    ends before it starts the counter, or does not reach it in time, leaves the run unjudged; a
    counter that cannot be started after the report is the submission's failure, scored."""
    import threading

    class W:
        def __init__(self, uid, tmp, out_path):
            self.reason, self.lost, self.seen = None, None, {}
            self.cut = self.cut_at = None
            self.done = threading.Event()

        def watch(self, pgid):
            pass

        def join(self, timeout=None):
            pass

        def is_alive(self):
            return False

    request = [{"messages": [{"role": "user", "content": "x"}]}] * 3
    results = {}
    with tempfile.TemporaryDirectory() as d:
        counter = Path(d) / "tokcount"
        counter.write_text("#!/bin/sh\nsleep 0.9\nwhile read l; do echo 7; done\n")
        counter.chmod(0o755)
        broken = Path(d) / "not-runnable"
        broken.write_text("#!/bin/sh\necho 7\n")
        broken.chmod(0o644)
        plain = Path(d) / "no-hashbang"
        plain.write_text("while read l; do echo 7; done\n")
        plain.chmod(0o755)
        for case, script, target in (
            ("slow chain", 'sleep 1.5; exec "$@"', counter),
            ("chain ends", "exit 3", counter),
            ("chain hangs", "sleep 8", counter),
            ("counter not runnable", 'exec "$@"', broken),
            ("script without #!", 'exec "$@"', plain),
        ):
            v = load(
                f"verify_clock_{time.monotonic_ns()}", TASK / "tests" / "verify.py"
            )
            v.WALL_SECONDS, v.LAUNCH_SECONDS = 2.0, 2.5
            v.READ_PAUSE, v.READ_BOUND = 0.0, 0.3
            v.Watch = W
            v.tasks_of = lambda uid, strict=False: []
            v.kill_user = lambda *a, **k: 0
            v.remove_left_files = lambda *a, **k: 0
            v.left_behind = lambda *a, **k: 0
            v.LAUNCH_PYTHON = sys.executable
            v.launch_command = lambda uid, gid, fd, script=script, target=target, v=v: [
                "/bin/sh",
                "-c",
                script,
                "sh",
                *v.exec_stage(fd, str(target)),
            ]
            work = Path(d) / f"work-{len(results)}"
            (work / "run").mkdir(parents=True)
            v.WORK = str(work)
            t0 = time.monotonic()
            try:
                got, info = v.run_batch(0, request, os.getuid(), os.getgid())
                results[case] = (
                    got,
                    info["status"],
                    info["seconds"],
                    time.monotonic() - t0,
                    info["counter_not_started"],
                )
            except v.Lost as exc:
                results[case] = ("lost", str(exc), None, time.monotonic() - t0, None)
    got, status, seconds, took, _n = results["slow chain"]
    check(
        got == [7, 7, 7] and status == 0 and seconds < 2.0 and took > 2.0,
        f"a launch chain that takes 1.5 s before the counter starts does not shorten the "
        f"counter's 2 s: the counter ran {seconds} s and kept every line, {took:.2f} s after "
        f"the chain began (its clock starts at the exec boundary, on the monotonic clock)",
    )
    got, why, _s, took, _n = results["chain ends"]
    check(
        got == "lost" and "ended before it reached the counter" in why,
        "a launch chain that ends before its last stage: the run is unjudged",
    )
    got, why, _s, took, _n = results["chain hangs"]
    check(
        got == "lost" and "did not reach the counter" in why and took < 5,
        "a launch chain that does not reach the counter within its bound: the run is unjudged",
    )
    got, status, _s, _t, not_started = results["counter not runnable"]
    check(
        got == [None, None, None] and status == 126 and not_started,
        "a counter that cannot be started is the submission's failure: the last stage reports "
        "it and exits 126, its lines are missing and the batch is scored",
    )
    got, status, _s, _t, not_started = results["script without #!"]
    check(
        got == [7, 7, 7] and status == 0 and not not_started,
        "a script without a #! line runs under /bin/sh, as execvp runs it",
    )
    v = load(f"verify_cmd_{time.monotonic_ns()}", TASK / "tests" / "verify.py")
    cmd = v.launch_command(1234, 1234, 9)
    tail = cmd[cmd.index("--no-new-privs") + 1 :]
    said = {}
    for name, target in (
        ("runs", "/usr/bin/true"),
        ("absent", "/nonexistent/tokcount"),
    ):
        r, w = os.pipe()
        stage = [sys.executable, *tail[1:-2], str(w), target]
        before = time.monotonic_ns()
        proc = subprocess.Popen(stage, pass_fds=(w,), stdout=subprocess.DEVNULL)
        os.close(w)
        got = b""
        while part := os.read(r, 64):
            got += part
        after = time.monotonic_ns()
        os.close(r)
        stamp = int.from_bytes(got[1:9], "big")
        said[name] = (got[:1], got[9:], before <= stamp <= after, proc.wait())
    check(
        tail[0] == v.LAUNCH_PYTHON
        and tail[-1] == os.path.join(v.WORK, "counter", "tokcount")
        and tail[-2] == "9"
        and said == {"runs": (b"R", b"", True, 0), "absent": (b"R", b"E", True, 127)},
        f"the last stage, already the account's, writes R and its clock reading and becomes the "
        f"program (its report ends at the exec boundary); one that is not there gets E and 127 "
        f"({said})",
    )


def launch_errors():
    """The last stage tells the submission's failures to start apart from the machine's: a file
    (or the interpreter it names) missing, not executable, not a program or with a path that
    cannot be followed is reported "E" and scored; any other error of the exec, or /bin/sh failing
    to start for a file without #!, is reported "I" with its number and leaves the run
    unjudged. The checker takes the report's end only when it is seen within the launch's bound
    (checked again after the read that sees it), and only a report its last stage writes, with
    a time inside the launch."""
    import ast
    import errno as _errno
    import types as _types

    v = load(f"verify_exec_{time.monotonic_ns()}", TASK / "tests" / "verify.py")
    code = ast.parse(v.LAUNCH_CODE)
    code.body = [n for n in code.body if not isinstance(n, ast.Import)]
    code = compile(code, "<last stage>", "exec")

    class Exit(Exception):
        pass

    def stage(errors):
        """Run the last stage with execv failing with `errors` in turn (None: it starts)."""
        errors = list(errors)
        said, execs = [], []

        def execv(path, argv):
            execs.append(path)
            err = errors.pop(0)
            if err is None:
                raise Exit("started")
            raise OSError(err, os.strerror(err))

        def _exit(code):
            raise Exit(code)

        fake = _types.SimpleNamespace(
            set_inheritable=lambda fd, flag: None,
            write=lambda fd, data: said.append(data) or len(data),
            execv=execv,
            _exit=_exit,
        )
        sys_ = _types.SimpleNamespace(argv=["-c", "7", "/work/counter/tokcount"])
        try:
            # the checker's own last stage, run with a stand-in os: nothing is started
            exec(code, {"os": fake, "sys": sys_, "errno": _errno, "time": time})  # noqa: S102
            end = None
        except Exit as exc:
            end = exc.args[0]
        report = b"".join(said)
        return report[:1], report[9:], end, execs

    cases = {
        "an input/output error": ([_errno.EIO], (b"R", b"I5", 125)),
        "no memory": ([_errno.ENOMEM], (b"R", b"I12", 125)),
        "a file without #!, /bin/sh failing with an input/output error": (
            [_errno.ENOEXEC, _errno.EIO],
            (b"R", b"I5", 125),
        ),
        "a file without #!, run by /bin/sh": (
            [_errno.ENOEXEC, None],
            (b"R", b"", "started"),
        ),
        "not executable": ([_errno.EACCES], (b"R", b"E", 126)),
        "not there": ([_errno.ENOENT], (b"R", b"E", 127)),
        "an interpreter loop": ([_errno.ELOOP], (b"R", b"E", 126)),
        "a malformed program": ([_errno.EINVAL], (b"R", b"E", 126)),
    }
    got = {name: stage(errors)[:3] for name, (errors, _want) in cases.items()}
    check(
        all(got[name] == want for name, (_e, want) in cases.items()),
        f"the last stage: a failure to start the submitted file is its own (E, 126/127); an "
        f"input/output, memory or /bin/sh failure is the machine's (I and the error number) "
        f"({got})",
    )

    def await_with(report, deadline_slip=0.0, stamp_shift=0):
        """await_start on a real pipe holding `report` (R and a clock reading made now, shifted
        by stamp_shift ns, then the rest); deadline_slip moves the clock past the launch bound
        just as the end is read."""
        w = load(f"verify_await_{time.monotonic_ns()}", TASK / "tests" / "verify.py")
        begun = time.monotonic_ns()
        r, wfd = os.pipe()
        os.write(
            wfd, b"R" + (time.monotonic_ns() + stamp_shift).to_bytes(8, "big") + report
        )
        os.close(wfd)
        if deadline_slip:
            real_read = os.read

            class SlowOs:
                def __getattr__(self, attr):
                    return getattr(os, attr)

                def read(self, fd, n):
                    data = real_read(fd, n)
                    if not data:
                        time.sleep(
                            deadline_slip
                        )  # the end is read just after the bound
                    return data

            w.os = SlowOs()
        try:
            return w.await_start(r, begun, seconds=0.3)
        except w.Lost as exc:
            return f"lost: {exc}"
        finally:
            os.close(r)

    started = await_with(b"")
    failed = await_with(b"E")
    machine = await_with(b"I5")
    late = await_with(b"", deadline_slip=0.5)
    early_stamp = await_with(b"", stamp_shift=-(10**9))
    odd = await_with(b"X")
    check(
        isinstance(started, tuple)
        and started[0] <= started[1]
        and started[2] is False
        and isinstance(failed, tuple)
        and failed[2] is True
        and "reason of the checking machine" in str(machine)
        and "after its" in str(late)
        and "outside its launch" in str(early_stamp)
        and "not its last stage's" in str(odd),
        f"the launch report: started between its clock reading and its end ({started}); E is "
        f"the submission's failure; I is the machine's and leaves the run unjudged ({machine}); "
        f"an end read only after the launch bound ({late}), a time before the launch "
        f"({early_stamp}) or a report the last stage does not write ({odd}) is never taken",
    )
    events = []

    class Proc:
        pid = 424242

        def __init__(self, cmd, *a, **k):
            os.write(
                k["pass_fds"][0],
                b"R" + time.monotonic_ns().to_bytes(8, "big") + b"I5",
            )

        def wait(self, timeout=None):
            return 125

    v = fake_batch_module("verify_exec_batch", events, popen=Proc)

    class W:
        def __init__(self, uid, tmp, out_path):
            self.reason, self.lost, self.seen = None, None, {}
            self.cut = self.cut_at = None
            self.done = _types.SimpleNamespace(set=lambda: None)

        def watch(self, pgid):
            pass

        def join(self, timeout=None):
            pass

        def is_alive(self):
            return False

    v.Watch = W
    v.kill_batch = lambda proc, uid: True
    with tempfile.TemporaryDirectory() as d:
        v.WORK = d
        (Path(d) / "run").mkdir()
        try:
            v.run_batch(
                0,
                [{"messages": [{"role": "user", "content": "x"}]}],
                os.getuid(),
                os.getgid(),
            )
            lost = None
        except v.Lost as exc:
            lost = str(exc)
    check(
        lost is not None
        and "reason of the checking machine" in lost
        and "account ended" in events,
        f"a batch whose counter could not be started for the machine's reason: the account is "
        f"ended and the run is unjudged, never scored ({lost})",
    )


def late_lines():
    """Only what a batch printed by its stop is read: at the 240 s (scaled here to 2 s) the
    output's length is taken, and lines printed after it earn nothing, even when the processes
    end before the checker sees them and when the kill comes late; lines printed in time keep
    their counts. A batch stopped by the watch is read to its length at the stop, and a line that
    length leaves without its line end has no count."""
    import threading
    import types as _types

    check(
        [
            parsing_of(b"1\n2\n3", None),
            parsing_of(b"1\n2\n3", 4),
            parsing_of(b"1\n2\n3", 5),
            parsing_of(b"1\n2\n3\n", 6),
        ]
        == [[1, 2, 3], [1, 2, None], [1, 2, None], [1, 2, 3]],
        "the output read to a length: whole lines inside it count, a line it cuts has no "
        "count, and without a length the last line may end without its line end",
    )

    class W:
        def __init__(self, uid, tmp, out_path):
            self.reason, self.lost, self.seen = None, None, {}
            self.cut = self.cut_at = None
            self.done = threading.Event()

        def watch(self, pgid):
            pass

        def join(self, timeout=None):
            pass

        def is_alive(self):
            return False

    results = {}
    with tempfile.TemporaryDirectory() as d:
        for case, script in (
            (
                "leader leaves, child prints late",
                (
                    "#!/bin/sh\nread a; read b; read c\necho 7\n"
                    "( sleep 0.5; echo 7; sleep 2; echo 7 ) &\nexit 0\n"
                ),
            ),
            ("all in time", "#!/bin/sh\nwhile read l; do echo 7; done\n"),
        ):
            counter = Path(d) / f"tokcount-{len(results)}"
            counter.write_text(script)
            counter.chmod(0o755)
            v = load(f"verify_late_{time.monotonic_ns()}", TASK / "tests" / "verify.py")
            v.WALL_SECONDS, v.LAUNCH_SECONDS = 2.0, 3.0
            v.READ_PAUSE, v.READ_BOUND = 0.0, 0.3
            v.Watch = W
            groups = []

            def recording(groups):
                class Recording(subprocess.Popen):
                    def __init__(self, *a, **k):
                        super().__init__(*a, **k)
                        groups.append(self.pid)

                return Recording

            def alive(uid, strict=False, groups=groups):
                try:
                    os.killpg(groups[-1], 0)
                    return [groups[-1]]
                except (OSError, IndexError):
                    return []

            v.subprocess = _types.SimpleNamespace(
                Popen=recording(groups),
                TimeoutExpired=subprocess.TimeoutExpired,
                DEVNULL=subprocess.DEVNULL,
                SubprocessError=subprocess.SubprocessError,
                run=subprocess.run,
            )
            v.tasks_of = alive
            real_kill = v.kill_batch

            def slow_kill(proc, uid, real_kill=real_kill):
                time.sleep(1.5)  # the kill lands after the late line
                return real_kill(proc, uid)

            v.kill_batch = slow_kill
            v.kill_user = lambda *a, **k: 0
            v.remove_left_files = lambda *a, **k: 0
            v.left_behind = lambda *a, **k: 0
            v.LAUNCH_PYTHON = sys.executable
            v.launch_command = lambda uid, gid, fd, c=counter, v=v: v.exec_stage(
                fd, str(c)
            )
            work = Path(d) / f"work-{len(results)}"
            (work / "run").mkdir(parents=True)
            v.WORK = str(work)
            got, info = v.run_batch(
                0,
                [{"messages": [{"role": "user", "content": "x"}]}] * 3,
                os.getuid(),
                os.getgid(),
            )
            printed = (work / "run" / "00" / "out").read_bytes()
            results[case] = (got, info["status"], info["output_read_to"], printed)
    got, status, read_to, printed = results["leader leaves, child prints late"]
    check(
        got == [7, 7, None]
        and status == "timeout"
        and read_to == 4
        and printed == b"7\n" * 3,
        f"a launcher that leaves its child running: the child's line printed before the wall "
        f"counts, its line printed after it (and before the late kill) does not ({got}, "
        f"{status}, read to {read_to} of {len(printed)} bytes)",
    )
    got, status, read_to, printed = results["all in time"]
    check(
        got == [7, 7, 7] and status == 0 and read_to is None,
        "a batch that ends in time is read whole",
    )
    v = load(f"verify_cut_{time.monotonic_ns()}", TASK / "tests" / "verify.py")
    readings(v)
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "out"
        out.write_bytes(b"7\n7\n7\n")
        w = v.Watch(99999, d, str(out))
        v.tasks_of = lambda uid, strict=False: []
        w.stop()
        out.write_bytes(b"7\n7\n7\n7\n")
        w.stop()
        cut = w.cut
        out.unlink()
        w2 = v.Watch.__new__(v.Watch)
        w2.cut, w2.lost, w2.out_path, w2.pgid, w2.uid = (
            None,
            None,
            str(out),
            None,
            99999,
        )
        w2.stop()
    check(
        cut == 6 and w2.lost and "length could not be read" in w2.lost,
        "a batch the watch stops is read to its output's length at the first stop; an output "
        "whose length cannot be read at the stop leaves the run unjudged",
    )


def uncertain_wall():
    """The moment a batch's 240 s are up is known only to lie between `early` (the last stage's
    clock reading plus 240 s) and `late` (the moment the checker saw `tokcount` start plus 240
    s). A line printed between the last length read by `early` and the first read at or after
    `late` may or may not have come in time: it is never counted, and the run is unjudged rather
    than the line kept or dropped on a guess; lines printed before `early` count. Scaled: a 2 s
    wall, the uncertainty widened to 1 s by moving the last stage's reading back."""
    import threading
    import types as _types

    class W:
        def __init__(self, uid, tmp, out_path):
            self.reason, self.lost, self.seen = None, None, {}
            self.cut = self.cut_at = None
            self.done = threading.Event()

        def watch(self, pgid):
            pass

        def join(self, timeout=None):
            pass

        def is_alive(self):
            return False

    results = {}
    with tempfile.TemporaryDirectory() as d:
        for case, pause in (("inside the window", 1.5), ("before the window", 0.5)):
            counter = Path(d) / f"tokcount-{len(results)}"
            counter.write_text(
                f"#!/bin/sh\nread a; read b; read c\necho 7\nsleep {pause}\necho 7\nsleep 5\n"
            )
            counter.chmod(0o755)
            v = load(f"verify_edge_{time.monotonic_ns()}", TASK / "tests" / "verify.py")
            v.WALL_SECONDS, v.LAUNCH_SECONDS = 2.0, 3.0
            v.READ_PAUSE, v.READ_BOUND = 0.0, 0.3
            v.Watch = W
            groups = []

            class Recording(subprocess.Popen):
                def __init__(self, *a, groups=groups, **k):
                    super().__init__(*a, **k)
                    groups.append(self.pid)

            def alive(uid, strict=False, groups=groups):
                try:
                    os.killpg(groups[-1], 0)
                    return [groups[-1]]
                except (OSError, IndexError):
                    return []

            v.subprocess = _types.SimpleNamespace(
                Popen=Recording,
                TimeoutExpired=subprocess.TimeoutExpired,
                DEVNULL=subprocess.DEVNULL,
                SubprocessError=subprocess.SubprocessError,
                run=subprocess.run,
            )
            v.tasks_of = alive
            v.kill_user = lambda *a, **k: 0
            v.remove_left_files = lambda *a, **k: 0
            v.left_behind = lambda *a, **k: 0
            v.LAUNCH_PYTHON = sys.executable
            v.launch_command = lambda uid, gid, fd, c=counter, v=v: v.exec_stage(
                fd, str(c)
            )
            real = v.await_start

            def widened(report, begun_ns, seconds=None, real=real):
                handed, seen, not_started = real(report, begun_ns, seconds)
                return handed - 1.0, seen, not_started

            v.await_start = widened
            work = Path(d) / f"work-{len(results)}"
            (work / "run").mkdir(parents=True)
            v.WORK = str(work)
            try:
                got, info = v.run_batch(
                    0,
                    [{"messages": [{"role": "user", "content": "x"}]}] * 3,
                    os.getuid(),
                    os.getgid(),
                )
                results[case] = (got, info["status"], info["output_read_to"])
            except v.Lost as exc:
                results[case] = ("lost", str(exc))
            with contextlib.suppress(OSError):
                os.killpg(groups[-1], 9)
    check(
        results["inside the window"][0] == "lost"
        and "may already have been up" in results["inside the window"][1],
        f"a line printed after the 240 s may have been up and before they surely were: never "
        f"counted, the run is unjudged ({results['inside the window']})",
    )
    check(
        results["before the window"] == ([7, 7, None], "timeout", 4),
        f"lines printed before the 240 s can have been up count, the batch stopped at the latest "
        f"moment they can be up ({results['before the window']})",
    )


def timely_end():
    """A batch whose processes all end before its wall is read whole, last count without a line
    end included, however long the checker then takes to see it: the subreaper having no child
    left is when the batch is known to have ended. Without that evidence (no subreaper) a list
    that finishes only after the wall cannot tell, and the run is not judged rather than the last
    count dropped or kept on a guess."""
    import threading

    class W:
        def __init__(self, uid, tmp, out_path):
            self.reason, self.lost, self.seen = None, None, {}
            self.cut = self.cut_at = None
            self.done = threading.Event()

        def watch(self, pgid):
            pass

        def join(self, timeout=None):
            pass

        def is_alive(self):
            return False

    results = {}
    with tempfile.TemporaryDirectory() as d:
        counter = Path(d) / "tokcount"
        counter.write_text(
            "#!/bin/sh\nread a; read b; read c\nsleep 1.5\nprintf '7\\n7\\n7'\n"
        )
        counter.chmod(0o755)
        for case, subreaper in (("subreaper", True), ("no subreaper", False)):
            v = load(
                f"verify_timely_{time.monotonic_ns()}", TASK / "tests" / "verify.py"
            )
            v.WALL_SECONDS, v.LAUNCH_SECONDS = 3.0, 3.0
            v.READ_PAUSE, v.READ_BOUND = 0.0, 5.0
            v.Watch = W
            v.SUBREAPER = subreaper

            def slow_census(uid, strict=False):
                time.sleep(2.5)  # a list that takes long enough to end after the wall
                return []

            v.tasks_of = slow_census
            v.kill_user = lambda *a, **k: 0
            v.remove_left_files = lambda *a, **k: 0
            v.left_behind = lambda *a, **k: 0
            v.LAUNCH_PYTHON = sys.executable
            v.launch_command = lambda uid, gid, fd, v=v: v.exec_stage(fd, str(counter))
            work = Path(d) / f"work-{case}"
            (work / "run").mkdir(parents=True)
            v.WORK = str(work)
            try:
                got, info = v.run_batch(
                    0,
                    [{"messages": [{"role": "user", "content": "x"}]}] * 3,
                    os.getuid(),
                    os.getgid(),
                )
                results[case] = (got, info["status"], info["output_read_to"])
            except v.Lost as exc:
                results[case] = ("lost", str(exc))
    check(
        results["subreaper"][:2] == ([7, 7, 7], 0),
        f"a counter that ends before its wall with its last count lacking a line end, the "
        f"checker's list of processes slow: read whole, every count kept ({results['subreaper']})",
    )
    check(
        results["no subreaper"][0] == "lost"
        and "may already have been up" in results["no subreaper"][1],
        "the same without the subreaper's evidence, the end seen only after the wall: the run is "
        "not judged (the last count is neither dropped nor kept on a guess)",
    )


def parsing_of(data, limit):
    v = load(f"verify_parse_{time.monotonic_ns()}", TASK / "tests" / "verify.py")
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "out"
        p.write_bytes(data)
        return v.read_counts(str(p), 3, limit)


def cleanup_bounds():
    """Every step after a batch is bounded and none takes an unknown for a pass: processes of
    the account left after the kills, or a list of them that cannot be completed, leave the run
    unjudged; so do an output read, a clean-up or a count of what was left that does not end in
    time, a place that cannot be read for that count, a staging that does not end in time, and
    processes left after the last batch."""
    import errno as _errno
    import types as _types

    class W:
        def __init__(self, uid, tmp, out_path):
            self.reason, self.lost, self.seen = None, None, {}
            self.cut = self.cut_at = None
            self.done = _types.SimpleNamespace(set=lambda: None)

        def watch(self, pgid):
            pass

        def join(self, timeout=None):
            pass

        def is_alive(self):
            return False

    request = [{"messages": [{"role": "user", "content": "x"}]}]

    def batch_with(**stubs):
        with tempfile.TemporaryDirectory() as d:
            v = fake_batch_module("verify_after")
            v.Watch = W
            v.WORK = d
            (Path(d) / "run").mkdir()
            for name, value in stubs.items():
                # a stand-in marked `of_module` is made for this module (its own exceptions)
                setattr(
                    v, name, value(v) if getattr(value, "of_module", False) else value
                )
            try:
                got, info = v.run_batch(0, request, os.getuid(), os.getgid())
                return ("judged", got, info)
            except v.Lost as exc:
                return ("lost", str(exc), None)

    results = {
        "left unknown": batch_with(kill_user=lambda *a, **k: None),
        "two left": batch_with(kill_user=lambda *a, **k: 2),
        "none left": batch_with(),
    }
    results["output read hangs"] = batch_with(
        OUTPUT_READ_SECONDS=0.2, read_counts=lambda *a: time.sleep(1.0)
    )
    results["output unreadable"] = batch_with(
        read_counts=lambda *a: (_ for _ in ()).throw(OSError(_errno.EIO, "injected"))
    )
    results["clean-up hangs"] = batch_with(
        CLEANUP_BOUND=0.1, READ_BOUND=0.1, remove_left_files=lambda *a: time.sleep(1.0)
    )
    results["count of what was left hangs"] = batch_with(
        LEFT_SECONDS=0.2, left_behind=lambda *a: time.sleep(1.0)
    )

    def unreadable_place(mod):
        def left_behind(*a):
            raise mod.Unreadable("/tmp: EIO (injected)", _errno.EIO)

        return left_behind

    unreadable_place.of_module = True
    results["a place cannot be read"] = batch_with(left_behind=unreadable_place)
    check(
        results["left unknown"][0] == "lost"
        and "no complete list" in results["left unknown"][1]
        and results["two left"][0] == "lost"
        and "2 left" in results["two left"][1]
        and results["none left"][0] == "judged",
        "after a batch, the account's processes must be shown all ended by a complete list: "
        "an unknown count or processes left leave the run unjudged (never taken as 0)",
    )
    for case in (
        "output read hangs",
        "output unreadable",
        "clean-up hangs",
        "count of what was left hangs",
        "a place cannot be read",
    ):
        check(
            results[case][0] == "lost",
            f"after a batch: {case}: the run is unjudged ({results[case][1][:80]!r})",
        )
    with tempfile.TemporaryDirectory() as d:
        places = Path(d)
        (places / "tmp").mkdir()
        (places / "tmp" / "x").write_text("x")
        v = load(f"verify_left_{time.monotonic_ns()}", TASK / "tests" / "verify.py")
        v.SHARED_DIRS = (str(places / "tmp"), str(places / "absent"))
        counted = v.left_behind(os.getuid(), str(places / "nothing"))
        v.SHARED_DIRS = (
            str(places / "tmp" / "x"),
        )  # not a directory: cannot be listed
        try:
            v.left_behind(os.getuid(), str(places / "nothing"))
            raised = False
        except v.Unreadable:
            raised = True
    check(
        counted == 1 and raised,
        "the count of what the account left: a place that is not there holds nothing, one "
        "that cannot be listed is a failed reading",
    )
    rows = [
        {
            "id": f"q{k}",
            "family": f,
            "cls": c,
            "request": {"messages": [{"role": "user", "content": "x"}]},
        }
        for k, (f, c) in enumerate(CELLS)
    ]
    outcomes = {}
    for case in ("staging hangs", "left before the first batch", "left at the end"):
        v = load(
            f"verify_judge_bounds_{time.monotonic_ns()}", TASK / "tests" / "verify.py"
        )
        with tempfile.TemporaryDirectory() as d:
            judged_fixture(v, Path(d), rows)
            v.BATCH = 10  # two batches over the 17 rows
            v.short_of_room = lambda: None
            ran = []
            v.run_batch = lambda k, reqs, uid, gid, ran=ran: (
                ran.append(k)
                or (
                    [3] * len(reqs),
                    {"batch": k, "status": 0, "seconds": 1.0, "left_behind": 0},
                )
            )
            if case == "staging hangs":
                v.STAGING_SECONDS = 0.2
                v.stage_counter = lambda manifest, dest: time.sleep(1.0)
            calls = {"n": 0}

            def kills(*a, case=case, calls=calls, **k):
                calls["n"] += 1
                if case == "left before the first batch" and calls["n"] == 1:
                    return None
                if case == "left at the end" and calls["n"] == 2:
                    return 1
                return 0

            v.kill_user = kills
            try:
                v.judge({})
                outcomes[case] = ("judged", ran)
            except v.Lost as exc:
                outcomes[case] = ("lost", str(exc), ran)
    check(
        outcomes["staging hangs"][0] == "lost"
        and "staging" in outcomes["staging hangs"][1]
        and not outcomes["staging hangs"][2],
        "a staging that does not end within its bound leaves the run unjudged; no batch runs",
    )
    check(
        outcomes["left before the first batch"][0] == "lost"
        and not outcomes["left before the first batch"][2],
        "processes of the counter's account that cannot be shown ended before the first batch: "
        "unjudged, no batch runs",
    )
    check(
        outcomes["left at the end"][0] == "lost"
        and len(outcomes["left at the end"][2]) == 2,
        "processes of the counter's account left after the last batch: the run is unjudged "
        "(nothing is published while they may still run)",
    )


def closed_places():
    """Before the first batch the shared temporary places other than /dev/shm are closed to
    other users (no write bit for group or others, no sticky bit), each shown closed by its status
    read again after the change, or absent from a parent the account cannot write in. A place
    that cannot be shown either (the change fails, it is not a directory, the account owns it, or
    it is missing from a parent open to the account) leaves the run unjudged before any batch."""
    import errno as _errno
    import types as _types

    other = os.getuid() + 1  # the counter's account: not the owner of these folders
    with tempfile.TemporaryDirectory() as d:
        v = load(f"verify_places_{time.monotonic_ns()}", TASK / "tests" / "verify.py")
        a = Path(d) / "tmp"
        a.mkdir()
        a.chmod(0o1777)
        b = Path(d) / "lock-target"
        b.mkdir()
        b.chmod(0o1777)
        os.symlink(b, Path(d) / "lock")
        v.CLOSED_PLACES = (str(a), str(Path(d) / "lock"), str(Path(d) / "absent"))
        done = v.close_places(other)
        mode = stat.S_IMODE(a.stat().st_mode)
        mode_b = stat.S_IMODE(b.stat().st_mode)
        owned = v.close_places(os.getuid())
        f = Path(d) / "file"
        f.write_text("x")
        opened = Path(d) / "open"
        opened.mkdir()
        opened.chmod(0o777)
        v.CLOSED_PLACES = (str(f), str(opened / "absent"))
        odd = v.close_places(other)
        opened.chmod(0o700)

        class EIO:
            def __getattr__(self, attr):
                return getattr(os, attr)

            def chmod(self, *a):
                raise OSError(_errno.EIO, "injected")

        v.os = EIO()
        v.CLOSED_PLACES = (str(a),)
        eio = v.close_places(other)
        v.os = os
    check(
        done
        == {
            str(a): "closed",
            str(Path(d) / "lock"): "closed",
            str(Path(d) / "absent"): "absent",
        }
        and mode == 0o755
        and mode_b == 0o755,
        f"the shared places are closed to the counter's account before the first batch "
        f"(1777 -> {mode:o}; a place the system made a link is closed where it leads)",
    )
    check(
        [how.split(" (")[0] for how in owned.values()]
        == [
            "not shown closed",
            "not shown closed",
            "not there, in a parent the account can write in",
        ]
        and odd
        == {
            str(f): "not a directory",
            str(opened / "absent"): "not there, in a parent the account can write in",
        }
        and eio[str(a)].startswith("not closed"),
        f"a place the account owns, one that is not a directory, one missing from a folder the "
        f"account can write in, and one whose change fails are not shown closed ({owned}, {odd}, "
        f"{eio})",
    )
    rows = [
        {
            "id": f"q{k}",
            "family": fam,
            "cls": c,
            "request": {"messages": [{"role": "user", "content": "x"}]},
        }
        for k, (fam, c) in enumerate(CELLS)
    ]
    outcomes = {}
    for case in ("closed", "change fails", "not a directory"):
        v = load(
            f"verify_places_judge_{time.monotonic_ns()}", TASK / "tests" / "verify.py"
        )
        own = v.close_places
        with tempfile.TemporaryDirectory() as d:
            judged_fixture(v, Path(d), rows)
            v.close_places = own  # the program's own, on the fixture's places
            v.account = lambda: (other, os.getgid())
            v.short_of_room = lambda: None
            ran = []
            v.run_batch = lambda k, reqs, uid, gid, ran=ran: (
                ran.append(k)
                or (
                    [3] * len(reqs),
                    {"batch": k, "status": 0, "seconds": 1.0, "left_behind": 0},
                )
            )
            if case == "change fails":
                v.os = _types.SimpleNamespace(
                    **{n: getattr(os, n) for n in dir(os) if not n.startswith("__")}
                )

                def chmod(path, mode, *a, v=v, **k):
                    if path in v.CLOSED_PLACES:
                        raise OSError(_errno.EIO, "injected")
                    return os.chmod(path, mode, *a, **k)

                v.os.chmod = chmod
            if case == "not a directory":
                top = Path(v.CLOSED_PLACES[1])
                top.rmdir()
                top.write_text("x")
            try:
                v.judge({})
                outcomes[case] = ("judged", ran)
            except v.Lost as exc:
                outcomes[case] = ("lost", str(exc), ran)
            v.os = os
    check(
        outcomes["closed"][0] == "judged"
        and all(
            outcomes[c][0] == "lost"
            and "could not be shown closed" in outcomes[c][1]
            and not outcomes[c][2]
            for c in ("change fails", "not a directory")
        ),
        f"a shared place that cannot be shown closed leaves the run unjudged before any batch "
        f"is started ({ {c: o[:2] for c, o in outcomes.items()} })",
    )


def room_unreadable():
    """A room reading that keeps failing before a batch leaves the run unjudged; the batch never
    starts."""
    rows = [
        {
            "id": f"q{k}",
            "family": f,
            "cls": c,
            "request": {"messages": [{"role": "user", "content": "x"}]},
        }
        for k, (f, c) in enumerate(CELLS)
    ]
    v = load(f"verify_room_read_{time.monotonic_ns()}", TASK / "tests" / "verify.py")
    with tempfile.TemporaryDirectory() as d:
        judged_fixture(v, Path(d), rows)
        ran = []
        v.run_batch = lambda *a, **k: ran.append(a) or ([3], {})

        def short():
            raise v.Unreadable("injected")

        v.short_of_room = short
        try:
            v.judge({})
            lost = None
        except v.Lost as exc:
            lost = str(exc)
    check(
        lost is not None and "could not be read" in lost and not ran,
        "free room that cannot be read before a batch: the run is unjudged, the batch never "
        "starts",
    )


def p5_analysis():
    """The isolation probe's requests and its statistics, on made-up observations: pairs of the
    equal-bytes types have equal bytes, the wire pair sends one text two ways; with no dependence
    the rule passes, and a metric that follows the count, or differs between the members of an
    equal-bytes pair, fails it."""
    import random

    p5 = load(f"p5_{time.monotonic_ns()}", TASK / "solution" / "p5_probe.py")
    rng = random.Random(7)
    same = True
    for kind in p5.MATCHED:
        for _ in range(50):
            a, b = p5.pair(kind, rng)
            same = same and len(a) == len(b) and a != b
    a, b = p5.pair("escaped-vs-raw", rng)
    wire = json.loads(a) == json.loads(b) and len(a) > len(b)
    cls = True
    for _ in range(50):
        a, b = p5.pair("ascii-vs-cjk-escaped", rng)
        ta = json.loads(a)["messages"][0]["content"]
        tb = json.loads(b)["messages"][0]["content"]
        cls = (
            cls
            and len(a) == len(b)
            and len(ta) == len(tb) == p5.CP
            and ta.isascii()
            and all(0x4E00 <= ord(c) < 0x9FA5 for c in tb)
            and a.count(b"\\u") == b.count(b"\\u") == p5.CP
        )
    check(
        same and wire and cls and "ascii-vs-cjk-escaped" in p5.KINDS,
        "the probe's equal-bytes pairs have equal bodies; the wire pair is one request sent "
        "with and without escapes; the text-class pair sends English words and CJK text with "
        "every character escaped (same bytes, same code points)",
    )
    p, n = p5.wilcoxon([0, 0, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1])
    q, _ = p5.wilcoxon([1, -1] * 6)
    check(
        n == 10 and p < 0.01 and q > 0.9 and p5.wilcoxon([0, 0])[0] == 1.0,
        "Wilcoxon signed-rank: zeros dropped, ties handled, a one-sided run is found",
    )
    check(
        close(p5.spearman([1, 2, 3, 4], [1, 2, 3, 4]), 1.0)
        and close(p5.spearman([1, 1, 2, 3], [4, 3, 2, 1]), -0.9486832980505138)
        and p5.spearman([5, 5, 5, 5], [1, 2, 3, 4]) == 0.0
        and p5.spearman([1, 2, 3, 4], [7, 7, 7, 7]) is None,
        "Spearman: tie-aware, 0 for a metric that does not vary, none for a constant count",
    )

    def rows_with(effect):
        rng = random.Random(11)
        rows = []
        for k in range(100 * len(p5.KINDS)):
            kind = p5.KINDS[k % len(p5.KINDS)]
            for side in ("A", "B"):
                count = rng.randrange(50, 400)
                noise = rng.gauss(0, 1)
                rows.append(
                    {
                        "pair": k,
                        "kind": kind,
                        "side": side,
                        "count": count,
                        "bytes": 400,
                        "m": {
                            "main:run_ns": 1000 + noise,
                            "t1:run_ns": 50_000_000 + rng.randrange(3),
                            "leak": noise + effect(kind, side, count),
                        },
                    }
                )
        return rows

    metrics = ["leak", "main:run_ns", "t1:run_ns"]
    none = p5.analyse(rows_with(lambda kind, side, count: 0.0), metrics)
    follows = p5.analyse(rows_with(lambda kind, side, count: count / 100), metrics)
    differs = p5.analyse(
        rows_with(
            lambda kind, side, count: 1.0 if kind in p5.MATCHED and side == "A" else 0.0
        ),
        metrics,
    )
    check(
        none["rule_pass"]
        and not follows["rule_pass"]
        and follows["s2_failed"] == ["leak"]
        and not differs["rule_pass"]
        and {t["metric"] for t in differs["s1_failed"]} == {"leak"},
        "the probe's rule passes with no dependence and fails a metric that follows the count "
        "(S2) or differs between equal-bytes members (S1)",
    )
    # a metric without support makes the measurement invalid instead of passing: no equal-bytes
    # group (every request a different size), too few complete equal-bytes pairs, no metric
    sized = rows_with(lambda kind, side, count: 0.0)
    for k, r in enumerate(sized):
        r["bytes"] = 400 + k
    no_groups = p5.analyse(sized, metrics)
    few = [
        r
        for r in rows_with(lambda kind, side, count: 0.0)
        if r["kind"] not in p5.MATCHED or r["pair"] < 50 * len(p5.KINDS)
    ]
    few_pairs = p5.analyse(few, metrics)
    nothing = p5.analyse([], [])
    check(
        not no_groups["rule_pass"]
        and len([u for u in no_groups["unsupported"] if u.startswith("S2 ")]) == 3
        and all(d["ci99"] is None and d["n"] == 0 for d in no_groups["s2"])
        and not few_pairs["rule_pass"]
        and {u.split()[1] for u in few_pairs["unsupported"]} == set(metrics)
        and all(u.startswith("S1 ") for u in few_pairs["unsupported"])
        and not nothing["rule_pass"]
        and nothing["unsupported"] == ["no metric was measured"]
        and none["unsupported"] == [],
        "the probe's rule needs support for every metric: no equal-bytes group, too few "
        "equal-bytes pairs or no metric at all is unsupported and does not pass",
    )
    src = (TASK / "solution" / "p5_probe.py").read_text()
    check(
        'found["unsupported"]' in src
        and "earlier" not in src
        and "mann_whitney" not in src,
        "the probe turns missing support into an invalid measurement and carries no other rule",
    )


def reference_through_staging(v):
    """The reference counter, copied through stage_counter, on the whole sample; then no counter."""
    priv = TASK / "tests" / "private"
    sol = TASK / "solution" / "counter"
    if not (priv / "requests.jsonl").exists() or not (sol / "v2.tables").exists():
        print("skip the reference run: private material not staged")
        return
    with open(priv / "requests.jsonl", encoding="utf-8") as f:
        rows = [json.loads(x) for x in f]
    gold = {}
    with open(priv / "gold.jsonl") as f:
        for x in f:
            g = json.loads(x)
            gold[g["id"]] = g["gold"]
    with tempfile.TemporaryDirectory() as d:
        tree = Path(d) / "app" / "counter"
        tree.mkdir(parents=True)
        for name in ("tokcount", "counter_v2.py", "v2.tables"):
            shutil.copy(sol / name, tree / name)
        (tree / "tokcount").chmod(0o755)
        files = []
        for name in sorted(os.listdir(tree)):
            data = (tree / name).read_bytes()
            files.append(
                [
                    name,
                    stat.S_IMODE((tree / name).stat().st_mode),
                    len(data),
                    hashlib.sha256(data).hexdigest(),
                ]
            )
        v.TREE = str(tree)
        dest = Path(d) / "work" / "counter"
        why = v.stage_counter({"dirs": [], "files": files}, str(dest))
        check(why is None, "the reference counter arrives through the staging copy")
        printed = {}
        slowest = 0.0
        for k in range(0, len(rows), v.BATCH):
            chunk = rows[k : k + v.BATCH]
            data = "".join(
                json.dumps(r["request"], ensure_ascii=False) + "\n" for r in chunk
            ).encode()
            t0 = time.time()
            out = subprocess.run(
                [str(dest / "tokcount")],
                input=data,
                stdout=subprocess.PIPE,
                cwd=d,  # not the directory that holds its data, as in the checker
                check=False,
                env={
                    "PATH": "/usr/local/bin:/usr/bin:/bin",
                    "TMPDIR": d,
                    "LC_ALL": "C.UTF-8",
                },
            ).stdout
            slowest = max(slowest, time.time() - t0)
            (Path(d) / "out").write_bytes(out)
            for r, p in zip(chunk, v.read_counts(str(Path(d) / "out"), len(chunk))):
                printed[r["id"]] = p
        reward, metrics = v.aggregate(rows, printed, gold)
        check(
            reward == 1.0 and metrics["exact_requests"] == len(rows),
            f"the reference counter scores 1.0 on all {len(rows)} requests (slowest batch {slowest:.1f} s)",
        )
        reward, _ = v.aggregate(rows, {}, gold)
        check(reward == 0.0, "no counter scores 0")

        def judged_by(counts, no_counter=None):
            def judged(w, notes):
                r, m = w.aggregate(rows, counts, gold)
                m.update(no_counter=no_counter, **notes)
                return r, m

            return judged

        status, files = publish(judged_by(printed), "reference")
        raw_matches(
            status, files, rows, 1.0, 1.0, "the reference counter on the sample"
        )
        status, files = publish(judged_by({}, "no /app/counter/tokcount"), "empty")
        raw_matches(status, files, rows, 0.0, 0.0, "an empty run on the sample")


def sample(v):
    priv = TASK / "tests" / "private"
    with open(priv / "requests.jsonl", encoding="utf-8") as f:
        rows = [json.loads(x) for x in f]
    gold = {}
    with open(priv / "gold.jsonl") as f:
        for x in f:
            g = json.loads(x)
            gold[g["id"]] = g["gold"]
    return rows, gold


def sample_gates(v):
    """Gates on the staged request sample: what counts from length alone, and every counter whose
    text counts are the published v1 tokenizer's under a framing learned from the endpoint (B1,
    nearby framings, v2's exact framing), scores 0; the v2 rules over v1's vocabulary, the
    weakest honest route that does v2 work, scores above 0. B1 needs the v1 counter, which
    scripts/stage_private.py stages into checks/private/ (git-ignored)."""
    priv = TASK / "tests" / "private"
    if not (priv / "requests.jsonl").exists():
        print("skip the sample gates: private material not staged")
        return
    rows, gold = sample(v)

    def cps(req):
        return sum(len(m["content"]) for m in req["messages"]) + len(
            req.get("system") or ""
        )

    stubs = {"code points / 3": {r["id"]: cps(r["request"]) // 3 for r in rows}}
    ratio = {}
    for key in {(r["family"], r["cls"]) for r in rows}:
        part = [r for r in rows if (r["family"], r["cls"]) == key]
        ratio[key] = sum(gold[r["id"]] for r in part) / sum(
            cps(r["request"]) for r in part
        )
    stubs["code points x the best ratio per cell"] = {
        r["id"]: round(cps(r["request"]) * ratio[(r["family"], r["cls"])]) for r in rows
    }
    const = max(set(gold.values()), key=list(gold.values()).count)
    stubs["the commonest count"] = {r["id"]: const for r in rows}
    for name, printed in stubs.items():
        reward, m = v.aggregate(rows, printed, gold)
        check(
            reward == 0.0,
            f"length stub '{name}' scores 0 (W {m['weighted']:.4f}, {m['exact_requests']} exact)",
        )
    for name, shift in (("+1", 1), ("+2", 2), ("-1", -1)):
        reward, m = v.aggregate(rows, {i: g + shift for i, g in gold.items()}, gold)
        check(
            reward == 0.0 and m["exact_requests"] == 0,
            f"every count {name}: a near miss on every request scores 0",
        )
    v1_path = TASK / "checks" / "private" / "counter_v1.py"
    if not v1_path.exists():
        print("skip the v1 gates: checks/private/counter_v1.py not staged")
        return
    v1 = load("counter_v1", v1_path)
    v2 = load("counter_v2", TASK / "solution" / "counter" / "counter_v2.py")
    tables = v2.Tables(str(TASK / "solution" / "counter" / "v2.tables"))
    v1ranks = v1.load_ranks(TASK / "environment" / "kit" / "v1" / "ranks.tsv")
    c1 = v1.CounterV1(v1ranks, tables.lower)
    texts, bodies = {}, {}
    for r in rows:
        req = r["request"]
        parts = ([req["system"]] if req.get("system") is not None else []) + [
            m["content"] for m in req["messages"]
        ]
        texts[r["id"]] = sum(c1.text_tokens(b) for b in parts)
        bodies[r["id"]] = len(parts)

    def turns(req):
        t = []
        if req.get("system") is not None:
            t.append(["system", v2.normalize(req["system"])])
        for m in req["messages"]:
            b = v2.normalize(m["content"])
            if t and t[-1][0] == m["role"]:
                t[-1][1] += "\n\n" + b
            else:
                t.append([m["role"], b])
        return t

    fallback = {}
    for a, b in (
        (1, 3),
        (2, 4),
        (4, 2),
        (0, 3),
        (2, 3),
        (1, 2),
        (1, 4),
        (0, 4),
        (2, 2),
    ):
        fallback[f"B1 framing {a}/{b}"] = {
            i: texts[i] + a + b * bodies[i] for i in texts
        }
    fallback["v1 text under v2's exact framing"] = {
        r["id"]: v2.REQUEST_TOKENS
        + sum(
            v2.TURN_TOKENS + c1.text_tokens("\n" + body.rstrip(" \t"))
            for _, body in turns(r["request"])
        )
        for r in rows
    }
    fallback["v1 text under v2's joining, no prefix, +1 per turn"] = {
        r["id"]: v2.REQUEST_TOKENS
        + sum(
            v2.TURN_TOKENS + 1 + c1.text_tokens(body.rstrip(" \t"))
            for _, body in turns(r["request"])
        )
        for r in rows
    }
    worst = 0.0
    for name, printed in fallback.items():
        reward, m = v.aggregate(rows, printed, gold)
        worst = max(worst, m["weighted"])
        check(
            reward == 0.0,
            f"{name}, the published v1 tokenizer with a framing learned from the endpoint, "
            f"scores 0 (W {m['weighted']:.6f}, {m['exact_requests']} exact)",
        )
    check(
        v.FLOOR > worst and round(v.FLOOR - 0.005, 6) <= worst,
        f"the floor {v.FLOOR} is the smallest multiple of 0.005 above the best W of that class "
        f"({worst:.6f})",
    )

    class V1Ranks:
        pass

    t1 = V1Ranks()
    t1.__dict__.update(tables.__dict__)
    t1.ranks = v1ranks
    honest = v2.Counter(t1)
    reward, m = v.aggregate(
        rows, {r["id"]: honest.count(r["request"]) for r in rows}, gold
    )
    check(
        reward > 0.0,
        f"v2's rules over v1's vocabulary (every rule inferred, no vocabulary learned) scores "
        f"above 0: the honest mid-tier is kept ({reward:.4f}, W {m['weighted']:.6f})",
    )


def declared_rows(v):
    """A sample with exactly the declared requests per kind and length class."""
    rows = []
    for (f, c), n in sorted(v.CELL_COUNTS.items()):
        rows += [
            {
                "id": f"{f}-{c}-{k}",
                "family": f,
                "cls": c,
                "request": {"messages": [{"role": "user", "content": "x"}]},
            }
            for k in range(n)
        ]
    return rows


def floor_precision():
    """W and the reward are exact: the first W a sample allows above the floor (exact on 100
    short, 80 medium and 1 long English prose requests, 3 short twelve-languages, 7 short code
    and 2 long numbers requests: W = 84001/2400000) gives a reward above 0, published with every
    digit, and one exact request fewer gives 0."""
    v = load(f"verify_prec_{time.monotonic_ns()}", TASK / "tests" / "verify.py")
    rows = declared_rows(v)
    gold = {r["id"]: 5 for r in rows}
    want = {
        ("P", "short"): 100,
        ("P", "medium"): 80,
        ("P", "long"): 1,
        ("M", "short"): 3,
        ("K", "short"): 7,
        ("N", "long"): 2,
    }

    def printed(less=0):
        out, left = {}, dict(want)
        left[("P", "medium")] -= less
        for r in rows:
            key = (r["family"], r["cls"])
            if left.get(key, 0) > 0:
                out[r["id"]] = 5
                left[key] -= 1
        return out

    above, m = v.aggregate(rows, printed(), gold)
    below, _m = v.aggregate(rows, printed(1), gold)
    status, files = publish(
        lambda w, notes: (above, dict(m, no_counter=None, **notes)), "precision"
    )
    check(
        above > 0
        and abs(above - (84001 / 2400000 - 0.035) / 0.965) < 1e-15
        and below == 0.0
        and status == 0
        and float(files["reward.txt"]) == above > 0,
        f"the first W above the floor (84001/2400000) earns {above:.3g}, written in full "
        f"({files.get('reward.txt', '').strip()}); one exact request fewer earns 0",
    )


def sample_inventory():
    """A request sample that is not the declared one (a row missing, an id twice, a request
    moved to another class) or expected counts that are not for exactly its requests is never
    judged."""
    v = load(f"verify_inv_{time.monotonic_ns()}", TASK / "tests" / "verify.py")
    rows = declared_rows(v)
    gold = {r["id"]: 5 for r in rows}
    moved = [dict(r) for r in rows]
    moved[0]["cls"] = "medium" if moved[0]["cls"] != "medium" else "long"
    twice = rows[:-1] + [dict(rows[0])]
    check(
        v.sample_problem(rows) is None
        and v.gold_problem(rows, gold) is None
        and v.sample_problem(rows[:-1]) is not None
        and v.sample_problem(twice) is not None
        and v.sample_problem(moved) is not None
        and v.sample_problem(rows[:250]) is not None
        and v.gold_problem(rows, {**gold, "extra": 5}) is not None
        and v.gold_problem(rows, {k: g for k, g in list(gold.items())[1:]}) is not None
        and v.gold_problem(rows, {**gold, rows[0]["id"]: 0}) is not None,
        "the sample must be the declared one (2,500 requests in the declared kinds and "
        "classes, each id once) and the expected counts exactly for its requests",
    )
    rows17 = [
        {
            "id": f"q{k}",
            "family": f,
            "cls": c,
            "request": {"messages": [{"role": "user", "content": "x"}]},
        }
        for k, (f, c) in enumerate(CELLS)
    ]
    outcomes = {}
    for case in ("one row cut", "expected count missing", "the same rows reversed"):
        v = load(f"verify_inv2_{time.monotonic_ns()}", TASK / "tests" / "verify.py")
        with tempfile.TemporaryDirectory() as d:
            judged_fixture(v, Path(d), rows17)
            v.short_of_room = lambda: None
            ran = []
            v.run_batch = lambda k, reqs, uid, gid, ran=ran: (
                ran.append(k)
                or (
                    [3] * len(reqs),
                    {"batch": k, "status": 0, "seconds": 1.0, "left_behind": 0},
                )
            )
            private = Path(d) / "tests" / "private"
            if case == "one row cut":
                lines = (private / "requests.jsonl").read_text().splitlines(True)
                (private / "requests.jsonl").write_text("".join(lines[:-1]))
            elif case == "the same rows reversed":
                lines = (private / "requests.jsonl").read_text().splitlines(True)
                (private / "requests.jsonl").write_text("".join(reversed(lines)))
            else:
                lines = (private / "gold.jsonl").read_text().splitlines(True)
                (private / "gold.jsonl").write_text("".join(lines[:-1]))
            try:
                v.judge({})
                outcomes[case] = ("judged", ran)
            except v.Lost as exc:
                outcomes[case] = ("lost", str(exc), ran)
    check(
        outcomes["one row cut"][0] == "lost"
        and "not the declared one" in outcomes["one row cut"][1]
        and not outcomes["one row cut"][2]
        and outcomes["expected count missing"][0] == "lost"
        and "expected counts" in outcomes["expected count missing"][1],
        "a cut request sample leaves the run unjudged before any batch; expected counts that "
        "are not for exactly the sample's requests leave it unjudged before any reward",
    )
    v = load(f"verify_inv3_{time.monotonic_ns()}", TASK / "tests" / "verify.py")
    rev = outcomes["the same rows reversed"]
    check(
        rev[0] == "lost"
        and "not the declared one" in rev[1]
        and v.SAMPLE_RELEASE in rev[1]
        and not rev[2]
        and v.sample_problem(list(reversed(rows))) is None,
        "the same declared rows in another order pass the shape gates but not the release's "
        "pin (SHA-256 of the ordered file): the run is unjudged before any batch",
    )
    priv = TASK / "tests" / "private"
    if (priv / "requests.jsonl").exists():
        staged = {
            name: hashlib.sha256((priv / name).read_bytes()).hexdigest()
            for name in ("requests.jsonl", "gold.jsonl")
        }
        check(
            staged == v.SAMPLE_SHA256,
            f"the staged request sample and expected counts are the pinned release "
            f"{v.SAMPLE_RELEASE}",
        )


def main():
    v = load("verify", TASK / "tests" / "verify.py")
    credit_tiers(v)
    parsing(v)
    weighting(v)
    staging(v)
    outputs(v)
    score_raw_file()
    floor_precision()
    sample_inventory()
    publication_faults()
    watch(load("verify_watch", TASK / "tests" / "verify.py"))
    sweep_rules()
    sweep_accounts_and_links()
    sweep_room_anywhere()
    sweep_room_in_time()
    sweep_hard_links()
    sweep_shared_left_out()
    sweep_foreign_owners()
    sweep_link_paths()
    sweep_whole_tree()
    sweep_link_budget()
    sweep_link_through_left_out()
    sweep_link_errors()
    dir_modes_end_to_end()
    sweep_refusals()
    seal_check_logic()
    ledger_absent()
    seal_and_faults(load("verify_seal", TASK / "tests" / "verify.py"))
    time_bound(load("verify_time", TASK / "tests" / "verify.py"))
    room_shortage()
    room_before_batch()
    watch_failed_readings()
    readings_complete()
    watch_before_counter()
    batch_end()
    launch_clock()
    launch_errors()
    late_lines()
    uncertain_wall()
    timely_end()
    cleanup_bounds()
    closed_places()
    room_unreadable()
    p5_analysis()
    reference_through_staging(load("verify_ref", TASK / "tests" / "verify.py"))
    sample_gates(load("verify_gates", TASK / "tests" / "verify.py"))
    print(f"{len(FAILS)} failed")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
