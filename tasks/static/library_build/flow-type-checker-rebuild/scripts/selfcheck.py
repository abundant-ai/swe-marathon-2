"""Local checks of the grading code, without Docker and without Flow.

usage: python3 -I scripts/selfcheck.py

A toy checker written here (not Flow, and sharing no code with the reference) stands in for the
delivered program: it reports an error on every line that holds a `BAD:<code>` marker and a
syntax error at every `@@`. Toy expected results are written from those rules. The checks run:
- the signature: Flow's JSON shape, a first message part without `loc` (legacy coordinates do
  not stand in for it), lints set to error and to warn, warnings only, multiset order, and the
  strict reading (a number for `passed`, a float, Boolean or string line, a non-string code, a
  document followed by anything, NaN and Infinity anywhere, a key twice in one object, deep
  nesting, over 16 MB); many warnings or a long path do not void an output;
- a mutation table on a Flow-shaped output: every change CI reads (a dropped, extra or repeated
  error, a changed or missing code, a line or column off by one, another path, a float or string
  location, `passed` flipped, a missing level, another exit status) changes the signature, and
  every documented unread difference (message text, other locations, warnings, order, legacy
  fields) does not;
- score() end to end: one corrupted project of one pair lowers its area's share by exactly one
  pair and the reward by that pair's points;
- score_raw.json: written with every reward (the toy reference and an empty delivery), matching
  the reward when recomputed from its components, and absent when no reward is written;
- the shipped expected results (when staged): their pinned digest, clean projects clean,
  counterparts failing, at least three dense pairs (five to eight errors) in every area F1-F9,
  counterparts with more than eight errors, lints set to warn, no lineage
  fields, accept-all and reject-all at most 0.02;
- how the checked set was made (from the private construction records, when staged): per area,
  upstream lineage, short template singles and structural codes under their caps, near-miss
  clean projects at least half of every area F1-F9, larger pairs coupled across modules;
- the working image: the examples ship as data only, with no runner and no comparison; the
  examples pin reproduces its own digest; the checking image records nothing and checks the
  expected results' digest;
- the shared slip kinds, constructs and pragmas, and the overlap index (a renamed copy of a
  docs block is caught);
- the examples' choice, opaque ids and pin (record_examples), end to end, pinned and unpinned;
- the memory and process measures on a fake /proc (a zombie first thread with a live thread,
  Pss with a resident-size fallback, /dev/shm files) and end_user's loop;
- the disk measure: each inode once, the run folders inside /var/tmp once, the projects and
  homes the checking program writes left out;
- the pack step (relative inward links kept as written, absolute inward links made relative,
  outward and dangling links, pipes, long paths and odd names removed, the entry limit, a user
  whose processes cannot be ended, the log folders) and the delivery check against its record
  (a file that is missing, resized or has other contents at its recorded size is not graded);
- the rounds (random from a seed, mixed, twins and counterparts of one clean project apart);
- verify.py's grading with the toy checker: delivered (1.0), nothing (0), accept-all and
  reject-all (at most 0.02), right only on clean projects (0), wrong on one area, a number for
  `passed`, a slow run, a run that ended in time but was looked at late (not slow), output over
  the limit, the disk limits (runs that have just ended included, and what one run leaves
  behind), a folder that arrived changed (exit 3 with the entry), and the faults that void the
  check (exit 4, no reward, no score_raw.json): a project that cannot be set up, a user whose
  processes cannot be ended, a fault while a run is finished, the checking time running out,
  expected results that are not the pinned ones, and a fault of the checking program itself;
- the brief: plain ASCII under 100 KB, no stated provenance rule, the strict JSON and integer
  rules stated, its limits in exact bytes (the ones the code applies), how time, memory and disk
  are measured, no POSIX queues, eight source files besides the .flowconfig;
- the v8 reading: diagnostic entries only, error_codes a list, deep ignored parts and long
  integers read, the iterative reader agreeing with the fast one (a fuzz), and the measured end of
  a run's main process deciding lateness just before and just after the limit.
The parts that need root or Linux (user switching, /proc, kill as another user, ipcrm, rlimits
only Linux has) are replaced by plain local runs; everything else is the shipped code.
"""

import copy
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV_SRC = os.path.join(TASK, "environment", "examples-src")
sys.path.insert(0, os.path.join(TASK, "scripts"))
sys.path.insert(0, os.path.join(TASK, "tests"))
import flowcheck
import overlap
import stage_oracle
import verify
from flowcheck import project, rules, usage
from flowcheck.signature import MAX_OUTPUT_BYTES, signature

# The working image's recorder and its modules (flowcheck.slips lives only there; signature.py
# is byte-identical in both).
flowcheck.__path__.append(os.path.join(ENV_SRC, "flowcheck"))
sys.path.append(ENV_SRC)
import record_examples
from flowcheck import slips

TOY = r"""#!/usr/bin/env -S python3 -B
import json, os, sys, time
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
                    errors.append({"kind": "parse", "level": "error", "error_codes": [], "message": [
                        {"descr": "Unexpected token `@`", "loc": {"source": rel, "start": {"line": n, "column": c},
                                                               "end": {"line": n, "column": c + 1}}}]})
                for k, part in enumerate(line.split("BAD:")[1:]):
                    c = line.index("BAD:") + 1 + k
                    code = part.split()[0]
                    errors.append({"kind": "infer", "level": "error", "error_codes": [code], "message": [
                        {"descr": "Cannot", "loc": {"source": rel, "start": {"line": n, "column": c},
                                                    "end": {"line": n, "column": c + 3}}}]})
                if "WARN" in line:
                    errors.append({"kind": "lint", "level": "warning", "error_codes": ["x"], "message": []})
bad = [e for e in errors if e["level"] == "error"]
PRINT
sys.exit(2 if bad else 0)
"""
PRINT = 'print(json.dumps({"errors": errors, "flowVersion": "0.343.0", "jsonVersion": "1", "passed": not bad}))'

FAMILY_CODE = {
    "F1": "invalid-compare",
    "F2": "prop-missing",
    "F3": "extra-arg",
    "F4": "missing-type-arg",
    "F5": "incompatible-type-guard",
    "F6": "invalid-override",
    "F7": "invalid-export",
    "F8": "invalid-render",
    "F9": "invalid-enum",
    "F10": "unused-promise",
}
LINEAGE_FIELDS = (
    "source",
    "lineage",
    "template",
    "prio",
    "topic",
    "near_miss",
    "parts",
)

checks = []


def check(name, cond, detail=""):
    checks.append((name, bool(cond), detail))
    print("{} {} {}".format("ok  " if cond else "FAIL", name, detail))


def write_program(path, mode_line="pass", printer=PRINT):
    with open(path, "w") as h:
        h.write(TOY.replace("MODE", mode_line).replace("PRINT", printer))
    os.chmod(path, 0o755)


def loc(path, line, col):
    return {
        "source": path,
        "start": {"line": line, "column": col},
        "end": {"line": line, "column": col + 4},
    }


def fixture_pairs(per_family):
    """Toy pairs: singles in every area, one with eleven errors in F3, one whose project sets a
    lint to warn in F10."""
    pairs, n = [], 0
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
            else:
                broken[f"m{n}.js"] = (
                    f"// @flow\nconst v{n} = 1; // BAD:{FAMILY_CODE[f]}\nWARN\n"
                )
            if k == 0 and f == "F9":
                clean["e.js.flow"] = broken["e.js.flow"] = "// @flow\nenum E {A, B}\n"
            pairs.append(
                {
                    "id": f"q{n:04d}",
                    "area": f,
                    "base": f"b{n}",
                    "clean": clean,
                    "broken": broken,
                }
            )
    n += 1
    many = {".flowconfig": "[options]\n"}
    broken = dict(many)
    for j in range(3):
        many[f"p{j}.js"] = (
            "// @flow\nconst a = 1;\nconst b = 2;\nconst c = 3;\nconst d = 4;\n"
        )
        broken[f"p{j}.js"] = "".join(
            f"const x{i} = 1; // BAD:{FAMILY_CODE['F3']}\n"
            for i in range(4 if j else 3)
        )
    pairs.append(
        {
            "id": f"q{n:04d}",
            "area": "F3",
            "base": f"b{n}",
            "clean": many,
            "broken": broken,
        }
    )
    n += 1
    warn = {
        ".flowconfig": "[options]\n\n[lints]\nsketchy-null-number=warn\n",
        "w.js": "// @flow\nWARN\n",
    }
    wbroken = dict(
        warn, **{"w.js": "// @flow\nWARN\nconst z = 1; // BAD:unused-promise\n"}
    )
    pairs.append(
        {
            "id": f"q{n:04d}",
            "area": "F10",
            "base": f"b{n}",
            "clean": warn,
            "broken": wbroken,
        }
    )
    return pairs


def run_toy(toy, files, work):
    root = tempfile.mkdtemp(prefix="toy-", dir=work)
    try:
        project.write(os.path.join(root, "p"), files)
        p = subprocess.run(
            [toy, "full-check", "--json", os.path.join(root, "p")],
            capture_output=True,
            check=False,
        )
        return signature(p.stdout, p.returncode)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def make_gold(pairs, toy, out_dir):
    """Toy expected results in the shipped format, written as gold.json with its pin."""
    os.makedirs(out_dir, exist_ok=True)
    gold_pairs = []
    for p in pairs:
        sigs = {t: run_toy(toy, p[t], out_dir) for t in ("clean", "broken")}
        codes = sorted(",".join(e[0]) for e in sigs["broken"]["errors"])
        gold_pairs.append(
            {
                "id": p["id"],
                "area": p["area"],
                "code": codes[0] if len(codes) == 1 else "many:" + ",".join(codes),
                "base": p["base"],
                "clean": {"files": p["clean"], "sig": sigs["clean"]},
                "broken": {"files": p["broken"], "sig": sigs["broken"]},
            }
        )
    order = {f: i for i, f in enumerate(rules.FAMILIES)}
    gold_pairs.sort(key=lambda p: (order[p["area"]], p["id"]))
    gold = {
        "format": "flow-gold-v7",
        "pairs_per_area": {
            f: sum(1 for p in gold_pairs if p["area"] == f) for f in rules.FAMILIES
        },
        "pairs": gold_pairs,
    }
    text = json.dumps(gold, sort_keys=True)
    with open(os.path.join(out_dir, "gold.json"), "w") as h:
        h.write(text)
    with open(os.path.join(out_dir, "gold-sha256.txt"), "w") as h:
        h.write(hashlib.sha256(text.encode()).hexdigest() + "\n")
    return gold


