"""Run the staged reference validator (solution/validator) on every staged private case and every example, twice,
and compare with the expected reports. Run: python checks/oracle_replay.py [PYTHON]"""

import concurrent.futures
import glob
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TASK = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(TASK, "tests"))

from verifier import score

NOW = "2027-01-15T00:00:00Z"
PY = sys.argv[1] if len(sys.argv) > 1 else sys.executable


def run(asset, trust):
    launcher = os.path.join(TASK, "solution", "validator", "run.py")
    p = subprocess.run(
        [PY, "-I", launcher, asset, "--trust", trust, "--now", NOW],
        capture_output=True,
        timeout=120,
        check=False,
    )
    return p.returncode, p.stdout


def strip_times(r):
    for m in r["crjson"]["manifests"]:
        m["validationResults"].pop("validationTime", None)
    return r


def one(item):
    asset, trust, gold_path = item
    rc1, out1 = run(asset, trust)
    rc2, out2 = run(asset, trust)
    with open(gold_path) as f:
        gold = json.load(f)
    r1 = json.loads(out1)
    s, c, det = score.score_case(r1, gold)
    same = json.dumps(strip_times(json.loads(out1)), sort_keys=True) == json.dumps(
        strip_times(json.loads(out2)), sort_keys=True
    )
    exact = json.dumps(strip_times(r1), sort_keys=True) == json.dumps(
        strip_times(json.loads(json.dumps(gold))), sort_keys=True
    )
    return asset, rc1 == 0 and rc2 == 0, s, c, same, exact, det


def main():
    items = []
    priv = os.path.join(TASK, "tests", "private")
    with open(os.path.join(priv, "index.json")) as f:
        index = json.load(f)
    for c in index:
        d = os.path.join(priv, "cases", c["id"])
        items.append(
            (
                os.path.join(d, c["asset"]),
                os.path.join(d, "trust.json"),
                os.path.join(d, "gold.json"),
            )
        )
    for d in sorted(glob.glob(os.path.join(TASK, "environment", "examples", "*", ""))):
        a = glob.glob(os.path.join(d, "asset.*"))
        if a:
            items.append(
                (a[0], os.path.join(d, "trust.json"), os.path.join(d, "expected.json"))
            )
    bad = 0
    with concurrent.futures.ThreadPoolExecutor(2) as ex:
        for asset, ok, s, c, same, exact, det in ex.map(one, items):
            if not (ok and s == 1.0 and c in (None, 1.0) and same and exact):
                bad += 1
                print(
                    "MISMATCH",
                    os.path.relpath(asset, TASK),
                    ok,
                    s,
                    c,
                    same,
                    exact,
                    det.get("missing"),
                    det.get("extra"),
                )
    print(f"{len(items)} assets, {bad} mismatches")
    sys.path.insert(0, os.path.join(TASK, "scripts"))
    import package

    package.STAMP.parent.mkdir(exist_ok=True)
    package.STAMP.write_text(
        json.dumps(
            {
                "digest": package.staged_digest(),
                "assets": len(items),
                "mismatches": bad,
            },
            indent=1,
        )
    )
    print("stamp", package.STAMP.relative_to(TASK))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
