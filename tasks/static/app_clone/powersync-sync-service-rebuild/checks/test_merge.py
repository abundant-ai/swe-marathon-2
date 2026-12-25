"""Development check of scripts/merge_passes.py on small hand-made passes (not recorded output):
agreeing passes merge, the filters drop what they should, and disagreement stops the merge.
Not shipped.

run: python3 checks/test_merge.py
"""

import gzip
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
MERGE = os.path.join(ROOT, "scripts", "merge_passes.py")


def check(name, cond):
    print(("ok   " if cond else "FAIL ") + name)
    return bool(cond)


def cases():
    p1 = [
        {"id": f"d{i}", "schema": "s0", "doc": "x", "klass": k, "mutations": []}
        for i, k in enumerate(
            ["valid", "semantic", "semantic", "parse", "semantic"] * 8
        )
    ]
    sess = [{"id": f"c{i}", "timeline": [{}] * 7} for i in range(40)]
    p4 = [
        {"id": f"t{i}", "table": "t", "columns": ["a"], "timeline": []}
        for i in range(40)
    ]
    return {
        "schemas": {"s0": ""},
        "deploy": {"s0": ""},
        "p1": p1,
        "p1c": sess,
        "p2": [dict(s, id="q" + s["id"]) for s in sess],
        "p3": [dict(s, id="w" + s["id"]) for s in sess],
        "p4": p4,
        "p5": {"users": [{"sub": "u1"}, {"sub": "u2"}]},
        "r1": [],
    }


def a_pass(c, wobble=None):
    p1 = {}
    for d in c["p1"]:
        n = int(d["id"][1:])
        if d["klass"] == "valid":
            p1[d["id"]] = {
                "errors": [],
                "tables": [["public", "t", None, ["id"], True, False, []]],
            }
        elif d["klass"] == "parse":
            p1[d["id"]] = {
                "errors": [["fatal", 5, 9, f"Strange token 'q{n}' near {n}"]],
                "tables": [],
            }
        else:
            p1[d["id"]] = {
                "errors": [
                    ["fatal", 3, 7, "Sync streams can only select from actual tables"]
                ],
                "tables": [],
            }
    if wobble:
        p1[wobble] = {"errors": [["fatal", 3, 8, "Other"]], "tables": []}
    unit = json.dumps(
        {"buckets": {"B0": [1, 3, [], []]}, "streams": [], "union": [["t", "1", "{}"]]}
    )
    win = json.dumps({"end": {"B0": [1, 3, []]}, "ops": {"B0": []}, "removed": []})
    return {
        "p1": p1,
        "r1": {},
        "p1c": {
            s["id"]: {"units": {"id0": unit}, "profile": {}, "connect_failed": []}
            for s in c["p1c"]
        },
        "p3": {s["id"]: {"units": {"w0#0": win}, "profile": {}} for s in c["p3"]},
        "p4": {s["id"]: {"units": {"r|a": "[1,1]"}} for s in c["p4"]},
        "p2": {
            s["id"]: {
                "truth": {"c0": {"0": "k0", "3": "k3"}},
                "sdk": {"c0": {"error": None, "agrees": True}},
            }
            for s in c["p2"]
        },
        "p5": {
            "users": {"u1": [3, "h1"], "u2": [4, "h2"]},
            "initial_s": 40.0,
            "lag_p95_s": 0.8,
            "rss_max": 500 << 20,
        },
        "timing": {"p1": 200, "p1c": 150, "p2": 300, "p3": 250, "p4": 50},
    }


def run(tmp, c, passes):
    cp = os.path.join(tmp, "cases.json")
    with open(cp, "w", encoding="utf-8") as f:
        json.dump(c, f)
    paths = []
    for i, p in enumerate(passes):
        path = os.path.join(tmp, f"pass{i}.json.gz")
        with gzip.open(path, "wt", encoding="utf-8") as f:
            json.dump(p, f)
        paths.append(path)
    out = os.path.join(tmp, "out")
    os.makedirs(out, exist_ok=True)
    for name in ("gold.json", "limits.json"):
        if os.path.exists(os.path.join(out, name)):
            os.unlink(os.path.join(out, name))
    rep = os.path.join(tmp, "report.json")
    proc = subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            MERGE,
            "--cases",
            cp,
            "--out",
            out,
            "--report",
            rep,
            *paths,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    with open(rep, encoding="utf-8") as f:
        report = json.load(f)
    gold = None
    if os.path.exists(os.path.join(out, "gold.json")):
        with open(os.path.join(out, "gold.json"), encoding="utf-8") as f:
            gold = json.load(f)
    return proc.returncode, report, gold, out


def main():
    results = []
    c = cases()
    with tempfile.TemporaryDirectory() as tmp:
        code, report, gold, out = run(tmp, c, [a_pass(c) for _ in range(3)])
        results.append(check("agreeing passes merge", code == 0 and gold is not None))
        if gold is not None:
            results.append(
                check(
                    "a parse-class message shape is free on every document",
                    all(
                        g["free"] == [True]
                        for d, g in gold["p1"].items()
                        if int(d[1:]) % 5 == 3
                    ),
                )
            )
            results.append(
                check(
                    "compiler wording stays strict",
                    all(
                        g["free"] == [False]
                        for d, g in gold["p1"].items()
                        if int(d[1:]) % 5 in (1, 2, 4)
                    ),
                )
            )
            results.append(check("P2 truth kept", len(gold["p2"]) == 40))
            with open(os.path.join(out, "limits.json"), encoding="utf-8") as f:
                limits = json.load(f)
            results.append(
                check(
                    "limits from the slowest pass",
                    limits["family_seconds"]["p2"] == 1200
                    and limits["p5"]["initial_s"] == 120.0
                    and limits["p5"]["lag_p95_s"] == 2.5,
                )
            )
        code, report, gold, _ = run(
            tmp, c, [a_pass(c), a_pass(c), a_pass(c, wobble="d1")]
        )
        results.append(
            check(
                "one unstable document is dropped, the merge goes on",
                code == 0
                and "d1" not in gold["p1"]
                and report["dropped"]["p1"]["unstable"] == 1,
            )
        )
        wobbly = [a_pass(c) for _ in range(3)]
        for i in range(1, 6):
            wobbly[2]["p1"][f"d{i * 5 + 1}"] = {
                "errors": [["fatal", 1, 2, "x"]],
                "tables": [],
            }
        code, report, gold, _ = run(tmp, c, wobbly)
        results.append(check("too many unstable documents stop the merge", code == 1))
        bad_sdk = [a_pass(c) for _ in range(3)]
        bad_sdk[1]["p2"]["qc0"]["sdk"]["c0"] = {"error": None, "agrees": False}
        code, report, gold, _ = run(tmp, c, bad_sdk)
        results.append(check("an SDK disagreement stops the merge", code == 1))
    print(f"{sum(results)} of {len(results)} checks passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