# ------------------------------------------------------------------------------------------------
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
        len(sig["errors"]) == 2,
    )
    check(
        "signature sorts codes inside an error",
        sig["errors"][1][0] == ["a-code", "b-code"],
    )
    legacy = signature(
        json.dumps(
            {
                "passed": False,
                "errors": [
                    {
                        "level": "error",
                        "error_codes": [],
                        "message": [
                            {
                                "path": "y.js",
                                "line": 4,
                                "start": 1,
                                "endline": 4,
                                "end": 2,
                            }
                        ],
                    }
                ],
            }
        ),
        2,
    )
    check(
        "legacy path/line/start/endline/end fields do not stand in for loc",
        legacy["errors"] == [[[], "", None, None, None, None]],
        str(legacy["errors"]),
    )
    check("signature of non-JSON is None", signature("oops", 0) is None)
    check(
        "signature of JSON without errors list is None",
        signature('{"passed": true}', 0) is None,
    )
    a = signature(json.dumps({"passed": True, "errors": []}), 0)
    b = signature(json.dumps({"passed": True, "errors": []}), 2)
    check("exit status is part of the signature", a != b)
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
    good = {
        "passed": False,
        "errors": [
            {
                "level": "error",
                "error_codes": ["c"],
                "message": [{"loc": loc("a.js", 1, 1)}],
            }
        ],
    }
    text = json.dumps(good)
    want = signature(text, 2)
    for name, doc in (
        ("passed 1", json.dumps(dict(good, passed=1))),
        ("passed 0", json.dumps({"passed": 0, "errors": []})),
        ("a line 1.0", text.replace('"line": 1,', '"line": 1.0,', 1)),
        ("a line 1e0", text.replace('"line": 1,', '"line": 1e0,', 1)),
        ("a line true", text.replace('"line": 1,', '"line": true,', 1)),
        ('a line "1"', text.replace('"line": 1,', '"line": "1",', 1)),
        ("a code that is a number", text.replace('["c"]', "[3]")),
        ("codes that are not a list", text.replace('["c"]', '"c"')),
        ("a path that is a number", text.replace('"a.js"', "7")),
        ("NaN in a field CI reads", text.replace('"line": 1,', '"line": NaN,', 1)),
        (
            "NaN in a field CI does not read",
            text[:-1] + ', "x": NaN}',
        ),
        ("Infinity", text[:-1] + ', "x": Infinity}'),
        ("-Infinity", text[:-1] + ', "x": -Infinity}'),
        (
            "errors given twice (the first empty)",
            '{"passed": false, "errors": [], ' + text[1:],
        ),
        (
            "passed given twice",
            text[:-1] + ', "passed": true}',
        ),
        (
            "a key twice inside an error",
            text.replace(
                '"level": "error",', '"level": "warning", "level": "error",', 1
            ),
        ),
        (
            "a key twice inside a part CI does not read",
            text.replace(
                '"message": [{', '"message": [{"descr": "a", "descr": "b", ', 1
            ),
        ),
    ):
        check(f"no signature for {name}", signature(doc, 2) is None, doc[:90])
    check(
        "a document followed by anything has no signature",
        signature(text + "\n  x", 2) is None,
    )
    check(
        "white space around one document is fine; bytes are read whole",
        signature((" \n" + text + " \n").encode(), 2) == want,
    )
    check(
        "deeply nested JSON has no signature",
        signature("[" * 200000 + "]" * 200000, 2) is None,
    )
    check(
        "output over 16 MB has no signature, even as one valid document",
        signature(" " * MAX_OUTPUT_BYTES + text, 2) is None,
    )
    warns = {
        "passed": False,
        "errors": good["errors"]
        + [
            {
                "kind": "lint",
                "level": "warning",
                "error_codes": ["unclear-type"],
                "message": [{"loc": loc("w.js", k + 1, 1)}],
            }
            for k in range(6000)
        ],
    }
    check(
        "thousands of warnings within 16 MB do not change the signature",
        signature(json.dumps(warns), 2) == want,
    )
    many = {"passed": False, "errors": good["errors"] * 6000}
    got = signature(json.dumps(many), 2)
    check(
        "thousands of errors are read in full",
        got is not None and len(got["errors"]) == 6000,
    )
    long_path = text.replace('"a.js"', json.dumps("p/" * 600 + "a.js"))
    got = signature(long_path, 2)
    check(
        "a long path is read (and simply does not match)",
        got is not None and got != want and got["errors"][0][1].endswith("/a.js"),
    )
    check(
        "invalid UTF-8 has no signature",
        signature(b'{"passed": true, "errors": []}\xff', 0) is None,
    )


def flow_like_output(errors, passed=False):
    """A Flow-shaped full-check document: every message part carries both `loc` and the legacy
    fields, errors carry `extra`, `kind`, `suppressions`, and the version fields are there."""
    out = []
    for codes, path, sl, sc, el, ec in errors:
        part = {
            "context": "const v = 1;",
            "descr": f"Cannot do this [{','.join(codes)}]",
            "end": ec,
            "endline": el,
            "line": sl,
            "loc": {
                "end": {"column": ec, "line": el, "offset": 30},
                "source": path,
                "start": {"column": sc, "line": sl, "offset": 27},
                "type": "SourceFile",
            },
            "path": path,
            "start": sc,
            "type": "Blame",
        }
        other = dict(part, descr="[1]", line=sl + 1)
        other["loc"] = dict(
            part["loc"], start={"column": 1, "line": sl + 1, "offset": 0}
        )
        out.append(
            {
                "error_codes": list(codes),
                "extra": [{"message": [other]}],
                "kind": "infer",
                "level": "error",
                "message": [part, other],
                "suppressions": [],
            }
        )
    return {
        "errors": out,
        "flowVersion": "0.343.0",
        "jsonVersion": "1",
        "passed": passed,
    }


def check_signature_mutations():
    """Every change CI reads changes the signature; every documented unread difference keeps it."""
    base_errors = [
        (["incompatible-type"], "a.js", 3, 19, 3, 21),
        (["prop-missing"], "lib/b.js", 7, 5, 7, 12),
        (["incompatible-type"], "a.js", 9, 1, 10, 4),
    ]
    oracle = flow_like_output(base_errors)
    want = signature(json.dumps(oracle), 2)

    def edit(fn):
        doc = copy.deepcopy(oracle)
        fn(doc)
        return doc

    def first_loc(doc, k=0):
        return doc["errors"][k]["message"][0]["loc"]

    def set_(d, key, value):
        d[key] = value

    corruptions = [
        ("a dropped error", lambda d: d["errors"].pop(1)),
        (
            "a fabricated extra error",
            lambda d: d["errors"].append(
                copy.deepcopy(d["errors"][0]) | {"error_codes": ["cannot-write"]}
            ),
        ),
        (
            "a repeated error",
            lambda d: d["errors"].append(copy.deepcopy(d["errors"][2])),
        ),
        (
            "a changed code",
            lambda d: set_(d["errors"][0], "error_codes", ["incompatible-use"]),
        ),
        ("a missing code list", lambda d: d["errors"][0].pop("error_codes")),
        (
            "an extra code",
            lambda d: d["errors"][0]["error_codes"].append("prop-missing"),
        ),
        ("start line + 1", lambda d: set_(first_loc(d)["start"], "line", 4)),
        ("start column - 1", lambda d: set_(first_loc(d)["start"], "column", 18)),
        ("end line + 1", lambda d: set_(first_loc(d)["end"], "line", 4)),
        ("end column + 1", lambda d: set_(first_loc(d)["end"], "column", 22)),
        ("another path", lambda d: set_(first_loc(d, 1), "source", "lib/c.js")),
        (
            "an absolute path",
            lambda d: set_(first_loc(d, 1), "source", "/root/lib/b.js"),
        ),
        ("a float location", lambda d: set_(first_loc(d)["start"], "line", 3.0)),
        ("a string location", lambda d: set_(first_loc(d)["start"], "column", "19")),
        ("passed flipped", lambda d: set_(d, "passed", True)),
        ("a missing level", lambda d: d["errors"][0].pop("level")),
        (
            "an error turned into a warning",
            lambda d: set_(d["errors"][0], "level", "warning"),
        ),
        ("the primary loc removed", lambda d: d["errors"][0]["message"][0].pop("loc")),
        (
            "the first two message parts swapped",
            lambda d: d["errors"][0]["message"].reverse(),
        ),
    ]
    for name, fn in corruptions:
        doc = edit(fn)
        got = signature(json.dumps(doc), 2)
        check(f"mutation table: {name} changes the signature", got != want)
    check(
        "mutation table: another exit status changes the signature",
        signature(json.dumps(oracle), 0) != want,
    )
    unread = [
        (
            "message text",
            lambda d: set_(d["errors"][0]["message"][0], "descr", "Other text"),
        ),
        ("context", lambda d: set_(d["errors"][0]["message"][0], "context", None)),
        ("offsets", lambda d: set_(first_loc(d)["start"], "offset", 999)),
        (
            "other locations",
            lambda d: set_(d["errors"][0]["message"][1]["loc"], "source", "z.js"),
        ),
        ("the extra messages", lambda d: set_(d["errors"][0], "extra", [])),
        (
            "kind and suppressions",
            lambda d: d["errors"][0].update(kind="lint", suppressions=[{}]),
        ),
        ("the order of the errors", lambda d: d["errors"].reverse()),
        (
            "the order of codes in an error",
            lambda d: d["errors"][0]["error_codes"].reverse(),
        ),
        (
            "a warning added",
            lambda d: d["errors"].append(
                {"level": "warning", "error_codes": ["unclear-type"], "message": []}
            ),
        ),
        (
            "legacy fields that disagree with loc",
            lambda d: d["errors"][0]["message"][0].update(
                line=99, start=99, path="q.js"
            ),
        ),
        ("the version fields", lambda d: d.update(flowVersion="x", jsonVersion="2")),
        ("an unknown field", lambda d: set_(d, "timing", {"ms": 3})),
    ]
    for name, fn in unread:
        got = signature(json.dumps(edit(fn)), 2)
        check(f"mutation table: {name} is not read", got == want)


