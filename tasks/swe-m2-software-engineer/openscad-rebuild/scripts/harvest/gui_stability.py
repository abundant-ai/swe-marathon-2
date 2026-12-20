#!/usr/bin/env python3
"""gui_stability.py RUN1 RUN2: compare two plays of the GUI sessions: written files and the
settings file (temporary paths normalised) and screenshots (share of differing pixels)."""
import hashlib, os, re, sys
from PIL import Image, ImageChops
TMP = re.compile(rb"/tmp/gui-[A-Za-z0-9_]+")
def files(d):
    r = {}
    for base in ("files",):
        for dd, _, fs in os.walk(os.path.join(d, base)):
            for f in fs:
                p = os.path.join(dd, f)
                r[os.path.relpath(p, d)] = hashlib.sha1(TMP.sub(b"{ROOT}", open(p, "rb").read())).hexdigest()
    c = os.path.join(d, "OpenSCAD.conf")
    if os.path.exists(c):
        r["OpenSCAD.conf"] = hashlib.sha1(TMP.sub(b"{ROOT}", open(c, "rb").read())).hexdigest()
    return r
a, b = sys.argv[1], sys.argv[2]
for s in sorted(os.listdir(a)):
    if not os.path.isdir(os.path.join(a, s)): continue
    fa, fb = files(os.path.join(a, s)), files(os.path.join(b, s))
    diff_files = sorted(k for k in set(fa) | set(fb) if fa.get(k) != fb.get(k))
    sa = sorted(os.listdir(os.path.join(a, s, "shots"))); sb = sorted(os.listdir(os.path.join(b, s, "shots")))
    worst = []
    for f in sorted(set(sa) & set(sb)):
        if "quit-question" in f: continue
        ia = Image.open(os.path.join(a, s, "shots", f)).convert("RGB"); ib = Image.open(os.path.join(b, s, "shots", f)).convert("RGB")
        d = ImageChops.difference(ia, ib).convert("L").point(lambda v: 255 if v > 24 else 0)
        frac = sum(d.histogram()[255:]) / (d.size[0] * d.size[1])
        if frac > 0.001: worst.append((round(frac, 4), f))
    st = open(os.path.join(a, s, "status")).read().split()[0] + "/" + open(os.path.join(b, s, "status")).read().split()[0]
    print(f"{s:14} {st:8} shots {len(sa)}/{len(sb)} differing>0.1%: {len(worst)} {sorted(worst, reverse=True)[:3]} files differ: {diff_files}")
