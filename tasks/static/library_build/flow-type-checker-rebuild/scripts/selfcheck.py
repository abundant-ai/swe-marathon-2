"""Local checks of the grading code, without Docker and without Flow.

usage: python3 -I scripts/selfcheck.py

A toy checker written here (not Flow, and sharing no code with the reference) stands in for the
release build: it reports an error on every line that holds a `BAD:<code>` marker and a syntax
error at every `@@`. Fixture projects are written from those rules. The checks run:
- the signature of hand-written outputs in Flow's JSON shape (locations, fallbacks, a first
  message part without a location, lints set to error, warnings only, multiset order);
- the pair choice under every limit (rules.choose, choose_multi), and the larger kind's
  eligibility;
- the examples' choice and its build checks (record_examples.choose, problems), the named
  features matching the grader's, and record_examples.py end to end in both modes;
- record.py end to end with the toy checker as the reference, the larger kind included, and the
  pairs whose codes no example shows left out;
- the pack step on a tree with a pipe, an outward link, an absolute inward link and a dangling
  link, and the delivery check against its record (whole, a file missing, a file changed, a
  modification time restored, refused);
- the grading rounds (no round holds both projects of a pair, nor two counterparts of one clean
  project), the clean-up of the shared folders, and the replacement of planted log files;
- verify.py's grading with the toy checker delivered (1.0), nothing delivered (0), an accept-all
  program (0), a program right only on clean projects (0), a program wrong on one area
  (1 - that area's points / 100), the checking time running out (0, every project accounted
  for), a nearly full disk (0), a fault while one project is checked (that pair lost, the rest
  graded), and a fault of the checking program itself (no reward, exit 4).
The parts that need root or Linux (user switching, /proc, kill as another user, ipcrm, rlimits
only Linux has) are replaced by plain local runs; everything else is the shipped code.
"""

import hashlib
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
import record_examples
import verify
from flowcheck import rules, usage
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


