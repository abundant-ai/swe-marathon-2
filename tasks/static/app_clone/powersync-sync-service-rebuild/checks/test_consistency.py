"""Development checks that the task's parts agree with each other. Not shipped.

- The harness modules the lab and the check share are byte-identical in both places.
- The client manifests in the two images are the same.
- The reference launcher is the same file in the lab, the solution and (when present) elsewhere.
- The areas' shares in COMPAT.md equal the check's weights.
- When tests/private/limits.json exists: COMPAT.md states the same time windows and scale targets.
- The lab's query-unit count follows LAB.md on a few configs (when PyYAML is installed).

run: python3 checks/test_consistency.py
"""

import filecmp
import json
import os
import re
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SHARED = [
    "__init__.py",
    "driver.py",
    "lanes.py",
    "pgadmin.py",
    "runs.py",
    "service.py",
    "wire.py",
    "witness.py",
]
CHECK_ONLY = ["canon.py", "gold.py", "scale.py"]

sys.path.insert(0, os.path.join(ROOT, "tests"))

import score


def check(name, cond):
    print(("ok   " if cond else "FAIL ") + name)
    return bool(cond)


def p(*parts):
    return os.path.join(ROOT, *parts)


def main():
    results = []
    for m in SHARED:
        results.append(
            check(
                f"shared module {m} is identical in the lab, the check and the solution",
                filecmp.cmp(
                    p("environment", "lab", "harness", m),
                    p("tests", "harness", m),
                    shallow=False,
                )
                and filecmp.cmp(
                    p("solution", "harness", m), p("tests", "harness", m), shallow=False
                ),
            )
        )
    for where in (("environment", "lab", "harness"), ("solution", "harness")):
        have = set(os.listdir(p(*where))) - {"__pycache__"}
        results.append(
            check(
                "/".join(where) + " carries no checking module",
                not (have & set(CHECK_ONLY)) and have == set(SHARED),
            )
        )
    with open(p("environment", "lab", "release-key.sha256"), encoding="ascii") as f:
        digest = f.read().split()
    results.append(
        check(
            "the lab keeps only the release key's SHA-256",
            len(digest) == 1 and re.fullmatch(r"[0-9a-f]{64}", digest[0]),
        )
    )
    for f in ("package.json", "package-lock.json"):
        results.append(
            check(
                f"client {f} is the same in both images",
                filecmp.cmp(
                    p("environment", "client", f),
                    p("tests", "client", f),
                    shallow=False,
                ),
            )
        )
    results.append(
        check(
            "kit manifests are the same in both images",
            all(
                filecmp.cmp(
                    p("environment", "kit", f), p("tests", "kit", f), shallow=False
                )
                for f in ("package.json", "package-lock.json", "requirements.txt")
            ),
        )
    )
    results.append(
        check(
            "the reference launcher is one file",
            filecmp.cmp(
                p("environment", "lab", "fieldline-ref"),
                p("solution", "fieldline-ref"),
                shallow=False,
            ),
        )
    )
    with open(p("environment", "docs", "COMPAT.md"), encoding="utf-8") as f:
        compat = f.read()
    shares = [int(x) for x in re.findall(r"\| (\d+)% \|", compat)]
    results.append(
        check(
            "COMPAT's area shares are the check's weights",
            shares
            == [
                score.WEIGHTS[k] for k in ("p1a", "p1b", "p1c", "p2", "p3", "p4", "p5")
            ],
        )
    )
    limits_path = p("tests", "private", "limits.json")
    if os.path.exists(limits_path):
        with open(limits_path, encoding="utf-8") as f:
            limits = json.load(f)
        windows = [
            int(x.replace(",", "")) for x in re.findall(r"\| ([\d,]+) s \|", compat)
        ]
        want = [limits["family_seconds"][k] for k in ("p1", "p1c", "p2", "p3", "p4")]
        results.append(check("COMPAT's windows are limits.json's", windows == want))
        m = re.search(r"within ([\d,]+) seconds of the service's start", compat)
        lag = re.search(r"is at most ([\d.]+) seconds", compat)
        results.append(
            check(
                "COMPAT's scale targets are limits.json's",
                m
                and lag
                and float(m.group(1).replace(",", "")) == limits["p5"]["initial_s"]
                and float(lag.group(1)) == limits["p5"]["lag_p95_s"],
            )
        )
    else:
        print("skip COMPAT against limits.json: no tests/private/limits.json here")
    try:
        import psycopg2  # noqa: F401
    except ImportError:
        # The unit count needs no database: stand in for the driver where it is not installed.
        stub = types.ModuleType("psycopg2")
        stub.extensions = types.ModuleType("psycopg2.extensions")
        stub.Error = Exception
        sys.modules["psycopg2"] = stub
        sys.modules["psycopg2.extensions"] = stub.extensions
    try:
        sys.path.insert(0, p("environment", "lab"))
        import pslabd
    except ImportError as e:
        print(f"skip query units: {e}")
    else:
        one = "config:\n  edition: 3\nstreams:\n  a:\n    query: SELECT * FROM t\n"
        many = (
            "config:\n  edition: 3\nwith:\n  g: SELECT 1\nstreams:\n  a:\n    queries:\n"
            "      - SELECT * FROM t\n      - SELECT * FROM u\n"
        )
        tagged = "config:\n  edition: 3\nstreams: {a: !x {query: x}, b: {query: y}}\n"
        broken = "config:\n  edition: 3\nstreams:\n  a:\n   query: [\n"
        results.append(
            check(
                "query units follow LAB.md",
                pslabd.query_units(one) == 1
                and pslabd.query_units(many) == 3
                and pslabd.query_units(tagged) == 4
                and pslabd.query_units(broken) == 4,
            )
        )
    print(f"{sum(results)} of {len(results)} checks passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