def check_score_end_to_end(gold):
    """score(): all projects right is 1.0; one corrupted project of one pair lowers its area's
    share by exactly one pair and the reward by that pair's share of the points."""
    results = {}
    for p in gold["pairs"]:
        for twin in ("clean", "broken"):
            results[(p["id"], twin)] = {
                "exit": p[twin]["sig"]["exit"],
                "stopped": None,
                "seconds": 0.1,
                "peak": 0,
                "method": "pss",
                "sig": copy.deepcopy(p[twin]["sig"]),
            }
    _m, r = verify.score(gold, results)
    check("score(): every project right is 1.0", r == 1.0, str(r))
    for p in gold["pairs"]:
        if p["area"] == "F2":
            break
    bad = copy.deepcopy(results)
    sig = bad[(p["id"], "broken")]["sig"]
    sig["errors"][0][2] += 1
    m2, r2 = verify.score(gold, bad)
    n = gold["pairs_per_area"]["F2"]
    check(
        "score(): one start line off by one in one counterpart costs exactly one pair of its area",
        m2["areas"]["F2"]["pairs_counted"] == n - 1
        and abs(m2["areas"]["F2"]["share"] - (n - 1) / n) < 1e-6
        and abs(r2 - (1 - rules.POINTS["F2"] / n / 100)) < 1e-6
        and all(m2["areas"][f]["share"] == 1.0 for f in rules.FAMILIES if f != "F2"),
        f"{r2} {m2['areas']['F2']}",
    )
    raw = verify.raw_score(m2)
    check(
        "score_raw is the plain pair fraction, and the reward follows from its components",
        abs(raw["score_raw"] - (len(gold["pairs"]) - 1) / len(gold["pairs"])) < 1e-6
        and abs(
            sum(
                c["points"] * c["passed"] / c["total"]
                for c in raw["components"].values()
            )
            / 100
            - r2
        )
        < 1e-6
        and raw["type_pairs_counted"] >= rules.GATE_PAIRS
        and raw["reward_formula"]
        == "sum(points*pairs_counted/pairs)/100 if type_pairs_counted >= 3 else 0"
        and raw["reward_formula_version"] == "flow-pairs-v2",
        json.dumps(raw)[:200],
    )
    stopped = copy.deepcopy(results)
    stopped[(p["id"], "clean")].update(stopped="over 10 s", sig=None)
    m3, r3 = verify.score(gold, stopped)
    check(
        "score(): a stopped clean project loses its pair",
        r3 == r2 and m3["stopped"] == 1,
    )


def check_shipped_gold():
    """The staged expected results (tests/private/gold.json), when present."""
    path = os.path.join(TASK, "tests", "private", "gold.json")
    if not os.path.exists(path):
        print("note: tests/private/gold.json is not staged; its checks are skipped")
        return
    with open(path, "rb") as h:
        data = h.read()
    with open(os.path.join(TASK, "tests", "gold-sha256.txt")) as h:
        pinned = h.read().strip()
    check(
        "the expected results have the pinned digest",
        hashlib.sha256(data).hexdigest() == pinned,
    )
    gold = json.loads(data)
    pairs = gold["pairs"]
    check(
        "every area's pair count matches the pairs",
        all(
            gold["pairs_per_area"][f] == sum(1 for p in pairs if p["area"] == f) > 0
            for f in rules.FAMILIES
        ),
        json.dumps(gold["pairs_per_area"]),
    )
    check(
        "every clean project passes with no error and exit 0",
        all(
            p["clean"]["sig"] == {"passed": True, "exit": 0, "errors": []}
            for p in pairs
        ),
    )
    check(
        "every counterpart fails with exit 2 and at least one error",
        all(
            p["broken"]["sig"]["passed"] is False
            and p["broken"]["sig"]["exit"] == 2
            and p["broken"]["sig"]["errors"]
            for p in pairs
        ),
    )
    dense = {
        f: sum(
            1
            for p in pairs
            if p["area"] == f and 5 <= len(p["broken"]["sig"]["errors"]) <= 8
        )
        for f in rules.FAMILIES[1:10]
    }
    check(
        "every area F1-F9 has at least three dense pairs (five to eight errors)",
        min(dense.values()) >= 3,
        json.dumps(dense),
    )
    many = [p for p in pairs if len(p["broken"]["sig"]["errors"]) > 8]
    check(
        "counterparts with more than eight errors are checked (8 pairs, in eight areas)",
        len(many) >= 8 and len({p["area"] for p in many}) >= 8,
        str(sorted((p["area"], len(p["broken"]["sig"]["errors"])) for p in many)),
    )
    warned = [
        p
        for p in pairs
        if any(
            "=warn" in ln.replace(" ", "")
            for ln in p["clean"]["files"].get(".flowconfig", "").splitlines()
        )
    ]
    check(
        "pairs whose projects set a lint to warn are checked, clean projects clean",
        len(warned) >= 3,
        str(len(warned)),
    )
    check(
        "the expected results carry no record of how a pair was made",
        not any(k in p for p in pairs for k in LINEAGE_FIELDS),
    )
    check("pair ids are unique", len({p["id"] for p in pairs}) == len(pairs))
    check(
        "every checked project has at most eight source files besides its .flowconfig",
        all(
            len([f for f in p[t]["files"] if f != ".flowconfig"]) <= 8
            for p in pairs
            for t in ("clean", "broken")
        ),
    )
    check(
        "a clean project that is only its .flowconfig is checked",
        any(set(p["clean"]["files"]) == {".flowconfig"} for p in pairs),
    )
    for opt in ("component_syntax", "enums"):
        off = [
            p
            for p in pairs
            if f"{opt}=false" in p["broken"]["files"][".flowconfig"].replace(" ", "")
        ]
        check(
            f"{opt}=false is checked: a clean project with it off, and one with it on whose "
            "counterpart turns it off",
            any(f"{opt}=false" in p["clean"]["files"][".flowconfig"] for p in off)
            and any(f"{opt}=true" in p["clean"]["files"][".flowconfig"] for p in off),
        )
    with open(os.path.join(ENV_SRC, "frozen-examples.json")) as h:
        pinned = set(json.load(h)["chosen"])
    with open(os.path.join(ENV_SRC, "candidates.json")) as h:
        examples = [c for c in json.load(h) if c["id"] in pinned]
    shown = set().union(*(slips.pragmas(c["files"]) for c in examples))
    used = set().union(
        *(slips.pragmas(p[t]["files"]) for p in pairs for t in ("clean", "broken"))
    )
    check(
        "the checked projects use only pragmas the pinned examples show",
        used <= shown,
        str(sorted(used - shown)),
    )
    for name, sig in (
        ("accept-all", {"passed": True, "exit": 0, "errors": []}),
        (
            "reject-all",
            {"passed": False, "exit": 2, "errors": [[["x"], "a.js", 1, 1, 1, 2]]},
        ),
    ):
        results = {
            (p["id"], t): {
                "exit": sig["exit"],
                "stopped": None,
                "seconds": 0.1,
                "peak": 0,
                "method": "pss",
                "sig": sig,
            }
            for p in pairs
            for t in ("clean", "broken")
        }
        _m, r = verify.score(gold, results)
        check(f"{name} scores at most 0.02 on the expected results", r <= 0.02, str(r))


def check_construction_shares():
    """How the checked set was made (the deep-QA difficulty item), from the private construction
    records (tests/private/pool.jsonl, pool-v7-*.jsonl and authoring/shares_v7.py), when staged:
    in every area F1-F10 at most 30% upstream lineage, 15% short template singles and 25%
    STRUCTURAL codes; in every area F1-F9 at least half the clean projects near misses; every
    larger pair coupled through a module that imports every part. The shipped expected results
    carry none of these records."""
    private = os.path.join(TASK, "tests", "private")
    tool = os.path.join(private, "authoring", "shares_v7.py")
    if not (
        os.path.exists(tool)
        and os.path.exists(os.path.join(private, "pool.jsonl"))
        and os.path.exists(os.path.join(private, "gold.json"))
    ):
        print(
            "note: the private construction records are not staged; share checks skipped"
        )
        return
    spec = importlib.util.spec_from_file_location("shares_v7", tool)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    rep = mod.report()
    check(
        "every checked pair has a construction record",
        not rep["pairs_without_a_record"],
        str(rep["pairs_without_a_record"][:5]),
    )
    check(
        "every area F1-F10: lineage <= 30%, template singles <= 15%, structural codes <= 25%",
        not rep["over_cap"]
        and mod.CAPS == {"lineage": 0.30, "template": 0.15, "structural": 0.25},
        str(rep["over_cap"]),
    )
    check(
        "every area F1-F9: at least half the clean projects are near misses",
        not rep["near_miss_under_floor"] and mod.NEAR_MISS_FLOOR == 0.5,
        str(rep["near_miss_under_floor"]),
    )
    check(
        "every larger pair is coupled through a module that imports every part",
        not rep["multi_not_coupled"]
        and sum(a["multi"] for a in rep["by_area"].values()) > 0,
        str(rep["multi_not_coupled"]),
    )
    # The rule is not vacuous: without F4's near-miss pairs the report names F4.
    pool = mod.load_pool()
    with open(os.path.join(private, "gold.json"), encoding="utf-8") as h:
        gold = json.load(h)
    gold["pairs"] = [
        p
        for p in gold["pairs"]
        if not (p["area"] == "F4" and pool.get(p["id"], {}).get("near_miss"))
    ]
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "gold.json")
        with open(path, "w", encoding="utf-8") as h:
            json.dump(gold, h)
        cut = mod.report(gold_path=path)
    check(
        "the near-miss rule names an area whose near-miss pairs are removed",
        [f for f, _ in cut["near_miss_under_floor"]] == ["F4"],
        str(cut["near_miss_under_floor"]),
    )


def check_working_image():
    """The working image ships the examples as data only: no runner of the examples and no copy
    of the comparison the checking program applies. The checking image records nothing."""
    env = os.path.join(TASK, "environment")
    with open(os.path.join(env, "Dockerfile"), encoding="utf-8") as h:
        final = h.read().split("\nFROM ")[-1]
    copies = [ln.split() for ln in final.splitlines() if ln.startswith("COPY ")]
    into_examples = [c for c in copies if c[-1].startswith("/app/examples")]
    check(
        "the working image ships the examples as data only (no runner, no comparison)",
        not os.path.exists(os.path.join(env, "examples"))
        and into_examples
        == [["COPY", "--from=record", "/record/out/examples/", "/app/examples/"]]
        and "signature" not in final
        and "run_examples" not in final,
        str(into_examples),
    )
    with open(os.path.join(TASK, "tests", "Dockerfile"), encoding="utf-8") as h:
        tests_df = h.read()
    check(
        "the checking image records nothing and checks the expected results' digest",
        "record.py" not in tests_df
        and "pool" not in tests_df
        and "COPY private/gold.json /tests/private/gold.json" in tests_df
        and "gold-sha256.txt" in tests_df
        and "sha256sum -c" in tests_df,
    )
    with open(os.path.join(ENV_SRC, "frozen-examples.json")) as h:
        pin = json.load(h)
    with open(os.path.join(ENV_SRC, "candidates.json")) as h:
        cands = {c["id"]: c for c in json.load(h)}
    chosen = sorted((cands[i] for i in pin["chosen"]), key=lambda c: c["id"])
    listing = json.dumps(
        [{"id": c["id"], "files": c["files"]} for c in record_examples.opaque(chosen)],
        indent=1,
        sort_keys=True,
    )
    check(
        "the examples pin names candidates whose listing has the pinned digest",
        pin["pinned"]
        and hashlib.sha256(listing.encode()).hexdigest() == pin["examples_sha256"],
    )
    manifest = stage_oracle.read_manifest()
    check(
        "the reference's source manifest lists the build's Rust crates and library files",
        "rust_port/Cargo.toml" in manifest
        and any(p.startswith("lib/") for p in manifest)
        and len(manifest) >= 990,
        str(len(manifest)),
    )
    check(
        "the reference's source lists no patch file (the solution holds readable source only)",
        not [p for p in manifest if p.rsplit(".", 1)[-1] in ("diff", "patch")],
    )
    staged = os.path.join(TASK, "solution", "source", "flow-0.343.0")
    if os.path.isdir(staged):
        wrong = stage_oracle.source_problems(staged, manifest)
        check(
            "the staged source is exactly the listed files",
            not wrong,
            "; ".join(wrong[:3]),
        )


