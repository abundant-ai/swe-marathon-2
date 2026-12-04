"""Stage the private packages and their recorded diagnostics for the checking image.

usage: stage_private.py CASES_DIR

CASES_DIR holds pairs.jsonl and bigs.jsonl from the private case builder, kept outside this
repository. Writes tests/private/units.jsonl.gz (deterministic bytes) and the fixed counts in
tests/verifier/expected.json: expected diagnostics per family, units, graded units (a changed
package or session check with something expected) and clean ones (nothing expected).
"""

import gzip
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TASK = os.path.dirname(HERE)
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
    counts, graded, clean = {}, 0, 0
    for u in units:
        golds = u["gold"] if u["shape"] == "session" else [u["gold"]]
        for g in golds:
            counts[u["family"]] = counts.get(u["family"], 0) + len(g)
            if g:
                graded += 1
            else:
                clean += 1
    for u in units:
        u.pop("edits", None)
    os.makedirs(os.path.join(TASK, "tests", "private"), exist_ok=True)
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as z:
        for u in units:
            z.write((json.dumps(u, sort_keys=True) + "\n").encode())
    with open(os.path.join(TASK, "tests", "private", "units.jsonl.gz"), "wb") as f:
        f.write(buf.getvalue())
    with open(os.path.join(TASK, "tests", "verifier", "expected.json"), "w") as f:
        json.dump(
            {
                "gold": counts,
                "units": len(units),
                "graded_units": graded,
                "clean": clean,
            },
            f,
            indent=1,
            sort_keys=True,
        )
        f.write("\n")
    print(json.dumps({"units": len(units), "graded_units": graded, "clean": clean}))


if __name__ == "__main__":
    main()
