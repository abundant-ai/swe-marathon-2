"""Second selection pass over a recorded dataset's tests.jsonl, after the per-check filter in
record.py (both KiCad replays pass, the do-nothing program fails, not answerable from the
unedited input). A test is one recorded run and passes only if all its checks pass, so a test is
weak if a program that knows only the usual result of each command could pass it. Removed:

- stub-passable tests: runs that succeed (exit 0) where every check is one a stub could pass
  without reading the input: stdout, stderr and each file's content equal to the most common
  value for that command and set of options, when that value comes from at least 3 different
  projects, and the list of files written. Failing runs (load errors, usage errors) give the
  same message for any input by nature; they are only thinned out as duplicates.
- duplicates: tests of a family with the same expected result (every check's expected value,
  paths normalised) as another; at most KEEP_PER_RESULT are kept, hidden inputs first. These
  are, for instance, the many truncated files that all give "Failed to load schematic", or
  position files that hold only the header.

    python3 select_tests.py DATASET [--tests TESTS_DIR] [--dry-run]
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import sys
from pathlib import Path

KEEP_PER_RESULT = 3
MIN_USUAL = 3


def shape(argv: list[str]) -> tuple:
    """The command and its option names, without option values or input files."""
    return tuple(a for a in argv if a.startswith("-") or not ("." in a or "/" in a))


def expected(r: dict, check: str, normalise) -> object:
    if check == "exit":
        return r["exit"]
    if check in ("stdout", "stderr"):
        return normalise(r[check], r["root"], r["home"])
    if check == "files":
        return sorted(r["output"]), sorted(r["removed"])
    rel = check[5:]
    return r["rendered"][rel] if rel in r["rendered"] else r["output"][rel]


def select(dataset: str, normalise) -> tuple[list[dict], collections.Counter]:
    tests = [
        json.loads(l) for l in Path(dataset, "tests.jsonl").read_text().splitlines()
    ]
    recs = {
        t["record"]: json.loads(Path(dataset, t["record"]).read_text()) for t in tests
    }
    exp = {
        t["record"]: {c: expected(recs[t["record"]], c, normalise) for c in t["checks"]}
        for t in tests
    }
    # The usual value of each check per command shape; files by their name without the folder.
    usual: dict[tuple, dict[str, set]] = collections.defaultdict(
        lambda: collections.defaultdict(set)
    )
    key = lambda t, c: (
        shape(recs[t["record"]]["argv"]),
        c if not c.startswith("file ") else "file " + os.path.basename(c[5:]),
    )
    for t in tests:
        for c in t["checks"]:
            usual[key(t, c)][json.dumps(exp[t["record"]][c], sort_keys=True)].add(
                recs[t["record"]]["project"]
            )

    def stub_passes(t):
        if recs[t["record"]]["exit"] != 0:
            return False
        for c in t["checks"]:
            if c == "files":
                continue
            values = usual[key(t, c)]
            v = max(values, key=lambda x: len(values[x]))
            if len(values[v]) < MIN_USUAL or v != json.dumps(
                exp[t["record"]][c], sort_keys=True
            ):
                return False
        return True

    counts = collections.Counter()
    groups: dict[str, list[dict]] = collections.defaultdict(list)
    for t in tests:
        if stub_passes(t):
            counts["dropped: a stub passes it"] += 1
            continue
        sig = json.dumps(
            [t["family"], sorted(exp[t["record"]].items())], sort_keys=True, default=str
        )
        groups[sig].append(t)
    kept = []
    for g in groups.values():
        g.sort(key=lambda t: (not t["hidden"], t["record"]))
        kept += g[:KEEP_PER_RESULT]
        counts["dropped: duplicate result"] += max(0, len(g) - KEEP_PER_RESULT)
    kept.sort(key=lambda t: t["record"])
    counts["kept"] = len(kept)
    return kept, counts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dataset")
    here = os.path.dirname(os.path.abspath(__file__))
    ap.add_argument("--tests", default=os.path.join(here, "..", "..", "tests"))
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    sys.path.insert(0, os.path.abspath(a.tests))
    from verifier.normalise import normalise

    kept, counts = select(a.dataset, normalise)
    if not a.dry_run:
        with open(os.path.join(a.dataset, "tests.jsonl"), "w") as f:
            f.writelines(json.dumps(t) + "\n" for t in kept)
    fam = collections.Counter(t["family"] for t in kept)
    print(
        json.dumps({**counts, "tests_by_family": dict(sorted(fam.items()))}, indent=1)
    )


if __name__ == "__main__":
    main()
