"""The reward a submission would get by storing KiCad's output for every input the agent can
see (the demos, usage errors and --help) and failing everything else: the per-family share of
checks on visible inputs, averaged like the reward. Run on tests.jsonl or on a dataset part.

    python3 visible_share.py tests.jsonl
    python3 visible_share.py dataset.tar.000         (reads dataset/tests.jsonl from the archive)
"""

from __future__ import annotations

import collections
import json
import sys
import tarfile


def lines(path):
    if path.endswith(".jsonl"):
        with open(path) as f:
            yield from f
        return
    with tarfile.open(path, "r|*") as t:
        for m in t:
            if m.name == "dataset/tests.jsonl":
                yield from (l.decode() for l in t.extractfile(m))
                return
    raise SystemExit(
        "dataset/tests.jsonl not found (it is in the last part of a split archive)"
    )


def main():
    fam = collections.defaultdict(lambda: [0, 0])
    for l in lines(sys.argv[1]):
        t = json.loads(l)
        fam[t["family"]][1] += len(t["checks"])
        if not t["hidden"]:
            fam[t["family"]][0] += len(t["checks"])
    for f, (v, n) in sorted(fam.items()):
        print(f"{f:12s} {v:6d} of {n:6d} checks on visible inputs ({v / n:.0%})")
    print(
        f"reward from storing visible outputs: {sum(v / n for v, n in fam.values()) / len(fam):.3f}"
    )


if __name__ == "__main__":
    main()
