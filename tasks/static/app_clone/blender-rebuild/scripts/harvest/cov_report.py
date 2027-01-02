#!/usr/bin/env python3
"""Summarize gcovr --json-summary coverage by Blender subsystem and report biggest uncovered areas."""
from __future__ import annotations

import json
import sys
from collections import defaultdict


def main() -> None:
    if len(sys.argv) < 2:
        raise SystemExit(f"usage: {sys.argv[0]} <cov-summary.json> [--gaps]")
    with open(sys.argv[1], encoding="utf-8") as fh:
        d = json.load(fh)
    show_gaps = "--gaps" in sys.argv[2:]

    agg = defaultdict(lambda: [0, 0])
    files_uncov = []
    for f in d.get("files", []):
        p = f["filename"].lstrip("./")
        parts = p.split("/")
        if parts[0] == "source" and len(parts) >= 3 and parts[1] == "blender":
            key = f"source/blender/{parts[2]}"
            top = "source/blender"
        elif parts[0] == "source" and len(parts) >= 2:
            key = f"source/{parts[1]}"
            top = "source"
        elif parts[0] == "intern" and len(parts) >= 2:
            key = f"intern/{parts[1]}"
            top = "intern"
        else:
            key = parts[0]
            top = parts[0]
        cov = f["line_covered"]
        tot = f["line_total"]
        agg[key][0] += cov
        agg[key][1] += tot
        agg["TOTAL " + top][0] += cov
        agg["TOTAL " + top][1] += tot
        if tot >= 200 and cov < tot:
            files_uncov.append((tot - cov, cov, tot, p))

    for k in sorted(agg, key=lambda s: (s.startswith("TOTAL "), s)):
        c, t = agg[k]
        print(f"{k:36s} {c:8d}/{t:<8d} {100.0 * c / max(t, 1):5.1f} %")
    print(f"{'ALL':36s} {d['line_covered']:8d}/{d['line_total']:<8d} {d['line_percent']:5.1f} %")

    if show_gaps:
        print("\nTop 40 files by uncovered executable lines (source/blender + intern):")
        for missed, cov, tot, p in sorted(files_uncov, reverse=True)[:40]:
            print(f"  {missed:6d} missed  ({cov:5d}/{tot:<5d} {100.0*cov/tot:4.1f}%)  {p}")


if __name__ == "__main__":
    main()
