"""Local checks of the grading code, without Docker and without Flow.

usage: python3 -I scripts/selfcheck.py

A toy checker written here (not Flow, and sharing no code with the reference) stands in for the
release build: it reports an error on every line that holds a `BAD:<code>` marker and a syntax
error at every `@@`. Fixture pairs are written from those rules. The checks run:
- the signature of hand-written outputs (locations, fallbacks, warnings, multiset order);
- the pair choice under every limit (rules.choose);
- record.py end to end with the toy checker as the reference;
- the pack step on a tree with a pipe, an outward link, an absolute inward link and a dangling
  link, and the delivery check against its record (whole, a file missing, a file changed,
  refused);
- verify.py's grading with the toy checker delivered (1.0), nothing delivered (0), an
  accept-all program (0), a program right only on clean projects (0) and a program wrong on one
  area (1 - that area's points / 100).
The parts that need root or Linux (user switching, /proc, address-space limits) are replaced by
plain local runs; everything else is the shipped code.
"""

import importlib.machinery
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(TASK, "tests"))
import record
import verify
from flowcheck import rules
from flowcheck.signature import signature

TOY = r"""#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
if args[:1] != ["full-check"]:
    sys.exit(64)
root = args[-1]
errors = []
for dirpath, _, files in sorted(os.walk(root)):
    for fn in sorted(files):
        if fn == ".flowconfig":
            continue
        path = os.path.join(dirpath, fn)
        rel = os.path.relpath(path, root)
        with open(path, encoding="utf-8") as h:
            for n, line in enumerate(h.read().splitlines(), 1):
                MODE
                if "@@" in line:
                    c = line.index("@@") + 1
                    errors.append({"kind": "parse", "level": "error", "message": [
                        {"descr": "Unexpected token", "loc": {"source": rel, "start": {"line": n, "column": c},
                                                               "end": {"line": n, "column": c + 1}}}]})
                if "BAD:" in line:
                    c = line.index("BAD:") + 1
                    code = line.split("BAD:")[1].split()[0]
                    errors.append({"kind": "infer", "level": "error", "error_codes": [code], "message": [
                        {"descr": "Cannot", "loc": {"source": rel, "start": {"line": n, "column": c},
                                                    "end": {"line": n, "column": c + 3}}}]})
                if "WARN" in line:
                    errors.append({"kind": "lint", "level": "warning", "error_codes": ["x"], "message": []})
bad = [e for e in errors if e["level"] == "error"]
print(json.dumps({"errors": errors, "flowVersion": "0.343.0", "jsonVersion": "1", "passed": not bad}))
sys.exit(2 if bad else 0)
"""

FAMILY_CODE = {
    "F1": "invalid-compare",
    "F2": "prop-missing",
    "F3": "extra-arg",
    "F4": "missing-type-arg",
    "F5": "incompatible-type-guard",
    "F6": "duplicate-class-member",
    "F7": "cannot-resolve-module",
    "F8": "invalid-render",
    "F9": "invalid-enum",
    "F10": "unused-promise",
}

checks = []


def check(name, cond, detail=""):
    checks.append((name, bool(cond), detail))
    print("{} {} {}".format("ok  " if cond else "FAIL", name, detail))


def write_program(path, mode_line):
    with open(path, "w") as h:
        h.write(TOY.replace("MODE", mode_line))
    os.chmod(path, 0o755)


def fixture_pool(per_family):
    pool, n = [], 0
    for f in rules.FAMILIES:
        for k in range(per_family):
            n += 1
            clean = {
                ".flowconfig": "[options]\nall=true\n",
                f"m{n}.js": f"// @flow\nconst v{n}: number = {k};\nexport default v{n};\n",
            }
            broken = dict(clean)
            if f == "F0":
                broken[f"m{n}.js"] = f"// @flow\nconst v{n}: number = {k} @@;\n"
                source, topic = "generator", "F0"
            else:
                broken[f"m{n}.js"] = (
                    f"// @flow\nconst v{n} = 1; // BAD:{FAMILY_CODE[f]}\nWARN\n"
                )
                source, topic = "mutation", f
            if k == 0 and f == "F9":
                clean["e.js.flow"] = broken["e.js.flow"] = "// @flow\nenum E {A, B}\n"
            pool.append(
                {
                    "id": f"q{n:04d}",
                    "source": source,
                    "topic": topic,
                    "template": "",
                    "base": f"b{n}",
                    "prio": (n * 7919) % 1000,
                    "clean": clean,
                    "broken": broken,
                }
            )
    return pool