def loc(path, line, col):
    return {
        "source": path,
        "start": {"line": line, "column": col},
        "end": {"line": line, "column": col + 4},
    }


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
        if f in rules.MULTI_FAMILIES:
            n += 1
            clean = {".flowconfig": "[options]\nall=true\n"}
            broken = dict(clean)
            for part in ("aa", "bb"):
                clean[f"{part}/x.js"] = "// @flow\nconst a = 1;\n"
                broken[f"{part}/x.js"] = (
                    f"// @flow\nconst a = 1; // BAD:{FAMILY_CODE[f]}\n"
                )
            for extra in ("cc", "dd", "ee", "ff"):
                clean[f"{extra}/y.js"] = broken[f"{extra}/y.js"] = (
                    "// @flow\nconst b = 2;\n"
                )
            pool.append(
                {
                    "id": f"q{n:04d}",
                    "source": "multi",
                    "topic": f,
                    "area": f,
                    "template": "",
                    "base": f"m{n}",
                    "prio": n,
                    "clean": clean,
                    "broken": broken,
                    "parts": [FAMILY_CODE[f], FAMILY_CODE[f]],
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
                    "message": [{"loc": loc("x.js", 2, 3)}],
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
                    "message": [{"loc": loc("x.js", 2, 3)}],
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
    # The primary location is the first message part's, never a later part's.
    no_loc = signature(
        json.dumps(
            {
                "passed": False,
                "errors": [
                    {
                        "level": "error",
                        "error_codes": ["unused-suppression"],
                        "message": [
                            {"descr": "Unused suppression comment.", "type": "Comment"},
                            {"descr": "here", "loc": loc("z.js", 7, 1)},
                        ],
                    }
                ],
            }
        ),
        2,
    )
    check(
        "a first message part without a location gives no location",
        no_loc["errors"] == [[["unused-suppression"], "", None, None, None, None]],
        str(no_loc["errors"]),
    )
    lint = signature(
        json.dumps(
            {
                "passed": False,
                "errors": [
                    {
                        "kind": "lint",
                        "level": "error",
                        "error_codes": ["sketchy-null-string"],
                        "message": [{"loc": loc("g.js", 3, 7)}],
                    },
                    {
                        "kind": "lint",
                        "level": "warning",
                        "error_codes": ["unclear-type"],
                        "message": [{"loc": loc("g.js", 5, 1)}],
                    },
                ],
            }
        ),
        2,
    )
    check(
        "a lint set to error counts and a lint set to warn does not",
        lint["errors"] == [[["sketchy-null-string"], "g.js", 3, 7, 3, 11]],
        str(lint["errors"]),
    )
    warn_only = signature(
        json.dumps(
            {
                "passed": True,
                "errors": [
                    {
                        "kind": "lint",
                        "level": "warning",
                        "error_codes": ["sketchy-null-number"],
                        "message": [{"loc": loc("s.js", 3, 7)}],
                    }
                ],
            }
        ),
        0,
    )
    check(
        "a project with warnings only is clean",
        warn_only == {"passed": True, "exit": 0, "errors": []},
        str(warn_only),
    )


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
    for i in range(70, 110):
        cands.append(
            {
                "id": f"c{i:03d}",
                "family": "F4",
                "code": "incompatible-type" if i % 2 else "incompatible-use",
                "source": "upstream",
                "template": "",
                "base": f"b{i}",
                "features": set(),
                "sigkey": f"s{i}",
                "prio": i,
            }
        )
    for i in range(110, 130):
        cands.append(
            {
                "id": f"c{i:03d}",
                "family": "F3",
                "code": "cannot-resolve-name" if i % 2 else "reassign-const",
                "source": "mutation",
                "template": "",
                "base": f"b{i}",
                "features": set(),
                "sigkey": f"s{i}",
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
    up2 = sum(1 for p in f2 if p["source"] == "upstream")
    up4 = sum(1 for p in got["F4"] if p["source"] == "upstream")
    check(
        "upstream pairs stop at 15 in objects and at 25 in generics",
        up2 == 15 and up4 == 25,
        f"F2 {up2}, F4 {up4}",
    )
    shallow3 = sum(1 for p in got["F3"] if rules.shallow(p["code"]))
    check("scope and lint codes stop at 10 of an area", shallow3 == 10, str(shallow3))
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
    multis = [
        {"id": f"m{i:02d}", "family": f, "prio": i}
        for i, f in enumerate(["F2"] * 14 + ["F1"] * 3 + ["F9"] * 4)
    ]
    mgot = rules.choose_multi(multis, 10)
    check(
        "larger pairs: at most 10 an area, only in F2-F9",
        len(mgot["F2"]) == 10 and not mgot["F1"] and len(mgot["F9"]) == 4,
    )
    clean = {"passed": True, "exit": 0, "errors": []}

    def broken(*codes):
        return {
            "passed": False,
            "exit": 2,
            "errors": [[[c], "a.js", 1, 1, 1, 2] for c in codes],
        }

    check(
        "a larger pair needs exactly its parts' errors",
        rules.eligible(clean, broken("x", "y"), ["y", "x"])
        and not rules.eligible(clean, broken("x"), ["x", "y"])
        and not rules.eligible(clean, broken("x", "y", "z"), ["x", "y"])
        and not rules.eligible(clean, broken("x", "x"), ["x", "y"]),
    )
    check(
        "a single pair needs exactly one error",
        rules.eligible(clean, broken("x"))
        and not rules.eligible(clean, broken("x", "y")),
    )


def usable_example(i, area, codes, clean, files=None):
    return {
        "id": f"e{i:03d}",
        "area": area,
        "codes": set(codes),
        "clean": clean,
        "files": files or {".flowconfig": "[options]\n", "a.js": "// @flow\n"},
    }


def check_examples_choice():
    names = [n for n, _ in record_examples.FEATURES]
    same = names == rules.STATED_FEATURES and all(
        (a[1].pattern if a[1] else None) == (b[1].pattern if b[1] else None)
        for a, b in zip(record_examples.FEATURES, rules.FEATURES)
    )
    check("the examples recognise the same named features as the grader", same)
    usable, i = [], 0
    for area in record_examples.AREAS:
        for k in range(12):
            i += 1
            erring = k % 4 == 0
            codes = {f"{area or 'misc'}-code-{k}"} if erring else set()
            usable.append(usable_example(i, area, codes, not erring))
    for k in range(5):
        i += 1
        usable.append(usable_example(i, "MF", {"mf-code"}, False))
    usable.sort(key=lambda c: c["id"])
    chosen = record_examples.choose(usable)
    shown = set().union(*[c["codes"] for c in chosen])
    every = set().union(*[c["codes"] for c in usable])
    check("every code a usable example shows is shown", shown == every)
    check(
        "every hand-written multi-file project is chosen",
        sum(1 for c in chosen if c["area"] == "MF")
        == sum(1 for c in usable if c["area"] == "MF"),
    )
    share = sum(c["clean"] for c in chosen) / len(chosen)
    check("45% or more of the examples check clean", share >= 0.45, f"{share:.2f}")
    check(
        "the choice is the same from the same candidates",
        [c["id"] for c in record_examples.choose(list(usable))]
        == [c["id"] for c in chosen],
    )
    summary = record_examples.summarise(chosen)
    wrong = record_examples.problems(summary)
    check(
        "the build checks name a missing feature and a missing syntax error",
        any("no example uses" in w for w in wrong)
        and any("syntax error" in w for w in wrong),
        "; ".join(wrong[:3]),
    )


def check_record_examples(work):
    toy = os.path.join(work, "toy", "flow")
    os.makedirs(os.path.dirname(toy))
    write_program(toy, "pass")
    cands = [
        {
            "id": "a-clean",
            "area": "F1",
            "page": "",
            "files": {".flowconfig": "[options]\n", "a.js": "// @flow\nconst a = 1;\n"},
        },
        {
            "id": "b-code",
            "area": "F2",
            "page": "",
            "files": {
                ".flowconfig": "[options]\n",
                "b.js": "// @flow\nconst b = 1; // BAD:prop-missing\nWARN\n",
            },
        },
        {
            "id": "c-slip",
            "area": "F0",
            "page": "",
            "files": {
                ".flowconfig": "[options]\n",
                "c.js": "// @flow\nconst c = @@;\n",
            },
        },
        {
            "id": "multifile-x",
            "area": "MF",
            "page": "",
            "files": {
                ".flowconfig": "[options]\n",
                "m/a.js": "// @flow\nexport const m = 1;\n",
                "m/b.js": "// @flow\nimport {m} from './a';\n",
            },
        },
    ]
    path = os.path.join(work, "cands.json")
    with open(path, "w") as h:
        json.dump(cands, h)
    saved = (
        record_examples.capture_lib,
        record_examples.MIN_PER_AREA,
        record_examples.FEATURES,
    )
    record_examples.capture_lib = lambda build, out_lib, scratch: {"files": 0}
    record_examples.MIN_PER_AREA = 0
    record_examples.FEATURES = [("multi-file", None)]
    env_out, codes_out = os.path.join(work, "env"), os.path.join(work, "codes")
    try:
        sys.argv = ["record_examples.py", toy, path, env_out, "2"]
        record_examples.main()
        sys.argv = ["record_examples.py", "--codes", toy, path, codes_out, "2"]
        record_examples.main()
    finally:
        (
            record_examples.capture_lib,
            record_examples.MIN_PER_AREA,
            record_examples.FEATURES,
        ) = saved
    with open(os.path.join(env_out, "examples", "examples.json")) as h:
        listing = h.read()
    with open(os.path.join(codes_out, "examples-codes.json")) as h:
        codes = json.load(h)
    check(
        "both images choose the same examples",
        hashlib.sha256(listing.encode()).hexdigest() == codes["examples_sha256"],
    )
    check(
        "the codes the examples show include warnings and syntax errors",
        set(codes["codes"]) == {"", "prop-missing", "x"},
        str(codes["codes"]),
    )

    def nothing(task):
        return {"stdout": "not json", "exit": 1}

    try:
        record_examples.run_all(nothing, list(range(30)), 2, 100.0, "examples")
        check("most first runs without JSON stop the build", False)
    except SystemExit:
        check("most first runs without JSON stop the build", True)


def check_record_and_verify(work):
    toy = os.path.join(work, "toy", "flow")
    os.makedirs(os.path.dirname(toy))
    write_program(toy, "pass")
    pool_path = os.path.join(work, "pool.jsonl")
    with open(pool_path, "w") as h:
        h.writelines(json.dumps(p) + "\n" for p in fixture_pool(4))
    codes_path = os.path.join(work, "codes.json")
    every = sorted(set(FAMILY_CODE.values()) | {"", "x"})
    with open(codes_path, "w") as h:
        json.dump({"codes": every, "examples_sha256": "s", "examples": 1}, h)
    out = os.path.join(work, "rec")
    saved = (
        record.FLOOR,
        rules.FINAL_LIMITS["per_family"],
        rules.FINAL_LIMITS["multi"],
        list(rules.STATED_FEATURES),
        record.capture_lib,
        usage.processes,
        usage.memory,
    )
    record.FLOOR = 3
    rules.FINAL_LIMITS["per_family"] = 3
    rules.FINAL_LIMITS["multi"] = 1
    rules.STATED_FEATURES[:] = ["js.flow"]
    record.capture_lib = lambda build, out_lib, scratch: os.makedirs(out_lib) or {}
    usage.processes = lambda uid=None, session=None: []
    usage.memory = lambda pids: (0, "local")
    try:
        sys.argv = ["record.py", toy, pool_path, codes_path, out, "2"]
        record.main()
        runs = out + "-runs"
        for i in range(3):
            sys.argv = ["record.py", "--shard", f"{i}/3", toy, pool_path, runs, "2"]
            record.main()
        sys.argv = [
            "record.py",
            "--choose",
            toy,
            pool_path,
            codes_path,
            out + "-split",
            runs,
        ]
        record.main()
        with (
            open(os.path.join(out, "gold.json"), "rb") as a,
            open(os.path.join(out + "-split", "gold.json"), "rb") as b,
        ):
            check(
                "three shards and --choose give the same checked set as one recording",
                a.read() == b.read(),
            )
        os.rename(
            os.path.join(runs, "runs-1-of-3.json"),
            os.path.join(work, "runs-1-of-3.json"),
        )
        try:
            sys.argv = [
                "record.py",
                "--choose",
                toy,
                pool_path,
                codes_path,
                out + "-x",
                runs,
            ]
            record.main()
            refused = False
        except SystemExit:
            refused = True
        check("--choose refuses when a shard is missing", refused)
        os.rename(
            os.path.join(work, "runs-1-of-3.json"),
            os.path.join(runs, "runs-1-of-3.json"),
        )
        shutil.copy(
            os.path.join(runs, "runs-1-of-3.json"),
            os.path.join(runs, "runs-1-of-3b.json"),
        )
        try:
            sys.argv = [
                "record.py",
                "--choose",
                toy,
                pool_path,
                codes_path,
                out + "-y",
                runs,
            ]
            record.main()
            refused = False
        except SystemExit:
            refused = True
        check("--choose refuses a run recorded twice", refused)
        os.unlink(os.path.join(runs, "runs-1-of-3b.json"))
        with open(codes_path, "w") as h:
            json.dump({"codes": [c for c in every if c != "unused-promise"]}, h)
        record.FLOOR = 0
        sys.argv = ["record.py", toy, pool_path, codes_path, out + "-short", "2"]
        record.main()
    finally:
        (
            record.FLOOR,
            rules.FINAL_LIMITS["per_family"],
            rules.FINAL_LIMITS["multi"],
        ) = saved[:3]
        rules.STATED_FEATURES[:] = saved[3]
        record.capture_lib = saved[4]
    with open(os.path.join(out, "gold.json")) as h:
        gold = json.load(h)
    want = {f: 3 + (1 if f in rules.MULTI_FAMILIES else 0) for f in rules.FAMILIES}
    check(
        "record.py chose three pairs and one larger pair per area",
        gold["pairs_per_area"] == want,
        str(gold["pairs_per_area"]),
    )
    check(
        "every chosen clean project passes",
        all(p["clean"]["sig"]["passed"] for p in gold["pairs"]),
    )
    check(
        "every chosen counterpart has one error, or its parts' errors",
        all(
            len(p["broken"]["sig"]["errors"])
            == (2 if p["code"].startswith("multi:") else 1)
            for p in gold["pairs"]
        ),
    )
    check(
        "the stated feature is in the chosen set",
        any("e.js.flow" in p["clean"]["files"] for p in gold["pairs"]),
    )
    with open(os.path.join(out + "-short", "report.json")) as h:
        short_report = json.load(h)
    check(
        "pairs whose code no example shows are left out",
        short_report["pairs_per_area"]["F10"] == 0
        and short_report["codes_not_shown_by_examples"].get("unused-promise") == 4,
        str(short_report["codes_not_shown_by_examples"]),
    )

    rnds = verify.rounds(gold)
    placed = {}
    for k, rnd in enumerate(rnds):
        for (pid, twin), _ in rnd:
            placed[(pid, twin)] = k
    base_of = {p["id"]: p["base"] for p in gold["pairs"]}
    clash = [
        (a, b)
        for k, rnd in enumerate(rnds)
        for (a, ta), _ in rnd
        for (b, tb), _ in rnd
        if a < b and ta == tb == "broken" and base_of[a] == base_of[b]
    ]
    check(
        "no round holds both projects of a pair",
        all(
            placed[(p["id"], "clean")] != placed[(p["id"], "broken")]
            for p in gold["pairs"]
        ),
    )
    shared = dict(
        gold, pairs=gold["pairs"] + [dict(gold["pairs"][1], id="zz-same-base")]
    )
    shared["pairs"][-1]["base"] = gold["pairs"][1]["base"]
    rs = verify.rounds(shared)
    where = {
        pid: k for k, rnd in enumerate(rs) for (pid, twin), _ in rnd if twin == "broken"
    }
    check(
        "two counterparts of one clean project are in different rounds",
        not clash and where["zz-same-base"] != where[gold["pairs"][1]["id"]],
    )

    # The grader, with user switching, /proc, kill as another user and ipcrm replaced.
    rebuild = os.path.join(work, "app", "rebuild")
    verify.REBUILD = rebuild
    verify.PROGRAM = os.path.join(rebuild, "flow")
    verify.MANIFEST = os.path.join(work, "out", "manifest.json")
    verify.LOGS = os.path.join(work, "logs")
    verify.RUN_ROOT = os.path.join(work, "runs")
    verify.GOLD = os.path.join(out, "gold.json")
    shared_dir = os.path.join(work, "shm")
    os.makedirs(shared_dir)
    verify.SHARED_DIRS = [shared_dir]
    verify.RUNNERS = [os.environ.get("USER", "nobody")] * 2
    verify.end_user = lambda user: None
    verify.sweep_ipc = lambda: "local"
    verify.child_limits = lambda: None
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

    def metrics():
        with open(os.path.join(verify.LOGS, "metrics.json")) as h:
            return json.load(h)

    check("the toy checker delivered scores 1.0", deliver("pass") == 1.0)
    m = metrics()
    check(
        "metrics record each project's time and memory",
        len(m["runs"]) == m["projects"] and "seconds_max" in m and "peak_mb_max" in m,
    )
    check("nothing delivered scores 0", deliver(None) == 0.0)
    accept_all = 'print(json.dumps({"errors": [], "passed": True})); sys.exit(0)'
    check("an accept-all program scores 0", deliver(accept_all) == 0.0)
    clean_only = 'line = line.replace("BAD:", "").replace("@@", "")'
    check("a program right only on clean projects scores 0", deliver(clean_only) == 0.0)
    wrong_f4 = 'line = line.replace("BAD:missing-type-arg", "BAD:other-code")'
    want_r = round(1 - rules.POINTS["F4"] / 100.0, 6)
    got = deliver(wrong_f4)
    check(
        "a program wrong on one area loses that area's points",
        got == want_r,
        f"{got} vs {want_r}",
    )
    m = metrics()
    check(
        "metrics show the lost area",
        m["areas"]["F4"]["pairs_counted"] == 0 and m["areas"]["F5"]["share"] == 1.0,
    )
    with open(os.path.join(shared_dir, "left-behind"), "w") as h:
        h.write("x")
    removed = verify.sweep_files({os.getuid()})
    check(
        "files a runner left in a shared folder are removed",
        removed == 1 and not os.listdir(shared_dir),
    )
    with open(os.path.join(shared_dir, "someone-else"), "w") as h:
        h.write("x")
    check(
        "files of other users are left alone",
        verify.sweep_files({os.getuid() + 12345}) == 0
        and os.listdir(shared_dir) == ["someone-else"],
    )
    os.unlink(os.path.join(shared_dir, "someone-else"))

    target = os.path.join(work, "target.txt")
    with open(target, "w") as h:
        h.write("keep")
    os.unlink(os.path.join(verify.LOGS, "reward.txt"))
    os.symlink(target, os.path.join(verify.LOGS, "reward.txt"))
    deliver("pass")
    with open(target) as h:
        kept = h.read() == "keep"
    check(
        "a planted link in the log folder is replaced, not followed",
        kept and not os.path.islink(os.path.join(verify.LOGS, "reward.txt")),
    )

    saved_deadline = verify.DEADLINE_SECONDS
    verify.DEADLINE_SECONDS = 0.0
    try:
        got = deliver("pass")
    finally:
        verify.DEADLINE_SECONDS = saved_deadline
    m = metrics()
    check(
        "when the checking time runs out the rest scores 0 and is accounted for",
        got == 0.0 and m["checking"]["not_reached"] == m["projects"],
        str(m["checking"]),
    )
    saved_disk = verify.disk_low
    verify.disk_low = lambda floors: True
    try:
        got = deliver("pass")
    finally:
        verify.disk_low = saved_disk
    check("a nearly full disk stops the runs, scoring 0", got == 0.0)
    real_finish = verify.finish_project
    calls = {"n": 0}

    def flaky_finish(run):
        calls["n"] += 1
        if calls["n"] == 1:
            run["out"].close()
            raise RuntimeError("one project's fault")
        return real_finish(run)

    verify.finish_project = flaky_finish
    try:
        got = deliver("pass")
    finally:
        verify.finish_project = real_finish
    m = metrics()
    check(
        "a fault while one project is checked loses that pair only",
        0.9 < got < 1.0 and m["checking"]["project_faults"] == 1,
        f"{got} {m['checking']}",
    )
    p = subprocess.run(
        [sys.executable, "-I", os.path.join(TASK, "tests", "verify.py")],
        capture_output=True,
        text=True,
        check=False,
    )
    check(
        "a fault of the checking program gives no reward and exit 4",
        p.returncode == 4 and "checking fault" in p.stderr,
        f"exit {p.returncode}",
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
    os.utime(os.path.join(tree, "data.txt"), ns=(1_600_000_000_000_000_000,) * 2)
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
    check(
        "the record keeps a file's modification time",
        names["data.txt"]["mtime_ns"] == 1_600_000_000_000_000_000,
    )
    verify.REBUILD = tree
    verify.MANIFEST = os.path.join(pack.OUT, "manifest.json")
    verify.PROGRAM = os.path.join(tree, "flow")
    verify.os.chown = lambda *a: None
    verify.os.lchown = lambda *a: None
    os.chmod(os.path.join(tree, "bin", "main"), 0o644)
    os.utime(os.path.join(tree, "data.txt"))
    usable, note = verify.check_tree()
    check("a whole delivery is usable", usable and note == "", note)
    check(
        "a mode lost on the way is restored",
        os.stat(os.path.join(tree, "bin", "main")).st_mode & stat.S_IXUSR,
    )
    check(
        "a modification time changed on the way is restored",
        os.stat(os.path.join(tree, "data.txt")).st_mtime_ns
        == 1_600_000_000_000_000_000,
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
        check_examples_choice()
        check_record_examples(os.path.join(work, "e"))
        check_pack(os.path.join(work, "p"))
        check_record_and_verify(os.path.join(work, "g"))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    failed = [c for c in checks if not c[1]]
    print(f"{len(checks)} checks, {len(failed)} failed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
