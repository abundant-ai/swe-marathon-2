"""Drops from a dataset's tests.jsonl the checks of parallel runs that depend on the timing of
the processes, so vary between identical runs:

- the printed output of runs in which a process fails (exits non-zero or calls MPI_ABORT):
  Open MPI stops the others at no fixed point ("You may or may not see output from other
  processes"), so which of their lines and "[0]" prefixes appear varies;
- the printed output of runs of cases with non-blocking communication (`*-nonblocking`), whose
  messages come in the order the transfers complete;
- the collision records of particles on each processor (`processor*/.../collisionRecords*`),
  written in the order the pairs arrive from the other processors.

Exit codes and other files are still checked.

usage: parallel_races.py <dataset dir>   (needs the record files of the mpirun runs)
"""

import json
import os
import re
import sys

ABORT = "MPI_ABORT was invoked"
COLLISIONS = re.compile(r"^file (?:.*/)?processor\d+/.*/collisionRecords")


def racy(t, dataset):
    """Names of the checks of test t that depend on process timing."""
    if t["program"] != "mpirun":
        return set()
    out = {n for n in t["checks"] if COLLISIONS.match(n)}
    with open(os.path.join(dataset, t["record"])) as f:
        rec = json.load(f)
    if (
        rec["exit"] != 0
        or ABORT in rec["stderr"]
        or ABORT in rec["stdout"]
        or "-nonblocking/" in t["record"]
    ):
        out |= {"stdout", "stderr"}
    return out


def main():
    dataset = sys.argv[1]
    path = os.path.join(dataset, "tests.jsonl")
    dropped, tests = 0, []
    with open(path) as stream:
        for line in stream:
            t = json.loads(line)
            gone = racy(t, dataset)
            kept = [n for n in t["checks"] if n not in gone]
            dropped += len(t["checks"]) - len(kept)
            t["checks"] = kept
            if t["checks"]:
                tests.append(t)
    with open(path, "w") as stream:
        stream.writelines(json.dumps(t) + "\n" for t in tests)
    kept = sum(len(t["checks"]) for t in tests)
    print(f"dropped {dropped} checks; {kept} checks in {len(tests)} runs remain")


if __name__ == "__main__":
    main()
