#!/usr/bin/env python3
"""Compare one output of a submission with the gold's, by format.

compare(name, gold_bytes, cand_bytes) -> (ok: bool, detail: str)

  text formats (echo, ast, csg, term, param, json, deps, scad, pov, stdout text):
      exact, after normalisation (record.normalise: paths, summary timings)
  summary JSON: same keys and values; numbers within 1e-6 relative
  3D meshes (stl, off, obj, wrl, amf, 3mf): same number of parts' volume, area and bounding
      box within 1e-4 of the bounding-box diagonal, symmetric point-to-surface distance
      below 1e-3 of the diagonal; empty meshes must both be empty
  dxf: polygons (ezdxf -> shapely), symmetric difference area below 1e-4 of the gold area
  svg, pdf: rasterised (rsvg-convert, pdftoppm) at a fixed size; foreground IoU >= 0.99
  png: same size; foreground IoU >= 0.97 and mean colour difference <= 0.06 over the union
Thresholds: the gold against itself and against its CGAL backend passes, other models fail.
"""
import io
import json
import os
import subprocess
import tempfile
import zipfile

TEXT = {"echo", "ast", "csg", "term", "param", "deps", "scad", "pov", "txt"}
MESH = {"stl", "off", "obj", "wrl", "amf", "3mf", "pov", "asciistl", "binstl"}
# summary JSON: counts that depend on the triangulation, not on the shape
# and the cache section (sizes of an implementation's caches)
KERNEL_KEYS = {"vertices", "facets", "cache"}


def ext_of(name):
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


# ------------------------------------------------------------------ text / json
def cmp_json(a, b, rel=1e-6):
    if isinstance(a, bool) or isinstance(b, bool):  # bool is an int in Python, not in JSON
        return type(a) is type(b) and a == b
    if type(a) is not type(b) and not (isinstance(a, (int, float)) and isinstance(b, (int, float))):
        return False
    if isinstance(a, dict):
        ka, kb = a.keys() - KERNEL_KEYS, b.keys() - KERNEL_KEYS
        return ka == kb and all(cmp_json(a[k], b[k], rel) for k in ka)
    if isinstance(a, list):
        return len(a) == len(b) and all(cmp_json(x, y, rel) for x, y in zip(a, b))
    if isinstance(a, float) or isinstance(b, float):
        return abs(a - b) <= rel * max(1.0, abs(a), abs(b))
    return a == b


# import()/surface() in CSG and AST dumps print the imported file's modification time
TIMESTAMP = __import__("re").compile(rb"timestamp = -?\d+")


# TRACE lines report recursion depth and frame counts, which depend on the stack size
TRACE_NUM = __import__("re").compile(rb"(?m)^(TRACE:.*)$")
NUMBER = __import__("re").compile(rb"-?\d+\.?\d*(?:[eE][-+]?\d+)?")


def _trace(b):
    return TRACE_NUM.sub(lambda m: NUMBER.sub(b"N", m.group(1)), b)


def numbers_close(g, c, rel=1e-9, abs_=1e-12):
    """Same text once every number is replaced, and the numbers within tolerance."""
    if NUMBER.sub(b"#", g) != NUMBER.sub(b"#", c):
        return False
    for x, y in zip(NUMBER.findall(g), NUMBER.findall(c)):
        fx, fy = float(x), float(y)
        if abs(fx - fy) > max(abs_, rel * max(abs(fx), abs(fy))):
            return False
    return True


def cmp_text(g, c):
    g, c = TIMESTAMP.sub(b"timestamp = T", g), TIMESTAMP.sub(b"timestamp = T", c)
    g, c = _trace(g), _trace(c)
    if g == c:
        return True, "identical"
    if numbers_close(g, c):
        return True, "numbers within tolerance"
    try:
        jg, jc = json.loads(g), json.loads(c)
        return (cmp_json(jg, jc, 1e-4), "json")
    except (ValueError, UnicodeDecodeError):
        pass
    gl, cl = g.decode("utf-8", "replace").splitlines(), c.decode("utf-8", "replace").splitlines()
    for i, (x, y) in enumerate(zip(gl, cl)):
        if x != y:
            return False, f"line {i + 1}: {x[:80]!r} != {y[:80]!r}"
    return False, f"{len(gl)} lines != {len(cl)} lines"


