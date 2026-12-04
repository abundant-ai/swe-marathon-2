"""score_raw.json is written beside the reward, and its numbers agree with the reward computation,
for a delivery whose lines are all right and for one that produced nothing. Needs the staged private
documents in tests/private/. Run: python3 checks/test_score_raw.py"""

import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TESTS = os.path.join(HERE, "..", "tests")
sys.path.insert(0, TESTS)

import verify
from gsqlscore import score


def lines_from_gold(gold):
    out = {}
    for d in gold["documents"]:
        lines = out.setdefault(d["id"], {})
        for s in d["statements"]:
            g = s["gold"]
            if g["status"] == "ok":
                obj = {"start": s["start"], "status": "ok", "kind": g["kind"]}
                if g["kind"] == "query":
                    obj["columns"] = [{"name": n, "type": t} for n, t in g["columns"]]
                    obj["value_table"] = g["value_table"]
                elif g["kind"] == "create_function":
                    obj["returns"] = g["returns"]
                else:
                    obj["columns"] = (
                        None
                        if g["columns"] is None
                        else [{"name": n, "type": t} for n, t in g["columns"]]
                    )
            else:
                obj = {
                    "start": s["start"],
                    "status": "error",
                    "line": g["line"],
                    "column": g["column"],
                    "message": g["message"],
                }
            lines[s["start"]] = obj
    # every twin of an error is ok in these lines when the twin is graded; ungraded twins get a bare ok
    for d in gold["documents"]:
        for s in d["statements"]:
            if "twin" in s:
                doc, start = s["twin"]
                out.setdefault(doc, {}).setdefault(
                    start, {"start": start, "status": "ok"}
                )
    return out


def run(produced):
    with open(os.path.join(TESTS, "private", "gold.json"), "rb") as h:
        raw = h.read()
    gold = json.loads(raw)
    results = {
        d["id"]: {
            "produced": produced.get(d["id"], {}),
            "exit": 0,
            "stopped": None,
            "seconds": 0.1,
        }
        for d in gold["documents"]
    }
    stats = {"runs_signalled": 0, "run_retries": 0, "ipc_removed": 0}
    metrics = {"note": ""}
    total, raw_counts = verify.build_metrics(metrics, gold, raw, results, stats)
    with tempfile.TemporaryDirectory() as d:
        out = verify.Outputs(d)
        verify.publish(out, metrics, total, raw_counts)
        with open(os.path.join(d, "score_raw.json")) as h:
            sr = json.load(h)
        with open(os.path.join(d, "reward.txt")) as h:
            reward = float(h.read())
    return gold, total, sr, reward


def check(sr, reward):
    assert sr["reward"] == reward
    assert 0.0 <= sr["score_raw"] <= 1.0
    assert (
        sr["formula"] == score.FORMULA
        and sr["formula_version"] == score.FORMULA_VERSION
    )
    fams = sr["families"]
    want = (
        sum(
            score.WEIGHTS[f] * fams[f]["credit"] / fams[f]["planned"]
            for f in score.WEIGHTS
        )
        / 100
    )
    assert abs(want - reward) < 1e-6, (want, reward)
    assert abs(sr["checks_passed"] / sr["checks"] - sr["score_raw"]) < 1e-6
    assert sr["goldparse"]["version"] and len(sr["gold_sha256"]) == 64


def main():
    gold, _, sr, reward = run({})
    check(sr, reward)
    assert reward == 0.0 and sr["score_raw"] == 0.0
    with open(os.path.join(TESTS, "private", "gold.json")) as h:
        perfect = lines_from_gold(json.load(h))
    gold, _, sr, reward = run(perfect)
    check(sr, reward)
    assert reward == 1.0 and sr["score_raw"] == 1.0
    print(
        json.dumps(
            {
                "ok": True,
                "statements": sum(len(d["statements"]) for d in gold["documents"]),
            }
        )
    )


if __name__ == "__main__":
    main()
