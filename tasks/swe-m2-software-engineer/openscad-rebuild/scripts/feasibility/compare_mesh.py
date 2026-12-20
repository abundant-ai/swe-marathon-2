"""Compares two meshes the way a verifier could: volume, area, bounding box, connected parts and a
sampled symmetric Hausdorff distance relative to the bounding-box diagonal.

    python compare_mesh.py DIR   (pairs NAME.man.stl with NAME.cgal.stl)
"""
import glob, json, os, sys
import numpy as np, trimesh

def stats(m):
    return {"vol": float(m.volume), "area": float(m.area), "bbox": m.bounds.tolist(),
            "parts": len(m.split(only_watertight=False)), "watertight": bool(m.is_watertight)}

def one_way(a, b, n):
    """Largest distance from points on a's surface (samples and vertices) to b's surface."""
    pa, _ = trimesh.sample.sample_surface(a, n, seed=1)
    pa = np.vstack([pa, a.vertices])
    return float(trimesh.proximity.closest_point(b, pa)[1].max())

def hausdorff(a, b, n=5000):
    return max(one_way(a, b, n), one_way(b, a, n))

def compare(fa, fb):
    a, b = trimesh.load(fa, force="mesh"), trimesh.load(fb, force="mesh")
    if a.is_empty or b.is_empty:
        return {"empty": [a.is_empty, b.is_empty]}
    sa, sb = stats(a), stats(b)
    diag = float(np.linalg.norm(a.bounds[1] - a.bounds[0])) or 1.0
    rel = lambda x, y: abs(x - y) / max(abs(x), abs(y), 1e-12)
    return {"dvol": rel(sa["vol"], sb["vol"]), "darea": rel(sa["area"], sb["area"]),
            "dbbox": float(np.abs(np.array(sa["bbox"]) - np.array(sb["bbox"])).max()) / diag,
            "haus": hausdorff(a, b) / diag, "parts": [sa["parts"], sb["parts"]],
            "faces": [len(a.faces), len(b.faces)], "wt": [sa["watertight"], sb["watertight"]]}

if __name__ == "__main__":
    d = sys.argv[1]; out = {}
    for fa in sorted(glob.glob(os.path.join(d, "*.man.stl"))):
        fb = fa.replace(".man.stl", ".cgal.stl")
        if os.path.exists(fb):
            out[os.path.basename(fa)[:-8]] = compare(fa, fb)
    json.dump(out, open(os.path.join(d, "compare.json"), "w"), indent=1)
    rows = [v for v in out.values() if "dvol" in v]
    for key in ["dvol", "darea", "dbbox", "haus"]:
        xs = sorted(r[key] for r in rows)
        print(key, "median %.2e p90 %.2e max %.2e" % (xs[len(xs)//2], xs[int(len(xs)*.9)], xs[-1]))
    print("pairs", len(out), "same faces", sum(r["faces"][0] == r["faces"][1] for r in rows),
          "parts differ", sum(r["parts"][0] != r["parts"][1] for r in rows))
    for k, v in out.items():
        if "dvol" in v and (v["dvol"] > 1e-3 or v["haus"] > 1e-3): print(" ", k, {x: (round(y, 5) if isinstance(y, float) else y) for x, y in v.items()})
