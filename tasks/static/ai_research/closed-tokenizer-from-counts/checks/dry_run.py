"""Dry run of the checking logic and the collect step on small fixtures, without Docker.

Usage: python3 checks/dry_run.py

The fixtures are made here from the stated rules (credit tiers, weights, the sign-off, the
manifest format), not from any counter's output: expected values are worked out by hand in each
check. When the private material is staged (tests/private, solution/counter), the reference
counter is also copied through the checking program's own staging step and run on the whole
request sample, batch by batch, which must give 1.0, and an empty tree must give 0.
"""

from __future__ import annotations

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
    check(v.credit(200, 200) == 1.0, "exact count earns 1")
    check(
        v.credit(201, 200) == 0.25 and v.credit(199, 200) == 0.25,
        "off by 1 of 200 (0.5% is 1) earns 1/4",
    )
    check(
        v.credit(202, 200) == 0.05,
        "off by 2 of 200 is past 0.5% but within 2% (4): 1/20",
    )
    check(
        v.credit(204, 200) == 0.05
        and v.credit(205, 200) == 0.02
        and v.credit(210, 200) == 0.02,
        "200: 2% is 4 and 5% is 10, so off by 4 earns 1/20, by 5 to 10 earns 1/50",
    )
    check(v.credit(211, 200) == 0.0, "off by 11 of 200 is past 5%: nothing")
    check(
        v.credit(1021, 1000) == 0.02
        and v.credit(1020, 1000) == 0.05
        and v.credit(1005, 1000) == 0.25
        and v.credit(1006, 1000) == 0.05
        and v.credit(1050, 1000) == 0.02
        and v.credit(1051, 1000) == 0.0,
        "1000: 0.5% is 5, 2% is 20, 5% is 50",
    )
    check(
        v.credit(5, 4) == 0.25
        and v.credit(6, 4) == 0.05
        and v.credit(7, 4) == 0.02
        and v.credit(8, 4) == 0.0,
        "small counts: at least 1 token for 1/4, 2 for 1/20, 3 for 1/50",
    )
    check(
        v.credit(8003, 8000) == 0.25
        and v.credit(8041, 8000) == 0.05
        and v.credit(8161, 8000) == 0.02
        and v.credit(8400, 8000) == 0.02
        and v.credit(8401, 8000) == 0.0,
        "8000: 0.5% is 40, 2% is 160, 5% is 400",
    )
    check(v.credit(None, 50) == 0.0, "a missing line earns nothing")


def parsing(v):
    got = v.parse_output(b"12\n 7 \n-3\nabc\n1e3\n\n4", 8)
    check(
        got == [12, 7, None, None, None, None, 4, None],
        "lines: integers kept, signs, junk, blanks and absences are None",
    )
    check(v.parse_output(b"", 2) == [None, None], "no output at all")
    check(v.parse_output(b"5\r\n6\r\n", 2) == [5, 6], "CR LF line ends")
    check(
        v.parse_output(b"5\n6\n\n\n", 2) == [5, 6], "blank lines at the end are allowed"
    )
    check(
        v.parse_output(b"5\n6\n7\n", 2) == [None, None],
        "a surplus line puts the batch out of step: none of its lines is taken",
    )
    check(
        v.parse_output(b"5\n6\ntotal 11\n", 2) == [None, None],
        "a footer after the counts is a surplus line",
    )


CELLS = (
    [("P", c) for c in ("short", "medium", "long")]
    + [("M", c) for c in ("short", "medium", "long")]
    + [("K", c) for c in ("short", "medium", "long")]
    + [("N", c) for c in ("short", "medium", "long")]
    + [("U", c) for c in ("short", "medium", "long")]
    + [("S", "medium"), ("S", "long")]
)