# ------------------------------------------------------------------ meshes
def load_mesh(b, ext):
    import trimesh
    if ext in ("asciistl", "binstl"):
        ext = "stl"
    if ext == "pov":
        return load_pov(b)
    if ext == "3mf":
        # 3MF: read every mesh in the package (lib3mf-independent)
        return trimesh.load(io.BytesIO(b), file_type="3mf", force="mesh")
    if ext == "wrl":
        return load_wrl(b)
    if ext == "amf":
        return load_amf(b)
    return trimesh.load(io.BytesIO(b), file_type=ext, force="mesh", process=False)


def load_wrl(b):
    import re
    import numpy as np
    import trimesh
    t = b.decode("utf-8", "replace")
    meshes = []
    for m in re.finditer(r"point\s*\[([^\]]*)\].*?coordIndex\s*\[([^\]]*)\]", t, re.S):
        pts = np.array([float(x) for x in re.split(r"[\s,]+", m.group(1).strip()) if x]).reshape(-1, 3)
        idx = [int(x) for x in re.split(r"[\s,]+", m.group(2).strip()) if x]
        faces, cur = [], []
        for i in idx:
            if i == -1:
                faces += [[cur[0], cur[k], cur[k + 1]] for k in range(1, len(cur) - 1)]
                cur = []
            else:
                cur.append(i)
        meshes.append(trimesh.Trimesh(pts, faces, process=False))
    return trimesh.util.concatenate(meshes) if meshes else trimesh.Trimesh()


def load_pov(b):
    import re
    import numpy as np
    import trimesh
    t = b.decode("utf-8", "replace")
    pts, faces = [], []
    for m in re.finditer(r"polygon\s*\{\s*(\d+)\s*,(.*?)texture", t, re.S):
        vs = [tuple(float(x) for x in v.split(",")) for v in re.findall(r"<([^>]*)>", m.group(2))]
        if vs and vs[0] == vs[-1]:
            vs = vs[:-1]
        base = len(pts)
        pts += vs
        faces += [[base, base + k, base + k + 1] for k in range(1, len(vs) - 1)]
    return trimesh.Trimesh(np.array(pts).reshape(-1, 3), faces, process=False)


def pov_scene(g, c):
    """Everything in a POV file except the mesh polygons (camera, lights, materials, colours),
    with numbers compared to 1e-6 relative."""
    import re
    def toks(b):
        t = re.sub(r"polygon\s*\{.*?\n\}\n", "", b.decode("utf-8", "replace"), flags=re.S)
        t = "\n".join(l for l in t.splitlines() if not l.startswith("//"))
        return re.findall(r"-?\d+\.?\d*(?:e-?\d+)?|[A-Za-z_]+|[^\s\w]", t)
    a, b = toks(g), toks(c)
    if len(a) != len(b):
        return False, f"pov scene: {len(a)} tokens != {len(b)}"
    for x, y in zip(a, b):
        if x == y:
            continue
        try:
            fx, fy = float(x), float(y)
            if abs(fx - fy) <= 1e-6 * max(1.0, abs(fx)):
                continue
        except ValueError:
            pass
        return False, f"pov scene: {x!r} != {y!r}"
    return True, "scene"


