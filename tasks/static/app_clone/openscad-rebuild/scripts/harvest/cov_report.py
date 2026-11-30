#!/usr/bin/env python3
"""cov_report.py DETAIL.json [BASE_DETAIL.json]: in-scope line coverage by area, and the
files that gained most against a baseline. Out of scope: the experimental AI assistant,
HTTP/OctoPrint printing services, platform GL context back-ends we do not run
(EGL, offscreen-old), and build-information output (--info)."""
import collections, json, re, sys
OUT_OF_SCOPE = re.compile(r"(AIClient|AIService|HTTPClient|/gui/ai/|OctoPrint|PrintService|PrintInitDialog|"
                          r"offscreen-old|EGL|LibraryInfo|/python/|ExternalToolInterface|CocoaUtils|"
                          r"/platform/PlatformUtils-(mac|win)|Dock|AutoUpdater|SparkleAutoUpdater)")
def load(p):
    d = json.load(open(p)); r = {}
    for f in d["files"]:
        if OUT_OF_SCOPE.search(f["file"]): continue
        ls = {l["line_number"]: l["count"] > 0 for l in f["lines"] if not l.get("gcovr/noncode")}
        # several entries per line (templates): covered if any is
        agg = collections.defaultdict(bool)
        for l in f["lines"]:
            if not l.get("gcovr/noncode"): agg[l["line_number"]] |= l["count"] > 0
        r[f["file"]] = agg
    return r
def area(fn):
    p = fn.split("/")
    return "gui" if "gui" in p else (p[1] if len(p) > 2 else "(top)")
def union(a, b):
    r = {fn: dict(ls) for fn, ls in a.items()}
    for fn, ls in b.items():
        t = r.setdefault(fn, {})
        for n, c in ls.items(): t[n] = t.get(n, False) or c
    return r
# DETAIL may be "a.json+b.json" (union of two runs)
def load_union(spec):
    parts = spec.split("+"); r = load(parts[0])
    for p in parts[1:]: r = union(r, load(p))
    return r
cur = load_union(sys.argv[1]); base = load_union(sys.argv[2]) if len(sys.argv) > 2 else None
A = collections.defaultdict(lambda: [0, 0])
for fn, ls in cur.items():
    a = area(fn); A[a][0] += sum(ls.values()); A[a][1] += len(ls)
tot = [sum(v[0] for v in A.values()), sum(v[1] for v in A.values())]
ng = [tot[0] - A["gui"][0], tot[1] - A["gui"][1]]
print(f"in scope: {100*tot[0]/tot[1]:.1f}% of {tot[1]} lines; without gui {100*ng[0]/ng[1]:.1f}% of {ng[1]}; gui {100*A['gui'][0]/max(A['gui'][1],1):.1f}% of {A['gui'][1]}")
print("  " + ", ".join(f"{a} {100*c/max(t,1):.0f}%" for a, (c, t) in sorted(A.items(), key=lambda x: -x[1][1])))
if base:
    gain = sorted(((sum(ls.values()) - sum(base.get(fn, {}).values()), fn) for fn, ls in cur.items()), reverse=True)
    print("gained:", ", ".join(f"{fn.split('/')[-1]} +{g}" for g, fn in gain[:25] if g > 0))
