"""Local checks of the checking program's logic, the brief and the bundle's text, without Docker.

usage: python3 -I scripts/selfcheck.py [--cases tests/private/cases.json] [--ty PATH]

1. Output reading (tests/parity/output.py) on hand-written outputs.
2. Scoring (tests/verify.py grade_scores and write_logs) on a hand-made set of two clean bases,
   three units and one full-size project whose expected diagnostics are written here by hand:
   a perfect delivery scores 1, nothing delivered scores 0, and four broken deliveries lose
   exactly the share worked out by hand. score_raw.json is written on every scored path, holds
   the plain share, and is absent when the check gives no reward.
3. With --cases: the private set's shape (fixed counts, every version distinct, gold sorted and
   never at 1:1), the reference's perfect and the empty delivery's zero through grade_scores, and
   the dealing of every version of a group into different rounds (plan).
4. With --ty (a native ty 1.0.0 build) and --cases: the reference launcher solution/tycheck,
   pointed at that build, is run on a sample of the private projects and must print exactly the
   recorded diagnostics.
5. The brief and every file the solver sees: plain ASCII text, under 100 KB, no words that talk
   about checking the work.
"""

import argparse
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(TASK, "tests"))
import verify
from parity import output, score

BANNED_WORDS = re.compile(
    r"\b(benchmark\w*|evaluat\w*|eval|graded?|grading|grader|test harness|hidden|scor\w*|"
    r"seeds?|twins?|mutations?|mutants?)\b",
    re.IGNORECASE,
)
FAILS = []


def read_bytes(path):
    with open(path, "rb") as h:
        return h.read()


def read_json(path):
    with open(path, encoding="utf-8") as h:
        return json.load(h)


def check(cond, what):
    if not cond:
        FAILS.append(what)
        print("FAIL", what)


def approx(a, b):
    return abs(a - b) < 1e-6


# ------------------------------------------------------------------------------------------------
# 1. Output reading


def check_output():
    ok = b'{"path": "a.py", "line": 3, "column": 5, "rule": "r"}\n'
    d, _ = output.parse(ok, 1)
    check(d == [("a.py", 3, 5, "r")], "one diagnostic is read")
    d, _ = output.parse(ok, 0)
    check(d is None, "a diagnostic with exit 0 is a failed run")
    d, _ = output.parse(b"", 0)
    check(d == [], "no output with exit 0 is a clean run")
    d, _ = output.parse(b"\n\n", 0)
    check(d == [], "blank lines are skipped")
    d, _ = output.parse(b"", 1)
    check(d is None, "exit 1 with no diagnostic is a failed run")
    d, _ = output.parse(b"", 2)
    check(d is None, "exit 2 is a failed run")
    d, _ = output.parse(
        b'{"path": "a.py", "line": true, "column": 5, "rule": "r"}\n', 1
    )
    check(d is None, "a boolean line number is refused")
    d, _ = output.parse(b'{"path": "a.py", "line": 0, "column": 5, "rule": "r"}\n', 1)
    check(d is None, "line 0 is refused")
    d, _ = output.parse(b"a.py:3:5: error[r] text\n", 1)
    check(d is None, "text output is refused")
    extra = b'{"path": "a.py", "line": 3, "column": 5, "rule": "r", "severity": "x", "message": "y"}'
    d, _ = output.parse(extra, 1)
    check(d == [("a.py", 3, 5, "r")], "extra keys are ignored")
    two = ok + ok
    d, _ = output.parse(two, 1)
    check(d == [("a.py", 3, 5, "r")] * 2, "a diagnostic printed twice counts twice")


# ------------------------------------------------------------------------------------------------
# 2. Scoring on a hand-made set

WEIGHTS = {
    "families": ["C0", "F1", "R"],
    "weights": {"C0": 50, "F1": 30, "R": 20},
}