def check_brief():
    with open(os.path.join(TASK, "instruction.md"), "rb") as h:
        raw = h.read()
    text = raw.decode("ascii")
    low = text.lower()
    check("the brief is plain ASCII under 100 KB", len(raw) < 100_000)
    check(
        "the brief never names the run as a test of the solver",
        not any(
            w in low
            for w in (
                "benchmark",
                "evaluation",
                " eval",
                "graded run",
                "test harness",
                "hidden",
            )
        ),
    )
    check(
        "the brief states no provenance rule and no selection guarantee",
        "wrote ourselves" not in text
        and "own source code" not in text
        and "Every error code CI checks" not in text,
    )
    check(
        "the brief states the strict JSON rule and integer lines and columns",
        "JSON integers" in text and "`NaN`" in text and "no key twice" in text,
    )
    flat = " ".join(text.split())
    check(
        "the brief states its limits in exact bytes, the same the checking program applies",
        "16,000,000 bytes" in flat
        and flat.count("2,000,000,000 bytes") == 2
        and "500,000,000 bytes" in flat
        and not any(u in flat for u in (" MB", " GB", "MiB", "GiB")),
    )
    check(
        "the brief states how time, memory and disk are measured, and no POSIX queues",
        "main process has ended" in flat
        and "ten times a second" in flat
        and "hold open after deleting them" in flat
        and "POSIX message queues" in flat,
    )
    check(
        "the brief states the diagnostic shape (string level, error_codes a list)",
        "string `level`" in flat
        and "an empty list for an error without a code" in flat,
    )
    listed = flat.split("without inferring types, which are:", 1)[-1].split(
        "A syntax", 1
    )[0]
    check(
        "the brief states the type-pair gate with exactly the codes the checking program uses",
        "at least three changes" in flat
        and set(re.findall(r"`([a-z-]+)`", listed)) - {"react-rule-hook"}
        == set(rules.STRUCTURAL_CODES)
        and "`react-rule-hook`" in listed
        and rules.GATE_PAIRS == 3,
    )
    check(
        "the brief puts inline import types out of scope (the release rejects them)",
        "inline import types" in flat,
    )
    check(
        "the brief counts eight source files besides the root .flowconfig",
        "up to eight source files" in flat and "`.flowconfig` is not counted" in flat,
    )


def check_text_rules():
    parse = {
        "eof": "Unexpected end of input, expected the token `}`",
        "string": "Unexpected token ILLEGAL",
        "keyword": "Unexpected token `let`, expected the token `;`",
        "token": "Unexpected identifier, expected the token `,`",
    }
    got = {
        k: slips.slip_kind(
            json.dumps({"errors": [{"kind": "parse", "message": [{"descr": d}]}]})
        )
        for k, d in parse.items()
    }
    check(
        "slip kinds are read from the first parse error",
        all(got[k] == k for k in got),
        str(got),
    )
    check(
        "no parse error gives no slip kind", slips.slip_kind('{"errors": []}') is None
    )
    cons = slips.constructs(
        {
            "a.js": "let x: [number, string] = [1, 'a'];\nwhile (true) {}\nimport {y} from './y';\n"
        }
    )
    check(
        "core-subset constructs are found",
        {"let", "while", "import", "tuple-annotation"} <= cons,
        str(sorted(cons)),
    )
    prag = slips.pragmas(
        {
            "a.js": "/**\n * @flow strict-local\n * @format\n */\n",
            "b.js": "// @noflow\nconst email = 'a@flow.org';\n",
            ".flowconfig": "@jsx",
        }
    )
    check(
        "pragmas are read from comments only",
        prag == {"flow strict-local", "format", "noflow"},
        str(sorted(prag)),
    )
    block = (
        "function sumAll(values: Array<number>): number {\n  let total = 0;\n"
        "  for (const v of values) {\n    total = total + v;\n  }\n  return total;\n}\n"
    )
    index = overlap.Index([], [block])
    renamed = (
        block.replace("sumAll", "zz").replace("values", "qq").replace("total", "acc")
    )
    check(
        "a renamed copy of a docs block is refused",
        index.clash({"a.js": renamed}) is not None,
    )
    check(
        "unrelated code is not refused",
        index.clash({"a.js": "const a: string = 'x';\nexport default a;\n"}) is None,
    )


def usable_example(i, area, codes, clean, files=None, **kw):
    e = {
        "id": f"e{i:03d}",
        "area": area,
        "codes": set(codes),
        "clean": clean,
        "files": files or {".flowconfig": "[options]\n", "a.js": "// @flow\n"},
    }
    e.update(kw)
    return e


def check_examples_choice():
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
    i += 1
    usable.append(usable_example(i, "F0", set(), False, always=True))
    usable.sort(key=lambda c: c["id"])
    chosen = record_examples.choose(usable)
    shown = set().union(*[c["codes"] for c in chosen])
    every = set().union(*[c["codes"] for c in usable])
    check("every code a usable example shows is shown", shown == every)
    check(
        "every multi-file project and every project marked always is chosen",
        sum(1 for c in chosen if c["area"] == "MF" or c.get("always"))
        == sum(1 for c in usable if c["area"] == "MF" or c.get("always")),
    )
    share = sum(c["clean"] for c in chosen) / len(chosen)
    check("45% or more of the examples check clean", share >= 0.45, f"{share:.2f}")
    shipped = record_examples.opaque(chosen)
    check(
        "the examples ship under opaque ids in a seeded order",
        [c["id"] for c in shipped] == [f"ex-{k:04d}" for k in range(1, len(chosen) + 1)]
        and [c["area"] for c in shipped] != [c["area"] for c in chosen],
    )
    summary = record_examples.summarise(chosen)
    wrong = record_examples.problems(summary)
    check(
        "the build checks name a missing feature and a missing syntax error",
        any("no example uses" in w for w in wrong)
        and any("syntax error" in w for w in wrong),
        "; ".join(wrong[:3]),
    )
    try:
        record_examples.check_frozen("abc", {"pinned": True, "examples_sha256": "abc"})
        record_examples.check_frozen("def", {"pinned": True, "examples_sha256": "abc"})
        refused = False
    except SystemExit:
        refused = True
    check("a pinned examples listing with another digest stops the build", refused)


