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


def read(path):
    with open(path) as h:
        return h.read()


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
    check(
        "the A0 list holds the same answer with its message id",
        a0 == [["S1", "7", "Authorize", ["E", "SecurityError"]]],
    )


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

    def auth(mid, status):
        return step(
            "send",
            {"send": "S1", "action": "Authorize", "payload": {}},
            {},
            [
                ("S1", "out", [2, mid, "Authorize", {"idTag": "AB"}]),
                ("S1", "in", [3, mid, {"idTagInfo": {"status": status}}]),
            ],
        )

    three = {
        "ready": True,
        "aborted": False,
        "steps": [auth("1", "Accepted"), auth("2", "Blocked"), auth("3", "Invalid")],
    }
    t3 = scoring.expected_forms("A0", three)
    missing = json.loads(json.dumps(three))
    missing["steps"][0]["frames"] = missing["steps"][0]["frames"][:1]
    check(
        "a missing A0 answer costs that answer only",
        scoring.judge("A0", missing, t3)[0] == 2,
    )
    extra = json.loads(json.dumps(three))
    extra["steps"].insert(0, auth("9", "Accepted"))
    check(
        "an extra A0 answer moves none of the others",
        scoring.judge("A0", extra, t3)[0] == 3,
    )


def test_reward():
    units = {f: 10 for f in scoring.WEIGHTS}
    check("weights add to 100", sum(scoring.WEIGHTS.values()) == 100)
    check("all units", abs(scoring.reward(units, units)[0] - 1.0) < 1e-12)
    check("no units", scoring.reward({}, units)[0] == 0.0)
    half = dict(units, T1=5)
    check("half of T1", abs(scoring.reward(half, units)[0] - 0.82) < 1e-12)
    engine = scoring.WEIGHTS["T1"] + scoring.WEIGHTS["T2"]
    check("half the weight on the tariff engine (CDRs and tariff checks)", engine >= 50)
    basics = sum(scoring.WEIGHTS[f] for f in ("A0", "A1", "A2"))
    check("the basics keep their floor", basics == 12)


def test_money_trace():
    def sessions(cost, status="active"):
        return step(
            "api",
            {"api": "GET", "path": "/api/sessions"},
            {
                "status": 200,
                "body": [
                    {
                        "id": "S9",
                        "station": "S1",
                        "evse": 1,
                        "token": "AB",
                        "transaction_id": 4,
                        "started_at": "2031-01-01T10:00:00Z",
                        "ended_at": None,
                        "status": status,
                        "energy_wh": 100,
                        "cost": {"excl_vat": cost, "incl_vat": cost, "currency": "EUR"},
                    }
                ],
            },
        )

    tick = step("tick", {"tick": "2031-01-01T10:05:00Z"}, {"status": 200})
    run = {"ready": True, "aborted": False, "steps": [tick, sessions("1.00")]}
    want = canon.money_trace(run["steps"])
    other = json.loads(json.dumps(run))
    other["steps"][1]["result"]["body"][0]["status"] = "weird"
    other["steps"][1]["result"]["body"][0]["energy_wh"] = 7
    other["steps"][0]["result"]["status"] = 500
    check(
        "the money trace ignores what is not money",
        canon.money_trace(other["steps"]) == want,
    )
    cent = json.loads(json.dumps(run))
    cent["steps"][1]["result"]["body"][0]["cost"]["excl_vat"] = "1.01"
    check(
        "a running cost a cent off changes the trace",
        canon.money_trace(cent["steps"]) != want,
    )
    cu = step(
        "send",
        {"send": "S1", "action": "TransactionEvent", "payload": {}},
        {},
        [
            ("S1", "out", [2, "4", "TransactionEvent", {}]),
            ("S1", "in", [3, "4", {"totalCost": 2.5}]),
            (
                "S1",
                "in",
                [2, "c1", "CostUpdated", {"totalCost": 2.5, "transactionId": "t"}],
            ),
        ],
    )
    tr = canon.money_trace([cu])
    check(
        "totalCost answers and CostUpdated calls are money",
        tr
        == [
            [
                0,
                {
                    "totalCost": [["S1", "2.50"]],
                    "CostUpdated": {"S1": [["CostUpdated", "2.50", "t"]]},
                },
            ]
        ],
    )


