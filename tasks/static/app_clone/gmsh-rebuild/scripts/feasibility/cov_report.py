#!/usr/bin/env python3
"""Line coverage per top-level directory from a gcovr --json-summary file.

  cov_report.py cov.json            (paths relative to the Gmsh source root)
"""
import json, sys
from collections import defaultdict

d = json.load(open(sys.argv[1]))
agg = defaultdict(lambda: [0, 0])
for f in d["files"]:
    p = f["filename"]
    parts = p.split("/")
    key = "/".join(parts[:2]) if parts[0] in ("src", "contrib", "api") else parts[0]
    agg[key][0] += f["line_covered"]; agg[key][1] += f["line_total"]
    top = parts[0]
    agg["TOTAL " + top][0] += f["line_covered"]; agg["TOTAL " + top][1] += f["line_total"]
for k in sorted(agg, key=lambda k: (k.startswith("TOTAL"), k)):
    c, t = agg[k]
    print(f"{k:34s} {c:8d}/{t:<8d} {100.0 * c / max(t, 1):5.1f} %")
print(f"{'ALL':34s} {d['line_covered']:8d}/{d['line_total']:<8d} {d['line_percent']:5.1f} %")
