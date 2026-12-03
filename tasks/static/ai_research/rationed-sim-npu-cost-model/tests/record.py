"""Record the expected cycle counts of the private set with a build of the timing model.

Usage: python3 -I record.py ARCHSIM CASES TRUTH OUT
Every candidate of cases.jsonl is lowered (wr2kit and card.py beside this file) and run; the
recorded counts must equal those the set was selected with (truth.json), so that every decision
pair keeps its order and its gap of at least 3%. Writes OUT (truth.json with the recorded counts);
exits 1 on any difference.
"""

import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import wr2kit
from card import card


def main(exe: str, cases_path: str, truth_path: str, out_path: str) -> int:
    with open(truth_path, encoding="utf-8") as f:
        truth = json.load(f)
    cases = {}
    with open(cases_path, encoding="utf-8") as f:
        for line in f:
            row = json.loads(line)
            cases[row["id"]] = row
    order = [i for s in truth["sets"] for i in s["ids"]]
    cards = []
    for i in order:
        _, _, plan = wr2kit.check(cases[i]["kernel"], cases[i]["schedule"])
        cards.append(card(plan))
    out = subprocess.run(
        [exe], input="".join(cards), capture_output=True, text=True, check=True
    ).stdout.split()
    if len(out) != len(order) or not all(v.isdigit() for v in out):
        print("the model did not answer every case", file=sys.stderr)
        return 1
    got = dict(zip(order, (int(v) for v in out)))
    wrong = 0
    for s in truth["sets"]:
        rec = [got[i] for i in s["ids"]]
        wrong += sum(1 for a, b in zip(rec, s["cycles"]) if a != b)
        s["cycles"] = rec
    for p in truth["pairs"]:
        c = truth["sets"][p["set"]]["cycles"]
        a, b = c[p["a"]], c[p["b"]]
        if abs(a - b) / min(a, b) < 0.03:
            wrong += 1
    print(f"{len(order) - wrong} of {len(order)} counts recorded as selected")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(truth, f)
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:5]))