def colours_3mf(b):
    """(unit, sorted colours, metadata) of a 3MF package; ignores generated time stamps."""
    import re
    z = zipfile.ZipFile(io.BytesIO(b))
    model = next(n for n in z.namelist() if n.lower().endswith(".model"))
    x = z.read(model).decode("utf-8", "replace")
    unit = (re.search(r'unit="([^"]+)"', x) or [None, "millimeter"])[1]
    cols = sorted(c.upper() for c in re.findall(r'(?:displaycolor|color)="(#[0-9A-Fa-f]+)"', x))
    meta = sorted((n, v) for n, v in re.findall(r'<metadata name="([^"]+)"[^>]*>([^<]*)</metadata>', x)
                  if n.lower() not in ("creationdate", "modificationdate"))
    return unit, cols, meta


def colours_off(b):
    """Share of the surface area per face colour of a COFF/OFF with colours ({} when plain).
    Area, not face counts, so a different triangulation of the same coloured surface matches."""
    import numpy as np
    lines = [l.split("#")[0].split() for l in b.decode("utf-8", "replace").splitlines()]
    lines = [l for l in lines if l]
    if not lines or not lines[0][0].endswith("OFF"):
        return {}
    head = lines[0][1:] or lines[1]
    off = 1 if lines[0][1:] else 2
    nv, nf = int(head[0]), int(head[1])
    verts = np.array([[float(x) for x in l[:3]] for l in lines[off: off + nv]] or [[0, 0, 0]])
    area = {}
    for l in lines[off + nv: off + nv + nf]:
        n = int(l[0])
        if len(l) > n + 1:
            col = tuple(round(float(v), 3) for v in l[n + 1:])
            p = verts[[int(i) for i in l[1:n + 1]]]
            a = 0.5 * np.linalg.norm(sum(np.cross(p[0] - p[k], p[0] - p[k + 1]) for k in range(1, n - 1)))
            area[col] = area.get(col, 0.0) + float(a)
    total = sum(area.values()) or 1.0
    return {k: v / total for k, v in area.items()}


def colours_match(cg, cc, tol=1e-3):
    if set(cg) != set(cc):
        return False
    return all(abs(cg[k] - cc[k]) <= tol for k in cg)


def load_amf(b):
    import xml.etree.ElementTree as ET
    import numpy as np
    import trimesh
    root = ET.fromstring(b)
    meshes = []
    for mesh in root.iter("mesh"):
        pts = np.array([[float(c.find(k).text) for k in ("x", "y", "z")] for c in mesh.iter("coordinates")])
        faces = [[int(t.find(k).text) for k in ("v1", "v2", "v3")] for t in mesh.iter("triangle")]
        meshes.append(trimesh.Trimesh(pts, faces, process=False))
    return trimesh.util.concatenate(meshes) if meshes else trimesh.Trimesh()


def stl_kind(b):
    """'ascii' or 'binary' STL (a binary STL is 84 + 50 * n bytes with n in its header)."""
    if len(b) >= 84 and len(b) == 84 + 50 * int.from_bytes(b[80:84], "little"):
        return "binary"
    return "ascii" if b.lstrip()[:5].lower() == b"solid" else "unknown"


