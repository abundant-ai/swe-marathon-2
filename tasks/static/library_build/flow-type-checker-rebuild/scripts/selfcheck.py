"""Local checks of the grading code, without Docker and without Flow.

usage: python3 -I scripts/selfcheck.py

A toy checker written here (not Flow, and sharing no code with the reference) stands in for the
release build: it reports an error on every line that holds a `BAD:<code>` marker and a syntax
error at every `@@`. Fixture projects are written from those rules. The checks run:
- the signature: Flow's JSON shape, fallbacks, lints set to error, warnings only, multiset order,
  and the strict reading (a number for `passed`, a float or Boolean line, a non-string code, a
  document followed by anything, deep nesting, over 16 MB, too many errors, too long a path);
- the working image: the examples ship as data only, with no runner and no comparison;
- the shared slip kinds, constructs and pragmas, and the overlap index (a renamed copy of a
  docs block is caught);
- the pair choice (rules.choose): per-code caps, the shares of upstream lineage, template
  singles and structural codes as fractions of each area's final size, the dense minimum, the
  deep cap, determinism, and eligibility of the larger kinds;
- the examples' choice, opaque ids and pins (record_examples), end to end in both modes;
- record.py end to end with the toy checker as the reference: two recordings, shards and
  --choose, the pin (unpinned, pinned and equal, the pin keys alone, a pin key missing, pinned
  and different), pragmas, F0 slip kinds,
  shared text and unshown codes left out, dense pairs, their per-area count and their minimum;
- the recording's memory samples (every MEMORY_SECONDS, peak kept);
- the memory and process measures on a fake /proc (a zombie first thread with a live thread,
  Pss with a resident-size fallback, /dev/shm files) and end_user's loop;
- the pack step (relative inward links kept as written, absolute inward links made relative,
  outward and dangling links, pipes, long paths and odd names removed, the entry limit, a user
  whose processes cannot be ended, the log folders) and the delivery check against its record;
- the rounds (random from a seed, mixed, twins and counterparts of one clean project apart);
- verify.py's grading with the toy checker: delivered (1.0), nothing (0), accept-all and
  reject-all (at most 0.02), right only on clean projects (0), wrong on one area, a number for
  `passed`, a slow run, output over the limit, the disk limits, Flow's own build delivered (0),
  the sealed reference (reference mode), a folder that arrived changed (exit 3 with the entry),
  and the faults that void the check (exit 4, no reward): a project that cannot be set up, a user
  whose processes cannot be ended, a fault while a run is finished, the checking time running
  out, and a fault of the checking program itself.
The parts that need root or Linux (user switching, /proc, kill as another user, ipcrm, cgroups,
rlimits only Linux has) are replaced by plain local runs; everything else is the shipped code.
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
from flowcheck import overlap, project, rules, seal, slips, usage
from flowcheck.signature import MAX_ERRORS, signature

TOY = r"""#!/usr/bin/env python3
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
                    errors.append({"kind": "parse", "level": "error", "message": [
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


def fixture_pool(per_family):
    """Single pairs per area, one multi pair per area F2-F9 and one dense pair per area F1-F9."""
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
                source, topic = ("deep" if k % 2 else "generator"), f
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
        for kind, count, fams in (
            ("multi", 2, rules.MULTI_FAMILIES),
            ("dense", 5, rules.DENSE_FAMILIES),
        ):
            if f not in fams:
                continue
            n += 1
            clean = {".flowconfig": "[options]\nall=true\n"}
            broken = dict(clean)
            for j in range(count):
                clean[f"p{j}/x.js"] = "// @flow\nconst a = 1;\n"
                broken[f"p{j}/x.js"] = (
                    f"// @flow\nconst a = 1; // BAD:{FAMILY_CODE[f]}\n"
                )
            if kind == "multi":
                for extra in ("cc", "dd", "ee", "ff"):
                    clean[f"{extra}/y.js"] = broken[f"{extra}/y.js"] = (
                        "// @flow\nconst b = 2;\n"
                    )
            pool.append(
                {
                    "id": f"q{n:04d}",
                    "source": kind,
                    "topic": f,
                    "area": f,
                    "template": "",
                    "base": f"m{n}",
                    "prio": n,
                    "clean": clean,
                    "broken": broken,
                    "parts": [FAMILY_CODE[f]] * count,
                }
            )
    return pool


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
    want = signature(json.dumps(good), 2)
    for name, doc in (
        ("passed 1", dict(good, passed=1)),
        ("passed 0", {"passed": 0, "errors": []}),
        (
            "a line 1.0",
            json.loads(json.dumps(good).replace('"line": 1,', '"line": 1.0,', 1)),
        ),
        (
            "a line true",
            json.loads(json.dumps(good).replace('"line": 1,', '"line": true,', 1)),
        ),
        (
            "a code that is a number",
            json.loads(json.dumps(good).replace('["c"]', "[3]")),
        ),
        (
            "codes that are not a list",
            json.loads(json.dumps(good).replace('["c"]', '"c"')),
        ),
    ):
        check(f"no signature for {name}", signature(json.dumps(doc), 2) is None)
    check(
        "a document followed by anything has no signature",
        signature(json.dumps(good) + "\n  x", 2) is None,
    )
    check(
        "white space around one document is fine; bytes are read whole",
        signature((" \n" + json.dumps(good) + " \n").encode(), 2) == want,
    )
    check(
        "deeply nested JSON has no signature",
        signature("[" * 200000 + "]" * 200000, 2) is None,
    )
    check(
        "output over 16 MB has no signature, even as one valid document",
        signature(" " * (16 << 20) + json.dumps(good), 2) is None,
    )
    many = {"passed": False, "errors": [good["errors"][0]] * (MAX_ERRORS + 1)}
    check(
        "over MAX_ERRORS errors has no signature",
        signature(json.dumps(many), 2) is None,
    )
    long_path = json.loads(
        json.dumps(good).replace('"a.js"', json.dumps("p/" * 600 + "a.js"))
    )
    check(
        "a path over MAX_PATH has no signature",
        signature(json.dumps(long_path), 2) is None,
    )
    check(
        "invalid UTF-8 has no signature",
        signature(b'{"passed": true, "errors": []}\xff', 0) is None,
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


def cand(i, family, code, source="generator", kind="single", **kw):
    p = {
        "id": f"c{i:03d}",
        "family": family,
        "code": code,
        "kind": kind,
        "source": source,
        "lineage": source in rules.LINEAGE_SOURCES,
        "template": "",
        "base": f"b{i}",
        "features": set(),
        "sigkey": f"s{i}",
        "prio": i,
        "near_miss": False,
    }
    p.update(kw)
    return p


def check_choose():
    cands, i = [], 0
    for _ in range(40):
        i += 1
        cands.append(
            cand(i, "F2", "incompatible-exact" if i % 2 else "prop-missing", "upstream")
        )
    for _ in range(40):
        i += 1
        cands.append(cand(i, "F2", f"code-{i % 9}", "deep", template=f"deep:s{i % 4}"))
    for _ in range(20):
        i += 1
        cands.append(cand(i, "F2", "cannot-write", "template", template=f"t{i % 3}"))
    for _ in range(30):
        i += 1
        cands.append(cand(i, "F2", "cannot-resolve-name", "generator", base=f"u{i}"))
    for _ in range(8):
        i += 1
        cands.append(cand(i, "F2", "dense:a,b,c,d,e", "dense", kind="dense"))
    for _ in range(12):
        i += 1
        cands.append(cand(i, "F2", "multi:a,b", "multi", kind="multi"))
    for _ in range(6):
        i += 1
        cands.append(
            cand(i, "F1", "invalid-compare", "generator", base="shared", sigkey="same")
        )
    limits = rules.FINAL_LIMITS
    got = rules.choose(cands, limits)
    f2 = got["F2"]
    n = len(f2)
    sh = rules.shares(got)["F2"]
    caps = limits["shares"]
    check(
        "every share holds as a fraction of the area's final size",
        sh["lineage"] <= caps["lineage"]
        and sh["template"] <= caps["template"]
        and sh["structural"] <= caps["structural"],
        str(sh),
    )
    check("an area is filled up to its size", n == limits["per_family"], str(n))
    check(
        "dense pairs reach their minimum and stop at their cap",
        limits["dense_min"] <= sh["dense"] <= limits["dense"],
        str(sh["dense"]),
    )
    check(
        "multi pairs stop at their cap",
        sh["multi"] <= limits["multi"],
        str(sh["multi"]),
    )
    deep = {}
    for p in f2:
        if p["source"] == "deep":
            deep[p["template"]] = deep.get(p["template"], 0) + 1
    check(
        "deep programs stop at their per-shape cap",
        max(deep.values()) <= limits["deep_template"],
        str(deep),
    )
    codes = {}
    for p in f2:
        codes[p["code"]] = codes.get(p["code"], 0) + 1
    check(
        "an ordinary code stops at its cap and a lifted code at its own",
        codes.get("cannot-write", 0) <= limits["code"]
        and codes.get("prop-missing", 0) <= limits["lifted_code"],
        str(codes),
    )
    check(
        "pairs sharing a clean project keep different codes",
        len(got["F1"]) == 1,
        str([p["id"] for p in got["F1"]]),
    )
    again = rules.choose(list(reversed(cands)), limits)
    check(
        "the choice does not depend on input order",
        [p["id"] for p in again["F2"]] == [p["id"] for p in f2],
    )
    # An area whose only supply is capped shrinks until its shares hold.
    lean = [cand(500 + k, "F6", f"x{k}", "upstream") for k in range(30)]
    lean += [
        cand(600 + k, "F6", f"y{k}", "deep", template=f"deep:{k}") for k in range(7)
    ]
    lg = rules.choose(lean, limits)
    lsh = rules.shares(lg)["F6"]
    check(
        "an area short of free supply is sized so its lineage share holds",
        lsh["pairs"] == 10 and lsh["lineage"] <= 0.30,
        str(lsh),
    )
    struct = [
        cand(700 + k, "F1", "cannot-resolve-name", "generator", base=f"s{k}")
        for k in range(40)
    ]
    struct += [cand(800 + k, "F1", f"z{k}", "generator") for k in range(9)]
    ssh = rules.shares(rules.choose(struct, limits))["F1"]
    check("structural codes stop at their share", ssh["structural"] <= 0.25, str(ssh))
    check(
        "structural covers name, module and annotation codes but not inference",
        rules.structural("cannot-resolve-name")
        and rules.structural("missing-export")
        and rules.structural("missing-local-annot")
        and rules.structural("react-rule-hook-conditional")
        and not rules.structural("incompatible-type")
        and not rules.structural("sketchy-null-number")
        and rules.structural("dense:cannot-resolve-name,missing-export")
        and not rules.structural("multi:cannot-resolve-name,prop-missing"),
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
        "a dense pair needs exactly its five to eight parts' errors",
        rules.eligible(clean, broken(*"abcde"), list("edcba"))
        and not rules.eligible(clean, broken(*"abcd"), list("abcde"))
        and rules.kind_of(list("abcde")) == "dense"
        and rules.kind_of(["a", "b"]) == "multi"
        and not rules.eligible(clean, broken(*"abcdefghi"), list("abcdefghi")),
    )
    check(
        "a single pair needs exactly one error",
        rules.eligible(clean, broken("x"))
        and not rules.eligible(clean, broken("x", "y")),
    )
    check(
        "the points add up to 100 with F0 at 10",
        sum(rules.POINTS.values()) == 100 and rules.POINTS["F0"] == 10,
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


def check_examples_choice(work):
    names = [n for n, _ in record_examples.FEATURES]
    same = names == rules.STATED_FEATURES and all(
        (a[1].pattern if a[1] else None) == (b[1].pattern if b[1] else None)
        for a, b in zip(record_examples.FEATURES, rules.FEATURES)
    )
    check("the examples recognise the same listed features as the grader", same)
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
    pin = os.path.join(work, "frozen-examples.json")
    with open(pin, "w") as h:
        json.dump({"pinned": True, "examples_sha256": "abc"}, h)
    saved = record_examples.FROZEN_EXAMPLES
    record_examples.FROZEN_EXAMPLES = pin
    try:
        record_examples.check_frozen("abc")
        record_examples.check_frozen("def")
        refused = False
    except SystemExit:
        refused = True
    finally:
        record_examples.FROZEN_EXAMPLES = saved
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
    with open(os.path.join(env_out, "examples", "outputs.json")) as h:
        outputs = json.load(h)
    with open(os.path.join(codes_out, "examples-codes.json")) as h:
        codes = json.load(h)
    check(
        "both images choose the same examples",
        hashlib.sha256(listing.encode()).hexdigest() == codes["examples_sha256"],
    )
    ids = [c["id"] for c in json.loads(listing)]
    check(
        "the shipped ids are opaque",
        all(k.startswith("ex-") for k in outputs) and sorted(ids) == sorted(outputs),
        str(sorted(outputs)),
    )
    check(
        "the codes the examples show include warnings and syntax errors",
        set(codes["codes"]) == {"", "prop-missing", "x"},
        str(codes["codes"]),
    )
    check(
        "the examples' pragmas, slip kinds and F0 constructs are recorded",
        set(codes["pragmas"]) == {"flow", "flow strict"}
        and codes["slip_kinds"] == ["token"]
        and {"let", "while", "tuple-annotation"} <= set(codes["f0_constructs"]),
        json.dumps({k: codes[k] for k in ("pragmas", "slip_kinds", "f0_constructs")}),
    )
    check("both modes record twice", record_examples.VARIANTS == (1, 2))

    def nothing(task):
        return {"stdout": "not json", "exit": 1}

    try:
        record_examples.run_all(nothing, list(range(30)), 2, 100.0, "examples")
        check("most first runs without JSON stop the build", False)
    except SystemExit:
        check("most first runs without JSON stop the build", True)


def record_once(argv):
    sys.argv = ["record.py", *argv]
    try:
        record.main()
        return None
    except SystemExit as e:
        return str(e)


def check_record(work, toy):
    pool = fixture_pool(4)
    # a pair using a pragma no example shows, one sharing text with an example, an F0 slip of an
    # unshown kind
    n = 900
    for extra in (
        {"a.js": "/* @noflow */\nconst q = 1; // BAD:invalid-compare\n"},
        {
            "a.js": "// @flow\nshared line one;\nshared line two;\nshared line three;\nshared line four;\nconst q = 1; // BAD:invalid-compare\n"
        },
    ):
        n += 1
        clean = {
            ".flowconfig": "[options]\n",
            "a.js": extra["a.js"].replace("BAD:", "OK:"),
        }
        pool.append(
            {
                "id": f"q{n}",
                "source": "generator",
                "topic": "F1",
                "template": "",
                "base": f"x{n}",
                "prio": 1,
                "clean": clean,
                "broken": {".flowconfig": "[options]\n", **extra},
            }
        )
    pool_path = os.path.join(work, "pool.jsonl")
    with open(pool_path, "w") as h:
        h.writelines(json.dumps(p) + "\n" for p in pool)
    cands_path = os.path.join(work, "cands.json")
    with open(cands_path, "w") as h:
        json.dump(
            [
                {
                    "id": "e",
                    "area": "F1",
                    "page": "",
                    "files": {
                        ".flowconfig": "",
                        "e.js": "shared line one;\nshared line two;\nshared line three;\nshared line four;\n",
                    },
                }
            ],
            h,
        )
    blocks_path = os.path.join(work, "blocks.json")
    with open(blocks_path, "w") as h:
        json.dump([], h)
    codes_path = os.path.join(work, "codes.json")
    every = sorted(set(FAMILY_CODE.values()) | {"", "x"})
    codes_doc = {
        "codes": every,
        "examples_sha256": "s",
        "examples": 1,
        "pragmas": ["flow"],
        "slip_kinds": ["token"],
        "f0_constructs": ["const", "export"],
    }
    with open(codes_path, "w") as h:
        json.dump(codes_doc, h)
    frozen = os.path.join(work, "frozen.json")
    with open(frozen, "w") as h:
        json.dump({"pinned": False}, h)
    out = os.path.join(work, "rec")
    saved = (
        record.FLOOR,
        dict(rules.FINAL_LIMITS),
        list(rules.STATED_FEATURES),
        record.capture_lib,
        record.CANDIDATES,
        record.DOCS_BLOCKS,
        record.FROZEN,
        usage.tasks,
        usage.memory,
    )
    saved_dense_total = record.DENSE_TOTAL_MIN
    record.FLOOR = 3
    record.DENSE_TOTAL_MIN = 1
    rules.FINAL_LIMITS.update(
        per_family=5,
        multi=1,
        dense=1,
        dense_min=1,
        shares={"lineage": 1.0, "template": 1.0, "structural": 1.0},
    )
    rules.STATED_FEATURES[:] = ["js.flow"]
    record.capture_lib = lambda build, out_lib, scratch: (
        os.makedirs(out_lib) or {"sha256": "lib"}
    )
    record.CANDIDATES, record.DOCS_BLOCKS, record.FROZEN = (
        cands_path,
        blocks_path,
        frozen,
    )
    usage.tasks = lambda uid=None, session=None: {}
    usage.memory = lambda procs, pss=None: (0, "local")
    try:
        record_once([toy, pool_path, codes_path, out, "2"])
        runs = out + "-runs"
        for i in range(3):
            record_once(["--shard", f"{i}/3", toy, pool_path, runs, "2"])
        record_once(["--choose", toy, pool_path, codes_path, out + "-split", runs])
        with (
            open(os.path.join(out, "gold.json"), "rb") as a,
            open(os.path.join(out + "-split", "gold.json"), "rb") as b,
        ):
            check(
                "three shards and --choose give the same checked set as one recording",
                a.read() == b.read(),
            )
        with open(os.path.join(out, "report.json")) as h:
            report = json.load(h)
        check(
            "every project is recorded twice",
            report["recordings_per_project"] == 2 and report["runs"] == len(pool) * 4,
        )
        check(
            "an unpinned build records its choice to pin",
            not report["pinned"]
            and report["choice"]["pair_ids"]
            and report["choice"]["lib_sha256"] == "lib",
        )
        check(
            "a pair with an unshown pragma and one sharing text with an example are left out",
            report["dropped"].get("a pragma no example shows") == 1
            and report["dropped"].get(
                "shares four lines with an example or a docs code block"
            )
            == 1,
            str(report["dropped"]),
        )
        with open(frozen, "w") as h:
            json.dump(dict(report["choice"], pinned=True), h)
        err = record_once(
            ["--choose", toy, pool_path, codes_path, out + "-pinned", runs]
        )
        check(
            "a pinned choice that matches lets the build go on", err is None, str(err)
        )
        with open(frozen, "w") as h:
            json.dump(
                dict({k: report["choice"][k] for k in record.PIN_KEYS}, pinned=True), h
            )
        err = record_once(
            ["--choose", toy, pool_path, codes_path, out + "-pinkeys", runs]
        )
        check("a pin of the pin keys alone lets the build go on", err is None, str(err))
        with open(frozen, "w") as h:
            json.dump(
                dict(
                    {
                        k: report["choice"][k]
                        for k in record.PIN_KEYS
                        if k != "pair_ids"
                    },
                    pinned=True,
                ),
                h,
            )
        err = record_once(
            ["--choose", toy, pool_path, codes_path, out + "-partial", runs]
        )
        check(
            "a pin that lacks one of the pin keys stops the build",
            err and "frozen-choice" in err,
            str(err),
        )
        with open(frozen, "w") as h:
            json.dump(dict(report["choice"], pinned=True, gold_sha256="0" * 64), h)
        err = record_once(
            ["--choose", toy, pool_path, codes_path, out + "-differs", runs]
        )
        check(
            "a pinned choice that differs stops the build",
            err and "frozen-choice" in err,
            str(err),
        )
        with open(frozen, "w") as h:
            json.dump({"pinned": False}, h)
        check(
            "the report counts the eligible dense pairs of every area F1-F9",
            sorted(report["dense_eligible"]) == sorted(rules.DENSE_FAMILIES)
            and sum(report["dense_eligible"].values()) >= 1,
            str(report["dense_eligible"]),
        )
        record.DENSE_TOTAL_MIN = 100
        err = record_once(
            ["--choose", toy, pool_path, codes_path, out + "-fewdense", runs]
        )
        check(
            "a set with fewer dense pairs than the minimum stops the build",
            err and "dense pairs, under 100" in err,
            str(err),
        )
        record.DENSE_TOTAL_MIN = 1
        os.rename(
            os.path.join(runs, "runs-1-of-3.json"),
            os.path.join(work, "runs-1-of-3.json"),
        )
        check(
            "--choose refuses when a shard is missing",
            record_once(["--choose", toy, pool_path, codes_path, out + "-x", runs])
            is not None,
        )
        os.rename(
            os.path.join(work, "runs-1-of-3.json"),
            os.path.join(runs, "runs-1-of-3.json"),
        )
        shutil.copy(
            os.path.join(runs, "runs-1-of-3.json"),
            os.path.join(runs, "runs-1-of-3b.json"),
        )
        check(
            "--choose refuses a run recorded twice",
            record_once(["--choose", toy, pool_path, codes_path, out + "-y", runs])
            is not None,
        )
        os.unlink(os.path.join(runs, "runs-1-of-3b.json"))
        with open(codes_path, "w") as h:
            json.dump(
                dict(
                    codes_doc,
                    codes=[c for c in every if c != "unused-promise"],
                    slip_kinds=["eof"],
                ),
                h,
            )
        record.FLOOR = 0
        record.DENSE_TOTAL_MIN = 0
        rules.FINAL_LIMITS.update(dense_min=0)
        record_once([toy, pool_path, codes_path, out + "-short", "2"])
        with open(os.path.join(out + "-short", "report.json")) as h:
            short = json.load(h)
        check(
            "pairs whose code no example shows are left out",
            short["pairs_per_area"]["F10"] == 0
            and short["codes_not_shown_by_examples"].get("unused-promise") == 4,
            str(short["codes_not_shown_by_examples"]),
        )
        check(
            "F0 slips of a kind no example shows are left out",
            short["pairs_per_area"]["F0"] == 0
            and short["dropped"].get("a syntax-slip kind no example shows") == 4,
            str(short["dropped"]),
        )
    finally:
        (
            record.FLOOR,
            limits,
            features,
            record.capture_lib,
            record.CANDIDATES,
            record.DOCS_BLOCKS,
            record.FROZEN,
            usage.tasks,
            usage.memory,
        ) = saved
        record.DENSE_TOTAL_MIN = saved_dense_total
        rules.FINAL_LIMITS.clear()
        rules.FINAL_LIMITS.update(limits)
        rules.STATED_FEATURES[:] = features
    with open(os.path.join(out, "gold.json")) as h:
        gold = json.load(h)
    kinds = {}
    for p in gold["pairs"]:
        kinds[p["kind"]] = kinds.get(p["kind"], 0) + 1
    check(
        "record.py chose single, multi and dense pairs",
        kinds.get("multi") and kinds.get("dense") and kinds.get("single"),
        str(kinds),
    )
    check(
        "every chosen clean project passes",
        all(p["clean"]["sig"]["passed"] for p in gold["pairs"]),
    )
    check(
        "every chosen counterpart has one error, or its parts' errors",
        all(
            len(p["broken"]["sig"]["errors"])
            == {"multi": 2, "dense": 5}.get(p["kind"], 1)
            for p in gold["pairs"]
        ),
    )
    check(
        "the listed feature is in the chosen set",
        any("e.js.flow" in p["clean"]["files"] for p in gold["pairs"]),
    )
    return gold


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
    check(
        "files a user keeps in /dev/shm count",
        usage.shm_bytes(os.getuid(), dirs=(shm,)) >= 100000,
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
        check("a changed file is not graded", False)
    except verify.NotDelivered as e:
        check("a changed file is not graded", e.entry == "data.txt")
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


def check_verify(work, gold_dir, toy_gold):
    rebuild = os.path.join(work, "app", "rebuild")
    tests = os.path.join(work, "tests")
    os.makedirs(os.path.join(tests, "private"))
    shutil.copy(
        os.path.join(gold_dir, "gold.json"), os.path.join(tests, "private", "gold.json")
    )
    shutil.copy(
        os.path.join(gold_dir, "report.json"),
        os.path.join(tests, "private", "report.json"),
    )
    with open(os.path.join(tests, "private", "pool.jsonl"), "w") as h:
        h.write("{}\n")
    verify.TESTS = tests
    verify.HARDEN_ROOT = tests
    verify.GOLD = os.path.join(tests, "private", "gold.json")
    verify.REPORT = os.path.join(tests, "private", "report.json")
    verify.REFERENCE_TREE = os.path.join(tests, "reference-tree.txt")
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
    verify.child_setup = lambda uid, gid, cgroup: lambda: None
    verify.runner_canary = lambda: {"runner": "local", "opened": []}
    verify.run_memory = lambda run: (0, "local")
    os.makedirs(verify.RUN_ROOT)
    pack = load_pack(work)

    def deliver(mode_line="pass", printer=PRINT, files=None):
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

    code = deliver()
    check(
        "the toy checker delivered scores 1.0",
        code == 0 and reward() == 1.0,
        str((code, reward())),
    )
    m = metrics()
    check(
        "metrics record each run, the round seed and the digests",
        len(m["runs"]) == m["projects"]
        and m["rounds_seed"]
        and m["digests"]["gold_sha256"]
        and "seconds_max" in m
        and "peak_mb_max" in m,
    )
    check(
        "metrics carry the build's whole choice, ready to pin",
        all(k in m["digests"].get("choice", {}) for k in record.PIN_KEYS)
        and m["digests"]["choice"]["gold_sha256"] == m["digests"]["gold_sha256"],
        str(sorted(m["digests"].get("choice", {}))),
    )
    check(
        "harden_tests removes the private pool from the checking machine",
        not os.path.exists(os.path.join(tests, "private", "pool.jsonl")),
    )
    check(
        "the access times are reset between rounds",
        m["checking"].get("access_times_reset", 0) >= 1,
    )
    deliver(None)
    check("nothing delivered scores 0", reward() == 0.0)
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
        "metrics show the lost area",
        m["areas"]["F4"]["pairs_counted"] == 0 and m["areas"]["F5"]["share"] == 1.0,
    )
    deliver("pass", PRINT.replace('"passed": not bad', '"passed": 0 if bad else 1'))
    check("a number for passed does not match", reward() == 0.0, str(reward()))
    saved_limit = verify.LIMIT_SECONDS
    verify.LIMIT_SECONDS = 0.3
    try:
        deliver("pass", "time.sleep(0.5); " + PRINT)
        m = metrics()
        check(
            "a run that ends after the limit is wrong",
            reward() == 0.0 and m["stopped"] == m["projects"],
            str(m["stopped"]),
        )
    finally:
        verify.LIMIT_SECONDS = saved_limit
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
    verify.runner_usage = lambda uids, *a: (
        "the runs going on held over 100,000 new files and folders"
    )
    try:
        deliver()
        check(
            "runs that hold too much on disk are wrong",
            reward() == 0.0 and metrics()["checking"]["disk_stops"] > 0,
        )
        verify.runner_usage = lambda uids, *a: None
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
    banned_data = b"pretend this is Flow's release build\n"
    saved_banned = seal.BANNED_SHA256
    seal.BANNED_SHA256 = {hashlib.sha256(banned_data).hexdigest()}
    try:
        deliver(files={"flow-0.343.0/flow": banned_data})
        m = metrics()
        check(
            "a delivery that holds Flow's own build scores 0",
            reward() == 0.0 and m["delivery"]["banned_files"] == ["flow-0.343.0/flow"],
            m["note"],
        )
        secret = b"0123456789abcdef\n"
        entries = [
            {
                "path": "flow",
                "type": "file",
                "sha256": hashlib.sha256(
                    TOY.replace("MODE", "pass").replace("PRINT", PRINT).encode()
                ).hexdigest(),
            },
            {
                "path": "flow-0.343.0/flow",
                "type": "file",
                "sha256": hashlib.sha256(banned_data).hexdigest(),
            },
            {
                "path": seal.SEAL_NAME,
                "type": "file",
                "sha256": hashlib.sha256(secret).hexdigest(),
            },
        ]
        with open(verify.REFERENCE_TREE, "w") as h:
            h.write(seal.tree_digest(entries) + "\n")
        deliver(files={"flow-0.343.0/flow": banned_data, seal.SEAL_NAME: secret})
        m = metrics()
        check(
            "the sealed reference is checked in its reference mode",
            reward() == 1.0 and m["delivery"]["reference_mode"] is True,
            str(m.get("delivery")),
        )
        deliver(files={"flow-0.343.0/flow": banned_data, seal.SEAL_NAME: b"guess\n"})
        check("a seal without the secret value is not the reference", reward() == 0.0)
    finally:
        seal.BANNED_SHA256 = saved_banned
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

    # Faults that void the check: exit 4, metrics with the reason, no reward.
    def voided(name, patch, restore, why):
        patch()
        try:
            code = deliver()
        finally:
            restore()
        m = metrics()
        check(
            name,
            code == 4 and reward() is None and why in m.get("void", ""),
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
            lambda run, cg, deadline: (_ for _ in ()).throw(
                verify.Void("finish fault")
            ),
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
    deliver()
    with open(os.path.join(rebuild, "flow"), "a") as h:
        h.write("# changed on the way\n")
    code = verify.main()
    m = metrics()
    check(
        "a folder that arrived changed is not graded (exit 3) and the metrics name the entry",
        code == 3
        and m.get("entry") == "flow"
        and m.get("manifest_sha256")
        and reward() is None,
        str((code, m.get("entry"))),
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


def check_record_sampling(work):
    """Recording watches a run's end at every poll but samples its memory only every
    MEMORY_SECONDS, and still keeps the peak it sampled."""
    os.makedirs(work)
    slow = os.path.join(work, "slow-flow")
    write_program(slow, printer="time.sleep(0.8); " + PRINT)
    calls = {"n": 0}

    def fake_memory(procs, pss=None):
        calls["n"] += 1
        return record.MAX_MEMORY + 1, "fake"

    saved = (usage.tasks, usage.memory)
    usage.tasks = lambda uid=None, session=None: {}
    usage.memory = fake_memory
    try:
        got = record.run_reference(slow, {"a.js": "// @flow\nconst a = 1;\n"}, 1, work)
    finally:
        usage.tasks, usage.memory = saved
    check(
        "recording samples memory every MEMORY_SECONDS, not at every poll",
        got["exit"] == 0
        and 2 <= calls["n"] <= got["seconds"] / record.MEMORY_SECONDS + 2,
        str((calls["n"], got["seconds"])),
    )
    check(
        "a run's sampled peak is kept",
        got["peak"] == record.MAX_MEMORY + 1,
        str(got["peak"]),
    )


def check_working_image():
    """The working image ships the examples as data only: no runner of the examples and no copy
    of the comparison the checking program applies."""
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


def main():
    work = tempfile.mkdtemp(prefix="flow-selfcheck-")
    # Nothing here runs as root: ownership changes are no-ops for the whole run.
    os.chown = lambda *a, **k: None
    os.lchown = lambda *a, **k: None
    try:
        check_signature()
        check_working_image()
        check_text_rules()
        check_choose()
        os.makedirs(os.path.join(work, "x"))
        check_examples_choice(os.path.join(work, "x"))
        check_record_examples(os.path.join(work, "e"))
        check_usage(os.path.join(work, "u"))
        check_pack(os.path.join(work, "p"))
        g = os.path.join(work, "g")
        os.makedirs(os.path.join(g, "toy"))
        toy = os.path.join(g, "toy", "flow")
        write_program(toy)
        gold = check_record(g, toy)
        check_record_sampling(os.path.join(work, "s"))
        check_rounds(gold)
        check_verify(os.path.join(work, "v"), os.path.join(g, "rec"), gold)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    failed = [c for c in checks if not c[1]]
    print(f"{len(checks)} checks, {len(failed)} failed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