def check_signature():
    out = json.dumps(
        {
            "passed": False,
            "errors": [
                {
                    "level": "error",
                    "error_codes": ["b-code", "a-code"],
                    "message": [
                        {
                            "loc": {
                                "source": "x.js",
                                "start": {"line": 2, "column": 3},
                                "end": {"line": 2, "column": 9},
                            }
                        }
                    ],
                },
                {
                    "level": "error",
                    "error_codes": [],
                    "message": [
                        {"path": "y.js", "line": 4, "start": 1, "endline": 4, "end": 2}
                    ],
                },
                {"level": "warning", "error_codes": ["w"], "message": []},
                {
                    "level": "error",
                    "error_codes": ["a-code", "b-code"],
                    "message": [
                        {
                            "loc": {
                                "source": "x.js",
                                "start": {"line": 2, "column": 3},
                                "end": {"line": 2, "column": 9},
                            }
                        }
                    ],
                },
            ],
        }
    )
    sig = signature(out, 2)
    check(
        "signature keeps errors as a multiset and drops warnings",
        len(sig["errors"]) == 3,
    )
    check(
        "signature sorts codes inside an error",
        sig["errors"][1][0] == ["a-code", "b-code"],
    )
    check(
        "signature falls back to path/line/start/endline/end",
        ["", "y.js", 4, 1, 4, 2] in [[",".join(e[0])] + e[1:] for e in sig["errors"]],
    )
    check("signature of non-JSON is None", signature("oops", 0) is None)
    check(
        "signature of JSON without errors list is None",
        signature('{"passed": true}', 0) is None,
    )
    a = signature(json.dumps({"passed": True, "errors": []}), 0)
    b = signature(json.dumps({"passed": True, "errors": []}), 2)
    check("exit status is part of the signature", a != b)


def check_choose():
    cands = []
    for i in range(40):
        cands.append(
            {
                "id": f"c{i:03d}",
                "family": "F2",
                "code": "incompatible-exact" if i % 2 else "prop-missing",
                "source": "upstream" if i < 30 else "mutation",
                "template": "",
                "base": f"b{i}",
                "features": set(),
                "sigkey": f"s{i}",
                "prio": i,
            }
        )
    for i in range(40, 60):
        cands.append(
            {
                "id": f"c{i:03d}",
                "family": "F2",
                "code": "cannot-write",
                "source": "template",
                "template": f"t{i % 3}",
                "base": f"b{i}",
                "features": set(),
                "sigkey": f"s{i}",
                "prio": i,
            }
        )
    for i in range(60, 70):
        cands.append(
            {
                "id": f"c{i:03d}",
                "family": "F1",
                "code": "cannot-resolve-name",
                "source": "mutation",
                "template": "",
                "base": "shared",
                "features": {"js.flow"} if i == 69 else set(),
                "sigkey": "same",
                "prio": i,
            }
        )
    limits = dict(rules.FINAL_LIMITS, per_family=50)
    got = rules.choose(cands, limits)
    f2 = got["F2"]
    codes = {
        c: sum(1 for p in f2 if p["code"] == c)
        for c in ("prop-missing", "incompatible-exact", "cannot-write")
    }
    check(
        "lifted codes stop at their cap",
        codes["prop-missing"] <= 20 and codes["incompatible-exact"] <= 20,
        str(codes),
    )
    check(
        "a template gives at most two pairs",
        codes["cannot-write"] <= 3 * limits["template"],
        str(codes),
    )
    check(
        "an ordinary code stops at its cap",
        codes["cannot-write"] <= limits["code"],
        str(codes),
    )
    check(
        "upstream pairs stop at their cap",
        sum(1 for p in f2 if p["source"] == "upstream") <= 25,
    )
    f1 = got["F1"]
    check(
        "pairs sharing a clean project keep different codes",
        len(f1) == 1,
        str([p["id"] for p in f1]),
    )
    check("a stated feature is taken first", f1 and f1[0]["id"] == "c069")
    again = rules.choose(list(reversed(cands)), limits)
    check(
        "the choice does not depend on input order",
        [p["id"] for p in again["F2"]] == [p["id"] for p in f2],
    )


