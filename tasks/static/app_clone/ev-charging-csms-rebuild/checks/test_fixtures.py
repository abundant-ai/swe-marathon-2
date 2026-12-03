"""Dry runs of the checking logic on small hand-built fixtures (no service, no reference involved).

usage: python3 -I checks/test_fixtures.py

Each fixture is written from the condition it exercises, not from any recorded run: canonical forms, the unit
rules of every family, the reward formula, the collect step on a tree with links, pipes and hard links, and the
transfer check against its manifest.
"""

import importlib.machinery
import importlib.util
import json
import os
import shutil
import stat
import sys
import tempfile

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(TASK, "tests", "verifier"))
sys.path.insert(0, os.path.join(TASK, "tests"))
import canon
import scoring

PASSED = []


def check(name, cond):
    if not cond:
        raise AssertionError(name)
    PASSED.append(name)


def frames(*fs):
    return [{"st": st, "d": d, "f": f} for st, d, f in fs]


def step(op, step_, result, fr=()):
    return {"op": op, "step": step_, "result": result, "frames": frames(*fr)}


def test_values():
    check("half up at a tie", canon.M("7.155") == "7.16")
    check("half up below a tie", canon.M(7.154851) == "7.15")
    check("a boolean is not money", canon.M(True).startswith("bad:"))
    check(
        "same instant, two offsets",
        canon.T("2031-10-26T01:35:00Z") == canon.T("2031-10-26T02:35:00+01:00"),
    )
    check(
        "a time with no offset is kept apart",
        canon.T("2031-10-26T01:35:00").startswith("naive:"),
    )
    check("decimals compare by value", canon.DEC("4123.0") == canon.DEC(4123) == "4123")
    check("zero has one form", canon.DEC("0.000") == canon.DEC(0))


def test_unmatched_and_answers():
    rec = step(
        "raw",
        {"raw": "S1", "text": "hello"},
        {"sent": True},
        [
            ("S1", "out", {"raw": "hello"}),
            ("S1", "in", [4, "-1", "RpcFrameworkError", "", {}]),
        ],
    )
    cs, _ = canon.canon_steps([rec])
    check(
        "an answer to no call is kept per station",
        cs[0]["other"] == {"S1": [["E", "-1", "RpcFrameworkError"]]},
    )
    rec = step(
        "send",
        {"send": "S1", "action": "Authorize", "payload": {}},
        {},
        [
            ("S1", "out", [2, "7", "Authorize", {"idTag": "AB"}]),
            ("S1", "in", [4, "7", "SecurityError", "", {}]),
        ],
    )
    cs, a0 = canon.canon_steps([rec])
    check(
        "a CALLERROR answer keeps only its code",
        cs[0]["answers"] == [["S1", "Authorize", ["E", "SecurityError"]]],
    )
    check("the A0 list holds the same answer", a0 == cs[0]["answers"])


def test_tariff_api():
    r = canon.Renamer()
    got = canon.canon_api(
        "PUT",
        "/api/tariffs/T1",
        400,
        {"error": {"code": "range", "path": "/elements/0"}},
        r,
        {},
    )
    check(
        "a refused tariff keeps code and pointer", got == [400, "range", "/elements/0"]
    )
    a = canon.canon_api(
        "GET", "/api/tariffs/T1", 200, {"id": "T1", "elements": [{"p": 0.30}]}, r, {}
    )
    b = canon.canon_api(
        "GET", "/api/tariffs/T1", 200, {"id": "T1", "elements": [{"p": 0.3}]}, r, {}
    )
    check("stored numbers compare by value", a == b)
    c = canon.canon_api(
        "GET", "/api/tariffs/T1", 200, {"id": "T1", "elements": [{"p": "0.30"}]}, r, {}
    )
    check("a number stored as a string differs", a != c)


def cdr(token, total):
    return {
        "id": "x",
        "session": "y",
        "station": "S1",
        "token": token,
        "tariff": "T",
        "currency": "EUR",
        "start_date_time": "2031-01-01T10:00:00Z",
        "end_date_time": "2031-01-01T11:00:00Z",
        "total_energy_wh": 1000,
        "total_time_s": 3600,
        "total_parking_time_s": 0,
        "total_cost": {"excl_vat": total, "incl_vat": total},
        "total_energy_cost": {"excl_vat": total, "incl_vat": total},
        "total_time_cost": {"excl_vat": "0.00", "incl_vat": "0.00"},
        "total_parking_cost": {"excl_vat": "0.00", "incl_vat": "0.00"},
        "total_fixed_cost": {"excl_vat": "0.00", "incl_vat": "0.00"},
        "charging_periods": [
            {
                "start_date_time": "2031-01-01T10:00:00Z",
                "dimensions": [{"type": "TIME", "volume": 3600}],
            }
        ],
    }


def test_cdr_units():
    a, b = canon.cdr_body(cdr("AA", "1.00")), canon.cdr_body(cdr("BB", "2.00"))
    check("both CDRs", scoring.cdr_units([a, b], [a, b]) == 2)
    check(
        "a CDR billed twice loses its unit", scoring.cdr_units([a, a, b], [a, b]) == 1
    )
    check("a missing CDR loses its unit", scoring.cdr_units([b], [a, b]) == 1)
    wrong = canon.cdr_body(cdr("AA", "1.01"))
    check("a cent off loses the unit", scoring.cdr_units([wrong, b], [a, b]) == 1)
    check(
        "ids do not matter",
        canon.cdr_body(dict(cdr("AA", "1.00"), id="z", session="q")) == a,
    )