def test_logs_closed():
    import verify

    base = tempfile.mkdtemp()
    try:
        logs = os.path.join(base, "verifier")
        os.makedirs(logs)
        os.chmod(logs, 0o777)
        outside = os.path.join(base, "outside.txt")
        with open(outside, "w") as h:
            h.write("keep\n")
        with open(os.path.join(logs, "reward.json"), "w") as h:
            h.write('{"reward": 1.0}')
        with open(os.path.join(logs, "test-stdout.txt"), "w") as h:
            h.write("log\n")
        os.symlink(outside, os.path.join(logs, "reward.txt"))
        os.makedirs(os.path.join(logs, "junk"))
        verify.LOGS = logs
        verify.close_logs()
        mode = stat.S_IMODE(os.stat(logs).st_mode)
        check("no one else may write in the output folder", mode & 0o022 == 0)
        check(
            "a planted reward is gone before grading",
            sorted(os.listdir(logs)) == ["test-stdout.txt"],
        )
        verify.write(0.25, {"reward": 0.25})
        with open(os.path.join(logs, "reward.json")) as h:
            check("reward.json holds our reward", json.load(h) == {"reward": 0.25})
        with open(os.path.join(logs, "reward.txt")) as h:
            check("reward.txt holds our reward", h.read() == "0.250000\n")
        with open(outside) as h:
            check(
                "a planted link is replaced, never written through",
                h.read() == "keep\n",
            )
        check(
            "only our files stay",
            sorted(os.listdir(logs))
            == ["metrics.json", "reward.json", "reward.txt", "test-stdout.txt"],
        )
    finally:
        shutil.rmtree(base)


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
        check(
            "no temporary copy is left behind",
            not [n for n in os.listdir(tree) if n.startswith(".swy-copy-")],
        )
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


def test_sweep_attacks():
    """Names planted in the folder must not turn the collect step's copies into writes or reads elsewhere."""
    base = tempfile.mkdtemp()
    try:
        tree, state = os.path.join(base, "switchyard"), os.path.join(base, "state")
        outside = os.path.join(base, "outside")
        os.makedirs(tree)
        os.makedirs(state)
        os.makedirs(outside)
        victim = os.path.join(outside, "victim")
        secret = os.path.join(outside, "secret")
        for path, text in ((victim, "victim\n"), (secret, "secret\n")):
            with open(path, "w") as h:
                h.write(text)
        with open(os.path.join(tree, "foo"), "w") as h:
            h.write("agent bytes\n")
        os.link(os.path.join(tree, "foo"), os.path.join(tree, "bar"))
        for name in (
            "bar.swy-copy",
            "foo.swy-copy",
            "lnk.swy-link",
            "lnk.swy-link.swy-copy",
        ):
            os.symlink(victim, os.path.join(tree, name))
        os.symlink("foo", os.path.join(tree, "lnk"))
        os.symlink(outside, os.path.join(tree, "zz"))
        os.symlink(
            os.path.join(tree, "zz", "secret"), os.path.join(tree, "a-through-zz")
        )
        os.symlink("zz/secret", os.path.join(tree, "b-through-zz"))
        os.symlink("/proc/self/status", os.path.join(tree, "proc-file"))
        os.symlink("loop2", os.path.join(tree, "loop1"))
        os.symlink("loop1", os.path.join(tree, "loop2"))
        mod = load_sweep(tree, state)
        check("the collect step finishes on planted names", mod.main() == 0)
        with open(os.path.join(state, "out", "manifest.json")) as h:
            man = json.load(h)
        names = {e["path"]: e for e in man["entries"]}
        with open(victim) as h:
            check("a planted copy name never writes outside", h.read() == "victim\n")
        for gone in (
            "zz",
            "a-through-zz",
            "b-through-zz",
            "proc-file",
            "loop1",
            "loop2",
        ):
            check(
                "removed: " + gone,
                not os.path.lexists(os.path.join(tree, gone)) and gone not in names,
            )
        for planted in (
            "bar.swy-copy",
            "foo.swy-copy",
            "lnk.swy-link",
            "lnk.swy-link.swy-copy",
        ):
            check("a planted outward link is removed: " + planted, planted not in names)
        with open(os.path.join(tree, "bar")) as h:
            check("a hard link keeps its own bytes", h.read() == "agent bytes\n")
        with open(os.path.join(tree, "lnk")) as h:
            check(
                "a link to a file of the folder becomes that file",
                h.read() == "agent bytes\n",
            )
        check(
            "nothing outside was copied in",
            all(
                "secret" not in read(os.path.join(tree, n))
                for n in names
                if names[n]["type"] == "file"
            ),
        )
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
        test_money_trace,
        test_logs_closed,
        test_sweep_and_transfer,
        test_sweep_attacks,
    ):
        t()
    print(f"{len(PASSED)} checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