def cmp_mesh(g, c, ext):
    import numpy as np
    import trimesh
    if ext in ("stl", "asciistl", "binstl") and stl_kind(g) != stl_kind(c):
        return False, f"{stl_kind(c)} STL, the gold wrote {stl_kind(g)}"
    try:
        mg = load_mesh(g, ext)
    except Exception as e:  # noqa: BLE001
        return (g == c), f"gold unreadable ({e}); bytes compared"
    try:
        mc = load_mesh(c, ext)
    except Exception as e:  # noqa: BLE001
        return False, f"unreadable: {e}"
    try:
        if ext == "pov":
            ok, det = pov_scene(g, c)
            if not ok:
                return False, det
        if ext == "3mf":
            cg, cc = colours_3mf(g), colours_3mf(c)
            if cg != cc:
                return False, f"3mf unit/colours/metadata {cg} != {cc}"[:300]
        if ext == "off" and not colours_match(colours_off(g), colours_off(c)):
            return False, "face colours differ (area per colour)"
    except Exception as e:  # noqa: BLE001
        return False, f"unreadable colours: {e}"
    if len(mg.faces) == 0 or len(mc.faces) == 0:
        return (len(mg.faces) == 0) == (len(mc.faces) == 0), "empty"
    diag = float(np.linalg.norm(mg.bounds[1] - mg.bounds[0])) or 1.0
    if np.abs(mg.bounds - mc.bounds).max() > 1e-4 * diag:
        return False, f"bounds {mg.bounds.tolist()} != {mc.bounds.tolist()}"
    if abs(mg.area - mc.area) > 1e-4 * max(mg.area, 1e-9):
        return False, f"area {mg.area:.6g} != {mc.area:.6g}"
    vg, vc = abs(mg.volume), abs(mc.volume)
    if abs(vg - vc) > 1e-4 * max(vg, 1e-9) + 1e-9 * diag ** 3:
        return False, f"volume {vg:.6g} != {vc:.6g}"

    def one_way(a, b):
        pts = np.vstack([a.vertices, trimesh.sample.sample_surface(a, 3000, seed=1)[0]])
        _, d, _ = trimesh.proximity.closest_point(b, pts)
        return float(d.max())
    h = max(one_way(mg, mc), one_way(mc, mg)) / diag
    return h <= 1e-3, f"hausdorff {h:.2e}"


# ------------------------------------------------------------------ 2D
def dxf_polys(b):
    import ezdxf
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    with tempfile.NamedTemporaryFile(suffix=".dxf") as f:
        f.write(b)
        f.flush()
        doc = ezdxf.readfile(f.name)
    rings = []
    for e in doc.modelspace():
        if e.dxftype() == "LWPOLYLINE":
            pts = [(p[0], p[1]) for p in e.get_points()]
        elif e.dxftype() == "POLYLINE":
            pts = [(v.dxf.location[0], v.dxf.location[1]) for v in e.vertices]
        else:
            continue
        if len(pts) >= 3:
            rings.append(Polygon(pts).buffer(0))
    # even-odd: symmetric difference of all rings
    acc = None
    for r in rings:
        acc = r if acc is None else acc.symmetric_difference(r)
    return acc if acc is not None else unary_union([])


def cmp_dxf(g, c):
    try:
        pg = dxf_polys(g)
    except Exception as e:  # noqa: BLE001
        return g == c, f"gold unreadable ({e})"
    try:
        pc = dxf_polys(c)
    except Exception as e:  # noqa: BLE001
        return False, f"unreadable: {e}"
    if pg.is_empty or pc.is_empty:
        return pg.is_empty == pc.is_empty, "empty"
    d = pg.symmetric_difference(pc).area
    return d <= 1e-4 * pg.area, f"symdiff {d:.3g} of {pg.area:.3g}"


def raster(b, ext, w=600):
    from PIL import Image
    with tempfile.TemporaryDirectory() as td:
        src = os.path.join(td, "in." + ext)
        open(src, "wb").write(b)
        if ext == "svg":
            subprocess.run(["rsvg-convert", "-w", str(w), "-b", "#808080", "-o", f"{td}/o.png", src],
                           check=True, capture_output=True, timeout=60)
            p = f"{td}/o.png"
        else:
            subprocess.run(["pdftoppm", "-png", "-r", "50", "-singlefile", src, f"{td}/o"],
                           check=True, capture_output=True, timeout=60)
            p = f"{td}/o.png"
        return Image.open(p).convert("RGB").copy()


def fg_mask(img, thr=24):
    import numpy as np
    a = np.asarray(img).astype(int)
    bg = a[0, 0]
    return np.abs(a - bg).sum(axis=2) > thr, a


def cmp_image(ig, ic, iou_min, col_max):
    import numpy as np
    if ig.size != ic.size:
        return False, f"size {ig.size} != {ic.size}"
    mg, ag = fg_mask(ig)
    mc, ac = fg_mask(ic)
    # the background (colour scheme) counts too, also when nothing is drawn
    bg = np.abs(ag[0, 0] - ac[0, 0]).max() / 255.0
    if bg > col_max:
        return False, f"background {ag[0, 0].tolist()} != {ac[0, 0].tolist()}"
    union = mg | mc
    if not union.any():
        return True, "both empty"
    iou = (mg & mc).sum() / union.sum()
    col = np.abs(ag - ac)[union].mean() / 255.0
    return (iou >= iou_min and col <= col_max), f"iou {iou:.4f} colour {col:.3f}"


