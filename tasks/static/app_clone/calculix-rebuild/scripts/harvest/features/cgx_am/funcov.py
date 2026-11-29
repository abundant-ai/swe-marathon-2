#!/usr/bin/env python3
"""funcov.py base_trace.json mine.json [files...]: per-function uncovered lines after merging."""
import json, sys
def load(p):
    d = {}
    for f in json.load(open(p))['files']:
        L = d.setdefault(f['file'], {'lines': {}, 'fn': {}})
        for l in f['lines']:
            L['lines'][l['line_number']] = L['lines'].get(l['line_number'], 0) + l['count']
        for fn in f.get('functions', []):
            L['fn'][fn['name']] = fn['lineno']
    return d
a, b = load(sys.argv[1]), load(sys.argv[2])
for t in sys.argv[3:]:
    lines = dict(a.get(t, {}).get('lines', {}))
    for k, v in b.get(t, {}).get('lines', {}).items(): lines[k] = lines.get(k, 0) + v
    fns = sorted({**a.get(t, {}).get('fn', {}), **b.get(t, {}).get('fn', {})}.items(), key=lambda x: x[1])
    print('==', t)
    for i, (n, s) in enumerate(fns):
        e = fns[i + 1][1] if i + 1 < len(fns) else 10**9
        tot = [k for k in lines if s <= k < e]; cov = [k for k in tot if lines[k] > 0]
        if len(tot) - len(cov) > 30: print(f"  {n[:36]:36s} {s:6d} {len(cov)}/{len(tot)}")