def hand_cases():
    files = {"m.py": "x = 1\n"}
    return {
        "bases": {"b0": {"files": files}, "b1": {"files": files}},
        "units": [
            {
                "id": "u0",
                "family": "C0",
                "base": "b0",
                "accepted": None,
                "error": {
                    "files": files,
                    "gold": [["m.py", 2, 7, "invalid-assignment"]],
                },
            },
            {
                "id": "u1",
                "family": "C0",
                "base": "b0",
                "accepted": {"files": files},
                "error": {
                    "files": files,
                    "gold": [
                        ["m.py", 4, 1, "unresolved-reference"],
                        ["m.py", 9, 12, "invalid-argument-type"],
                    ],
                },
            },
            {
                "id": "u2",
                "family": "F1",
                "base": "b1",
                "accepted": None,
                "error": {
                    "files": files,
                    "gold": [["pkg/a.py", 3, 5, "missing-argument"]],
                },
            },
        ],
        "full": [
            {
                "id": "r0",
                "files": files,
                "gold": [
                    ["a.py", 1, 2, "x"],
                    ["a.py", 5, 1, "y"],
                    ["b.py", 7, 3, "x"],
                    ["b.py", 8, 3, "z"],
                ],
            }
        ],
        "n": {"C0": 2, "F1": 1, "R": 1},
        "n_full": 1,
    }


def run(diags):
    return {
        "diags": None if diags is None else sorted(tuple(d) for d in diags),
        "why": "" if diags is not None else "failed",
        "seconds": 0.1,
        "peak": 0,
        "method": None,
        "stopped": None,
        "exit": 0,
    }


def perfect_results(cases):
    res = {}
    for b in cases["bases"]:
        res[("base", b)] = run([])
    for u in cases["units"]:
        res[("error", u["id"])] = run(u["error"]["gold"])
        if u.get("accepted") is not None:
            res[("accepted", u["id"])] = run([])
    for r in cases["full"]:
        res[("full", r["id"])] = run(r["gold"])
    return res


def check_scoring():
    cases = hand_cases()
    _m, reward, raw = verify.grade_scores(cases, perfect_results(cases), WEIGHTS, "w")
    check(
        approx(reward, 1.0) and approx(raw["score_raw"], 1.0),
        "perfect delivery scores 1",
    )
    _m, reward, raw = verify.grade_scores(cases, {}, WEIGHTS, "w")
    check(reward == 0 and raw["score_raw"] == 0, "nothing delivered scores 0")
    # (a) one column off in u0: C0 loses one unit of two -> reward 1 - 0.5*0.5 = 0.75
    res = perfect_results(cases)
    res[("error", "u0")] = run([["m.py", 2, 8, "invalid-assignment"]])
    _m, reward, raw = verify.grade_scores(cases, res, WEIGHTS, "w")
    check(approx(reward, 0.75), f"a column off costs its unit (got {reward})")
    check(
        approx(raw["score_raw"], 3 / 4), "plain share counts units and full-size scores"
    )
    # (b) a diagnostic on the shared base b0 fails u0 and u1: C0 0 -> reward 0.5
    res = perfect_results(cases)
    res[("base", "b0")] = run([["m.py", 1, 1, "invalid-assignment"]])
    _m, reward, raw = verify.grade_scores(cases, res, WEIGHTS, "w")
    check(
        approx(reward, 0.5),
        f"an extra diagnostic on a base fails its groups (got {reward})",
    )
    # (c) the accepted version of u1 fails its run -> C0 1/2 -> 0.75
    res = perfect_results(cases)
    res[("accepted", "u1")] = run(None)
    _m, reward, raw = verify.grade_scores(cases, res, WEIGHTS, "w")
    check(
        approx(reward, 0.75),
        f"a failed run of an accepted version fails its group ({reward})",
    )
    # (d) full-size: one missing, one extra -> TP 3, FP 1, FN 1 -> F1 6/8 -> R 0.75 -> 0.95
    res = perfect_results(cases)
    res[("full", "r0")] = run(
        [
            ["a.py", 1, 2, "x"],
            ["a.py", 5, 1, "y"],
            ["b.py", 7, 3, "x"],
            ["b.py", 9, 3, "z"],
        ]
    )
    _m, reward, raw = verify.grade_scores(cases, res, WEIGHTS, "w")
    check(
        approx(reward, 0.95),
        f"full-size F1 is the balance of missing and extra ({reward})",
    )
    check(
        approx(raw["score_raw"], (3 + 0.75) / 4), "plain share takes the full-size F1"
    )
    # (e) full-size failed run -> R 0 -> 0.8
    res = perfect_results(cases)
    res[("full", "r0")] = run(None)
    _m, reward, raw = verify.grade_scores(cases, res, WEIGHTS, "w")
    check(approx(reward, 0.8), f"a failed full-size run scores 0 ({reward})")
    check(
        score.f1([], [])[0] == 1.0, "an empty expected set matched by nothing scores 1"
    )
    # score_raw.json and reward.txt are written together, and neither on a void check
    logs = tempfile.mkdtemp()
    old = verify.LOGS
    verify.LOGS = logs
    try:
        verify.write_logs({"x": 1}, reward, raw)
        got = read_json(os.path.join(logs, "score_raw.json"))
        txt = read_bytes(os.path.join(logs, "reward.txt")).decode().strip()
        check(
            approx(float(txt), reward) and approx(got["reward"], reward),
            "reward.txt and score_raw.json agree",
        )
        check(
            got["formula"] == score.FORMULA
            and got["formula_version"] == score.FORMULA_VERSION,
            "score_raw.json names its formula",
        )
        check(
            "families" in got and "small_units" in got and "full_size" in got,
            "score_raw.json holds per-component counts",
        )
        verify.write_logs({"void": "x"}, None)
        check(
            not os.path.exists(os.path.join(logs, "score_raw.json"))
            and not os.path.exists(os.path.join(logs, "reward.txt")),
            "a check with no reward leaves no reward.txt and no score_raw.json",
        )
    finally:
        verify.LOGS = old
        shutil.rmtree(logs)


