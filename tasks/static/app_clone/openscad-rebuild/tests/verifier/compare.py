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
import math
import os
import subprocess
import tempfile
import zipfile

class GraderError(RuntimeError):
    """Failure inside the grader itself (not a candidate mismatch)."""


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
        if not (math.isfinite(a) and math.isfinite(b)):
            return a == b and not math.isnan(a)
        return abs(a - b) <= rel * max(1.0, abs(a), abs(b))
    return a == b


# import()/surface() in CSG and AST dumps print the imported file's modification time
TIMESTAMP = __import__("re").compile(rb"timestamp = -?\d+")


# TRACE lines report skipped recursion frame counts (and recursion-counter arguments when stack
# overflow occurs), which depend on the machine stack size. Normalize only those volatile fields
# and preserve all diagnostic filenames, line numbers, and non-recursion arguments.
TRACE_EXCLUDED_FRAMES = __import__("re").compile(
    rb"(?m)^(TRACE:\s+\*\*\*\s+Excluding\s+)\d+(\s+frames\s+\*\*\*)"
)
TRACE_RECURSION_CALL = __import__("re").compile(
    rb"(?m)^(TRACE:\s+call of '[^(']+\()([^')]*)(\)')"
)
NUMBER = __import__("re").compile(
    rb"(?<![A-Za-z0-9_])-?\d+\.?\d*(?:[eE][-+]?\d+)?(?![A-Za-z0-9_])"
)
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _trace(b):
    b = TRACE_EXCLUDED_FRAMES.sub(rb"\g<1>N\g<2>", b)
    if b"Recursion detected" in b:
        b = TRACE_RECURSION_CALL.sub(
            lambda m: m.group(1) + NUMBER.sub(b"N", m.group(2)) + m.group(3),
            b,
        )
    return b


def numbers_close(g, c, rel=1e-9, abs_=1e-12):
    """Same text outside standalone numbers, same count of numbers, and numbers within tolerance."""
    if NUMBER.split(g) != NUMBER.split(c):
        return False
    ng, nc = NUMBER.findall(g), NUMBER.findall(c)
    if len(ng) != len(nc):
        return False
    for x, y in zip(ng, nc):
        fx, fy = float(x), float(y)
        if not (math.isfinite(fx) and math.isfinite(fy)):
            if fx != fy or math.isnan(fx):
                return False
            continue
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
            if math.isfinite(fx) and math.isfinite(fy) and abs(fx - fy) <= 1e-6 * max(1.0, abs(fx)):
                continue
        except ValueError:
            pass
        return False, f"pov scene: {x!r} != {y!r}"
    return True, "scene"


def _ltag(el):
    return el.tag.split("}", 1)[-1].lower()


def _parse_3mf_transform(s):
    import numpy as np
    if not s:
        return np.eye(4, dtype=float)
    vals = [float(x) for x in s.split()]
    if len(vals) != 12:
        return np.eye(4, dtype=float)
    m = np.eye(4, dtype=float)
    # 3MF stores a 4x3 row-vector affine matrix: m00 m01 m02 m10 m11 m12 m20 m21 m22 m30 m31 m32
    m[0, :3] = vals[0:3]
    m[1, :3] = vals[3:6]
    m[2, :3] = vals[6:9]
    m[3, :3] = vals[9:12]
    return m