def weighting(v):
    rows = [{"id": f"r{k}", "family": f, "cls": c} for k, (f, c) in enumerate(CELLS)]
    sign_off(v, rows)
    v.SIGN_OFF_EXACT = 0  # the weights alone, from here on
    gold = {r["id"]: 100 for r in rows}
    check(close(v.aggregate(rows, dict(gold), gold)[0], 1.0), "every count exact: 1")
    check(
        close(v.aggregate(rows, {i: 101 for i in gold}, gold)[0], 0.25),
        "every count off by 1 of 100: 1/4",
    )
    check(
        close(v.aggregate(rows, {i: 102 for i in gold}, gold)[0], 0.05),
        "every count off by 2 of 100: 1/20",
    )
    check(
        close(v.aggregate(rows, {i: 105 for i in gold}, gold)[0], 0.02),
        "every count off by 5 of 100: 1/50",
    )
    check(close(v.aggregate(rows, {}, gold)[0], 0.0), "nothing printed: 0")
    only = {
        r["id"]: (100 if (r["family"], r["cls"]) == ("P", "long") else None)
        for r in rows
    }
    check(
        close(v.aggregate(rows, only, gold)[0], 0.08 * 0.45),
        "only English prose, long: 8% of 45%",
    )
    only = {
        r["id"]: (100 if (r["family"], r["cls"]) == ("S", "long") else None)
        for r in rows
    }
    check(
        close(v.aggregate(rows, only, gold)[0], 0.18 * 0.60),
        "only sessions, long: 18% of 60%",
    )
    only = {
        r["id"]: (100 if (r["family"], r["cls"]) == ("S", "medium") else None)
        for r in rows
    }
    check(
        close(v.aggregate(rows, only, gold)[0], 0.18 * 0.40),
        "only sessions, medium: 18% of 40%",
    )
    only = {r["id"]: (100 if r["cls"] == "short" else None) for r in rows}
    check(
        close(
            v.aggregate(rows, only, gold)[0], 0.20 * (0.08 + 0.24 + 0.22 + 0.16 + 0.12)
        ),
        "every short request exact: 20% of the five kinds that have short requests",
    )
    only = {
        r["id"]: (100 if r["cls"] == "medium" and r["family"] != "S" else None)
        for r in rows
    }
    check(
        close(
            v.aggregate(rows, only, gold)[0], 0.35 * (0.08 + 0.24 + 0.22 + 0.16 + 0.12)
        ),
        "every medium request of the five kinds exact: 35% of their weight",
    )
    two = rows + [{"id": "extra", "family": "M", "cls": "long"}]
    g2 = dict(gold, extra=100)
    check(
        close(
            v.aggregate(two, {r["id"]: 100 for r in rows}, g2)[0], 1.0 - 0.24 * 0.45 / 2
        ),
        "a cell's credit is the mean over its requests",
    )


def sign_off(v, rows):
    more = [{"id": f"x{k}", "family": "P", "cls": "short"} for k in range(120)]
    gold = dict({r["id"]: 100 for r in rows}, **{f"x{k}": 1000 + k for k in range(120)})
    allrows = rows + more
    check(
        close(v.aggregate(allrows, dict(gold), gold)[0], 1.0),
        "exact everywhere: signed off",
    )
    near = {i: g + 1 for i, g in gold.items()}
    check(
        v.aggregate(allrows, near, gold)[0] == 0.0,
        "every count off by one: not signed off, 0",
    )
    some = dict(near)
    for k in range(99):
        some[f"x{k}"] = 1000 + k
    check(
        v.aggregate(allrows, some, gold)[0] == 0.0, "99 exact requests: not signed off"
    )
    some["x99"] = 1099
    check(v.aggregate(allrows, some, gold)[0] > 0.0, "100 exact requests: signed off")
    check(
        v.aggregate(allrows, some, gold)[1]["exact_requests"] == 100,
        "metrics count the exact requests",
    )


def staging(v):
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
        why = v.stage_counter({"dirs": ["lib"], "files": files}, str(dest))
        check(
            why is None and (dest / "lib" / "data.bin").read_bytes() == b"\x00\x01",
            "listed files are copied",
        )
        check(
            stat.S_IMODE((dest / "tokcount").stat().st_mode) == 0o755,
            "permission bits come from the manifest",
        )
        bad = [files[0], ["tokcount", 0o755, 3, files[1][3]]]
        try:
            v.stage_counter({"dirs": ["lib"], "files": bad}, str(dest))
            lost = False
        except v.Lost:
            lost = True
        check(
            lost,
            "a file that differs from its manifest line means the run cannot be judged",
        )
        (tree / "tokcount").unlink()
        why = v.stage_counter({"dirs": ["lib"], "files": [files[0]]}, str(dest))
        check(why == "no /app/counter/tokcount", "no program: no counter")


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