# ------------------------------------------------------------------------------------------------
# 3. The private set


def check_cases(path):
    cases = read_json(path)
    weights = read_json(os.path.join(TASK, "tests", "weights.json"))
    fams = weights["families"]
    for f in fams:
        if f == "R":
            check(
                cases["n"]["R"] == cases["n_full"] == len(cases["full"]),
                "full-size count",
            )
        else:
            got = sum(1 for u in cases["units"] if u["family"] == f)
            check(got == cases["n"][f], f"family {f} has its fixed count")
    seen = set()
    for u in cases["units"]:
        base = json.dumps(cases["bases"][u["base"]]["files"], sort_keys=True)
        err = json.dumps(u["error"]["files"], sort_keys=True)
        check(base != err, f"{u['id']}: error version differs from its base")
        check(err not in seen, f"{u['id']}: error version is not reused")
        seen.add(err)
        gold = u["error"]["gold"]
        check(1 <= len(gold) <= 4, f"{u['id']}: 1 to 4 diagnostics")
        check(
            all(not (g[1] == 1 and g[2] == 1) for g in gold), f"{u['id']}: none at 1:1"
        )
        if u.get("accepted") is not None:
            acc = json.dumps(u["accepted"]["files"], sort_keys=True)
            check(
                acc != base and acc != err, f"{u['id']}: accepted version is distinct"
            )
    for r in cases["full"]:
        check(len(r["gold"]) >= 1, f"{r['id']}: full-size project has diagnostics")
    res = {}
    for b in cases["bases"]:
        res[("base", b)] = run([])
    for u in cases["units"]:
        res[("error", u["id"])] = run(u["error"]["gold"])
        if u.get("accepted") is not None:
            res[("accepted", u["id"])] = run([])
    for r in cases["full"]:
        res[("full", r["id"])] = run(r["gold"])
    try:
        _m, reward, raw = verify.grade_scores(cases, res, weights, "w")
        check(
            approx(reward, 1.0) and approx(raw["score_raw"], 1.0),
            f"the recorded output scores 1 ({reward}, {raw['score_raw']})",
        )
        _m, reward, raw = verify.grade_scores(cases, {}, weights, "w")
        check(reward == 0 and raw["score_raw"] == 0, "the empty delivery scores 0")
    except verify.Void as v:
        check(False, f"the checked set cannot be scored: {v}")
    rounds = verify.plan(cases, "fixed")
    where = {}
    for i, r in enumerate(rounds):
        for key, _files, _limit in r:
            check(key not in where, f"{key} is dealt once")
            where[key] = i
    want = {("base", b) for b in cases["bases"]}
    want |= {("error", u["id"]) for u in cases["units"]}
    want |= {
        ("accepted", u["id"]) for u in cases["units"] if u.get("accepted") is not None
    }
    want |= {("full", r["id"]) for r in cases["full"]}
    check(set(where) == want, "every project is dealt")
    groups = {}
    for u in cases["units"]:
        groups.setdefault(u["base"], [("base", u["base"])])
        groups[u["base"]].append(("error", u["id"]))
        if u.get("accepted") is not None:
            groups[u["base"]].append(("accepted", u["id"]))
    for keys in groups.values():
        slots = [where[k] for k in keys]
        check(
            len(set(slots)) == len(slots), "a group's versions are in different rounds"
        )
    return cases