def colours_3mf(b):
    """Parsed 3MF (unit, sorted colours, metadata, per-colour area and centroid).

    Uses XML parsing (independent of quote style/attribute order) and resolves material/colour
    bindings to mesh faces so swapped palette assignments are caught.
    """
    import xml.etree.ElementTree as ET
    import numpy as np
    z = zipfile.ZipFile(io.BytesIO(b))
    model = next(n for n in z.namelist() if n.lower().endswith(".model"))
    root = ET.fromstring(z.read(model))
    unit = root.attrib.get("unit", "millimeter")
    meta = sorted(
        (el.attrib.get("name", ""), el.text or "")
        for el in root.iter()
        if _ltag(el) == "metadata" and el.attrib.get("name", "").lower() not in ("creationdate", "modificationdate")
    )
    palettes = {}
    loose_cols = []
    for el in root.iter():
        lt = _ltag(el)
        if lt == "colorgroup":
            entries = [c.attrib["color"].upper() for c in el if _ltag(c) == "color" and "color" in c.attrib]
            if "id" in el.attrib:
                palettes[el.attrib["id"]] = entries
            else:
                loose_cols.extend(entries)
        elif lt == "basematerials":
            entries = [c.attrib["displaycolor"].upper() for c in el if _ltag(c) == "base" and "displaycolor" in c.attrib]
            if "id" in el.attrib:
                palettes[el.attrib["id"]] = entries
            else:
                loose_cols.extend(entries)
    cols = sorted(loose_cols + [c for p in palettes.values() for c in p])

    def lookup(pid, idx):
        if pid is None or pid not in palettes:
            return None
        pal = palettes[pid]
        try:
            i = int(idx)
        except (TypeError, ValueError):
            return None
        return pal[i] if 0 <= i < len(pal) else None

    objects = {}
    for el in root.iter():
        if _ltag(el) != "object" or "id" not in el.attrib:
            continue
        oid = el.attrib["id"]
        opid = el.attrib.get("pid")
        opidx = el.attrib.get("pindex", "0")
        verts = None
        tris = []
        comps = []
        for ch in el:
            clt = _ltag(ch)
            if clt == "mesh":
                vs = []
                for mch in ch:
                    mlt = _ltag(mch)
                    if mlt == "vertices":
                        for v in mch:
                            if _ltag(v) == "vertex":
                                vs.append((float(v.attrib["x"]), float(v.attrib["y"]), float(v.attrib["z"])))
                    elif mlt == "triangles":
                        for t in mch:
                            if _ltag(t) == "triangle":
                                tpid = t.attrib.get("pid", opid)
                                tp1 = t.attrib.get("p1", opidx if tpid == opid else "0")
                                tris.append((int(t.attrib["v1"]), int(t.attrib["v2"]), int(t.attrib["v3"]), lookup(tpid, tp1)))
                verts = np.array(vs, dtype=float) if vs else np.zeros((0, 3), dtype=float)
            elif clt == "components":
                for c in ch:
                    if _ltag(c) == "component" and "objectid" in c.attrib:
                        comps.append((c.attrib["objectid"], _parse_3mf_transform(c.attrib.get("transform"))))
        objects[oid] = (verts, tris, opid, opidx, comps)

    build_items = []
    for el in root.iter():
        if _ltag(el) == "build":
            for it in el:
                if _ltag(it) == "item" and "objectid" in it.attrib:
                    build_items.append((it.attrib["objectid"], _parse_3mf_transform(it.attrib.get("transform"))))
    if not build_items:
        build_items = [(oid, np.eye(4, dtype=float)) for oid in objects]

    area_by_col = {}
    wctr_by_col = {}

    def walk(oid, xform, inherited_col, seen):
        if oid not in objects or oid in seen:
            return
        seen = seen | {oid}
        verts, tris, opid, opidx, comps = objects[oid]
        obj_col = lookup(opid, opidx) or inherited_col
        if verts is not None and len(verts) and tris:
            ones = np.ones((len(verts), 1), dtype=float)
            tv = (np.hstack([verts, ones]) @ xform)[:, :3]
            for v1, v2, v3, tcol in tris:
                col = tcol or obj_col
                if col is None:
                    continue
                p0, p1, p2 = tv[v1], tv[v2], tv[v3]
                a = 0.5 * float(np.linalg.norm(np.cross(p1 - p0, p2 - p0)))
                if a <= 0.0:
                    continue
                area_by_col[col] = area_by_col.get(col, 0.0) + a
                ctr = (p0 + p1 + p2) / 3.0
                wctr_by_col[col] = wctr_by_col.get(col, np.zeros(3, dtype=float)) + a * ctr
        for cid, cx in comps:
            walk(cid, cx @ xform, obj_col, seen)

    for oid, xf in build_items:
        walk(oid, xf, None, set())

    total_a = sum(area_by_col.values()) or 1.0
    bindings = {
        c: (area_by_col[c] / total_a, (wctr_by_col[c] / area_by_col[c]).tolist())
        for c in area_by_col
    }
    return unit, cols, meta, bindings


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
        c3g = c3c = None
        if ext == "3mf":
            c3g, c3c = colours_3mf(g), colours_3mf(c)
            if c3g[:3] != c3c[:3]:
                return False, f"3mf unit/colours/metadata {c3g[:3]} != {c3c[:3]}"[:300]
        if ext == "off" and not colours_match(colours_off(g), colours_off(c)):
            return False, "face colours differ (area per colour)"
    except Exception as e:  # noqa: BLE001
        return False, f"unreadable colours: {e}"
    if len(mg.faces) == 0 or len(mc.faces) == 0:
        return (len(mg.faces) == 0) == (len(mc.faces) == 0), "empty"
    diag = float(np.linalg.norm(mg.bounds[1] - mg.bounds[0])) or 1.0
    if ext == "3mf" and (c3g[3] or c3c[3]):
        bg, bc = c3g[3], c3c[3]
        if set(bg) != set(bc):
            return False, f"3mf face colour sets differ: {sorted(bg)} != {sorted(bc)}"[:300]
        for col in bg:
            ag, cg_ = bg[col]
            ac, cc_ = bc[col]
            if abs(ag - ac) > 1e-3:
                return False, f"3mf colour {col} area share {ag:.4f} != {ac:.4f}"
            if float(np.linalg.norm(np.array(cg_) - np.array(cc_))) > 1e-3 * diag:
                return False, f"3mf colour {col} surface centroid mismatch"
    if np.abs(mg.bounds - mc.bounds).max() > 1e-4 * diag:
        return False, f"bounds {mg.bounds.tolist()} != {mc.bounds.tolist()}"
    if abs(mg.area - mc.area) > 1e-4 * max(mg.area, 1e-9):
        return False, f"area {mg.area:.6g} != {mc.area:.6g}"
    vg, vc = abs(mg.volume), abs(mc.volume)
    if abs(vg - vc) > 1e-4 * max(vg, 1e-9) + 1e-9 * diag ** 3:
        return False, f"volume {vg:.6g} != {vc:.6g}"
    if abs(mg.volume) > 1e-6 * diag ** 3 and (mg.volume * mc.volume < 0):
        return False, f"inverted winding (signed volume {mg.volume:.6g} vs {mc.volume:.6g})"

    def one_way(a, b):
        pts = np.vstack([a.vertices, trimesh.sample.sample_surface(a, 3000, seed=1)[0]])
        _, d, _ = trimesh.proximity.closest_point(b, pts)
        return float(d.max())
    h = max(one_way(mg, mc), one_way(mc, mg)) / diag
    return h <= 1e-3, f"hausdorff {h:.2e}"


