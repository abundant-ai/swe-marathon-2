"""Dry run of the checking logic and the collect step on small fixtures, without Docker.

Usage: python3 checks/dry_run.py

The fixtures are made here from the stated rules (credit tiers, weights, the manifest format), not
from any counter's output: expected values are worked out by hand in each check.
"""

from __future__ import annotations

import hashlib
import importlib.machinery
import importlib.util
import json
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
FAILS = []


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
        v.credit(204, 200) == 0.05 and v.credit(205, 200) == 0.0,
        "2% of 200 is 4: off by 4 earns 1/20, by 5 nothing",
    )
    check(
        v.credit(1021, 1000) == 0.0
        and v.credit(1020, 1000) == 0.05
        and v.credit(1005, 1000) == 0.25
        and v.credit(1006, 1000) == 0.05,
        "1000: 0.5% is 5, 2% is 20",
    )
    check(
        v.credit(6, 4) == 0.05 and v.credit(5, 4) == 0.25 and v.credit(7, 4) == 0.0,
        "small counts: at least 1 token for 1/4 and 2 for 1/20",
    )
    check(
        v.credit(8003, 8000) == 0.25
        and v.credit(8041, 8000) == 0.05
        and v.credit(8161, 8000) == 0.0,
        "8000: 0.5% is 40, 2% is 160",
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


def weighting(v):
    cells = (
        [("P", c) for c in ("short", "medium", "long")]
        + [("M", c) for c in ("short", "medium", "long")]
        + [("K", c) for c in ("short", "medium", "long")]
        + [("N", c) for c in ("short", "medium", "long")]
        + [("U", c) for c in ("short", "medium", "long")]
        + [("S", "medium"), ("S", "long")]
    )
    rows = [{"id": f"r{k}", "family": f, "cls": c} for k, (f, c) in enumerate(cells)]
    # 45 more requests with distinct counts, in a cell of their own kind, so the sign-off holds
    rows_more = [{"id": f"x{k}", "family": "P", "cls": "short"} for k in range(45)]
    gold_more = {f"x{k}": 1000 + k for k in range(45)}
    gate(v, rows, rows_more, gold_more)
    v.SIGN_OFF_DISTINCT = 0  # the weights alone, from here on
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
    check(close(v.aggregate(rows, {}, gold)[0], 0.0), "nothing printed: 0")
    only = {
        r["id"]: (100 if (r["family"], r["cls"]) == ("P", "long") else None)
        for r in rows
    }
    check(
        close(v.aggregate(rows, only, gold)[0], 0.08 * 0.55),
        "only English prose, long: 8% of 55%",
    )
    only = {
        r["id"]: (100 if (r["family"], r["cls"]) == ("S", "long") else None)
        for r in rows
    }
    check(
        close(v.aggregate(rows, only, gold)[0], 0.18 * 0.65),
        "only sessions, long: 18% of 65%",
    )
    only = {r["id"]: (100 if r["cls"] == "short" else None) for r in rows}
    check(
        close(
            v.aggregate(rows, only, gold)[0], 0.15 * (0.08 + 0.24 + 0.22 + 0.16 + 0.12)
        ),
        "every short request exact: 15% of the five kinds that have short requests",
    )
    two = rows + [{"id": "extra", "family": "M", "cls": "long"}]
    g2 = dict(gold, extra=100)
    check(
        close(
            v.aggregate(two, {r["id"]: 100 for r in rows}, g2)[0], 1.0 - 0.24 * 0.55 / 2
        ),
        "a cell's credit is the mean over its requests",
    )


def gate(v, rows, more, gold_more):
    gold = dict({r["id"]: 100 for r in rows}, **gold_more)
    allrows = rows + more
    exact_all = {i: g for i, g in gold.items()}
    check(
        close(v.aggregate(allrows, exact_all, gold)[0], 1.0),
        "exact everywhere: 46 distinct counts, signed off",
    )
    const = {i: 100 for i in gold}
    check(
        v.aggregate(allrows, const, gold)[0] == 0.0,
        "a constant that hits many requests of one count is not signed off",
    )
    some = dict(const, **{f"x{k}": 1000 + k for k in range(43)})
    check(
        v.aggregate(allrows, some, gold)[0] == 0.0,
        "44 distinct exact counts: not signed off",
    )
    some[f"x{43}"] = 1043
    check(
        v.aggregate(allrows, some, gold)[0] > 0.0,
        "45 distinct exact counts: signed off",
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
        exited = []
        v.lost = lambda reason: (
            exited.append(reason),
            (_ for _ in ()).throw(SystemExit(3)),
        )
        bad = [files[0], ["tokcount", 0o755, 3, files[1][3]]]
        try:
            v.stage_counter({"dirs": ["lib"], "files": bad}, str(dest))
        except SystemExit:
            pass
        check(
            bool(exited),
            "a file that differs from its manifest line means the run cannot be judged",
        )
        (tree / "tokcount").unlink()
        why = v.stage_counter({"dirs": ["lib"], "files": [files[0]]}, str(dest))
        check(why == "no /app/counter/tokcount", "no program: no counter")


def sweep():
    sw = load("sweep", TASK / "environment" / "fsmaint" / "fsmaint-sweep")
    with tempfile.TemporaryDirectory() as d:
        tree = Path(d) / "counter"
        (tree / "sub").mkdir(parents=True)
        (tree / "tokcount").write_text("#!/bin/sh\n")
        (tree / "tokcount").chmod(0o4755)
        (tree / "sub" / "rules.txt").write_text("x" * 10)
        os.symlink("sub/rules.txt", tree / "inside-link")
        os.symlink("/etc/hostname", tree / "outside-link")
        os.symlink(str(tree / "sub"), tree / "dir-link")
        os.mkfifo(tree / "pipe")
        sw.TREE = str(tree)
        sw.OUT = str(Path(d) / "out")
        sw.ASIDE = str(Path(d) / "aside")
        sw.stop_user = lambda: 0
        os_chown = os.chown
        os.chown = lambda *a, **k: None
        try:
            sw.main()
        finally:
            os.chown = os_chown
        m = json.loads((Path(d) / "out" / "manifest.json").read_text())
        names = [f[0] for f in m["files"]]
        check(
            names == ["inside-link", "sub/rules.txt", "tokcount"],
            "a link to a file of the tree becomes a copy",
        )
        check(
            not os.path.lexists(tree / "outside-link")
            and not os.path.lexists(tree / "dir-link"),
            "links out of the tree and links to directories are removed",
        )
        check(not os.path.lexists(tree / "pipe"), "pipes are removed")
        mode = {f[0]: f[1] for f in m["files"]}
        check(mode["tokcount"] == 0o755, "set-id bits are not kept")
        sha = {f[0]: f[3] for f in m["files"]}
        check(
            sha["sub/rules.txt"] == hashlib.sha256(b"x" * 10).hexdigest(),
            "files are listed with their SHA-256",
        )
        check(
            m["dirs"] == ["sub"] and m["refused"] is None,
            "directories listed, nothing refused",
        )


def io_contract():
    """A stand-in counter (it prints each request's message count) driven like the real one."""
    with tempfile.TemporaryDirectory() as d:
        prog = Path(d) / "tokcount"
        prog.write_text(
            "#!/usr/bin/env python3\nimport sys, json\n"
            "for line in sys.stdin:\n    print(len(json.loads(line)['messages']))\n"
        )
        prog.chmod(0o755)
        reqs = [{"messages": [{"role": "user", "content": "a"}] * k} for k in (1, 3, 2)]
        data = "".join(json.dumps(r) + "\n" for r in reqs).encode()
        out = subprocess.run(
            [str(prog)], input=data, stdout=subprocess.PIPE, check=True
        ).stdout
        v = load("verify_io", TASK / "tests" / "verify.py")
        check(
            v.parse_output(out, 3) == [1, 3, 2], "one integer per input line, in order"
        )


def main():
    v = load("verify", TASK / "tests" / "verify.py")
    credit_tiers(v)
    parsing(v)
    weighting(v)
    staging(v)
    sweep()
    io_contract()
    print(f"{len(FAILS)} failed")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