# ------------------------------------------------------------------------------------------------
# 4. The reference launcher on a sample, with a native ty build


def check_launcher(cases, ty, sample=120):
    work = tempfile.mkdtemp()
    try:
        os.makedirs(os.path.join(work, "checker", "ty-1.0.0"))
        shutil.copy(
            os.path.join(TASK, "solution", "tycheck"), os.path.join(work, "checker")
        )
        shutil.copy(ty, os.path.join(work, "checker", "ty-1.0.0", "ty"))
        rng = random.Random(7)
        units = rng.sample(cases["units"], min(sample, len(cases["units"])))
        jobs = []
        for u in units:
            jobs.append((cases["bases"][u["base"]]["files"], []))
            jobs.append((u["error"]["files"], u["error"]["gold"]))
            if u.get("accepted") is not None:
                jobs.append((u["accepted"]["files"], []))
        for r in cases["full"][:4]:
            jobs.append((r["files"], r["gold"]))
        bad = 0
        for n, (files, gold) in enumerate(jobs):
            root = os.path.join(work, f"p{n}")
            for rel, text in files.items():
                p = os.path.join(root, *rel.split("/"))
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "w", encoding="utf-8", newline="") as h:
                    h.write(text)
            p = subprocess.run(
                ["python3", "-I", os.path.join(work, "checker", "tycheck"), root],
                capture_output=True,
                cwd=work,
                check=False,
                env={"PATH": "/usr/bin:/bin", "HOME": work, "TMPDIR": work},
            )
            got, why = output.parse(p.stdout, p.returncode)
            if got != sorted(tuple(g) for g in gold):
                bad += 1
                if bad <= 3:
                    print("  launcher mismatch:", why, (got or [])[:3], gold[:3])
        check(
            bad == 0,
            f"the launcher prints the recorded diagnostics ({bad} of {len(jobs)} off)",
        )
    finally:
        shutil.rmtree(work)


# ------------------------------------------------------------------------------------------------
# 5. What the solver sees


def solver_files():
    out = [os.path.join(TASK, "instruction.md")]
    for dp, _dns, fns in os.walk(os.path.join(TASK, "environment")):
        for fn in fns:
            out.append(os.path.join(dp, fn))
    return out


def check_text():
    brief = read_bytes(os.path.join(TASK, "instruction.md"))
    check(len(brief) < 100_000, "instruction.md is under 100 KB")
    try:
        brief.decode("ascii")
    except UnicodeDecodeError:
        check(False, "instruction.md is ASCII")
    check(
        b"\t" not in brief and b"\r" not in brief, "instruction.md has no tabs or CRs"
    )
    budget = re.compile(
        r"\b\d+(\.\d+)?\s*(hours?|days?|minutes?)\b|\btime budget\b", re.IGNORECASE
    )
    check(not budget.search(brief.decode()), "instruction.md states no time budget")
    for path in solver_files():
        text = read_bytes(path).decode("utf-8", "replace")
        rel = os.path.relpath(path, TASK)
        if rel.endswith("examples.json"):
            for r in json.loads(text):
                for name, body in r["files"].items():
                    hit = BANNED_WORDS.search(body) or BANNED_WORDS.search(name)
                    check(
                        not hit,
                        f"{rel}:{r['id']}/{name} uses '{hit.group(0) if hit else ''}'",
                    )
                    if any(ord(ch) > 0x7E and ch not in "\n" for ch in body):
                        check(False, f"{rel}:{r['id']}/{name} is not plain ASCII")
            continue
        for n, line in enumerate(text.splitlines(), 1):
            hit = BANNED_WORDS.search(line)
            check(not hit, f"{rel}:{n} uses '{hit.group(0) if hit else ''}'")
        if any(ord(ch) > 0xFFFF for ch in text):
            check(False, f"{rel} has characters outside the basic plane")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--cases")
    ap.add_argument("--ty")
    a = ap.parse_args()
    check_output()
    check_scoring()
    cases = check_cases(a.cases) if a.cases else None
    if cases is not None and a.ty:
        check_launcher(cases, a.ty)
    check_text()
    print(f"{len(FAILS)} failed" if FAILS else "all checks passed")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