# ------------------------------------------------------------------ 2D
def dxf_extract(b):
    """Extract 2D polygon geometry and any extra/non-polygonized modelspace entities from DXF."""
    import collections
    import ezdxf
    from shapely.geometry import LineString, Polygon
    from shapely.ops import polygonize, unary_union

    with tempfile.NamedTemporaryFile(suffix=".dxf") as f:
        f.write(b)
        f.flush()
        doc = ezdxf.readfile(f.name)
    rings = []
    line_segs = []
    extras = collections.Counter()
    for e in doc.modelspace():
        etype = e.dxftype()
        if etype == "LWPOLYLINE":
            pts = [(float(p[0]), float(p[1])) for p in e.get_points()]
            if len(pts) >= 3:
                rings.append(Polygon(pts).buffer(0))
            elif len(pts) == 2:
                line_segs.append(LineString(pts))
            else:
                extras[etype] += 1
        elif etype == "POLYLINE":
            pts = [(float(v.dxf.location[0]), float(v.dxf.location[1])) for v in e.vertices]
            if len(pts) >= 3:
                rings.append(Polygon(pts).buffer(0))
            elif len(pts) == 2:
                line_segs.append(LineString(pts))
            else:
                extras[etype] += 1
        elif etype == "CIRCLE":
            cx, cy = float(e.dxf.center.x), float(e.dxf.center.y)
            r = abs(float(e.dxf.radius))
            if r > 0:
                pts = [(cx + r * math.cos(2 * math.pi * i / 64), cy + r * math.sin(2 * math.pi * i / 64))
                       for i in range(64)]
                rings.append(Polygon(pts).buffer(0))
            else:
                extras[etype] += 1
        elif etype == "LINE":
            s, t = e.dxf.start, e.dxf.end
            line_segs.append(LineString([(float(s.x), float(s.y)), (float(t.x), float(t.y))]))
        elif etype in ("ARC", "ELLIPSE", "SPLINE"):
            try:
                pts = [(float(p.x), float(p.y)) for p in e.flattening(distance=1e-2)]
            except Exception:  # noqa: BLE001
                extras[etype] += 1
                continue
            if len(pts) >= 3 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) <= 1e-4:
                rings.append(Polygon(pts).buffer(0))
            elif len(pts) >= 2:
                for p0, p1 in zip(pts, pts[1:]):
                    line_segs.append(LineString([p0, p1]))
            else:
                extras[etype] += 1
        else:
            extras[etype] += 1
    line_geom = None
    if line_segs:
        polys = [p.buffer(0) for p in polygonize(line_segs) if not p.is_empty]
        if polys:
            # polygonize() returns minimal planar faces (outer ring AND its hole face). Apply
            # even-odd nesting depth over each face's exterior so holes are excluded rather than
            # filled back in by symmetric_difference.
            exteriors = [Polygon(p.exterior) for p in polys]
            kept = []
            for i, p in enumerate(polys):
                pt = p.representative_point()
                depth = sum(1 for j, ext_j in enumerate(exteriors) if j != i and ext_j.contains(pt))
                if depth % 2 == 0:
                    kept.append(p)
            line_geom = unary_union(kept) if kept else None
        boundary = unary_union([p.boundary for p in polys]) if polys else unary_union([])
        open_count = 0
        for seg in line_segs:
            if boundary.is_empty or seg.difference(boundary.buffer(1e-5)).length > 1e-4:
                open_count += 1
        if open_count:
            extras["OPEN_SEGMENTS"] += open_count
    # even-odd: symmetric difference of all rings, then combine with even-odd polygonized line faces
    acc = None
    for r in rings:
        acc = r if acc is None else acc.symmetric_difference(r)
    if line_geom is not None and not line_geom.is_empty:
        acc = line_geom if acc is None else acc.symmetric_difference(line_geom)
    geom = acc if acc is not None else unary_union([])
    return geom, dict(sorted(extras.items()))


