"""Stage the private packages and their recorded diagnostics for the checking image.

usage: stage_private.py CASES_DIR

CASES_DIR holds pairs.jsonl and bigs.jsonl from the private case builder, kept outside this
repository, and optionally extra.jsonl (units added in version 3: pairs for catalogue kinds the
first set never produced, and a real-size package at the stated size bound), appended as they
are. Writes tests/private/units.jsonl.gz (deterministic bytes) and the fixed counts in
tests/verifier/expected.json, as the checking program computes them (verify.count_units):
expected weight per family (a session counts each distinct diagnostic once), all expected
diagnostics, units, graded units (a changed package or session check with something expected)
and clean ones (nothing expected).
"""

import gzip
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TASK = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(TASK, "tests"))
import verify

PAIRS = {
    "F0": 150,
    "F1": 110,
    "F2": 75,
    "F3": 60,
    "F4": 60,
    "F5": 170,
    "F6": 90,
    "F7": 90,
    "F8": 220,
    "F9": 45,
    "F10": 40,
}


def main():
    src = sys.argv[1]
    by_family = {}
    with open(os.path.join(src, "pairs.jsonl")) as f:
        for line in f:
            u = json.loads(line)
            by_family.setdefault(u["family"], []).append(u)
    units = []
    for fam, want in PAIRS.items():
        got = by_family.get(fam, [])
        pairs = [got[i : i + 2] for i in range(0, len(got), 2)]
        if len(pairs) < want:
            sys.exit(f"{fam}: {len(pairs)} pairs, {want} wanted")
        for p in pairs[:want]:
            units.extend(p)
    with open(os.path.join(src, "bigs.jsonl")) as f:
        units.extend(json.loads(line) for line in f)
    extra = os.path.join(src, "extra.jsonl")
    if os.path.exists(extra):
        with open(extra) as f:
            units.extend(json.loads(line) for line in f)
    for u in units:
        u.pop("edits", None)
    os.makedirs(os.path.join(TASK, "tests", "private"), exist_ok=True)
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as z:
        for u in units:
            z.write((json.dumps(u, sort_keys=True) + "\n").encode())
    with open(os.path.join(TASK, "tests", "private", "units.jsonl.gz"), "wb") as f:
        f.write(buf.getvalue())
    fixed = verify.count_units(units)
    with open(os.path.join(TASK, "tests", "verifier", "expected.json"), "w") as f:
        json.dump(fixed, f, indent=1, sort_keys=True)
        f.write("\n")
    print(
        json.dumps(
            {k: fixed[k] for k in ("units", "graded_units", "clean", "diagnostics")}
        )
    )


if __name__ == "__main__":
    main()
