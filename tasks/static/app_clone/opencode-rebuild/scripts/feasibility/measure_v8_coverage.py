#!/usr/bin/env python3
"""Accurately map Node.js NODE_V8_COVERAGE JSON files through Bun's external sourcemap to exact first-party TS line & function coverage.

V8 coverage format:
Within a single script entry, `functions` contains nested ranges (the top-level module spans [0, len)
with count=1, while unexecuted inner functions/branches appear as nested ranges with count=0).
Therefore, at any byte offset within one process's script record, the true execution count is the
count of the INNERMOST (smallest length) range covering that offset across ALL functions in that script.
Across multiple spawned processes, an offset is covered iff its count > 0 in at least one process.
"""

import bisect
import json
import sys
from collections import defaultdict
from pathlib import Path

B64 = {c: i for i, c in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/")}


def decode_vlq_line(line: str):
    if not line:
        return []
    out = []
    for seg in line.split(","):
        if not seg:
            continue
        vals = []
        i = 0
        n = len(seg)
        while i < n:
            result = 0
            shift = 0
            while True:
                digit = B64[seg[i]]
                i += 1
                result |= (digit & 31) << shift
                shift += 5
                if (digit & 32) == 0:
                    break
            neg = result & 1
            val = result >> 1
            vals.append(-val if neg else val)
        out.append(vals)
    return out


def flatten_script_covered_spans(functions):
    """Return list of (start, end) byte intervals where innermost V8 range has count > 0.

    Uses an O(R log R) event sweep with a stack (valid because V8 ranges are strictly nested).
    """
    all_ranges = []
    for fn in functions:
        for r in fn.get("ranges", []):
            s, e, c = r["startOffset"], r["endOffset"], r["count"]
            if e > s:
                all_ranges.append((s, e, c))
    if not all_ranges:
        return []
    # Sort by start asc, length desc (outer before inner), count asc (0 wins if identical bounds)
    all_ranges.sort(key=lambda x: (x[0], -(x[1] - x[0]), x[2]))

    # Sweep line using stack of active nested ranges (top of stack = innermost range)
    # Build atomic intervals using start/end events
    events = []
    for idx, (s, e, c) in enumerate(all_ranges):
        events.append((s, 1, -(e - s), idx, e, c))
        events.append((e, 0, (e - s), idx, e, c))
    events.sort()

    # Maintain active set keyed by range length using a sorted list/heap? Since nesting depth < 30, a tiny list is super fast!
    active = []  # list of (length, idx, count)
    covered = []
    prev_pos = None
    i = 0
    ne = len(events)
    while i < ne:
        pos = events[i][0]
        if prev_pos is not None and pos > prev_pos and active:
            # Innermost range = smallest length (tie-break: smallest count so count=0 inner beats count>0 outer)
            inner = min(active, key=lambda x: (x[0], x[2]))
            if inner[2] > 0:
                if covered and covered[-1][1] == prev_pos:
                    covered[-1] = (covered[-1][0], pos)
                else:
                    covered.append((prev_pos, pos))
        # Process all events at `pos`
        while i < ne and events[i][0] == pos:
            _, kind, _, idx, e, c = events[i]
            s0, e0, c0 = all_ranges[idx]
            item = (e0 - s0, idx, c0)
            if kind == 1:
                active.append(item)
            else:
                try:
                    active.remove(item)
                except ValueError:
                    pass
            i += 1
        prev_pos = pos
    return covered


def main():
    cov_dir = Path(sys.argv[1])
    bundle_path = Path(sys.argv[2]).resolve()
    map_path = Path(str(bundle_path) + ".map")

    bundle_text = bundle_path.read_text(encoding="utf-8")
    bundle_u16_len = len(bundle_text.encode("utf-16-le")) // 2
    line_starts = [0]
    pos = 0
    for ln in bundle_text.splitlines(keepends=True):
        pos += len(ln.encode("utf-16-le")) // 2
        line_starts.append(pos)

    bundle_url = bundle_path.as_uri()
    covered_spans = []
    fn_hit = {}  # (start, end) -> bool (non-empty named/anonymous functions)
    total_files = 0
    for jf in sorted(cov_dir.glob("coverage-*.json")):
        total_files += 1
        data = json.loads(jf.read_text())
        for script in data.get("result", []):
            url = script.get("url", "")
            if url != bundle_url and not url.endswith("/" + bundle_path.name):
                continue
            fns = script.get("functions", [])
            covered_spans.extend(flatten_script_covered_spans(fns))
            for fn in fns:
                ranges = fn.get("ranges", [])
                if not ranges:
                    continue
                r0 = ranges[0]
                key = (r0["startOffset"], r0["endOffset"])
                if key[0] == 0 and key[1] >= bundle_u16_len - 10:
                    continue  # skip module wrapper
                fn_hit[key] = fn_hit.get(key, False) or (r0["count"] > 0)

    covered_spans.sort()
    merged = []
    for a, b in covered_spans:
        if merged and a <= merged[-1][1]:
            if b > merged[-1][1]:
                merged[-1] = (merged[-1][0], b)
        else:
            merged.append((a, b))
    starts = [x[0] for x in merged]

    def is_covered(offset: int) -> bool:
        idx = bisect.bisect_right(starts, offset) - 1
        return idx >= 0 and merged[idx][0] <= offset < merged[idx][1]

    smap = json.loads(map_path.read_text())
    sources = smap["sources"]
    src_idx = 0
    orig_line = 0
    orig_col = 0
    name_idx = 0

    pkg_mapped = defaultdict(set)
    pkg_hit = defaultdict(set)
    file_mapped = defaultdict(set)
    file_hit = defaultdict(set)

    # Track per-offset first-party mapping for function coverage too
    # Fast map: map each generated line segment
    bundle_dir = bundle_path.parent
    for gen_line_idx, line in enumerate(smap["mappings"].split(";")):
        if gen_line_idx >= len(line_starts) - 1:
            break
        gen_col = 0
        base_off = line_starts[gen_line_idx]
        for vals in decode_vlq_line(line):
            gen_col += vals[0]
            if len(vals) >= 4:
                src_idx += vals[1]
                orig_line += vals[2]
                orig_col += vals[3]
                if len(vals) >= 5:
                    name_idx += vals[4]
                src = sources[src_idx]
                if "node_modules" in src:
                    continue
                norm = src.replace("\\", "/")
                if "/packages/" in norm:
                    rel = norm.split("/packages/", 1)[1]
                elif norm.startswith("../"):
                    resolved = (bundle_dir / norm).resolve().as_posix()
                    if "/packages/" not in resolved or "node_modules" in resolved:
                        continue
                    rel = resolved.split("/packages/", 1)[1]
                else:
                    continue
                if "/src/" not in rel:
                    continue
                pkg = rel.split("/", 1)[0]
                key = (rel, orig_line)
                pkg_mapped[pkg].add(key)
                file_mapped[rel].add(orig_line)
                if is_covered(base_off + gen_col):
                    pkg_hit[pkg].add(key)
                    file_hit[rel].add(orig_line)

    # Separate module-eval vs executable body? Note: top-level declarations run at import time;
    # function coverage below gives the strictest non-module-init signal too!
    tot_fn = len(fn_hit)
    hit_fn = sum(1 for v in fn_hit.values() if v)
    print(f"V8 coverage files merged: {total_files} | covered byte spans: {len(merged)}")
    print(f"All-bundle V8 functions hit (incl. deps): {hit_fn}/{tot_fn} ({100.0*hit_fn/tot_fn if tot_fn else 0:.1f}%)")
    print(f"{'PACKAGE':20s} {'HIT_LINES':>10s} {'MAPPED_LINES':>13s} {'COVERAGE':>10s} {'FILES_HIT':>12s}")
    tot_h = tot_m = 0
    for pkg in sorted(pkg_mapped, key=lambda k: -len(pkg_mapped[k])):
        h = len(pkg_hit[pkg])
        m = len(pkg_mapped[pkg])
        tot_h += h
        tot_m += m
        pct = 100.0 * h / m if m else 0.0
        pf = [f for f in file_mapped if f.startswith(pkg + "/")]
        pfh = sum(1 for f in pf if file_hit[f])
        print(f"{pkg:20s} {h:10d} {m:13d} {pct:9.1f}% {pfh:5d}/{len(pf):<6d}")
    tot_pct = 100.0 * tot_h / tot_m if tot_m else 0.0
    print(f"{'TOTAL FIRST-PARTY':20s} {tot_h:10d} {tot_m:13d} {tot_pct:9.1f}% {sum(1 for f in file_mapped if file_hit[f]):5d}/{len(file_mapped):<6d}")
    if "--details" in sys.argv:
        print("\nTop 35 files by uncovered lines:")
        rows = []
        for f, mset in file_mapped.items():
            h = len(file_hit[f])
            m = len(mset)
            rows.append((m - h, h, m, f))
        rows.sort(reverse=True)
        for uncov, h, m, f in rows[:35]:
            pct = 100.0 * h / m if m else 0.0
            print(f"  {uncov:5d} uncov  ({h:5d}/{m:<5d} = {pct:5.1f}%)  {f}")


if __name__ == "__main__":
    main()
