"""Image measures for OpenSCAD renders: foreground mask IoU (background = the colour scheme's
background, taken from the corner pixel) and mean colour difference inside the union.
Prints same-geometry pairs (preview vs render vs thrown-together) against wrong-model pairs.

    python compare_png.py DIR
"""
import glob, os, sys
import numpy as np
from PIL import Image

def load(p): return np.asarray(Image.open(p).convert("RGB")).astype(int)

def measures(a, b):
    bg = a[0, 0]
    ma = np.abs(a - bg).sum(2) > 24; mb = np.abs(b - bg).sum(2) > 24
    u = ma | mb
    iou = (ma & mb).sum() / max(u.sum(), 1)
    col = np.abs(a - b).sum(2)[u].mean() / 765 if u.any() else 0.0
    return iou, col

d = sys.argv[1]
names = sorted(os.path.basename(p)[:-9] for p in glob.glob(os.path.join(d, "*.prev.png")))
def row(label, pairs):
    m = np.array([measures(load(x), load(y)) for x, y in pairs])
    print(f"{label:22} IoU min {m[:,0].min():.3f} p10 {np.percentile(m[:,0],10):.3f} med {np.median(m[:,0]):.3f}"
          f" | colour med {np.median(m[:,1]):.3f} max {m[:,1].max():.3f}")
    return m
P = lambda n, k: os.path.join(d, f"{n}.{k}.png")
row("preview vs render", [(P(n, "prev"), P(n, "rend")) for n in names if os.path.exists(P(n, "rend"))])
row("preview vs thrown", [(P(n, "prev"), P(n, "tt")) for n in names if os.path.exists(P(n, "tt"))])
row("wrong model", [(P(names[i], "prev"), P(names[(i + 1) % len(names)], "prev")) for i in range(len(names))])