def check_record_and_verify(work):
    toy = os.path.join(work, "toy", "flow")
    os.makedirs(os.path.dirname(toy))
    write_program(toy, "pass")
    pool_path = os.path.join(work, "pool.jsonl")
    with open(pool_path, "w") as h:
        h.writelines(json.dumps(p) + "\n" for p in fixture_pool(4))
    out = os.path.join(work, "rec")
    saved = (
        record.FLOOR,
        rules.FINAL_LIMITS["per_family"],
        list(rules.STATED_FEATURES),
    )
    record.FLOOR = 3
    rules.FINAL_LIMITS["per_family"] = 3
    rules.STATED_FEATURES[:] = ["js.flow"]
    record.capture_lib = lambda build, out_lib, scratch: os.makedirs(out_lib) or 0
    sys.argv = ["record.py", toy, pool_path, out, "2"]
    try:
        record.main()
    finally:
        record.FLOOR, rules.FINAL_LIMITS["per_family"] = saved[0], saved[1]
        rules.STATED_FEATURES[:] = saved[2]
    with open(os.path.join(out, "gold.json")) as h:
        gold = json.load(h)
    check(
        "record.py chose three pairs per area",
        all(v == 3 for v in gold["pairs_per_area"].values()),
        str(gold["pairs_per_area"]),
    )
    check(
        "every chosen clean project passes",
        all(p["clean"]["sig"]["passed"] for p in gold["pairs"]),
    )
    check(
        "every chosen counterpart has one error",
        all(len(p["broken"]["sig"]["errors"]) == 1 for p in gold["pairs"]),
    )
    check(
        "the stated feature is in the chosen set",
        any("e.js.flow" in p["clean"]["files"] for p in gold["pairs"]),
    )

    # The grader, with user switching, /proc and the address-space limit replaced by local runs.
    rebuild = os.path.join(work, "app", "rebuild")
    verify.REBUILD = rebuild
    verify.PROGRAM = os.path.join(rebuild, "flow")
    verify.MANIFEST = os.path.join(work, "out", "manifest.json")
    verify.LOGS = os.path.join(work, "logs")
    verify.RUN_ROOT = os.path.join(work, "runs")
    verify.GOLD = os.path.join(out, "gold.json")
    verify.RUNNERS = [os.environ.get("USER", "nobody")] * 2
    verify.end_user = lambda uid: 0
    verify.user_processes = lambda uid: []
    verify.limits = lambda: None
    verify.os.chown = lambda *a: None
    verify.os.lchown = lambda *a: None
    real_popen = subprocess.Popen

    def local_popen(*a, **kw):
        for k in ("user", "group", "extra_groups"):
            kw.pop(k, None)
        return real_popen(*a, **kw)

    verify.subprocess.Popen = local_popen
    os.makedirs(verify.RUN_ROOT)
    pack = load_pack(work)

    def deliver(mode_line):
        if os.path.lexists(rebuild):
            shutil.rmtree(rebuild)
        os.makedirs(rebuild)
        if mode_line is not None:
            write_program(os.path.join(rebuild, "flow"), mode_line)
        pack.main()
        verify.main()
        with open(os.path.join(verify.LOGS, "reward.txt")) as h:
            return float(h.read())

    check("the toy checker delivered scores 1.0", deliver("pass") == 1.0)
    check("nothing delivered scores 0", deliver(None) == 0.0)
    accept_all = 'print(json.dumps({"errors": [], "passed": True})); sys.exit(0)'
    check("an accept-all program scores 0", deliver(accept_all) == 0.0)
    clean_only = 'line = line.replace("BAD:", "").replace("@@", "")'
    check("a program right only on clean projects scores 0", deliver(clean_only) == 0.0)
    wrong_f4 = 'line = line.replace("BAD:missing-type-arg", "BAD:other-code")'
    want = round(1 - rules.POINTS["F4"] / 100.0, 6)
    got = deliver(wrong_f4)
    check(
        "a program wrong on one area loses that area's points",
        got == want,
        f"{got} vs {want}",
    )
    with open(os.path.join(verify.LOGS, "metrics.json")) as h:
        m = json.load(h)
    check(
        "metrics show the lost area",
        m["areas"]["F4"]["pairs_counted"] == 0 and m["areas"]["F5"]["share"] == 1.0,
    )