def cmp_raster(g, c, ext):
    try:
        ig = raster(g, ext)
    except Exception as e:  # noqa: BLE001
        return g == c, f"gold unreadable ({e})"
    try:
        ic = raster(c, ext)
    except Exception as e:  # noqa: BLE001
        return False, f"unreadable: {e}"
    return cmp_image(ig, ic, 0.99, 0.05)


def cmp_png(g, c):
    from PIL import Image
    try:
        ic = Image.open(io.BytesIO(c)).convert("RGB")
    except Exception as e:  # noqa: BLE001
        return False, f"unreadable: {e}"
    ig = Image.open(io.BytesIO(g)).convert("RGB")
    return cmp_image(ig, ic, 0.97, 0.06)


# ------------------------------------------------------------------ dispatch
def compare(name, g, c):
    if c is None:
        return False, "missing"
    if g == c:
        return True, "identical bytes"
    return _guarded(_compare, name, g, c)


# A comparison that runs longer than this (pathological geometry) counts as a mismatch.
COMPARE_TIMEOUT = 120


def _guarded(fn, *a):
    """Run fn in a forked child with a time limit; return its (ok, detail)."""
    import pickle
    r, w = os.pipe()
    pid = os.fork()
    if pid == 0:
        os.close(r)
        try:
            out = fn(*a)
            out = (bool(out[0]), str(out[1]))
        except Exception as e:  # noqa: BLE001
            out = (False, f"comparison error: {e}"[:300])
        os.write(w, pickle.dumps(out))
        os._exit(0)
    os.close(w)
    import select
    import signal
    import time
    buf, deadline = b"", time.time() + COMPARE_TIMEOUT
    while True:
        left = deadline - time.time()
        if left <= 0 or not select.select([r], [], [], left)[0]:
            os.kill(pid, signal.SIGKILL)
            os.waitpid(pid, 0)
            os.close(r)
            return False, f"comparison timed out after {COMPARE_TIMEOUT}s"
        chunk = os.read(r, 65536)
        if not chunk:
            break
        buf += chunk
    os.close(r)
    os.waitpid(pid, 0)
    try:
        return pickle.loads(buf)
    except Exception:  # noqa: BLE001
        return False, "comparison crashed"


def _compare(name, g, c):
    ext = ext_of(name)
    if name == "stdout":
        # stdout without --export-format: sniff the format
        if g[:8] == b"\x89PNG\r\n\x1a\n":
            return cmp_png(g, c)
        if g[:2] == b"PK":
            return cmp_mesh(g, c, "3mf")
        if g[:5] == b"%PDF-":
            return cmp_raster(g, c, "pdf")
        if g.lstrip()[:5] in (b"<?xml", b"<svg ") and b"<svg" in g[:4096]:
            return cmp_raster(g, c, "svg")
        if g[:5] == b"solid" or (len(g) > 84 and b"\0" in g[:84]):
            return cmp_mesh(g, c, "stl")
        return cmp_text(g, c)
    # stdout with --export-format arrives as "stdout.<format>" and is compared as that format
    if ext in MESH:
        return cmp_mesh(g, c, ext)
    if ext == "dxf":
        return cmp_dxf(g, c)
    if ext in ("svg", "pdf"):
        return cmp_raster(g, c, ext)
    if ext == "png":
        return cmp_png(g, c)
    return cmp_text(g, c)


if __name__ == "__main__":
    import sys
    a, b = sys.argv[1], sys.argv[2]
    print(compare(os.path.basename(a), open(a, "rb").read(), open(b, "rb").read()))