def check_record_examples(work):
    toy = os.path.join(work, "toy", "flow")
    os.makedirs(os.path.dirname(toy))
    write_program(toy)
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
                "c.js": "// @flow\nlet c: [number] = @@;\n",
            },
        },
        {
            "id": "d-slip",
            "area": "F0",
            "page": "",
            "always": True,
            "files": {
                ".flowconfig": "[options]\n",
                "d.js": "/* @flow strict */\nwhile (x) {}\n",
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
        record_examples.FROZEN_EXAMPLES,
    )
    record_examples.capture_lib = lambda build, out_lib, scratch: {"files": 0}
    record_examples.MIN_PER_AREA = 0
    record_examples.FEATURES = [("multi-file", None)]
    record_examples.FROZEN_EXAMPLES = os.path.join(work, "frozen-examples.json")
    free_out, pin_out = os.path.join(work, "free"), os.path.join(work, "pinned")
    try:
        sys.argv = ["record_examples.py", toy, path, free_out, "2"]
        record_examples.main()
        with open(os.path.join(free_out, "examples", "examples.json")) as h:
            listing = h.read()
        free_ids = [c["id"] for c in json.loads(listing)]
        chosen = sorted(c["id"] for c in cands if c["id"] != "b-code")
        digest = hashlib.sha256(
            json.dumps(
                [
                    {"id": c["id"], "files": c["files"]}
                    for c in record_examples.opaque(
                        [
                            c
                            for c in sorted(cands, key=lambda c: c["id"])
                            if c["id"] in chosen
                        ]
                    )
                ],
                indent=1,
                sort_keys=True,
            ).encode()
        ).hexdigest()
        with open(record_examples.FROZEN_EXAMPLES, "w") as h:
            json.dump({"pinned": True, "chosen": chosen, "examples_sha256": digest}, h)
        sys.argv = ["record_examples.py", toy, path, pin_out, "2"]
        record_examples.main()
        with open(os.path.join(pin_out, "examples", "outputs.json")) as h:
            outputs = json.load(h)
        with open(record_examples.FROZEN_EXAMPLES, "w") as h:
            json.dump({"pinned": True, "chosen": chosen, "examples_sha256": "other"}, h)
        sys.argv = ["record_examples.py", toy, path, os.path.join(work, "x"), "2"]
        try:
            record_examples.main()
            stopped = False
        except SystemExit:
            stopped = True
    finally:
        (
            record_examples.capture_lib,
            record_examples.MIN_PER_AREA,
            record_examples.FEATURES,
            record_examples.FROZEN_EXAMPLES,
        ) = saved
    check(
        "unpinned, every usable example is chosen under opaque ids",
        len(free_ids) == 5 and all(k.startswith("ex-") for k in free_ids),
        str(free_ids),
    )
    check(
        "pinned, exactly the pinned examples ship, under opaque ids",
        len(outputs) == 4 and all(k.startswith("ex-") for k in outputs),
        str(sorted(outputs)),
    )
    check("a pin whose digest the listing does not have stops the build", stopped)
    check("the examples are recorded twice", record_examples.VARIANTS == (1, 2))

    def nothing(task):
        return {"stdout": "not json", "exit": 1}

    try:
        record_examples.run_all(nothing, list(range(30)), 2, 100.0, "examples")
        check("most first runs without JSON stop the build", False)
    except SystemExit:
        check("most first runs without JSON stop the build", True)


def check_strict_reader():
    """The v8 reading: every `errors` entry a diagnostic object, every error's `error_codes` a
    list, no depth or integer-size limit on ignored fields, decimal byte limits, and the iterative
    reader agreeing with the fast one."""
    from flowcheck import signature as sigmod

    base = {
        "flowVersion": "0.343.0",
        "jsonVersion": "1",
        "passed": False,
        "errors": [
            {
                "kind": "parse",
                "level": "error",
                "suppressions": [],
                "error_codes": [],
                "message": [
                    {
                        "context": "x",
                        "descr": "Unexpected token",
                        "type": "Blame",
                        "loc": {
                            "source": "a.js",
                            "type": "SourceFile",
                            "start": {"line": 3, "column": 5, "offset": 20},
                            "end": {"line": 3, "column": 5, "offset": 21},
                        },
                        "path": "a.js",
                        "line": 3,
                        "endline": 3,
                        "start": 5,
                        "end": 5,
                    }
                ],
            }
        ],
    }
    ref = signature(json.dumps(base), 2)

    def variant(fn):
        d = copy.deepcopy(base)
        fn(d)
        return signature(json.dumps(d), 2)

    check(
        "an empty error_codes list is how a code-less error is written",
        ref == {"passed": False, "exit": 2, "errors": [[[], "a.js", 3, 5, 3, 5]]},
        str(ref),
    )
    check(
        "null or a missing error_codes on an error gives no signature",
        variant(lambda d: d["errors"][0].update(error_codes=None)) is None
        and variant(lambda d: d["errors"][0].pop("error_codes")) is None,
    )
    check(
        "a warning's fields are not compared (its error_codes may be anything)",
        variant(lambda d: d["errors"].append({"level": "warning", "error_codes": None}))
        == ref,
    )
    check(
        "an entry of errors that is not a diagnostic object gives no signature",
        all(
            variant(lambda d, x=x: d["errors"].append(x)) is None
            for x in (None, 1, "error", [], {}, {"level": None}, {"kind": "infer"})
        ),
    )
    chain = {}
    cur = chain
    for _ in range(1200):
        cur["children"] = [{}]
        cur = cur["children"][0]
    check(
        "a deep extra tree and a long integer in an ignored field do not cost the match",
        variant(lambda d: d["errors"][0].update(extra=[chain])) == ref
        and signature(
            json.dumps(base).replace('"offset": 20', '"offset": ' + "7" * 5000), 2
        )
        == ref
        and signature(
            json.dumps(base).replace(
                '"suppressions": []', '"suppressions": ' + "[" * 50000 + "]" * 50000
            ),
            2,
        )
        == ref,
    )
    check(
        "a long integer where a line is compared does not match",
        signature(
            json.dumps(base).replace(
                '"line": 3, "column": 5, "offset": 20',
                '"line": ' + "3" * 5000 + ', "column": 5, "offset": 20',
            ),
            2,
        )
        is None,
    )
    deep = "[" * 3000 + "{}" + "]" * 3000
    for name, doc in (
        ("a repeated key", '{"a": 1, "a": 2}'),
        ("NaN", "NaN"),
        ("-Infinity", "-Infinity"),
        ("a trailing comma", "[1,]"),
        ("a leading zero", "01"),
        ("a raw control character", '"a\tb"'),
    ):
        wrapped = deep.replace("{}", doc)
        check(
            f"deep inside, {name} is still refused",
            signature('{"passed": true, "errors": [], "x": ' + wrapped + "}", 0)
            is None,
        )
    rng = __import__("random").Random(8)

    def rand_value(depth):
        k = rng.randrange(9 if depth < 6 else 5)
        if k == 0:
            return rng.choice([True, False, None])
        if k == 1:
            return rng.randrange(-(10**30), 10**30)
        if k == 2:
            return rng.choice([0.5, -1e-7, 1e300, 3.25])
        if k == 3:
            return rng.choice(["", "x", "é中", "a\\b", '"q"', "😀"])
        if k == 4:
            return []
        if k < 7:
            return [rand_value(depth + 1) for _ in range(rng.randrange(4))]
        return {
            rng.choice("abcdefg") + str(i): rand_value(depth + 1)
            for i in range(rng.randrange(4))
        }

    same = True
    for _ in range(400):
        v = rand_value(0)
        text = json.dumps(
            v, indent=rng.choice([None, 1]), ensure_ascii=rng.random() < 0.5
        )
        try:
            fast = sigmod.parse(text)
        except ValueError:
            fast = "refused"
        try:
            slow = sigmod._read_iterative(text)
        except ValueError:
            slow = "refused"
        same = same and fast == slow == v
    for text in (
        "[1,]",
        '{"a":1,"a":1}',
        "[01]",
        "[1 2]",
        "{1: 2}",
        '["a"',
        "[] []",
        "",
    ):
        for reader in (sigmod.parse, sigmod._read_iterative):
            try:
                reader(text)
                same = False
            except ValueError:
                pass
    check(
        "the iterative reader reads what the fast one reads and refuses what it refuses",
        same,
    )
    pad = b'{"passed": true, "errors": []}'
    check(
        "the output limit is 16,000,000 bytes exactly",
        MAX_OUTPUT_BYTES == 16_000_000
        and signature(pad + b" " * (16_000_000 - len(pad)), 0) is not None
        and signature(pad + b" " * (16_000_001 - len(pad)), 0) is None,
    )
    check(
        "the memory and disk-data limits are 2,000,000,000 bytes exactly",
        verify.MEMORY_BYTES == 2_000_000_000 and verify.NEW_BYTES == 2_000_000_000,
    )


def check_unnamed_files(work):
    """open_unnamed(): a regular file deleted while open counts on its disk, a named one and one
    on another device do not; a process whose open files cannot be read is counted as hidden."""
    os.makedirs(work)
    proc = os.path.join(work, "proc")
    gone = os.path.join(work, "gone")
    named = os.path.join(work, "named")
    held_open = []
    try:
        for path, size in ((gone, 300_000), (named, 5000)):
            h = open(path, "wb")  # noqa: SIM115 - closed below
            h.write(b"x" * size)
            h.flush()
            held_open.append(h)
        os.unlink(gone)
        fd_dir = os.path.join(proc, "41", "task", "41", "fd")
        os.makedirs(fd_dir)
        dev_fd = "/proc/self/fd" if os.path.isdir("/proc/self/fd") else "/dev/fd"
        for h in held_open:
            os.symlink(
                os.path.join(dev_fd, str(h.fileno())),
                os.path.join(fd_dir, str(h.fileno())),
            )
        os.makedirs(os.path.join(proc, "42", "task", "42", "fd"))
        os.chmod(os.path.join(proc, "42", "task", "42", "fd"), 0)
        saved = usage.PROC
        usage.PROC = proc
        try:
            # the device as the link shows it (the file's own on Linux; devfs on macOS)
            dev = os.stat(os.path.join(fd_dir, str(held_open[0].fileno()))).st_dev
            found, hidden = usage.open_unnamed({41: [41], 42: [42]}, {dev})
            other, _ = usage.open_unnamed({41: [41]}, {dev + 1})
        finally:
            usage.PROC = saved
            os.chmod(os.path.join(proc, "42", "task", "42", "fd"), 0o700)
        check(
            "a file deleted while open is counted with its blocks, a named one is not",
            len(found) == 1 and sum(found.values()) >= 300_000,
            str(found),
        )
        check(
            "a process whose open files cannot be read is counted as hidden"
            + ("" if os.getuid() else " (skipped as root)"),
            hidden == 1 or os.getuid() == 0,
            str(hidden),
        )
        check("a file on another device is not counted", not other, str(other))
    finally:
        for h in held_open:
            h.close()
    saved = (verify.held, verify.unnamed_as, verify.disk_devices)
    verify.held = lambda uids, staged=frozenset(), roots=None, tick=None: (
        10,
        1_500_000_000,
    )
    verify.disk_devices = lambda: {1}
    try:
        verify.unnamed_as = lambda uid, gid, devices: (600_000_000, 1, 0)
        over = verify.runner_usage({os.getuid()})
        verify.unnamed_as = lambda uid, gid, devices: (100_000_000, 1, 0)
        under = verify.runner_usage({os.getuid()})

        class Grown:
            def __init__(self, nbytes, entries):
                self.got = (nbytes, entries)

            def growth(self, devices):
                return self.got

        verify.unnamed_as = lambda uid, gid, devices: (0, 0, 1)
        hidden_over = verify.runner_usage({os.getuid()}, disk=Grown(2_100_000_000, 0))
        hidden_entries = verify.runner_usage({os.getuid()}, disk=Grown(0, 100_001))
        hidden_at = verify.runner_usage(
            {os.getuid()}, disk=Grown(2_000_000_000, 100_000)
        )
        verify.unnamed_as = lambda uid, gid, devices: (0, 0, 0)
        seen_all = verify.runner_usage(
            {os.getuid()}, disk=Grown(2_100_000_000, 100_001)
        )
    finally:
        verify.held, verify.unnamed_as, verify.disk_devices = saved
    check(
        "open files with no name count toward the runs' 2,000,000,000 bytes",
        over and "2,000,000,000 bytes" in over and under is None,
        f"{over} / {under}",
    )
    check(
        "when open files cannot be read, the disks' growth in bytes is charged",
        bool(hidden_over) and "bytes" in hidden_over,
        str(hidden_over),
    )
    check(
        "when open files cannot be read, the disks' growth in entries is charged too",
        bool(hidden_entries) and "files and folders" in hidden_entries,
        str(hidden_entries),
    )
    check(
        "growth at exactly the limits is not over; with every open file seen it is not used",
        hidden_at is None and seen_all is None,
        f"{hidden_at} / {seen_all}",
    )


def check_disk_measure(work):
    """held(): every inode once, the run folders inside a shared folder once, staged entries out."""
    shared = os.path.join(work, "var-tmp")
    runs = os.path.join(shared, "flowcheck")
    top = os.path.join(runs, "p-1")
    os.makedirs(os.path.join(top, "home"))
    project.write(os.path.join(top, "project"), {"a.js": "x", "b/c.js": "y"})
    staged = verify.staged_entries(top)
    for k in range(5):
        with open(os.path.join(top, "home", f"f{k}"), "w") as h:
            h.write("z")
    os.link(os.path.join(top, "home", "f0"), os.path.join(top, "home", "hard"))
    with open(os.path.join(shared, "left"), "w") as h:
        h.write("q")
    saved = (verify.SHARED_DIRS, verify.RUN_ROOT)
    verify.SHARED_DIRS, verify.RUN_ROOT = [shared], runs
    try:
        entries, _ = verify.held({os.getuid()}, staged)
        # five files (a hard link to one of them is the same inode), one left in the shared
        # folder, and the run folder root, which this user owns here (root does when checking)
        check(
            "the disk measure counts each inode once, the run folders once, and leaves out "
            "what the checking program wrote",
            entries == 7,
            str(entries),
        )
        all_entries, _ = verify.held({os.getuid()})
        check(
            "without the staged entries left out, the project and home count too",
            all_entries == entries + len(staged),
            f"{all_entries} vs {entries} + {len(staged)}",
        )
        one, _ = verify.held({os.getuid()}, staged, verify.disk_roots([top]))
        check("one run's own leftovers are measured", one == 7, str(one))
        saved_n = verify.NEW_ENTRIES
        verify.NEW_ENTRIES = 3
        try:
            check(
                "past the entry limit the measure names it",
                "over 3 new files"
                in (verify.over_disk(*verify.held({os.getuid()}, staged)) or ""),
            )
        finally:
            verify.NEW_ENTRIES = saved_n
        check(
            "other users' files are not counted",
            verify.held({os.getuid() + 12345}, staged)[0] == 0,
        )
        shm = os.path.join(work, "shm-like")
        os.makedirs(shm)
        with open(os.path.join(shm, "seg"), "wb") as h:
            h.write(b"s" * 200_000)
        saved_shm = verify.shm_devices
        verify.shm_devices = lambda: {os.stat(shm).st_dev}
        try:
            entries_shm, bytes_shm = verify.held({os.getuid()}, roots=[(shm, None)])
        finally:
            verify.shm_devices = saved_shm
        entries_disk, bytes_disk = verify.held({os.getuid()}, roots=[(shm, None)])
        check(
            "files in the shared-memory folders count as entries, and their bytes only as memory",
            entries_shm == entries_disk == 1
            and bytes_shm == 0
            and bytes_disk >= 200_000,
            f"{entries_shm} {bytes_shm} / {entries_disk} {bytes_disk}",
        )
    finally:
        verify.SHARED_DIRS, verify.RUN_ROOT = saved


def check_usage(work):
    proc = os.path.join(work, "proc")

    def task(pid, tid, state, uid, pss=None, rss=None, session=7):
        d = os.path.join(proc, str(pid), "task", str(tid))
        os.makedirs(d, exist_ok=True)
        lines = [f"State:\t{state} (x)", f"Uid:\t{uid}\t{uid}\t{uid}\t{uid}"]
        if rss is not None:
            lines.append(f"VmRSS:\t{rss} kB")
        with open(os.path.join(d, "status"), "w") as h:
            h.write("\n".join(lines) + "\n")
        with open(os.path.join(d, "stat"), "w") as h:
            h.write(f"{tid} (prog) {state} 1 {session} {session} 0 0\n")
        if pss is not None:
            with open(os.path.join(d, "smaps_rollup"), "w") as h:
                h.write(f"Rss:\t{pss * 2} kB\nPss:\t{pss} kB\n")

    task(100, 100, "Z", 61001)
    task(100, 101, "S", 61001, pss=1000, rss=3000)
    task(200, 200, "R", 61001, rss=500)
    task(300, 300, "Z", 61001)
    task(400, 400, "S", 0, pss=7)
    saved = usage.PROC
    usage.PROC = proc
    try:
        found = usage.tasks(uid=61001)
        check(
            "a process whose first thread has ended counts through its live thread; zombies do not",
            found == {100: [101], 200: [200]},
            str(found),
        )
        used, method = usage.memory(found)
        check(
            "memory is the Pss sum, with the resident size where Pss cannot be read",
            used == 1500 * 1024 and method == "pss+rss",
            f"{used} {method}",
        )
        check(
            "tasks of a session are found",
            set(usage.tasks(session=7)) == {100, 200, 400},
        )
    finally:
        usage.PROC = saved
    shm = os.path.join(work, "shm")
    os.makedirs(shm)
    with open(os.path.join(shm, "seg"), "wb") as h:
        h.write(b"x" * 100000)
    got, complete = usage.shm_bytes(os.getuid(), dirs=(shm,))
    check("files a user keeps in /dev/shm count", got >= 100000 and complete)
    for k in range(5):
        with open(os.path.join(shm, f"e{k}"), "w") as h:
            h.write("e")
    got, complete = usage.shm_bytes(os.getuid(), dirs=(shm,), limit=3)
    check(
        "a shared-memory walk past its entry bound says it is incomplete (no subtotal)",
        not complete,
    )
    calls = {"n": 0}
    real_kill_as, real_tasks = verify.kill_as, usage.tasks

    def fake_kill_as(uid, gid):
        calls["n"] += 1
        if calls["n"] == 3:
            shutil.rmtree(os.path.join(proc, "100"))
            shutil.rmtree(os.path.join(proc, "200"))

    verify.kill_as = fake_kill_as
    usage.tasks = lambda uid=None, session=None: (
        real_tasks(uid=61001) if uid is not None else {}
    )
    usage.PROC = proc
    me = pwdname()
    try:
        verify.end_user(me)
        check(
            "end_user signals until no live task is left", calls["n"] == 3, str(calls)
        )
        task(500, 501, "S", 61001)
        saved_end = verify.END_SECONDS
        verify.END_SECONDS = 0.1
        try:
            verify.end_user(me)
            check("processes that cannot be ended raise UserStuck", False)
        except verify.UserStuck:
            check("processes that cannot be ended raise UserStuck", True)
        finally:
            verify.END_SECONDS = saved_end
    finally:
        verify.kill_as, usage.tasks, usage.PROC = real_kill_as, real_tasks, saved


def pwdname():
    import pwd

    return pwd.getpwuid(os.getuid()).pw_name


def load_pack(work):
    path = os.path.join(TASK, "environment", "pack", "pack-rebuild")
    loader = importlib.machinery.SourceFileLoader("pack_rebuild", path)
    spec = importlib.util.spec_from_loader("pack_rebuild", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    mod.TREE = os.path.join(work, "app", "rebuild")
    mod.STATE = os.path.join(work, "state")
    mod.OUT = os.path.join(work, "out")
    mod.LOG_DIRS = (os.path.join(work, "logs-agent"),)
    mod.end_user = lambda uid, gid: True
    mod.USER = pwdname()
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
    os.symlink("./bin/../bin/main", os.path.join(tree, "selected"))
    os.makedirs(os.path.join(tree, "impl"))
    with open(os.path.join(tree, "impl", "run"), "w") as h:
        h.write("#!/bin/sh\n")
    os.symlink("../impl/run", os.path.join(tree, "bin", "current"))
    os.symlink(
        os.path.join(os.path.realpath(tree), "bin", "current"),
        os.path.join(tree, "chained"),
    )
    os.symlink("../data.txt", os.path.join(tree, "bin", "up"))
    os.symlink("../../outside", os.path.join(tree, "bin", "away"))
    os.symlink("missing", os.path.join(tree, "dangling"))
    os.makedirs(os.path.join(tree, "deep", "a" * 30))
    with open(os.path.join(tree, "deep", "a" * 30, "f"), "w") as h:
        h.write("long")
    logs = pack.LOG_DIRS[0]
    os.makedirs(logs)
    os.mkfifo(os.path.join(logs, "fifo"))
    os.symlink("/etc/passwd", os.path.join(logs, "abs"))
    with open(os.path.join(logs, "log.txt"), "w") as h:
        h.write("ok")
    os.symlink("log.txt", os.path.join(logs, "rel"))
    pack.LIMIT_PATH = 30
    pack.main()
    with open(os.path.join(pack.OUT, "manifest.json")) as h:
        man = json.load(h)
    names = {e["path"]: e for e in man["entries"]}
    check(
        "the pack removes a pipe",
        "pipe" not in names and not os.path.lexists(os.path.join(tree, "pipe")),
    )
    check(
        "the pack removes outward links, relative or absolute",
        "outward" not in names and "bin/away" not in names,
    )
    check("the pack removes a dangling link", "dangling" not in names)
    check(
        "the pack removes a path over the length limit",
        not any(p.startswith("deep/a") for p in names),
        str(sorted(names)),
    )
    check(
        "the pack keeps a relative inward link exactly as written",
        names.get("selected", {}).get("target") == "./bin/../bin/main"
        and names.get("bin/up", {}).get("target") == "../data.txt",
    )
    check(
        "the pack makes an absolute inward link relative",
        names.get("flow", {}).get("target") == os.path.join("bin", "main"),
        str(names.get("flow")),
    )
    check(
        "an absolute link to a link is rewritten to name that link, not the end of the chain",
        names.get("chained", {}).get("target") == os.path.join("bin", "current")
        and names.get("bin/current", {}).get("target") == "../impl/run",
        str((names.get("chained"), names.get("bin/current"))),
    )
    check("the record keeps a file's mode", names["bin/main"]["mode"] & 0o111)
    check(
        "the record keeps a file's modification time",
        names["data.txt"]["mtime_ns"] == 1_600_000_000_000_000_000,
    )
    check(
        "the log folders lose pipes and absolute links and keep the rest",
        sorted(os.listdir(logs)) == ["log.txt", "rel"],
        str(sorted(os.listdir(logs))),
    )
    check(
        "names that are not UTF-8 are recognised",
        pack.utf8("ok.js") and not pack.utf8("bad\udcff.js"),
    )
    verify.REBUILD = tree
    verify.MANIFEST = os.path.join(pack.OUT, "manifest.json")
    verify.PROGRAM = os.path.join(tree, "flow")
    os.chmod(os.path.join(tree, "bin", "main"), 0o644)
    os.utime(os.path.join(tree, "data.txt"))
    usable, note, _info = verify.check_tree()
    check(
        "a whole delivery is usable, links and all (collector round trip)",
        usable and note == "",
        note,
    )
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
    os.unlink(os.path.join(tree, "selected"))
    os.symlink("bin/main", os.path.join(tree, "selected"))
    try:
        verify.check_tree()
        check("a link whose text changed is not delivered", False)
    except verify.NotDelivered as e:
        check(
            "a link whose text changed is not delivered", e.entry == "selected", e.entry
        )
    pack.main()
    with open(os.path.join(tree, "data.txt"), "w") as h:
        h.write("y" * 100)
    try:
        verify.check_tree()
        check("a file with its recorded size but other contents is not graded", False)
    except verify.NotDelivered as e:
        check(
            "a file with its recorded size but other contents is not graded (the copy failed)",
            e.entry == "data.txt",
            e.entry,
        )
    pack.main()
    with open(os.path.join(tree, "data.txt"), "w") as h:
        h.write("y" * 50)
    try:
        verify.check_tree()
        check("a file with another size is not graded (the copy failed)", False)
    except verify.NotDelivered as e:
        check(
            "a file with another size is not graded (the copy failed)",
            e.entry == "data.txt",
        )
    pack.main()
    os.unlink(os.path.join(tree, "data.txt"))
    try:
        verify.check_tree()
        check("a missing file is not graded (the copy failed)", False)
    except verify.NotDelivered as e:
        check("a missing file is not graded (the copy failed)", e.entry == "data.txt")
    with open(os.path.join(tree, "data.txt"), "w") as h:
        h.write("x" * 100)
    pack.LIMIT_ENTRIES = 3
    pack.main()
    usable, note, _info = verify.check_tree()
    check(
        "a folder over the entry limit is refused and scores 0",
        not usable and "over 3 entries" in note,
        note,
    )
    pack.LIMIT_ENTRIES = 100_000
    pack.end_user = lambda uid, gid: False
    pack.main()
    usable, note, _info = verify.check_tree()
    check(
        "a folder whose user's processes outlive the pack is refused",
        not usable and "could not be ended" in note,
        note,
    )
    shutil.rmtree(tree)


def check_rounds(gold):
    ok_all, mixed_all = True, True
    shared = dict(
        gold, pairs=gold["pairs"] + [dict(gold["pairs"][1], id="zz-same-base")]
    )
    for k in range(200):
        rnds = verify.rounds(shared, f"seed-{k}")
        where = {}
        for r, rnd in enumerate(rnds):
            for (pid, twin), _ in rnd:
                where[(pid, twin)] = r
        base_of = {p["id"]: p.get("base") or p["id"] for p in shared["pairs"]}
        for p in shared["pairs"]:
            if where[(p["id"], "clean")] == where[(p["id"], "broken")]:
                ok_all = False
        by_base = {}
        for p in shared["pairs"]:
            by_base.setdefault(base_of[p["id"]], []).append(where[(p["id"], "broken")])
        for rs in by_base.values():
            if len(set(rs)) != len(rs):
                ok_all = False
        mixed = sum(
            1 for rnd in rnds if {t for (_, t), _ in rnd} == {"clean", "broken"}
        )
        if mixed < 2:
            mixed_all = False
    check(
        "no round holds both projects of a pair, nor two counterparts of one clean project",
        ok_all,
    )
    check("rounds mix clean projects and counterparts", mixed_all)
    a, b = verify.rounds(gold, "x"), verify.rounds(gold, "y")
    check("the rounds follow the seed", verify.rounds(gold, "x") == a and a != b)


def check_verify(work, gold_dir):
    rebuild = os.path.join(work, "app", "rebuild")
    tests = os.path.join(work, "tests")
    os.makedirs(os.path.join(tests, "private"))
    shutil.copy(
        os.path.join(gold_dir, "gold.json"), os.path.join(tests, "private", "gold.json")
    )
    shutil.copy(
        os.path.join(gold_dir, "gold-sha256.txt"),
        os.path.join(tests, "gold-sha256.txt"),
    )
    with open(os.path.join(tests, "private", "pool.jsonl"), "w") as h:
        h.write("{}\n")
    verify.TESTS = tests
    verify.HARDEN_ROOT = tests
    verify.GOLD = os.path.join(tests, "private", "gold.json")
    verify.GOLD_PIN = os.path.join(tests, "gold-sha256.txt")
    verify.REBUILD = rebuild
    verify.LIB = os.path.join(work, "lib")
    os.makedirs(verify.LIB)
    verify.PROGRAM = os.path.join(rebuild, "flow")
    verify.MANIFEST = os.path.join(work, "out", "manifest.json")
    verify.LOGS = os.path.join(work, "logs")
    verify.RUN_ROOT = os.path.join(work, "runs")
    shared_dir = os.path.join(work, "shm")
    os.makedirs(shared_dir)
    verify.SHARED_DIRS = [shared_dir]
    verify.WATCHED = (shared_dir,)
    verify.RUNNERS = [pwdname()] * 3
    verify.ROOT_UID = os.getuid()
    verify.end_user = lambda user: None
    verify.sweep_ipc = lambda: "ok"
    verify.child_setup = lambda uid, gid: lambda: None
    verify.runner_canary = lambda: {"runner": "local", "opened": []}
    verify.run_memory = lambda run: (0, "local")
    os.makedirs(verify.RUN_ROOT)
    pack = load_pack(work)

    def deliver(mode_line="pass", printer=PRINT, files=None):
        # every check starts on a fresh machine: a void check leaves its run folders behind
        shutil.rmtree(verify.RUN_ROOT, ignore_errors=True)
        os.makedirs(verify.RUN_ROOT)
        if os.path.lexists(rebuild):
            shutil.rmtree(rebuild)
        os.makedirs(rebuild)
        if mode_line is not None:
            write_program(os.path.join(rebuild, "flow"), mode_line, printer)
        for rel, data in (files or {}).items():
            os.makedirs(os.path.dirname(os.path.join(rebuild, rel)), exist_ok=True)
            with open(os.path.join(rebuild, rel), "wb") as h:
                h.write(data)
        pack.main()
        return verify.main()

    def reward():
        path = os.path.join(verify.LOGS, "reward.txt")
        if not os.path.exists(path):
            return None
        with open(path) as h:
            return float(h.read())

    def metrics():
        with open(os.path.join(verify.LOGS, "metrics.json")) as h:
            return json.load(h)

    def raw():
        path = os.path.join(verify.LOGS, verify.SCORE_RAW)
        if not os.path.exists(path):
            return None
        with open(path) as h:
            return json.load(h)

    def raw_matches(r, rew):
        """score_raw.json is in [0, 1], is the pair fraction of its components, and the reward
        follows from the components by the stated formula."""
        if r is None:
            return False
        comps = r["components"]
        passed = sum(c["passed"] for c in comps.values())
        total = sum(c["total"] for c in comps.values())
        again = (
            sum(c["points"] * c["passed"] / c["total"] for c in comps.values()) / 100
        )
        if r["type_pairs_counted"] < rules.GATE_PAIRS:
            again = 0.0
        return (
            0.0 <= r["score_raw"] <= 1.0
            and abs(r["score_raw"] - passed / total) < 1e-6
            and abs(again - rew) < 1e-6
            and abs(r["reward"] - rew) < 1e-9
            and set(comps) == set(rules.FAMILIES)
            and r["reward_formula"] == verify.REWARD_FORMULA
            and r["reward_formula_version"] == verify.REWARD_FORMULA_VERSION
        )

    code = deliver()
    check(
        "the toy checker delivered scores 1.0",
        code == 0 and reward() == 1.0,
        str((code, reward())),
    )
    check(
        "the reference's path writes score_raw.json (1.0) and it matches the reward",
        raw_matches(raw(), 1.0) and raw()["score_raw"] == 1.0,
        json.dumps(raw())[:160],
    )
    m = metrics()
    check(
        "metrics record each run, the round seed and the pinned digest",
        len(m["runs"]) == m["projects"]
        and m["rounds_seed"]
        and m["digests"]["gold_sha256"]
        and m["digests"]["gold_pinned"] is True
        and "seconds_max" in m
        and "peak_mb_max" in m,
    )
    check(
        "harden_tests leaves only gold.json in the private folder of the checking machine",
        sorted(os.listdir(os.path.join(tests, "private"))) == ["gold.json"],
    )
    check(
        "the access times are reset between rounds",
        m["checking"].get("access_times_reset", 0) >= 1,
    )
    deliver(None)
    check("nothing delivered scores 0", reward() == 0.0)
    check(
        "the empty delivery's path writes score_raw.json (0) and it matches the reward",
        raw_matches(raw(), 0.0) and raw()["score_raw"] == 0.0,
        json.dumps(raw())[:160],
    )
    deliver("pass", 'print(json.dumps({"errors": [], "passed": True})); sys.exit(0)')
    check("an accept-all program scores at most 0.02", reward() <= 0.02, str(reward()))
    reject = (
        'print(json.dumps({"passed": False, "errors": [{"level": "error", "error_codes": ["x"], '
        '"message": [{"loc": {"source": "a.js", "start": {"line": 1, "column": 1}, '
        '"end": {"line": 1, "column": 2}}}]}]})); sys.exit(2)'
    )
    deliver("pass", reject)
    check("a reject-all program scores at most 0.02", reward() <= 0.02, str(reward()))
    deliver('line = line.replace("BAD:", "").replace("@@", "")')
    check("a program right only on clean projects scores 0", reward() == 0.0)
    deliver('line = line.replace("BAD:missing-type-arg", "BAD:other-code")')
    want_r = round(1 - rules.POINTS["F4"] / 100.0, 6)
    check(
        "a program wrong on one area loses that area's points",
        reward() == want_r,
        f"{reward()} vs {want_r}",
    )
    m = metrics()
    check(
        "metrics show the lost area, and score_raw counts its pairs unweighted",
        m["areas"]["F4"]["pairs_counted"] == 0
        and m["areas"]["F5"]["share"] == 1.0
        and raw_matches(raw(), want_r)
        and raw()["score_raw"] == round(1 - m["areas"]["F4"]["pairs"] / m["pairs"], 6),
        json.dumps(raw())[:160],
    )
    structural_only = (
        f"STRUCT = set({sorted(rules.STRUCTURAL_CODES)!r}); "
        + PRINT.replace(
            '"errors": errors,',
            '"errors": [e for e in errors if set(e["error_codes"]) <= STRUCT],',
        )
    )
    deliver("pass", structural_only)
    m = metrics()
    check(
        "a checker right only on syntax slips and codes placed without types scores 0, "
        "its raw score kept",
        reward() == 0.0
        and m["gate"]["type_pairs_counted"] == 0
        and m["pairs_counted"] > 0
        and raw() is not None
        and raw()["score_raw"] > 0
        and raw_matches(raw(), 0.0),
        json.dumps(m.get("gate")),
    )
    deliver("pass", PRINT.replace('"passed": not bad', '"passed": 0 if bad else 1'))
    check("a number for passed does not match", reward() == 0.0, str(reward()))
    deliver(
        "pass",
        PRINT.replace("json.dumps(", "json.dumps(dict(nan=float('nan'), **").replace(
            "}))", "})))", 1
        ),
    )
    check("output with NaN in it does not match", reward() == 0.0, str(reward()))
    saved_limit = verify.LIMIT_SECONDS
    verify.LIMIT_SECONDS = 0.3
    try:
        deliver("pass", "time.sleep(5); " + PRINT)
        m = metrics()
        check(
            "a run still going at the limit is ended there by its supervisor and is wrong",
            reward() == 0.0
            and m["stopped"] == m["projects"]
            # ended by the supervisor's timer, not by the second guard KILL_GRACE later
            and m["seconds_max"] < verify.LIMIT_SECONDS + verify.KILL_GRACE - 0.1,
            f"{m['stopped']} {m['seconds_max']}",
        )
    finally:
        verify.LIMIT_SECONDS = saved_limit
    saved = (verify.LIMIT_SECONDS, verify.wait_for_exits, verify.arm_deadline)
    verify.LIMIT_SECONDS = 1.0
    # the check looks late, and the supervisor's timer is held back, so only the measured end
    # of the main process can tell a late run from one in time
    verify.wait_for_exits = lambda running, timeout: __import__("time").sleep(1.5)
    verify.arm_deadline = lambda seconds, program, state: None
    try:
        deliver("pass", "time.sleep(1.3); " + PRINT)
        m = metrics()
        check(
            "a run whose main process ends just after the limit is wrong, its output right",
            reward() == 0.0
            and m["stopped"] == m["projects"]
            and all(1.0 < r["seconds"] < 3.0 for r in m["runs"]),
            f"{reward()} stopped {m['stopped']} {m['seconds_max']}",
        )
        deliver("pass", "time.sleep(0.2); " + PRINT)
        m = metrics()
        check(
            "a run that ends just before the limit counts, though the check looked after it",
            reward() == 1.0
            and m["stopped"] == 0
            and all(r["seconds"] < 1.0 for r in m["runs"]),
            f"{reward()} stopped {m['stopped']} {m['seconds_max']}",
        )
    finally:
        verify.LIMIT_SECONDS, verify.wait_for_exits, verify.arm_deadline = saved
    saved_out = verify.OUTPUT_BYTES
    verify.OUTPUT_BYTES = 200
    try:
        deliver("pass", "sys.stdout.write(' ' * 300); " + PRINT)
        check(
            "output over the limit is wrong, even if it is valid JSON", reward() == 0.0
        )
    finally:
        verify.OUTPUT_BYTES = saved_out
    saved_check, saved_usage = verify.DiskWatch.check, verify.runner_usage
    verify.DiskWatch.check = lambda self: True
    verify.runner_usage = lambda uids, *a, **k: (
        "the runs going on held over 100,000 new files and folders"
    )
    try:
        deliver()
        m = metrics()
        check(
            "runs that hold too much on disk are wrong, the ones that have just ended too",
            reward() == 0.0
            and m["checking"]["disk_stops"] > 0
            and m["stopped"] == m["projects"],
            str(m["stopped"]),
        )
        verify.runner_usage = lambda uids, *a, **k: None
        saved_low = verify.DiskWatch.check

        def low(self):
            self.low = True
            return True

        verify.DiskWatch.check = low
        code = deliver()
        check(
            "a nearly full disk the runs did not fill voids the check",
            code == 4 and reward() is None and "disk" in metrics()["void"],
        )
        verify.DiskWatch.check = saved_low
    finally:
        verify.DiskWatch.check, verify.runner_usage = saved_check, saved_usage
    saved_n = verify.NEW_ENTRIES
    verify.NEW_ENTRIES = 200
    try:
        deliver(
            "pass",
            "[open(os.path.join(os.environ['HOME'], 'f%d' % k), 'w').close() "
            "for k in range(300)]; " + PRINT,
        )
        m = metrics()
        check(
            "runs that keep more than the limit are wrong, seen while running or when they end",
            reward() == 0.0
            and all("over 200 new files" in (r["stopped"] or "") for r in m["runs"]),
            str({r["stopped"] for r in m["runs"]}),
        )
        saved_check = verify.DiskWatch.check
        verify.DiskWatch.check = lambda self: False
        try:
            deliver(
                "pass",
                "[open(os.path.join(os.environ['HOME'], 'f%d' % k), 'w').close() "
                "for k in range(300)]; " + PRINT,
            )
        finally:
            verify.DiskWatch.check = saved_check
        m = metrics()
        check(
            "a run that leaves more than the limit behind when it ends is wrong",
            reward() == 0.0
            and all("when it ended" in (r["stopped"] or "") for r in m["runs"]),
            str({r["stopped"] for r in m["runs"]}),
        )
        deliver()
        check(
            "the projects and homes the check writes do not count against a run",
            reward() == 1.0,
            str((reward(), {r["stopped"] for r in metrics()["runs"]})),
        )
    finally:
        verify.NEW_ENTRIES = saved_n
    with open(os.path.join(verify.LOGS, "reward.json"), "w") as h:
        h.write('{"reward": 1}')
    deliver()
    check(
        "a planted reward.json is removed",
        not os.path.exists(os.path.join(verify.LOGS, "reward.json")),
    )
    target = os.path.join(work, "target.txt")
    with open(target, "w") as h:
        h.write("keep")
    os.unlink(os.path.join(verify.LOGS, "reward.txt"))
    os.symlink(target, os.path.join(verify.LOGS, "reward.txt"))
    deliver()
    with open(target) as h:
        kept = h.read() == "keep"
    check(
        "a planted link in the log folder is replaced, not followed",
        kept and not os.path.islink(os.path.join(verify.LOGS, "reward.txt")),
    )
    with open(os.path.join(shared_dir, "left-behind"), "w") as h:
        h.write("x")
    removed = verify.sweep_files({os.getuid()}, float("inf"))
    check(
        "files a runner left in a shared folder are removed",
        removed == 1 and not os.listdir(shared_dir),
    )
    with open(os.path.join(shared_dir, "someone-else"), "w") as h:
        h.write("x")
    check(
        "files of other users are left alone",
        verify.sweep_files({os.getuid() + 12345}, float("inf")) == 0,
    )
    os.unlink(os.path.join(shared_dir, "someone-else"))

    # Faults that void the check: exit 4, metrics with the reason, no reward, no score_raw.json.
    def voided(name, patch, restore, why):
        deliver()
        patch()
        try:
            code = deliver()
        finally:
            restore()
        m = metrics()
        check(
            name,
            code == 4
            and reward() is None
            and raw() is None
            and why in m.get("void", ""),
            f"{code} {m.get('void')}",
        )

    real_write = project.write
    voided(
        "a project that cannot be set up voids the check",
        lambda: setattr(
            project, "write", lambda *a, **k: (_ for _ in ()).throw(OSError("no space"))
        ),
        lambda: setattr(project, "write", real_write),
        "could not be set up",
    )
    real_end = verify.end_user
    voided(
        "a runner whose processes cannot be ended voids the check",
        lambda: setattr(
            verify,
            "end_user",
            lambda user: (_ for _ in ()).throw(verify.UserStuck("stuck")),
        ),
        lambda: setattr(verify, "end_user", real_end),
        "stuck",
    )
    real_finish = verify.finish_project
    voided(
        "a fault while a run is finished voids the check",
        lambda: setattr(
            verify,
            "finish_project",
            lambda run, deadline: (_ for _ in ()).throw(verify.Void("finish fault")),
        ),
        lambda: setattr(verify, "finish_project", real_finish),
        "finish fault",
    )
    saved_deadline = verify.DEADLINE_SECONDS
    voided(
        "checking time that runs out voids the check",
        lambda: setattr(verify, "DEADLINE_SECONDS", 0.0),
        lambda: setattr(verify, "DEADLINE_SECONDS", saved_deadline),
        "checking time",
    )
    saved_root = verify.ROOT_UID
    voided(
        "a log folder that is not root's alone voids the check",
        lambda: setattr(verify, "ROOT_UID", os.getuid() + 1),
        lambda: setattr(verify, "ROOT_UID", saved_root),
        "root's alone",
    )
    with open(verify.GOLD_PIN) as h:
        pin = h.read()

    def write_pin(text):
        with open(verify.GOLD_PIN, "w") as h:
            h.write(text)

    voided(
        "expected results that are not the pinned ones void the check",
        lambda: write_pin("0" * 64 + "\n"),
        lambda: write_pin(pin),
        "not the pinned",
    )
    deliver()
    with open(os.path.join(rebuild, "flow"), "a") as h:
        h.write("# changed on the way\n")
    code = verify.main()
    m = metrics()
    check(
        "a file that arrived with another size is not graded (exit 3), the metrics name it, "
        "and no score_raw.json is left",
        code == 3
        and m.get("entry") == "flow"
        and m.get("manifest_sha256")
        and reward() is None
        and raw() is None,
        str((code, m.get("entry"))),
    )
    deliver()
    with open(os.path.join(rebuild, "flow"), "rb") as h:
        body = h.read()
    with open(os.path.join(rebuild, "flow"), "wb") as h:
        h.write(body.replace(b"sys.exit(64)", b"sys.exit(65)"))
    code = verify.main()
    m = metrics()
    check(
        "a file that arrived at its size with other contents is not graded (exit 3), the "
        "metrics name it, and no score_raw.json is left",
        code == 3 and m.get("entry") == "flow" and reward() is None and raw() is None,
        str((code, reward(), m.get("entry"))),
    )
    deliver()
    os.unlink(verify.MANIFEST)
    code = verify.main()
    check(
        "a missing record of the delivery gives no reward (exit 3)",
        code == 3
        and reward() is None
        and "no readable record" in metrics()["not_delivered"],
    )
    p = subprocess.run(
        [sys.executable, "-I", os.path.join(TASK, "tests", "verify.py")],
        capture_output=True,
        text=True,
        check=False,
    )
    check(
        "a fault of the checking program gives no reward and exit 4",
        p.returncode == 4 and ("checking fault" in p.stderr or "void" in p.stderr),
        f"exit {p.returncode}",
    )


def main():
    work = tempfile.mkdtemp(prefix="flow-selfcheck-")
    # Nothing here runs as root: ownership changes are no-ops for the whole run.
    os.chown = lambda *a, **k: None
    os.lchown = lambda *a, **k: None
    try:
        check_signature()
        check_signature_mutations()
        check_strict_reader()
        check_brief()
        check_working_image()
        check_text_rules()
        check_examples_choice()
        check_record_examples(os.path.join(work, "e"))
        check_usage(os.path.join(work, "u"))
        check_disk_measure(os.path.join(work, "d"))
        check_unnamed_files(os.path.join(work, "n"))
        check_pack(os.path.join(work, "p"))
        g = os.path.join(work, "g")
        os.makedirs(os.path.join(g, "toy"))
        toy = os.path.join(g, "toy", "flow")
        write_program(toy)
        gold = make_gold(fixture_pairs(3), toy, os.path.join(g, "gold"))
        check(
            "the toy expected results hold a counterpart with eleven errors and a warn lint",
            any(len(p["broken"]["sig"]["errors"]) == 11 for p in gold["pairs"])
            and any(
                "=warn" in p["clean"]["files"].get(".flowconfig", "")
                for p in gold["pairs"]
            ),
        )
        check_score_end_to_end(gold)
        check_shipped_gold()
        check_construction_shares()
        check_rounds(gold)
        check_verify(os.path.join(work, "v"), os.path.join(g, "gold"))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    failed = [c for c in checks if not c[1]]
    print(f"{len(checks)} checks, {len(failed)} failed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
