#!/usr/bin/env python3
"""uncov.py BASE_TRACE MINE_TRACE file...: line ranges still uncovered after merging."""
import json, sys
def load(p):
    d = {}
    for f in json.load(open(p))["files"]:
        d.setdefault(f["file"], {})
        for l in f["lines"]:
            d[f["file"]][l["line_number"]] = d[f["file"]].get(l["line_number"], 0) + l["count"]
    return d
a, b = load(sys.argv[1]), load(sys.argv[2])
for fn in sys.argv[3:]:
    L = dict(a.get(fn, {}))
    for k, v in b.get(fn, {}).items():
        L[k] = L.get(k, 0) + v
    unc = sorted(k for k, v in L.items() if v == 0)
    r = []
    for n in unc:
        if r and n <= r[-1][1] + 3: r[-1][1] = n
        else: r.append([n, n])
    print(fn, " ".join(f"{x}-{y}" if x != y else str(x) for x, y in r))
