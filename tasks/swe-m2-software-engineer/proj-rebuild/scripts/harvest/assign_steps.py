"""Assigns each kept test of a command-line dataset to the step that introduces what it needs, and
writes the step into tests.jsonl. A step's verifier replays the tests of that step and of every
earlier one.

    1  projections and geodesics: proj, invproj, geod, invgeod, with PROJ strings
    2  transformations: cct and cs2cs with PROJ strings (pipelines, Helmert, grid shifts)
    3  the CRS database: projinfo, and any run naming an object by authority code (EPSG:4326),
       by name, or through --area/--bbox, epochs or files of EPSG coordinates

    python3 assign_steps.py DATASET
"""
import collections
import gzip
import json
import os
import re
import sys

AUTHORITY = re.compile(r"\b[A-Z][A-Za-z0-9_]*:[A-Za-z0-9_.]+\b")   # EPSG:4326, IGNF:LAMB93, ESRI:103651
STEP_OF_PROGRAM = {"proj": 1, "invproj": 1, "geod": 1, "invgeod": 1, "cct": 2, "cs2cs": 2, "projinfo": 3}


def step_of(argv: list[str]) -> int:
    step = STEP_OF_PROGRAM[argv[0]]
    if any(AUTHORITY.search(a) or a.startswith("+init=") for a in argv[1:]):
        step = 3
    return step


def main():
    dataset = sys.argv[1]
    path = os.path.join(dataset, "tests.jsonl")
    rows = [json.loads(l) for l in open(path)]
    count = collections.Counter()
    for t in rows:
        with gzip.open(os.path.join(dataset, t["record"])) as f:
            argv = json.load(f)["argv"]
        t["step"] = step_of(argv)
        count[(t["step"], t["family"], t["kind"])] += len(t["checks"])
    with open(path, "w") as f:
        for t in rows:
            f.write(json.dumps(t) + "\n")
    s = json.load(open(os.path.join(dataset, "summary.json")))
    by_step = collections.defaultdict(dict)
    for (step, fam, kind), n in sorted(count.items()):
        by_step[str(step)][f"{fam}/{kind}"] = n
    s["checks_by_step"] = by_step
    json.dump(s, open(os.path.join(dataset, "summary.json"), "w"), indent=1)
    print(json.dumps(by_step, indent=1))


if __name__ == "__main__":
    main()