def dxf_polys(b):
    geom, _extras = dxf_extract(b)
    return geom


def cmp_dxf(g, c):
    try:
        pg, eg = dxf_extract(g)
    except Exception as e:  # noqa: BLE001
        return g == c, f"gold unreadable ({e})"
    try:
        pc, ec = dxf_extract(c)
    except Exception as e:  # noqa: BLE001
        return False, f"unreadable: {e}"
    if ec != eg:
        return False, f"unexpected DXF entities: candidate={ec} vs gold={eg}"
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
    return bool(iou >= iou_min and col <= col_max), f"iou {iou:.4f} colour {col:.3f}"


def cmp_raster(g, c, ext):
    ig = None
    for attempt in range(2):
        try:
            ig = raster(g, ext)
            break
        except subprocess.TimeoutExpired as e:
            if attempt == 1:
                raise GraderError(f"gold {ext} rasterization timed out: {e}") from e
        except Exception as e:  # noqa: BLE001
            return g == c, f"gold unreadable ({e})"
    try:
        ic = raster(c, ext)
    except Exception as e:  # noqa: BLE001
        return False, f"unreadable: {e}"
    return cmp_image(ig, ic, 0.99, 0.05)


def _decode_png_rgba(b, label):
    from PIL import Image
    if not b.startswith(PNG_SIGNATURE):
        return None, 0, f"{label}: not a PNG (missing PNG signature)"
    try:
        img = Image.open(io.BytesIO(b))
        if img.format != "PNG":
            return None, 0, f"{label}: not a PNG (format={img.format!r})"
        n_frames = int(getattr(img, "n_frames", 1))
        img.load()
        return img.convert("RGBA"), n_frames, ""
    except Exception as e:  # noqa: BLE001
        return None, 0, f"{label}: unreadable PNG ({e})"


def _composite_rgb(rgba, bg_rgba):
    from PIL import Image
    bg = Image.new("RGBA", rgba.size, bg_rgba)
    return Image.alpha_composite(bg, rgba).convert("RGB")


def cmp_png(g, c):
    ic_rgba, c_frames, err_c = _decode_png_rgba(c, "candidate")
    if ic_rgba is None:
        return False, err_c
    ig_rgba, g_frames, err_g = _decode_png_rgba(g, "gold")
    if ig_rgba is None:
        raise GraderError(err_g)
    if g_frames == 1 and c_frames != 1:
        return False, f"candidate: animated/multi-frame PNG ({c_frames} frames) vs static gold"
    # Composite over both white and black backgrounds so transparent pixels (e.g. alpha=0) cannot pass.
    ok_w, det_w = cmp_image(
        _composite_rgb(ig_rgba, (255, 255, 255, 255)),
        _composite_rgb(ic_rgba, (255, 255, 255, 255)),
        0.97,
        0.06,
    )
    if not ok_w:
        return False, f"on-white: {det_w}"
    ok_b, det_b = cmp_image(
        _composite_rgb(ig_rgba, (0, 0, 0, 255)),
        _composite_rgb(ic_rgba, (0, 0, 0, 255)),
        0.97,
        0.06,
    )
    if not ok_b:
        return False, f"on-black: {det_b}"
    return True, det_w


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
            out = ("ok", bool(out[0]), str(out[1]))
        except GraderError as e:
            out = ("grader_error", str(e)[:300])
        except Exception as e:  # noqa: BLE001
            out = ("ok", False, f"comparison error: {e}"[:300])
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
        res = pickle.loads(buf)
    except Exception:  # noqa: BLE001
        return False, "comparison crashed"
    if isinstance(res, tuple) and res and res[0] == "grader_error":
        raise GraderError(res[1])
    if isinstance(res, tuple) and len(res) == 3 and res[0] == "ok":
        return res[1], res[2]
    return res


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