def test_judge_units():
    run = {
        "ready": True,
        "aborted": False,
        "lost": [],
        "violations": [],
        "steps": [
            step(
                "api",
                {"api": "PUT", "path": "/api/tariffs/T1", "body": {}, "unit": True},
                {
                    "status": 400,
                    "body": {"error": {"code": "missing", "path": "/currency"}},
                },
            ),
            step(
                "api",
                {"api": "PUT", "path": "/api/tariffs/T2", "body": {}, "unit": True},
                {"status": 200, "body": {}},
            ),
            step(
                "api",
                {"api": "GET", "path": "/api/stations"},
                {"status": 200, "body": []},
            ),
        ],
    }
    truth = scoring.expected_forms("T2", run)
    check(
        "marked steps only",
        truth["marks"] == [0, 1] and scoring.unit_count("T2", truth) == 2,
    )
    worse = json.loads(json.dumps(run))
    worse["steps"][0]["result"]["body"]["error"]["path"] = "/elements"
    check("a wrong pointer costs one unit", scoring.judge("T2", worse, truth)[0] == 1)
    check(
        "not ready costs everything",
        scoring.judge("T2", {"ready": False}, truth)[0] == 0,
    )
    hb = step(
        "send",
        {"send": "S1", "action": "Heartbeat", "payload": {}},
        {},
        [
            ("S1", "out", [2, "1", "Heartbeat", {}]),
            ("S1", "in", [3, "1", {"currentTime": "2031-01-01T00:00:00Z"}]),
        ],
    )
    run_a0 = {"ready": True, "aborted": False, "steps": [hb]}
    t = scoring.expected_forms("A0", run_a0)
    late = json.loads(json.dumps(run_a0))
    late["steps"][0]["frames"][1]["f"][2]["currentTime"] = "2040-01-01T00:00:00Z"
    check("A0 ignores time fields", scoring.judge("A0", late, t)[0] == 1)


def test_reward():
    units = {f: 10 for f in scoring.WEIGHTS}
    check("weights add to 100", sum(scoring.WEIGHTS.values()) == 100)
    check("all units", abs(scoring.reward(units, units)[0] - 1.0) < 1e-12)
    check("no units", scoring.reward({}, units)[0] == 0.0)
    half = dict(units, T1=5)
    check("half of T1", abs(scoring.reward(half, units)[0] - 0.86) < 1e-12)
    rule1 = scoring.WEIGHTS["T1"] + scoring.WEIGHTS["T2"] + scoring.WEIGHTS["N1"]
    check("half the weight on exact money, tariff and message decisions", rule1 >= 50)


def load_sweep(tree, state):
    path = os.path.join(TASK, "environment", "collect", "swy-sweep")
    loader = importlib.machinery.SourceFileLoader("swy_sweep", path)
    spec = importlib.util.spec_from_loader("swy_sweep", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    mod.TREE, mod.STATE = tree, state
    mod.OUT, mod.ASIDE = os.path.join(state, "out"), os.path.join(state, "aside")
    mod.end_user = lambda uid: None
    mod.uid_of = lambda name: -1
    return mod


def test_sweep_and_transfer():
    base = tempfile.mkdtemp()
    try:
        tree, state = os.path.join(base, "switchyard"), os.path.join(base, "state")
        os.makedirs(os.path.join(tree, "lib"))
        os.makedirs(state)
        with open(os.path.join(tree, "start.sh"), "w") as h:
            h.write("#!/bin/bash\nexit 0\n")
        os.chmod(os.path.join(tree, "start.sh"), 0o755)
        with open(os.path.join(tree, "lib", "core.py"), "w") as h:
            h.write("X = 1\n")
        os.symlink("lib/core.py", os.path.join(tree, "core-link.py"))
        os.symlink("/etc/hosts", os.path.join(tree, "outward"))
        os.symlink("lib", os.path.join(tree, "dir-link"))
        os.symlink("missing", os.path.join(tree, "dangling"))
        os.mkfifo(os.path.join(tree, "pipe"))
        os.link(os.path.join(tree, "lib", "core.py"), os.path.join(tree, "hard.py"))
        mod = load_sweep(tree, state)
        check("the collect step finishes", mod.main() == 0)
        with open(os.path.join(state, "out", "manifest.json")) as h:
            man = json.load(h)
        names = {e["path"]: e for e in man["entries"]}
        check(
            "a link to a file becomes that file",
            os.path.isfile(os.path.join(tree, "core-link.py"))
            and not os.path.islink(os.path.join(tree, "core-link.py"))
            and "core-link.py" in names,
        )
        for gone in ("outward", "dir-link", "dangling", "pipe"):
            check(
                "removed: " + gone,
                not os.path.lexists(os.path.join(tree, gone)) and gone not in names,
            )
        check(
            "a hard link becomes a file of its own",
            os.stat(os.path.join(tree, "hard.py")).st_nlink == 1,
        )
        check("modes are kept", names["start.sh"]["mode"] & stat.S_IXUSR)
        import verify

        verify.APP, verify.MANIFEST = tree, os.path.join(state, "out", "manifest.json")
        entries, _ = verify.check_transfer()
        check(
            "a whole folder passes the transfer check",
            len(entries) == len(man["entries"]),
        )
        os.unlink(os.path.join(tree, "lib", "core.py"))
        try:
            verify.check_transfer()
            lost = False
        except verify.Lost:
            lost = True
        check("a file missing after the copy means a lost run", lost)
        os.unlink(os.path.join(state, "out", "manifest.json"))
        try:
            verify.check_transfer()
            lost = False
        except verify.Lost:
            lost = True
        check("no manifest means a lost run", lost)
    finally:
        shutil.rmtree(base)


def main():
    for t in (
        test_values,
        test_unmatched_and_answers,
        test_tariff_api,
        test_cdr_units,
        test_judge_units,
        test_reward,
        test_sweep_and_transfer,
    ):
        t()
    print(f"{len(PASSED)} checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