def load_pack(work):
    path = os.path.join(TASK, "environment", "pack", "pack-rebuild")
    loader = importlib.machinery.SourceFileLoader("pack_rebuild", path)
    spec = importlib.util.spec_from_loader("pack_rebuild", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    mod.TREE = os.path.join(work, "app", "rebuild")
    mod.STATE = os.path.join(work, "state")
    mod.OUT = os.path.join(work, "out")
    mod.end_user = lambda uid: None
    return mod


def check_pack(work):
    pack = load_pack(work)
    tree = pack.TREE
    os.makedirs(os.path.join(tree, "bin"))
    with open(os.path.join(tree, "bin", "main"), "w") as h:
        h.write("#!/bin/sh\necho hi\n")
    os.chmod(os.path.join(tree, "bin", "main"), 0o755)
    with open(os.path.join(tree, "data.txt"), "w") as h:
        h.write("x" * 100)
    os.mkfifo(os.path.join(tree, "pipe"))
    os.symlink("/etc/hosts", os.path.join(tree, "outward"))
    os.symlink(
        os.path.join(os.path.realpath(tree), "bin", "main"), os.path.join(tree, "flow")
    )
    os.symlink("missing", os.path.join(tree, "dangling"))
    pack.main()
    with open(os.path.join(pack.OUT, "manifest.json")) as h:
        man = json.load(h)
    names = {e["path"]: e for e in man["entries"]}
    check(
        "the pack removes a pipe",
        "pipe" not in names and not os.path.lexists(os.path.join(tree, "pipe")),
    )
    check("the pack removes an outward link", "outward" not in names)
    check("the pack removes a dangling link", "dangling" not in names)
    check(
        "the pack makes an inward absolute link relative",
        names.get("flow", {}).get("target") == os.path.join("bin", "main"),
        str(names.get("flow")),
    )
    check("the record keeps a file's mode", names["bin/main"]["mode"] & 0o111)
    verify.REBUILD = tree
    verify.MANIFEST = os.path.join(pack.OUT, "manifest.json")
    verify.PROGRAM = os.path.join(tree, "flow")
    verify.os.chown = lambda *a: None
    verify.os.lchown = lambda *a: None
    os.chmod(os.path.join(tree, "bin", "main"), 0o644)
    usable, note = verify.check_tree()
    check("a whole delivery is usable", usable and note == "", note)
    check(
        "a mode lost on the way is restored",
        os.stat(os.path.join(tree, "bin", "main")).st_mode & stat.S_IXUSR,
    )
    with open(os.path.join(tree, "extra"), "w") as h:
        h.write("not recorded")
    verify.check_tree()
    check(
        "an entry not in the record is removed",
        not os.path.exists(os.path.join(tree, "extra")),
    )
    with open(os.path.join(tree, "data.txt"), "w") as h:
        h.write("y" * 100)
    try:
        verify.check_tree()
        check("a changed file is not graded", False)
    except verify.NotDelivered:
        check("a changed file is not graded", True)
    os.unlink(os.path.join(tree, "data.txt"))
    try:
        verify.check_tree()
        check("a missing file is not graded", False)
    except verify.NotDelivered:
        check("a missing file is not graded", True)
    pack.LIMIT_BYTES = 10
    pack.main()
    usable, note = verify.check_tree()
    check(
        "a folder over the limit is refused and scores 0",
        not usable and "over" in note,
        note,
    )
    shutil.rmtree(tree)


def main():
    work = tempfile.mkdtemp(prefix="flow-selfcheck-")
    try:
        check_signature()
        check_choose()
        check_pack(os.path.join(work, "p"))
        check_record_and_verify(os.path.join(work, "g"))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    failed = [c for c in checks if not c[1]]
    print(f"{len(checks)} checks, {len(failed)} failed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
