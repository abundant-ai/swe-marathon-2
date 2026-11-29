"""Rewrites the `checks` of tests/unstable_checks.json for a new dataset revision from its
`projects` list ("family project-prefix"): for every test of that family whose project starts
with the prefix, every check except exit, stderr and files is left out of grading. Record ids
change with each harvest; the projects do not.

usage: python3 -I unstable.py DATASET REVISION [UNSTABLE_JSON]
"""

import json
import os
import sys
from pathlib import Path

here = os.path.dirname(os.path.abspath(__file__))
KEEP = ("exit", "stderr", "files")


def main():
    dataset, revision = sys.argv[1], sys.argv[2]
    path = (
        sys.argv[3]
        if len(sys.argv) > 3
        else os.path.join(here, "..", "..", "tests", "unstable_checks.json")
    )
    u = json.loads(Path(path).read_text())
    pairs = [p.split(" ", 1) for p in u["projects"]]
    checks = {}
    for line in Path(dataset, "tests.jsonl").read_text().splitlines():
        t = json.loads(line)
        project = json.loads(Path(dataset, t["record"]).read_text())["project"]
        if any(t["family"] == f and project.startswith(p) for f, p in pairs):
            left = sorted(c for c in t["checks"] if c not in KEEP)
            if left:
                checks[t["record"]] = left
    u["checks"] = dict(sorted(checks.items()))
    u["dataset_revision"] = revision
    u["_comment"] = u["_comment"].replace(
        u["_comment"].split("dataset revision ")[1][:8], revision[:8], 1
    )
    Path(path).write_text(json.dumps(u, indent=1) + "\n")
    print(f"{len(checks)} records with checks left out")


if __name__ == "__main__":
    main()