def watch(v):
    """The batch watch stops a batch for its own memory or disk use, not for the disk's state."""
    w = v.Watch(1, 99999)
    w.base_memory = None
    v._account_memory = lambda uid: 1 << 30
    w.base_disk = 10 << 30
    v._free_disk = lambda: 300 << 20
    check(w.over() == "disk", "a batch that wrote nearly 10 GiB is stopped for disk")
    w.base_disk = 310 << 20
    check(
        w.over() is None, "a disk already nearly full before the batch does not stop it"
    )
    w.base_disk = 3 << 30
    v._free_disk = lambda: 900 << 20
    check(w.over() == "disk", "more than 2 GiB written in one batch is stopped")
    v._free_disk = lambda: 3 << 30
    v._account_memory = lambda uid: 4 << 30
    check(w.over() == "memory", "more than 3 GiB of the account's memory is stopped")
    w.base_memory = 100 << 20
    v._cgroup_memory = lambda: (100 << 20) + (2 << 30)
    check(
        w.over() is None,
        "2 GiB over the machine's memory at the batch's start is allowed",
    )
    v._cgroup_memory = lambda: (100 << 20) + (4 << 30)
    check(
        w.over() == "memory",
        "4 GiB over the machine's memory at the batch's start is stopped",
    )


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
    sw.PACK_DIR = str(base)
    sw.RM = PORTABLE_RM
    sw.LEFT_DIRS = (os.fsencode(base / "left"),)  # never the host's own /tmp
    sw.USER = pwd.getpwuid(os.getuid()).pw_name
    (base / "left").mkdir()
    (base / "left" / "leftover").write_text("x")
    sw.end_user = lambda: 0
    return sw


def run_sweep(sw, base):
    lchown = os.lchown
    os.lchown = lambda *a, **k: None
    try:
        sw.main()
    finally:
        os.lchown = lchown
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
        (base / "ledger").write_text("30\n54\n\n")
        sw = sweep_module(base)
        m = run_sweep(sw, base)
        check(
            m["units_spent"] == 84,
            "the units the service charged are summed from its ledger",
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
            m["dirs"] == ["sub"] and m["refused"] is None,
            "directories listed, nothing refused",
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
        def fail(_sweep):
            raise RuntimeError("an entry that cannot be read")

        sw.walk = fail

    def slow(sw, tree):
        sw.SECONDS = 1

        def wait(_sweep):
            time.sleep(3)
            return [], [], 0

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
                    depth = max(len(Path(x).parts) for x in m["dirs"])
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
        manifest.write_text(json.dumps({"refused": None, "files": [], "dirs": []}))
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
                cwd=str(dest),
                check=False,
                env={
                    "PATH": "/usr/local/bin:/usr/bin:/bin",
                    "TMPDIR": d,
                    "LC_ALL": "C.UTF-8",
                },
            ).stdout
            slowest = max(slowest, time.time() - t0)
            for r, p in zip(chunk, v.parse_output(out, len(chunk))):
                printed[r["id"]] = p
        v.SIGN_OFF_EXACT = 100
        reward, metrics = v.aggregate(rows, printed, gold)
        check(
            reward == 1.0 and metrics["exact_requests"] == len(rows),
            f"the reference counter scores 1.0 on all {len(rows)} requests (slowest batch {slowest:.1f} s)",
        )
        reward, _ = v.aggregate(rows, {}, gold)
        check(reward == 0.0, "no counter scores 0")


def main():
    v = load("verify", TASK / "tests" / "verify.py")
    credit_tiers(v)
    parsing(v)
    weighting(v)
    staging(v)
    outputs(v)
    watch(load("verify_watch", TASK / "tests" / "verify.py"))
    sweep_rules()
    sweep_refusals()
    seal_check_logic()
    ledger_absent()
    seal_and_faults(load("verify_seal", TASK / "tests" / "verify.py"))
    reference_through_staging(load("verify_ref", TASK / "tests" / "verify.py"))
    print(f"{len(FAILS)} failed")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
