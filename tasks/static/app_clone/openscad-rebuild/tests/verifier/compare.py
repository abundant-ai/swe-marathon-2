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
import posixpath
import subprocess
import tempfile
import zipfile
import zlib


class GraderError(RuntimeError):
    """Failure inside the grader itself (not a candidate mismatch)."""


TEXT = {"echo", "ast", "csg", "term", "param", "deps", "scad", "pov", "txt"}
EXACT_TEXT = {"scad", "deps"}
MESH = {"stl", "off", "obj", "wrl", "amf", "3mf", "pov", "asciistl", "binstl"}
# summary JSON: top-level sections emitted by OpenSCAD --summary-file
SUMMARY_TOP_KEYS = frozenset(
    {"time", "cache", "camera", "geometry", "bounding_box", "area"}
)
SUMMARY_DICT_KEYS = frozenset({"time", "cache", "camera", "geometry", "bounding_box"})
# summary JSON: counts inside geometry that depend on the triangulation, not on the shape
SUMMARY_GEOM_SKIP = frozenset(
    {"vertices", "facets", "edges", "halfedges", "halffacets", "triangles"}
)
SUMMARY_TOP_SKIP = frozenset({"cache", "time"})
# Backwards-compatible constant name
KERNEL_KEYS = {"vertices", "facets", "cache"}


def ext_of(name):
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def is_summary_json(obj):
    """True when obj has the schema of OpenSCAD's --summary-file JSON output."""
    if not isinstance(obj, dict) or not obj:
        return False
    keys = set(obj.keys())
    if not keys <= SUMMARY_TOP_KEYS:
        return False
    for k in keys & SUMMARY_DICT_KEYS:
        if not isinstance(obj[k], dict):
            return False
    if "area" in obj and not isinstance(obj["area"], (int, float, dict)):
        return False
    return not ("area" in obj and isinstance(obj["area"], bool))


# ------------------------------------------------------------------ text / json
def _cmp_json_inner(a, b, rel=1e-6, *, skip_keys=frozenset()):
    if isinstance(a, bool) or isinstance(
        b, bool
    ):  # bool is an int in Python, not in JSON
        return type(a) is type(b) and a == b
    if type(a) is not type(b) and not (
        isinstance(a, (int, float)) and isinstance(b, (int, float))
    ):
        return False
    if isinstance(a, dict):
        ka, kb = a.keys() - skip_keys, b.keys() - skip_keys
        return ka == kb and all(_cmp_json_inner(a[k], b[k], rel) for k in ka)
    if isinstance(a, list):
        return len(a) == len(b) and all(
            _cmp_json_inner(x, y, rel) for x, y in zip(a, b)
        )
    if isinstance(a, float) or isinstance(b, float):
        if not (math.isfinite(a) and math.isfinite(b)):
            return a == b and not math.isnan(a)
        return abs(a - b) <= rel * max(1.0, abs(a), abs(b))
    return a == b


def cmp_json(a, b, rel=1e-6):
    if is_summary_json(a) and is_summary_json(b):
        ka, kb = a.keys() - SUMMARY_TOP_SKIP, b.keys() - SUMMARY_TOP_SKIP
        if ka != kb:
            return False
        for k in ka:
            sk = SUMMARY_GEOM_SKIP if k == "geometry" else frozenset()
            if not _cmp_json_inner(a[k], b[k], rel, skip_keys=sk):
                return False
        return True
    return _cmp_json_inner(a, b, rel)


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
_QUOTED_OR_NUM = __import__("re").compile(
    rb'(?P<str>"(?:\\.|[^"\\])*")|(?P<num>(?<![A-Za-z0-9_])-?\d+\.?\d*(?:[eE][-+]?\d+)?(?![A-Za-z0-9_]))'
)
_PURE_INT = __import__("re").compile(rb"^-?\d+$")
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _trace(b):
    b = TRACE_EXCLUDED_FRAMES.sub(rb"\g<1>N\g<2>", b)
    if b"Recursion detected" in b:
        b = TRACE_RECURSION_CALL.sub(
            lambda m: m.group(1) + NUMBER.sub(b"N", m.group(2)) + m.group(3),
            b,
        )
    return b


def _split_unquoted_numbers(b):
    """Split bytes into (template_chunks, numeric_tokens), leaving quoted strings verbatim."""
    chunks = []
    nums = []
    pos = 0
    for m in _QUOTED_OR_NUM.finditer(b):
        if m.group("num") is not None:
            chunks.append(b[pos : m.start()])
            nums.append(m.group("num"))
            pos = m.end()
    chunks.append(b[pos:])
    return chunks, nums


def numbers_close(g, c, rel=1e-9, abs_=1e-12):
    """Same text outside unquoted float numbers; quoted strings and pure integers match exactly."""
    tg, ng = _split_unquoted_numbers(g)
    tc, nc = _split_unquoted_numbers(c)
    if tg != tc or len(ng) != len(nc):
        return False
    for x, y in zip(ng, nc):
        if x == y:
            continue
        # Pure integer literals (no decimal point or exponent) must match verbatim so e.g.
        # 12345678901 != 12345678902 and 001 != 1; float-vs-int (like -3.8e-17 vs 0) uses tol.
        if _PURE_INT.match(x) and _PURE_INT.match(y):
            return False
        fx, fy = float(x), float(y)
        if not (math.isfinite(fx) and math.isfinite(fy)):
            if fx != fy or math.isnan(fx):
                return False
            continue
        if abs(fx - fy) > max(abs_, rel * max(abs(fx), abs(fy))):
            return False
    return True


def _reject_json_constant(val):
    raise ValueError(f"non-standard JSON constant: {val!r}")


def cmp_text(g, c, *, allow_numeric_tol=True, strict_json=False):
    g, c = TIMESTAMP.sub(b"timestamp = T", g), TIMESTAMP.sub(b"timestamp = T", c)
    g, c = _trace(g), _trace(c)
    if g == c:
        return True, "identical"
    if allow_numeric_tol:
        # Validate JSON strictly BEFORE numeric-tolerance text matching so invalid JSON
        # literals like `8.` or `NaN`/`Infinity` never pass.
        if strict_json or g.lstrip()[:1] in (b"{", b"["):
            try:
                jg = json.loads(g)
            except (ValueError, UnicodeDecodeError, RecursionError):
                jg = None
                gold_is_json = False
            else:
                gold_is_json = True
            if gold_is_json:
                try:
                    jc = json.loads(c, parse_constant=_reject_json_constant)
                except (ValueError, UnicodeDecodeError, RecursionError) as e:
                    return False, f"invalid json: {e}"
                return (cmp_json(jg, jc, 1e-4), "json")
        if numbers_close(g, c):
            return True, "numbers within tolerance"
        try:
            jg = json.loads(g)
            jc = json.loads(c, parse_constant=_reject_json_constant)
            return (cmp_json(jg, jc, 1e-4), "json")
        except (ValueError, UnicodeDecodeError, RecursionError):
            pass
    gl, cl = (
        g.decode("utf-8", "replace").splitlines(),
        c.decode("utf-8", "replace").splitlines(),
    )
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
        with zipfile.ZipFile(io.BytesIO(b)) as z:
            _, opc_err = _resolve_3mf_rels_target(z)
        if opc_err is not None:
            raise ValueError(f"invalid 3MF OPC package: {opc_err}")
        # 3MF: read every mesh in the package (lib3mf-independent)
        return trimesh.load(io.BytesIO(b), file_type="3mf", force="mesh")
    if ext == "wrl":
        return load_wrl(b)
    if ext == "amf":
        return load_amf(b)
    return trimesh.load(io.BytesIO(b), file_type=ext, force="mesh", process=False)


def _wrl_strip_comments(text):
    """Strip VRML # comments outside double-quoted strings."""
    import re

    return re.sub(
        r'"(?:\\.|[^"\\])*"|#[^\n]*',
        lambda m: m.group(0) if m.group(0).startswith('"') else "",
        text,
    )


def _wrl_find_matching(text, open_pos, open_ch, close_ch):
    """Return index of matching close_ch for open_ch at open_pos, skipping quoted strings."""
    depth = 1
    i = open_pos + 1
    n = len(text)
    in_str = False
    while i < n and depth > 0:
        ch = text[i]
        if in_str:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return n


def _wrl_top_level_fields(body):
    """Return text of a VRML node body with nested {...} and [...] blocks blanked out."""
    out = []
    i = 0
    n = len(body)
    in_str = False
    while i < n:
        ch = body[i]
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(body[i + 1])
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
        elif ch == '"':
            in_str = True
            out.append(ch)
            i += 1
        elif ch == "{":
            i = _wrl_find_matching(body, i, "{", "}") + 1
            out.append(" ")
        elif ch == "[":
            i = _wrl_find_matching(body, i, "[", "]") + 1
            out.append(" ")
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _wrl_rot_mat(rx, ry, rz, angle):
    import numpy as np

    norm = math.sqrt(rx * rx + ry * ry + rz * rz)
    if norm == 0.0 or angle == 0.0:
        return np.eye(4, dtype=float)
    ux, uy, uz = rx / norm, ry / norm, rz / norm
    c = math.cos(angle)
    s = math.sin(angle)
    t = 1.0 - c
    m = np.eye(4, dtype=float)
    m[0, :3] = [t * ux * ux + c, t * ux * uy - s * uz, t * ux * uz + s * uy]
    m[1, :3] = [t * ux * uy + s * uz, t * uy * uy + c, t * uy * uz - s * ux]
    m[2, :3] = [t * ux * uz - s * uy, t * uy * uz + s * ux, t * uz * uz + c]
    return m


def _wrl_transform_matrix(body):
    """Build 4x4 affine matrix for a VRML2 Transform node: T * C * R * SR * S * SR^-1 * C^-1."""
    import re

    import numpy as np

    top = _wrl_top_level_fields(body)
    fnum = r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?"
    sep = r"[\s,]+"

    def grab(name, count):
        pat = rf"\b{name}\s+(" + sep.join([fnum] * count) + r")\b"
        m = re.search(pat, top)
        if not m:
            return None
        return [float(x) for x in re.split(r"[\s,]+", m.group(1).strip()) if x]

    tr = grab("translation", 3) or [0.0, 0.0, 0.0]
    rot = grab("rotation", 4) or [0.0, 0.0, 1.0, 0.0]
    sc = grab("scale", 3) or [1.0, 1.0, 1.0]
    ctr = grab("center", 3) or [0.0, 0.0, 0.0]
    sor = grab("scaleOrientation", 4) or [0.0, 0.0, 1.0, 0.0]

    t_mat = np.eye(4, dtype=float)
    t_mat[:3, 3] = tr
    c_mat = np.eye(4, dtype=float)
    c_mat[:3, 3] = ctr
    c_inv = np.eye(4, dtype=float)
    c_inv[:3, 3] = [-v for v in ctr]
    r_mat = _wrl_rot_mat(*rot)
    sr_mat = _wrl_rot_mat(*sor)
    sr_inv = _wrl_rot_mat(sor[0], sor[1], sor[2], -sor[3])
    s_mat = np.diag([sc[0], sc[1], sc[2], 1.0])
    return t_mat @ c_mat @ r_mat @ sr_mat @ s_mat @ sr_inv @ c_inv


def _wrl_parse_node_list(text, *, single=False):
    """Split a VRML2 MFNode list (or single SFNode) into top-level node slices."""
    items = []
    n = len(text)
    i = 0

    def skip_ws(k):
        while k < n and text[k] in " \t\r\n,":
            k += 1
        return k

    def read_ident(k):
        start = k
        while k < n and text[k] not in ' \t\r\n,{}[]"':
            k += 1
        return text[start:k], k

    while i < n:
        i = skip_ws(i)
        if i >= n:
            break
        start = i
        tok, i = read_ident(i)
        if not tok:
            i += 1
            continue
        if tok == "NULL":
            items.append("")
        elif tok == "USE":
            i = skip_ws(i)
            _, i = read_ident(i)
            items.append(text[start:i])
        else:
            if tok == "DEF":
                i = skip_ws(i)
                _, i = read_ident(i)
                i = skip_ws(i)
                _, i = read_ident(i)
            i = skip_ws(i)
            if i < n and text[i] == "{":
                close_pos = _wrl_find_matching(text, i, "{", "}")
                items.append(text[start : close_pos + 1])
                i = close_pos + 1
            else:
                continue
        if single:
            break
    return items


def _wrl_extract_switch_choices(body):
    """Extract ordered top-level node slices from a VRML2 Switch node's choice field."""
    n = len(body)
    i = 0
    in_str = False
    while i < n:
        ch = body[i]
        if in_str:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
        elif ch == '"':
            in_str = True
            i += 1
        elif ch == "{":
            i = _wrl_find_matching(body, i, "{", "}") + 1
        elif ch == "[":
            i = _wrl_find_matching(body, i, "[", "]") + 1
        elif (
            body.startswith("choice", i)
            and (i == 0 or not (body[i - 1].isalnum() or body[i - 1] == "_"))
            and (i + 6 >= n or not (body[i + 6].isalnum() or body[i + 6] == "_"))
        ):
            j = i + 6
            while j < n and body[j] in " \t\r\n,":
                j += 1
            if j < n and body[j] == "[":
                close_b = _wrl_find_matching(body, j, "[", "]")
                return _wrl_parse_node_list(body[j + 1 : close_b], single=False)
            return _wrl_parse_node_list(body[j:], single=True)
        else:
            i += 1
    return []


def _wrl_collect_defs(text, defs):
    """Collect VRML2 `DEF <name> <NodeType> { ... }` bindings in lexical order without emitting geometry."""
    import re

    def_re = re.compile(
        r'"(?:\\.|[^"\\])*"|\bDEF\s+([^\s,{}[\]"]+)\s+([A-Za-z_][A-Za-z0-9_]*)\s*\{'
    )
    pos = 0
    n = len(text)
    while pos < n:
        m = def_re.search(text, pos)
        if not m:
            break
        def_name = m.group(1)
        if def_name is None:
            pos = m.end()
            continue
        open_pos = m.end() - 1
        close_pos = _wrl_find_matching(text, open_pos, "{", "}")
        defs[def_name] = text[m.start(2) : close_pos + 1]
        _wrl_collect_defs(text[open_pos + 1 : close_pos], defs)
        pos = close_pos + 1


def _wrl_walk_nodes(
    text,
    cur_xform,
    out,
    state=None,
    *,
    active_uses=frozenset(),
    depth=0,
    record_defs=True,
):
    """Recursively walk VRML2 Transform, Switch, IndexedFaceSet, DEF, and USE blocks, composing transforms."""
    import re

    if depth > 64:
        return
    if state is None:
        state = {
            "saw_switch": False,
            "defs": {},
            "use_count": 0,
            "unsupported_prims": [],
        }
    else:
        state.setdefault("defs", {})
        state.setdefault("use_count", 0)
        state.setdefault("unsupported_prims", [])
    node_re = re.compile(
        r'"(?:\\.|[^"\\])*"'
        r'|\bDEF\s+([^\s,{}[\]"]+)\s+([A-Za-z_][A-Za-z0-9_]*)\s*\{'
        r'|\bUSE\s+([^\s,{}[\]"]+)'
        r"|\b(Transform|Switch|IndexedFaceSet|Sphere|Box|Cylinder|Cone)\s*\{"
    )

    def _handle_block(kind, body, next_active):
        if kind == "Transform":
            child_xform = cur_xform @ _wrl_transform_matrix(body)
            _wrl_walk_nodes(
                body,
                child_xform,
                out,
                state,
                active_uses=next_active,
                depth=depth + 1,
                record_defs=record_defs,
            )
        elif kind == "Switch":
            state["saw_switch"] = True
            top = _wrl_top_level_fields(body)
            m_wc = re.search(r"\bwhichChoice\s+([+-]?\d+)\b", top)
            which = int(m_wc.group(1)) if m_wc else -1
            choices = _wrl_extract_switch_choices(body)
            for idx, ch in enumerate(choices):
                if idx == which and ch:
                    _wrl_walk_nodes(
                        ch,
                        cur_xform,
                        out,
                        state,
                        active_uses=next_active,
                        depth=depth + 1,
                        record_defs=record_defs,
                    )
                elif record_defs and ch:
                    _wrl_collect_defs(ch, state["defs"])
        elif kind == "IndexedFaceSet":
            if record_defs:
                _wrl_collect_defs(body, state["defs"])
            out.append((body, cur_xform, dict(state["defs"])))
        elif kind in ("Sphere", "Box", "Cylinder", "Cone"):
            state["unsupported_prims"].append(kind)
        else:
            _wrl_walk_nodes(
                body,
                cur_xform,
                out,
                state,
                active_uses=next_active,
                depth=depth + 1,
                record_defs=record_defs,
            )

    pos = 0
    n = len(text)
    while pos < n:
        m = node_re.search(text, pos)
        if not m:
            break
        def_name, def_kind, use_name, kind = (
            m.group(1),
            m.group(2),
            m.group(3),
            m.group(4),
        )
        if def_name is not None:
            open_pos = m.end() - 1
            close_pos = _wrl_find_matching(text, open_pos, "{", "}")
            body = text[open_pos + 1 : close_pos]
            if record_defs:
                state["defs"][def_name] = text[m.start(2) : close_pos + 1]
            _handle_block(def_kind, body, active_uses | {def_name})
            pos = close_pos + 1
        elif use_name is not None:
            target = state["defs"].get(use_name)
            if (
                target
                and use_name not in active_uses
                and depth < 64
                and state["use_count"] < 50000
            ):
                state["use_count"] += 1
                _wrl_walk_nodes(
                    target,
                    cur_xform,
                    out,
                    state,
                    active_uses=active_uses | {use_name},
                    depth=depth + 1,
                    record_defs=False,
                )
            pos = m.end()
        elif kind is not None:
            open_pos = m.end() - 1
            close_pos = _wrl_find_matching(text, open_pos, "{", "}")
            body = text[open_pos + 1 : close_pos]
            _handle_block(kind, body, active_uses)
            pos = close_pos + 1
        else:
            pos = m.end()


def load_wrl(b):
    import re

    import numpy as np
    import trimesh

    t = b.decode("utf-8", "replace")
    clean = _wrl_strip_comments(t)
    blocks = []
    state = {
        "saw_switch": False,
        "defs": {},
        "use_count": 0,
        "unsupported_prims": [],
    }
    _wrl_walk_nodes(clean, np.eye(4, dtype=float), blocks, state)
    if state["unsupported_prims"]:
        prims = ", ".join(sorted(set(state["unsupported_prims"])))
        raise ValueError(f"unsupported VRML geometry primitive(s): {prims}")
    pairs = []
    for blk, xform, defs_snap in blocks:
        mp = re.search(r"\bpoint\s*\[([^\]]*)\]", blk, re.DOTALL)
        if not mp:
            mu = re.search(r'\bcoord\s+USE\s+([^\s,{}[\]"]+)', blk)
            if mu and mu.group(1) in defs_snap:
                mp = re.search(
                    r"\bpoint\s*\[([^\]]*)\]", defs_snap[mu.group(1)], re.DOTALL
                )
        mc = re.search(r"\bcoordIndex\s*\[([^\]]*)\]", blk, re.DOTALL)
        if mp and mc:
            top_fields = _wrl_top_level_fields(blk)
            ccw = not bool(re.search(r"\bccw\s+FALSE\b", top_fields))
            pairs.append((mp.group(1), mc.group(1), xform, ccw))
    if not pairs and not state["saw_switch"]:
        eye = np.eye(4, dtype=float)
        for m in re.finditer(
            r"\bpoint\s*\[([^\]]*)\].*?\bcoordIndex\s*\[([^\]]*)\]", clean, re.DOTALL
        ):
            pairs.append((m.group(1), m.group(2), eye, True))
    meshes = []
    for pts_s, idx_s, xform, ccw in pairs:
        pts_vals = [float(x) for x in re.split(r"[\s,]+", pts_s.strip()) if x]
        if not pts_vals:
            continue
        pts = np.array(pts_vals, dtype=float).reshape(-1, 3)
        pts = (pts @ xform[:3, :3].T) + xform[:3, 3]
        idx = [int(x) for x in re.split(r"[\s,]+", idx_s.strip()) if x]
        faces, cur = [], []
        for i in idx:
            if i == -1:
                if ccw:
                    faces += [
                        [cur[0], cur[k], cur[k + 1]] for k in range(1, len(cur) - 1)
                    ]
                else:
                    faces += [
                        [cur[0], cur[k + 1], cur[k]] for k in range(1, len(cur) - 1)
                    ]
                cur = []
            else:
                cur.append(i)
        if len(cur) >= 3:
            if ccw:
                faces += [[cur[0], cur[k], cur[k + 1]] for k in range(1, len(cur) - 1)]
            else:
                faces += [[cur[0], cur[k + 1], cur[k]] for k in range(1, len(cur) - 1)]
        meshes.append(trimesh.Trimesh(pts, faces, process=False))
    return trimesh.util.concatenate(meshes) if meshes else trimesh.Trimesh()


def _strip_pov_comments(text):
    """Strip POV-Ray // line comments and /* ... */ block comments outside double-quoted strings."""
    import re

    return re.sub(
        r'"(?:\\.|[^"\\])*"|//[^\n]*|/\*.*?\*/',
        lambda m: m.group(0) if m.group(0).startswith('"') else " ",
        text,
        flags=re.DOTALL,
    )


def _pov_tokenize(text):
    import re

    return re.findall(
        r'"(?:\\.|[^"\\])*"|-?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?|[A-Za-z_][A-Za-z0-9_]*|[^\s\w]',
        text,
    )


def _parse_pov_polygons(text):
    """Extract balanced `polygon { N, <v0>, ..., <v_{N-1}> [modifiers...] }` blocks.

    Returns a list of `(vertices, modifiers_text)` tuples, where `vertices` is a list of
    `(x, y, z)` float triples (with duplicate closing vertex stripped when closed).
    """
    import re

    polygons = []
    pos = 0
    n = len(text)
    pat = re.compile(r'"(?:\\.|[^"\\])*"|\bpolygon\s*\{')
    while pos < n:
        m = pat.search(text, pos)
        if not m:
            break
        if m.group(0).startswith('"'):
            pos = m.end()
            continue
        open_pos = m.end() - 1
        close_pos = _wrl_find_matching(text, open_pos, "{", "}")
        if close_pos >= n:
            raise ValueError("unclosed POV-Ray polygon block")
        body = text[open_pos + 1 : close_pos]
        mcnt = re.match(r"\s*(\d+)\s*,?", body)
        if not mcnt:
            raise ValueError("malformed POV-Ray polygon vertex count")
        n_verts = int(mcnt.group(1))
        p = mcnt.end()
        blen = len(body)
        vs = []
        for _ in range(n_verts):
            while p < blen and body[p] in " \t\r\n,":
                p += 1
            if p >= blen or body[p] != "<":
                raise ValueError("malformed POV-Ray polygon vertices")
            end_v = body.find(">", p + 1)
            if end_v == -1:
                raise ValueError("unclosed POV-Ray polygon vertex vector")
            raw_coords = [c.strip() for c in body[p + 1 : end_v].split(",")]
            if len(raw_coords) not in (2, 3):
                raise ValueError("invalid POV-Ray polygon vertex dimension")
            coords = tuple(float(c) for c in raw_coords)
            if not all(math.isfinite(v) for v in coords):
                raise ValueError("non-finite POV-Ray polygon vertex")
            if len(coords) == 2:
                coords = (coords[0], coords[1], 0.0)
            vs.append(coords)
            p = end_v + 1
        if len(vs) >= 2 and vs[0] == vs[-1]:
            vs = vs[:-1]
        rest = body[p:].strip()
        polygons.append((vs, rest))
        pos = close_pos + 1
    return polygons


def load_pov(b):
    import numpy as np
    import trimesh

    t = b.decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n")
    t = _strip_pov_comments(t)
    pts, faces = [], []
    for vs, _ in _parse_pov_polygons(t):
        if len(vs) < 3:
            continue
        base = len(pts)
        pts += vs
        faces += [[base, base + k, base + k + 1] for k in range(1, len(vs) - 1)]
    return trimesh.Trimesh(
        np.array(pts, dtype=float).reshape(-1, 3), faces, process=False
    )


def _strip_pov_polygons(text):
    """Remove balanced `polygon { ... }` blocks from normalized POV-Ray text."""
    import re

    out = []
    pos = 0
    n = len(text)
    pat = re.compile(r'"(?:\\.|[^"\\])*"|\bpolygon\s*\{')
    while pos < n:
        m = pat.search(text, pos)
        if not m:
            out.append(text[pos:])
            break
        if m.group(0).startswith('"'):
            out.append(text[pos : m.end()])
            pos = m.end()
            continue
        out.append(text[pos : m.start()])
        open_pos = m.end() - 1
        close_pos = _wrl_find_matching(text, open_pos, "{", "}")
        pos = close_pos + 1
    return "".join(out)


_POV_COLOR_KEYWORDS = frozenset(
    {"rgb", "rgbf", "rgbt", "rgbft", "srgb", "srgbf", "srgbt", "srgbft"}
)


def _canon_pov_modifier_tokens(rest):
    """Canonicalize POV-Ray polygon modifier/texture/pigment/color tokens for semantic comparison."""
    raw = _pov_tokenize(rest)
    toks = []
    for tok in raw:
        try:
            fv = float(tok)
            if math.isfinite(fv):
                toks.append(fv + 0.0)
                continue
        except ValueError:
            pass
        toks.append(tok)

    # Unwrap trivial outer `texture { pigment/finish/normal { ... } ... }` wrapper
    if len(toks) >= 4 and toks[0] == "texture" and toks[1] == "{" and toks[-1] == "}":
        depth = 0
        closes_at_end = True
        for idx in range(1, len(toks)):
            if toks[idx] == "{":
                depth += 1
            elif toks[idx] == "}":
                depth -= 1
                if depth == 0 and idx != len(toks) - 1:
                    closes_at_end = False
                    break
        if closes_at_end and toks[2] in ("pigment", "finish", "normal"):
            toks = toks[2:-1]

    # Strip optional `color`/`colour` before rgb* keywords and normalize opaque rgbf/rgbt/rgbft
    out = []
    i = 0
    n = len(toks)
    while i < n:
        t = toks[i]
        if (
            t in ("color", "colour")
            and i + 1 < n
            and isinstance(toks[i + 1], str)
            and toks[i + 1] in _POV_COLOR_KEYWORDS
        ):
            i += 1
            continue
        if (
            t in ("rgbf", "rgbt", "srgbf", "srgbt")
            and i + 9 < n
            and toks[i + 1] == "<"
            and isinstance(toks[i + 2], float)
            and toks[i + 3] == ","
            and isinstance(toks[i + 4], float)
            and toks[i + 5] == ","
            and isinstance(toks[i + 6], float)
            and toks[i + 7] == ","
            and isinstance(toks[i + 8], float)
            and toks[i + 9] == ">"
            and abs(toks[i + 8]) <= 1e-6
        ):
            base_kw = "srgb" if t.startswith("s") else "rgb"
            out.extend(
                [base_kw, "<", toks[i + 2], ",", toks[i + 4], ",", toks[i + 6], ">"]
            )
            i += 10
            continue
        if (
            t in ("rgbft", "srgbft")
            and i + 11 < n
            and toks[i + 1] == "<"
            and isinstance(toks[i + 2], float)
            and toks[i + 3] == ","
            and isinstance(toks[i + 4], float)
            and toks[i + 5] == ","
            and isinstance(toks[i + 6], float)
            and toks[i + 7] == ","
            and isinstance(toks[i + 8], float)
            and toks[i + 9] == ","
            and isinstance(toks[i + 10], float)
            and toks[i + 11] == ">"
            and abs(toks[i + 8]) <= 1e-6
            and abs(toks[i + 10]) <= 1e-6
        ):
            base_kw = "srgb" if t.startswith("s") else "rgb"
            out.extend(
                [base_kw, "<", toks[i + 2], ",", toks[i + 4], ",", toks[i + 6], ">"]
            )
            i += 12
            continue
        out.append(t)
        i += 1
    return tuple(out)


def _pov_sig_close(sig_a, sig_b, tol=1e-4):
    if len(sig_a) != len(sig_b):
        return False
    for x, y in zip(sig_a, sig_b):
        if isinstance(x, float) and isinstance(y, float):
            if not (
                math.isfinite(x)
                and math.isfinite(y)
                and abs(x - y) <= tol * max(1.0, abs(x))
            ):
                return False
        elif x != y:
            return False
    return True


def _pov_polygon_materials(polygons):
    """Aggregate per-material (area_share, centroid, axis_dir_abs_share) over POV-Ray polygons."""
    import numpy as np

    if not polygons:
        return 1.0, 0.0, []
    all_pts = []
    exact_groups = {}
    for vs, rest in polygons:
        sig = _canon_pov_modifier_tokens(rest)
        if sig not in exact_groups:
            exact_groups[sig] = [
                0.0,
                np.zeros(3, dtype=float),
                np.zeros(3, dtype=float),
                0,
            ]
        rec = exact_groups[sig]
        rec[3] += 1
        if len(vs) < 3:
            continue
        all_pts.extend(vs)
        p0 = np.array(vs[0], dtype=float)
        for k in range(1, len(vs) - 1):
            p1 = np.array(vs[k], dtype=float)
            p2 = np.array(vs[k + 1], dtype=float)
            nvec = 0.5 * np.cross(p1 - p0, p2 - p0)
            a = float(np.linalg.norm(nvec))
            if a <= 0.0:
                continue
            rec[0] += a
            rec[1] += a * ((p0 + p1 + p2) / 3.0)
            rec[2] += np.abs(nvec)

    if all_pts:
        arr = np.array(all_pts, dtype=float)
        diag = float(np.linalg.norm(arr.max(axis=0) - arr.min(axis=0))) or 1.0
    else:
        diag = 1.0

    # Merge exact signatures within the same file whose numeric values are within rounding tol
    clusters = []
    for sig, rec in exact_groups.items():
        merged = False
        for cl in clusters:
            if _pov_sig_close(cl[0], sig, tol=1e-4):
                cl[1] += rec[0]
                cl[2] += rec[1]
                cl[3] += rec[2]
                cl[4] += rec[3]
                merged = True
                break
        if not merged:
            clusters.append([sig, rec[0], rec[1].copy(), rec[2].copy(), rec[3]])

    total_area = sum(cl[1] for cl in clusters)
    items = []
    for sig, area, wctr, dir_abs, count in clusters:
        if total_area > 0.0 and area > 0.0:
            items.append(
                (
                    sig,
                    area / total_area,
                    (wctr / area).tolist(),
                    (dir_abs / total_area).tolist(),
                    count,
                )
            )
        else:
            items.append((sig, 0.0, [0.0, 0.0, 0.0], [0.0, 0.0, 0.0], count))
    items.sort(key=lambda it: (-it[1], -it[4]))
    return diag, total_area, items


def _match_pov_materials(g_info, c_info):
    import numpy as np

    diag, total_g, items_g = g_info
    _, total_c, items_c = c_info
    if len(items_g) != len(items_c):
        return (
            False,
            f"pov polygon materials count differ: {len(items_g)} != {len(items_c)}",
        )
    if not items_g:
        return True, "pov polygon materials match"

    used = [False] * len(items_c)
    check_geom = total_g > 0.0 and total_c > 0.0

    def backtrack(idx):
        if idx == len(items_g):
            return True
        sg, ag, cg, dg, _ = items_g[idx]
        for j, (sc, ac, cc, dc, _) in enumerate(items_c):
            if used[j]:
                continue
            if check_geom and abs(ag - ac) > 1e-3:
                continue
            if not _pov_sig_close(sg, sc, tol=1e-4):
                continue
            if check_geom and ag > 0.0:
                if float(np.linalg.norm(np.array(cg) - np.array(cc))) > 1e-3 * diag:
                    continue
                if float(np.linalg.norm(np.array(dg) - np.array(dc))) > 1e-3:
                    continue
            used[j] = True
            if backtrack(idx + 1):
                return True
            used[j] = False
        return False

    if not backtrack(0):
        return False, "pov polygon materials/textures differ"
    return True, "pov polygon materials match"


def pov_scene(g, c):
    """Compare POV-Ray scene directives (camera, lights, declarations) AND per-polygon
    textures/pigments/colours (tolerating whitespace, numeric rounding, and polygon order)."""

    def norm(b):
        t = b.decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n")
        return _strip_pov_comments(t)

    tg, tc = norm(g), norm(c)
    a = _pov_tokenize(_strip_pov_polygons(tg))
    b = _pov_tokenize(_strip_pov_polygons(tc))
    if len(a) != len(b):
        return False, f"pov scene: {len(a)} tokens != {len(b)}"
    for x, y in zip(a, b):
        if x == y:
            continue
        try:
            fx, fy = float(x), float(y)
            if (
                math.isfinite(fx)
                and math.isfinite(fy)
                and abs(fx - fy) <= 1e-6 * max(1.0, abs(fx))
            ):
                continue
        except ValueError:
            pass
        return False, f"pov scene: {x!r} != {y!r}"

    try:
        pg = _parse_pov_polygons(tg)
        pc = _parse_pov_polygons(tc)
    except ValueError as e:
        return False, f"pov polygon parse error: {e}"
    if bool(pg) != bool(pc):
        return False, f"pov polygons: {len(pg)} != {len(pc)}"
    if pg:
        ok_m, det_m = _match_pov_materials(
            _pov_polygon_materials(pg),
            _pov_polygon_materials(pc),
        )
        if not ok_m:
            return False, det_m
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


def _norm_3mf_color(raw):
    """Canonicalize 3MF hex colours so #RRGGBB equals #RRGGBBFF."""
    s = (raw or "").strip().upper()
    if len(s) == 7 and s.startswith("#"):
        return s + "FF"
    return s


def _hex_rgba(col):
    if len(col) == 9 and col.startswith("#"):
        try:
            return tuple(int(col[i : i + 2], 16) for i in (1, 3, 5, 7))
        except ValueError:
            return None
    return None


def _3mf_color_close(a, b, max_lsb=1):
    if a == b:
        return True
    ra, rb = _hex_rgba(a), _hex_rgba(b)
    if ra is None or rb is None:
        return False
    return all(abs(x - y) <= max_lsb for x, y in zip(ra, rb))


def _match_3mf_palettes(pg, pc, max_lsb=1):
    """True when deduplicated palettes pg and pc have a 1-to-1 matching within max_lsb per channel."""
    if len(pg) != len(pc):
        return False
    used = [False] * len(pc)

    def backtrack(idx):
        if idx == len(pg):
            return True
        for j, cj in enumerate(pc):
            if not used[j] and _3mf_color_close(pg[idx], cj, max_lsb=max_lsb):
                used[j] = True
                if backtrack(idx + 1):
                    return True
                used[j] = False
        return False

    return backtrack(0)


def _match_3mf_bindings(bg, bc, diag, max_lsb=1):
    """Match per-colour (area_share, centroid) dicts allowing 1-LSB hex rounding differences."""
    import numpy as np

    if len(bg) != len(bc):
        return False, f"3mf face colour sets differ: {sorted(bg)} != {sorted(bc)}"[:300]
    g_items = sorted(bg.items())
    c_items = sorted(bc.items())
    used = [False] * len(c_items)

    def backtrack(idx):
        if idx == len(g_items):
            return True
        cg_name, (ag, ctr_g) = g_items[idx]
        for j, (cc_name, (ac, ctr_c)) in enumerate(c_items):
            if used[j]:
                continue
            if not _3mf_color_close(cg_name, cc_name, max_lsb=max_lsb):
                continue
            if abs(ag - ac) > 1e-3:
                continue
            if float(np.linalg.norm(np.array(ctr_g) - np.array(ctr_c))) > 1e-3 * diag:
                continue
            used[j] = True
            if backtrack(idx + 1):
                return True
            used[j] = False
        return False

    if not backtrack(0):
        return False, f"3mf colour bindings differ: {sorted(bg)} vs {sorted(bc)}"[:300]
    return True, "3mf colour bindings match"


def _resolve_3mf_rels_target(z):
    """Validate 3MF OPC structure ([Content_Types].xml + _rels/.rels 3dmodel target); return (target_member, error)."""
    import xml.etree.ElementTree as ET

    model_ct = "application/vnd.ms-package.3dmanufacturing-3dmodel+xml"
    names = set(z.namelist())
    if "[Content_Types].xml" not in names:
        return None, "missing required OPC part [Content_Types].xml"
    try:
        ct_txt = z.read("[Content_Types].xml").decode("utf-8", errors="replace")
        ct_root = ET.fromstring(ct_txt)
    except (
        zipfile.BadZipFile,
        KeyError,
        RuntimeError,
        zlib.error,
        EOFError,
        OSError,
        ET.ParseError,
    ) as e:
        return None, f"unreadable [Content_Types].xml: {e}"
    ct_root_tag = ct_root.tag.split("}", 1)[-1]
    if ct_root_tag != "Types":
        return (
            None,
            f"invalid [Content_Types].xml root <{ct_root_tag}> (expected <Types>)",
        )
    has_model_default = False
    override_model_parts = set()
    for child in ct_root:
        clt = _ltag(child)
        ctype = (child.attrib.get("ContentType") or "").strip().lower()
        if ctype != model_ct:
            continue
        if clt == "default":
            ext_a = (child.attrib.get("Extension") or "").strip().lstrip(".").lower()
            if ext_a == "model":
                has_model_default = True
        elif clt == "override":
            raw_p = (child.attrib.get("PartName") or "").strip()
            if raw_p:
                norm_p = posixpath.normpath(raw_p.replace("\\", "/").lstrip("/"))
                if (
                    norm_p
                    and norm_p not in (".", "..")
                    and not norm_p.startswith("../")
                ):
                    override_model_parts.add(norm_p)
    if not has_model_default and not override_model_parts:
        return (
            None,
            f"[Content_Types].xml missing .model content type ({model_ct})",
        )
    if "_rels/.rels" not in names:
        return None, "missing required OPC part _rels/.rels"
    try:
        rels_txt = z.read("_rels/.rels").decode("utf-8", errors="replace")
        root = ET.fromstring(rels_txt)
    except (
        zipfile.BadZipFile,
        KeyError,
        RuntimeError,
        zlib.error,
        EOFError,
        OSError,
        ET.ParseError,
    ) as e:
        return None, f"unreadable _rels/.rels: {e}"
    rels_root_tag = root.tag.split("}", 1)[-1]
    if rels_root_tag.lower() != "relationships":
        return (
            None,
            f"invalid _rels/.rels root <{rels_root_tag}> (expected <Relationships>)",
        )
    targets = []
    for el in root.iter():
        if _ltag(el) != "relationship":
            continue
        rtype = (el.attrib.get("Type") or el.attrib.get("type") or "").strip().lower()
        if "schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel" not in rtype:
            continue
        raw_t = (el.attrib.get("Target") or el.attrib.get("target") or "").strip()
        if not raw_t:
            return None, "empty 3dmodel Target in _rels/.rels"
        norm_t = posixpath.normpath(raw_t.replace("\\", "/").lstrip("/"))
        if not norm_t or norm_t in (".", "..") or norm_t.startswith("../"):
            return None, f"invalid 3dmodel Target {raw_t!r} in _rels/.rels"
        if not norm_t.lower().endswith(".model"):
            return None, f"3dmodel Target {raw_t!r} in _rels/.rels is not a .model part"
        if norm_t not in names:
            return (
                None,
                f"broken _rels/.rels 3dmodel Target {raw_t!r} (part {norm_t!r} missing from archive)",
            )
        targets.append(norm_t)
    if not targets:
        return None, "missing 3dmodel relationship in _rels/.rels"
    if not has_model_default:
        for target in targets:
            if target not in override_model_parts:
                return (
                    None,
                    f"[Content_Types].xml missing content type ({model_ct}) for {target!r}",
                )
    return targets[0], None


def colours_3mf(b):
    """Parsed 3MF (unit, sorted deduplicated #RRGGBBFF colours, metadata, per-colour area and centroid).

    Validates OPC package structure ([Content_Types].xml, _rels/.rels, 3D model relationship targets,
    and build/component object references), uses XML parsing (independent of quote style/attribute
    order), and resolves material/colour bindings to mesh faces so swapped palette assignments are caught.
    """
    import xml.etree.ElementTree as ET

    import numpy as np

    with zipfile.ZipFile(io.BytesIO(b)) as z:
        model, opc_err = _resolve_3mf_rels_target(z)
        if opc_err is not None or model is None:
            raise ValueError(f"invalid 3MF OPC package: {opc_err}")
        names = set(z.namelist())
        root = ET.fromstring(z.read(model))
        if _ltag(root) != "model":
            raise ValueError(
                f"invalid 3MF model root <{root.tag.split('}', 1)[-1]}> (expected <model>)"
            )
        unit = root.attrib.get("unit", "millimeter")
        meta = sorted(
            (el.attrib.get("name", ""), el.text or "")
            for el in root.iter()
            if _ltag(el) == "metadata"
            and el.attrib.get("name", "").lower()
            not in ("creationdate", "modificationdate")
        )

        palettes_by_part = {}
        loose_cols = []
        objects = {}
        parsed_parts = set()

        def lookup(part, pid, idx):
            pals = palettes_by_part.get(part, {})
            if pid is None or pid not in pals:
                return None
            pal = pals[pid]
            try:
                i = int(idx)
            except (TypeError, ValueError):
                return None
            return pal[i] if 0 <= i < len(pal) else None

        def parse_part(part_path, part_root=None):
            if part_path in parsed_parts:
                return
            parsed_parts.add(part_path)
            if part_root is None:
                part_root = ET.fromstring(z.read(part_path))
                if _ltag(part_root) != "model":
                    raise ValueError(f"invalid 3MF model root in {part_path!r}")
            pals = {}
            palettes_by_part[part_path] = pals
            for el in part_root.iter():
                lt = _ltag(el)
                if lt == "colorgroup":
                    entries = [
                        _norm_3mf_color(c.attrib["color"])
                        for c in el
                        if _ltag(c) == "color" and "color" in c.attrib
                    ]
                    if "id" in el.attrib:
                        pals[el.attrib["id"]] = entries
                    else:
                        loose_cols.extend(entries)
                elif lt == "basematerials":
                    entries = [
                        _norm_3mf_color(c.attrib["displaycolor"])
                        for c in el
                        if _ltag(c) == "base" and "displaycolor" in c.attrib
                    ]
                    if "id" in el.attrib:
                        pals[el.attrib["id"]] = entries
                    else:
                        loose_cols.extend(entries)

            external_parts = []
            for el in part_root.iter():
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
                                        vs.append(
                                            (
                                                float(v.attrib["x"]),
                                                float(v.attrib["y"]),
                                                float(v.attrib["z"]),
                                            )
                                        )
                            elif mlt == "triangles":
                                for t in mch:
                                    if _ltag(t) == "triangle":
                                        tpid = t.attrib.get("pid", opid)
                                        default_p1 = opidx if tpid == opid else "0"
                                        tp1 = t.attrib.get("p1", default_p1)
                                        tp2 = t.attrib.get("p2", tp1)
                                        tp3 = t.attrib.get("p3", tp1)
                                        tris.append(
                                            (
                                                int(t.attrib["v1"]),
                                                int(t.attrib["v2"]),
                                                int(t.attrib["v3"]),
                                                lookup(part_path, tpid, tp1),
                                                lookup(part_path, tpid, tp2),
                                                lookup(part_path, tpid, tp3),
                                            )
                                        )
                        nv = len(vs)
                        for v1, v2, v3, _, _, _ in tris:
                            if not (0 <= v1 < nv and 0 <= v2 < nv and 0 <= v3 < nv):
                                raise ValueError("3MF triangle index out of range")
                        verts = (
                            np.array(vs, dtype=float)
                            if vs
                            else np.zeros((0, 3), dtype=float)
                        )
                    elif clt == "components":
                        for c in ch:
                            if _ltag(c) == "component":
                                raw_cid = (c.attrib.get("objectid") or "").strip()
                                if not raw_cid:
                                    raise ValueError("3MF <component> missing objectid")
                                c_part = part_path
                                for ak, av in c.attrib.items():
                                    if ak.split("}", 1)[-1].lower() == "path":
                                        raw_p = (av or "").strip()
                                        if raw_p:
                                            norm_p = posixpath.normpath(
                                                raw_p.replace("\\", "/").lstrip("/")
                                            )
                                            if (
                                                not norm_p
                                                or norm_p in (".", "..")
                                                or norm_p.startswith("../")
                                                or not norm_p.lower().endswith(".model")
                                                or norm_p not in names
                                            ):
                                                raise ValueError(
                                                    f"broken 3MF component model path {raw_p!r}"
                                                )
                                            c_part = norm_p
                                            external_parts.append(norm_p)
                                comps.append(
                                    (
                                        c_part,
                                        raw_cid,
                                        _parse_3mf_transform(c.attrib.get("transform")),
                                    )
                                )
                objects[(part_path, oid)] = (verts, tris, opid, opidx, comps)

            for ep in external_parts:
                parse_part(ep)

        parse_part(model, root)

    cols = sorted(
        set(
            loose_cols
            + [
                c
                for pals in palettes_by_part.values()
                for p in pals.values()
                for c in p
            ]
        )
    )

    build_items = []
    for el in root.iter():
        if _ltag(el) == "build":
            for it in el:
                if _ltag(it) == "item":
                    raw_oid = (it.attrib.get("objectid") or "").strip()
                    if not raw_oid:
                        raise ValueError("3MF <build><item> missing objectid")
                    build_items.append(
                        (
                            model,
                            raw_oid,
                            _parse_3mf_transform(it.attrib.get("transform")),
                        )
                    )
    area_by_col = {}
    wctr_by_col = {}

    def walk(key, xform, inherited_col, seen):
        if key not in objects:
            raise ValueError(f"3MF references nonexistent objectid={key[1]!r}")
        if key in seen:
            return
        seen = seen | {key}
        part_path = key[0]
        verts, tris, opid, opidx, comps = objects[key]
        obj_col = lookup(part_path, opid, opidx) or inherited_col
        if verts is not None and len(verts) and tris:
            ones = np.ones((len(verts), 1), dtype=float)
            tv = (np.hstack([verts, ones]) @ xform)[:, :3]
            for v1, v2, v3, tc1, tc2, tc3 in tris:
                c1 = tc1 or obj_col
                c2 = tc2 or obj_col
                c3 = tc3 or obj_col
                if c1 is None and c2 is None and c3 is None:
                    continue
                p0, p1, p2 = tv[v1], tv[v2], tv[v3]
                a = 0.5 * float(np.linalg.norm(np.cross(p1 - p0, p2 - p0)))
                if a <= 0.0:
                    continue
                if c1 == c2 == c3 and c1 is not None:
                    area_by_col[c1] = area_by_col.get(c1, 0.0) + a
                    ctr = (p0 + p1 + p2) / 3.0
                    wctr_by_col[c1] = (
                        wctr_by_col.get(c1, np.zeros(3, dtype=float)) + a * ctr
                    )
                else:
                    a3 = a / 3.0
                    for ci, wi in (
                        (c1, (2.0 * p0 + p1 + p2) * 0.25),
                        (c2, (p0 + 2.0 * p1 + p2) * 0.25),
                        (c3, (p0 + p1 + 2.0 * p2) * 0.25),
                    ):
                        if ci is None:
                            continue
                        area_by_col[ci] = area_by_col.get(ci, 0.0) + a3
                        wctr_by_col[ci] = (
                            wctr_by_col.get(ci, np.zeros(3, dtype=float)) + a3 * wi
                        )
        for c_part, cid, cx in comps:
            walk((c_part, cid), cx @ xform, obj_col, seen)

    for b_part, oid, xf in build_items:
        walk((b_part, oid), xf, None, set())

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
    verts = np.array(
        [[float(x) for x in l[:3]] for l in lines[off : off + nv]] or [[0, 0, 0]]
    )
    area = {}
    for l in lines[off + nv : off + nv + nf]:
        n = int(l[0])
        if len(l) > n + 1:
            col = tuple(round(float(v), 3) for v in l[n + 1 :])
            p = verts[[int(i) for i in l[1 : n + 1]]]
            a = 0.5 * np.linalg.norm(
                sum(np.cross(p[0] - p[k], p[0] - p[k + 1]) for k in range(1, n - 1))
            )
            area[col] = area.get(col, 0.0) + float(a)
    total = sum(area.values()) or 1.0
    return {k: v / total for k, v in area.items()}


def colours_match(cg, cc, tol=1e-3):
    if set(cg) != set(cc):
        return False
    return all(abs(cg[k] - cc[k]) <= tol for k in cg)


_AMF_UNIT_TO_MM = {
    "millimeter": 1.0,
    "mm": 1.0,
    "inch": 25.4,
    "in": 25.4,
    "foot": 304.8,
    "ft": 304.8,
    "meter": 1000.0,
    "m": 1000.0,
    "micron": 0.001,
    "micrometer": 0.001,
    "centimeter": 10.0,
    "cm": 10.0,
}


def load_amf(b):
    import xml.etree.ElementTree as ET

    import numpy as np
    import trimesh

    root = ET.fromstring(b)
    unit = (root.attrib.get("unit") or "millimeter").strip().lower()
    if unit not in _AMF_UNIT_TO_MM:
        raise ValueError(f"unsupported AMF unit: {unit!r}")
    scale = _AMF_UNIT_TO_MM[unit]
    meshes = []
    for mesh in (el for el in root.iter() if _ltag(el) == "mesh"):
        pts_list = []
        for c in (el for el in mesh.iter() if _ltag(el) == "coordinates"):
            by_tag = {_ltag(ch): ch.text for ch in c}
            pts_list.append([float(by_tag[k]) for k in ("x", "y", "z")])
        pts = np.array(pts_list, dtype=float).reshape(-1, 3) * scale
        faces = []
        for t in (el for el in mesh.iter() if _ltag(el) == "triangle"):
            by_tag = {_ltag(ch): ch.text for ch in t}
            faces.append([int(by_tag[k]) for k in ("v1", "v2", "v3")])
        meshes.append(trimesh.Trimesh(pts, faces, process=False))
    return trimesh.util.concatenate(meshes) if meshes else trimesh.Trimesh()


def stl_kind(b):
    """'ascii' or 'binary' STL (a binary STL is 84 + 50 * n bytes with n in its header)."""
    if len(b) >= 84 and len(b) == 84 + 50 * int.from_bytes(b[80:84], "little"):
        return "binary"
    return "ascii" if b.lstrip()[:5].lower() == b"solid" else "unknown"


def _mesh_winding_stats(mesh, diag):
    """Compute local winding consistency, closedness (unpaired half-edges), duplicate faces,
    and normal flux over merged/quantized vertices so STL (unmerged), OBJ, OFF, etc. all work."""
    import numpy as np

    tris = np.asarray(mesh.triangles, dtype=float)
    if len(tris) == 0 or not np.isfinite(tris).all():
        return {
            "unique_faces": 0,
            "duplicate_faces": 0,
            "shared_edges": 0,
            "winding_consistent": False,
            "unpaired_half_edges": 0,
            "closed_consistent": False,
            "flux": np.zeros(3, dtype=float),
            "flux_ratio": 0.0,
        }
    e1 = tris[:, 1] - tris[:, 0]
    e2 = tris[:, 2] - tris[:, 0]
    cross = 0.5 * np.cross(e1, e2)
    areas = np.linalg.norm(cross, axis=1)
    total_area = float(areas.sum())
    flux = cross.sum(axis=0)
    flux_ratio = float(np.linalg.norm(flux)) / total_area if total_area > 0.0 else 0.0

    eps = max(diag * 1e-7, 1e-9)
    flat_pts = tris.reshape(-1, 3)
    origin = flat_pts.min(axis=0)
    q = np.ascontiguousarray(np.rint((flat_pts - origin) / eps).astype(np.int64))
    qv = q.view(np.dtype((np.void, q.dtype.itemsize * 3))).ravel()
    _, inv = np.unique(qv, return_inverse=True)
    fidx = inv.reshape(-1, 3)
    valid = (
        (fidx[:, 0] != fidx[:, 1])
        & (fidx[:, 1] != fidx[:, 2])
        & (fidx[:, 0] != fidx[:, 2])
    )
    fidx = fidx[valid]
    if len(fidx) == 0:
        return {
            "unique_faces": 0,
            "duplicate_faces": 0,
            "shared_edges": 0,
            "winding_consistent": False,
            "unpaired_half_edges": 0,
            "closed_consistent": False,
            "flux": flux,
            "flux_ratio": flux_ratio,
        }

    fsort = np.ascontiguousarray(np.sort(fidx, axis=1))
    fv = fsort.view(np.dtype((np.void, fsort.dtype.itemsize * 3))).ravel()
    unique_faces = len(np.unique(fv))
    duplicate_faces = len(fidx) - unique_faces

    u = np.concatenate([fidx[:, 0], fidx[:, 1], fidx[:, 2]])
    v = np.concatenate([fidx[:, 1], fidx[:, 2], fidx[:, 0]])
    lo = np.minimum(u, v)
    hi = np.maximum(u, v)
    edges_undir = np.ascontiguousarray(np.column_stack([lo, hi]))
    ev = edges_undir.view(np.dtype((np.void, edges_undir.dtype.itemsize * 2))).ravel()
    _, inv_e, counts_e = np.unique(ev, return_inverse=True, return_counts=True)
    pos_counts = np.bincount(inv_e, weights=(u < v), minlength=len(counts_e)).astype(
        np.int64
    )
    neg_counts = counts_e - pos_counts
    unpaired = int(np.abs(pos_counts - neg_counts).sum())
    two_face = counts_e == 2
    shared_edges = int(two_face.sum())
    winding_consistent = bool(np.all(pos_counts[two_face] == 1))
    closed_consistent = bool(
        unique_faces >= 4 and duplicate_faces == 0 and unpaired == 0
    )
    return {
        "unique_faces": unique_faces,
        "duplicate_faces": duplicate_faces,
        "shared_edges": shared_edges,
        "winding_consistent": winding_consistent,
        "unpaired_half_edges": unpaired,
        "closed_consistent": closed_consistent,
        "flux": flux,
        "flux_ratio": flux_ratio,
    }


def _check_mesh_winding(mg, mc, diag):
    """Require candidate local winding consistency and closedness when gold has it,
    aligning with show.py without false-failing legitimately open/non-manifold gold meshes."""
    import numpy as np

    wg = _mesh_winding_stats(mg, diag)
    wc = _mesh_winding_stats(mc, diag)
    if wg["duplicate_faces"] == 0 and wc["duplicate_faces"] > 0:
        return (
            False,
            f"inconsistent winding: {wc['duplicate_faces']} duplicate face(s)",
        )
    if wg["closed_consistent"]:
        if not wc["closed_consistent"] or not wc["winding_consistent"]:
            return (
                False,
                (
                    f"inconsistent winding (unpaired_half_edges={wc['unpaired_half_edges']}, "
                    f"winding_consistent={wc['winding_consistent']}, "
                    f"duplicate_faces={wc['duplicate_faces']})"
                ),
            )
        if wg["flux_ratio"] < 1e-3 and wc["flux_ratio"] > 1e-2:
            return (
                False,
                f"inconsistent winding (normal flux ratio {wc['flux_ratio']:.4f})",
            )
    elif wg["shared_edges"] > 0 and wg["winding_consistent"]:
        if not wc["winding_consistent"]:
            return False, "inconsistent local face winding"
        gnorm = float(np.linalg.norm(wg["flux"]))
        cnorm = float(np.linalg.norm(wc["flux"]))
        if (
            wg["flux_ratio"] > 0.1
            and gnorm > 0.0
            and cnorm > 0.0
            and float(np.dot(wg["flux"], wc["flux"])) < -0.5 * gnorm * cnorm
        ):
            return False, "inverted winding (reversed surface normal flux)"
    return True, "winding consistent"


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
            if c3g[0] != c3c[0] or c3g[2] != c3c[2]:
                return (
                    False,
                    f"3mf unit/metadata {(c3g[0], c3g[2])} != {(c3c[0], c3c[2])}"[:300],
                )
            if not _match_3mf_palettes(c3g[1], c3c[1]):
                return False, f"3mf colours {c3g[1]} != {c3c[1]}"[:300]
        if ext == "off" and not colours_match(colours_off(g), colours_off(c)):
            return False, "face colours differ (area per colour)"
    except Exception as e:  # noqa: BLE001
        return False, f"unreadable colours: {e}"
    if len(mg.faces) == 0 or len(mc.faces) == 0:
        return (len(mg.faces) == 0) == (len(mc.faces) == 0), "empty"
    diag = float(np.linalg.norm(mg.bounds[1] - mg.bounds[0])) or 1.0
    if ext == "3mf" and (c3g[3] or c3c[3]):
        ok_b, det_b = _match_3mf_bindings(c3g[3], c3c[3], diag)
        if not ok_b:
            return False, det_b
    if np.abs(mg.bounds - mc.bounds).max() > 1e-4 * diag:
        return False, f"bounds {mg.bounds.tolist()} != {mc.bounds.tolist()}"
    if abs(mg.area - mc.area) > 1e-4 * max(mg.area, 1e-9):
        return False, f"area {mg.area:.6g} != {mc.area:.6g}"
    vg, vc = abs(mg.volume), abs(mc.volume)
    if abs(vg - vc) > 1e-4 * max(vg, 1e-9) + 1e-9 * diag**3:
        return False, f"volume {vg:.6g} != {vc:.6g}"
    if abs(mg.volume) > 1e-6 * diag**3 and (mg.volume * mc.volume < 0):
        return (
            False,
            f"inverted winding (signed volume {mg.volume:.6g} vs {mc.volume:.6g})",
        )

    # Fast path for identical decoded geometry (e.g. different STL binary header or facet/vertex
    # ordering): avoids building heavy R-trees over 100k+ triangles when surfaces are identical.
    if len(mg.faces) == len(mc.faces):
        tg, tc = mg.triangles, mc.triangles
        if np.array_equal(tg, tc):
            return True, "hausdorff 0.00e+00 (identical triangles)"

        # Canonicalize each triangle's 3 vertices up to cyclic rotation (preserves winding), then sort.
        def _canon_tris(tris):
            flat = np.round(tris, 7) + 0.0  # canonicalize -0.0 -> +0.0
            a, b, c = flat[:, 0], flat[:, 1], flat[:, 2]

            def _lt3(p, q):
                return (p[:, 0] < q[:, 0]) | (
                    (p[:, 0] == q[:, 0])
                    & (
                        (p[:, 1] < q[:, 1])
                        | ((p[:, 1] == q[:, 1]) & (p[:, 2] < q[:, 2]))
                    )
                )

            # Rotate each triangle cyclically (preserving winding) so its smallest vertex is first
            b_lt_a = _lt3(b, a)
            m01 = np.where(b_lt_a[:, None], b, a)
            c_lt_m = _lt3(c, m01)
            r0 = np.concatenate([a, b, c], axis=1)
            r1 = np.concatenate([b, c, a], axis=1)
            r2 = np.concatenate([c, a, b], axis=1)
            best = np.where(c_lt_m[:, None], r2, np.where(b_lt_a[:, None], r1, r0))
            best = np.ascontiguousarray(best)
            bv = best.view(np.dtype((np.void, best.dtype.itemsize * 9))).ravel()
            return np.sort(bv)

        if np.array_equal(_canon_tris(tg), _canon_tris(tc)):
            return True, "hausdorff 0.00e+00 (identical triangle set)"

    ok_w, det_w = _check_mesh_winding(mg, mc, diag)
    if not ok_w:
        return False, det_w

    from scipy.spatial import cKDTree

    tol = 1e-3 * diag
    vg_uniq = np.unique(mg.vertices, axis=0)
    vc_uniq = np.unique(mc.vertices, axis=0)

    def one_way(a_verts, a_mesh, b_verts, b_mesh):
        samples = trimesh.sample.sample_surface(a_mesh, 3000, seed=1)[0]
        pts = np.vstack([a_verts, samples]) if len(a_verts) else samples
        if len(pts) == 0:
            return 0.0
        # Exact upper bound: dist(p, surface(B)) <= dist(p, vertices(B)). Any point within tol
        # of a vertex of B is guaranteed within tol of B's surface without R-tree queries.
        vdist, _ = cKDTree(b_verts).query(pts)
        far_mask = vdist > tol
        if not np.any(far_mask):
            return float(vdist.max())
        near_max = float(vdist[~far_mask].max()) if np.any(~far_mask) else 0.0
        far_pts = pts[far_mask]
        far_order = np.argsort(-vdist[far_mask])
        far_pts = far_pts[far_order]
        max_d = near_max
        batch_size = 4096
        for start in range(0, len(far_pts), batch_size):
            _, d, _ = trimesh.proximity.closest_point(
                b_mesh, far_pts[start : start + batch_size]
            )
            bmax = float(d.max())
            max_d = max(max_d, bmax)
            if max_d > tol:
                return max_d
        return max_d

    h1 = one_way(vg_uniq, mg, vc_uniq, mc) / diag
    if h1 > 1e-3:
        return False, f"hausdorff {h1:.2e}"
    h2 = one_way(vc_uniq, mc, vg_uniq, mg) / diag
    h = max(h1, h2)
    return h <= 1e-3, f"hausdorff {h:.2e}"


# ------------------------------------------------------------------ 2D
def _symdiff_balanced(geoms):
    """Associative balanced pairwise symmetric_difference reduction (O(N log N) overlays)."""
    items = [g for g in geoms if g is not None and not g.is_empty]
    if not items:
        return None
    while len(items) > 1:
        nxt = []
        for i in range(0, len(items), 2):
            if i + 1 < len(items):
                nxt.append(items[i].symmetric_difference(items[i + 1]))
            else:
                nxt.append(items[i])
        items = nxt
    return items[0]


def dxf_extract(b):
    """Extract 2D polygon geometry and any extra/non-polygonized modelspace entities from DXF."""
    import collections
    import itertools

    import ezdxf
    from shapely.geometry import LineString, Polygon
    from shapely.ops import polygonize, unary_union
    from shapely.prepared import prep

    with tempfile.NamedTemporaryFile(suffix=".dxf") as f:
        f.write(b)
        f.flush()
        doc = ezdxf.readfile(f.name)
    rings = []
    raw_rings = []
    line_segs = []
    extras = collections.Counter()

    def _add_ring(pts):
        rings.append(Polygon(pts).buffer(0))
        closed_pts = pts if pts[0] == pts[-1] else [*pts, pts[0]]
        raw_rings.append(LineString(closed_pts))

    for e in doc.modelspace():
        etype = e.dxftype()
        if etype == "LWPOLYLINE":
            if getattr(e, "has_arc", False):
                pts = [(float(p.x), float(p.y)) for p in e.flattening(distance=1e-2)]
            else:
                pts = [(float(p[0]), float(p[1])) for p in e.get_points()]
            is_closed = bool(e.closed) or (
                len(pts) >= 4
                and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) <= 1e-5
            )
            if is_closed and len(pts) >= 3:
                _add_ring(pts)
            elif len(pts) >= 2:
                for p0, p1 in itertools.pairwise(pts):
                    line_segs.append(LineString([p0, p1]))
            else:
                extras[etype] += 1
        elif etype == "POLYLINE":
            has_bulge = any(
                abs(float(getattr(v.dxf, "bulge", 0.0))) > 1e-9 for v in e.vertices
            )
            if has_bulge and hasattr(e, "flattening"):
                pts = [(float(p.x), float(p.y)) for p in e.flattening(distance=1e-2)]
            else:
                pts = [
                    (float(v.dxf.location[0]), float(v.dxf.location[1]))
                    for v in e.vertices
                ]
            is_closed = bool(e.is_closed) or (
                len(pts) >= 4
                and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) <= 1e-5
            )
            if is_closed and len(pts) >= 3:
                _add_ring(pts)
            elif len(pts) >= 2:
                for p0, p1 in itertools.pairwise(pts):
                    line_segs.append(LineString([p0, p1]))
            else:
                extras[etype] += 1
        elif etype == "CIRCLE":
            cx, cy = float(e.dxf.center.x), float(e.dxf.center.y)
            r = abs(float(e.dxf.radius))
            if r > 0:
                pts = [
                    (
                        cx + r * math.cos(2 * math.pi * i / 64),
                        cy + r * math.sin(2 * math.pi * i / 64),
                    )
                    for i in range(64)
                ]
                _add_ring(pts)
            else:
                extras[etype] += 1
        elif etype == "LINE":
            s, t = e.dxf.start, e.dxf.end
            line_segs.append(
                LineString([(float(s.x), float(s.y)), (float(t.x), float(t.y))])
            )
        elif etype in ("ARC", "ELLIPSE", "SPLINE"):
            try:
                pts = [(float(p.x), float(p.y)) for p in e.flattening(distance=1e-2)]
            except Exception:  # noqa: BLE001
                extras[etype] += 1
                continue
            if (
                len(pts) >= 3
                and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) <= 1e-4
            ):
                _add_ring(pts)
            elif len(pts) >= 2:
                for p0, p1 in itertools.pairwise(pts):
                    line_segs.append(LineString([p0, p1]))
            else:
                extras[etype] += 1
        else:
            extras[etype] += 1
    line_geom = None
    polys = []
    if line_segs:
        polys = [p.buffer(0) for p in polygonize(line_segs) if not p.is_empty]
        if polys:
            # polygonize() returns minimal planar faces (outer ring AND its hole face). Apply
            # even-odd nesting depth over each face's exterior so holes are excluded rather than
            # filled back in by symmetric_difference.
            exteriors = [Polygon(p.exterior) for p in polys]
            ext_bounds = [e.bounds for e in exteriors]
            ext_preps = [prep(e) for e in exteriors]
            kept = []
            for i, p in enumerate(polys):
                pt = p.representative_point()
                px, py = pt.x, pt.y
                depth = sum(
                    1
                    for j, (bx0, by0, bx1, by1) in enumerate(ext_bounds)
                    if j != i
                    and bx0 <= px <= bx1
                    and by0 <= py <= by1
                    and ext_preps[j].contains(pt)
                )
                if depth % 2 == 0:
                    kept.append(p)
            line_geom = unary_union(kept) if kept else None
    # even-odd: balanced pairwise symmetric difference of all rings, then combine with line faces
    acc = _symdiff_balanced(rings)
    if line_geom is not None and not line_geom.is_empty:
        acc = line_geom if acc is None else acc.symmetric_difference(line_geom)
    geom = acc if acc is not None else unary_union([])
    geom_boundary = geom.boundary if not geom.is_empty else unary_union([])
    geom_buf = (
        geom_boundary.buffer(1e-5, quad_segs=2) if not geom_boundary.is_empty else None
    )
    geom_buf_prep = prep(geom_buf) if geom_buf is not None else None
    open_count = 0
    interior_count = 0
    ring_interior = 0
    if line_segs:
        poly_boundary = (
            unary_union([p.boundary for p in polys]) if polys else unary_union([])
        )
        poly_buf = (
            poly_boundary.buffer(1e-5, quad_segs=2)
            if not poly_boundary.is_empty
            else None
        )
        poly_buf_prep = prep(poly_buf) if poly_buf is not None else None
        for seg in line_segs:
            if poly_buf is None or (
                not poly_buf_prep.covers(seg) and seg.difference(poly_buf).length > 1e-4
            ):
                open_count += 1
            elif geom_buf is None or (
                not geom_buf_prep.covers(seg) and seg.difference(geom_buf).length > 1e-4
            ):
                interior_count += 1
        if open_count:
            extras["OPEN_SEGMENTS"] += open_count
        if interior_count:
            extras["INTERIOR_SEGMENTS"] += interior_count
    if raw_rings:
        for r, raw_r in zip(rings, raw_rings):
            # Check raw polyline ring segments BEFORE Polygon(...).buffer(0) strips retraced
            # zero-area excursions (e.g. (5,0)->(5,-50)->(5,0)) or collapsed rings.
            has_extra = (
                raw_r.length > 1e-4
                and (
                    geom_buf is None
                    or (
                        not geom_buf_prep.covers(raw_r)
                        and raw_r.difference(geom_buf).length > 1e-4
                    )
                )
            ) or (
                not r.is_empty
                and (
                    geom_buf is None
                    or (
                        not geom_buf_prep.covers(r.boundary)
                        and r.boundary.difference(geom_buf).length > 1e-4
                    )
                )
            )
            if has_extra:
                ring_interior += 1
        if ring_interior:
            extras["INTERIOR_SEGMENTS"] += ring_interior
    if (
        (line_segs or raw_rings)
        and not open_count
        and not interior_count
        and not ring_interior
        and not geom.is_empty
    ):
        total_drawn_len = sum(seg.length for seg in line_segs) + sum(
            raw_r.length for raw_r in raw_rings
        )
        if total_drawn_len > geom_boundary.length * (1.0 + 1e-3) + 1e-4:
            extras["DUPLICATE_SEGMENTS"] += 1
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


_SVG_UNIT_TO_MM = {
    "mm": 1.0,
    "cm": 10.0,
    "in": 25.4,
    "pt": 25.4 / 72.0,
    "pc": 25.4 / 6.0,
    "px": 25.4 / 96.0,
    "": None,
}
_SVG_DIM_RE = __import__("re").compile(
    r"^\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)\s*([a-zA-Z%]*)\s*$"
)
_SVG_DRAW_TAGS = frozenset(
    {"path", "polygon", "polyline", "rect", "circle", "ellipse", "line"}
)
_PDF_SIZE_RE = __import__("re").compile(
    r"([+-]?\d+(?:\.\d+)?)\s*x\s*([+-]?\d+(?:\.\d+)?)\s*pts"
)


def _parse_svg_dim(raw):
    if raw is None:
        return None, None
    m = _SVG_DIM_RE.match(raw)
    if not m:
        return None, None
    val = float(m.group(1))
    if not math.isfinite(val):
        return None, None
    unit = m.group(2).lower()
    if unit in _SVG_UNIT_TO_MM and _SVG_UNIT_TO_MM[unit] is not None:
        return val * _SVG_UNIT_TO_MM[unit], "mm"
    return val, unit


_SVG_PATH_TOKEN_RE = __import__("re").compile(
    r"[MmLlHhVvCcSsQqTtAaZz]|[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?"
)
_SVG_NUM_RE = __import__("re").compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")


def _svg_path_has_geometry(d):
    """True only when an SVG path contains a drawing command with non-zero geometric span."""
    tokens = _SVG_PATH_TOKEN_RE.findall(d)
    if not tokens:
        return False
    cx = cy = sx = sy = 0.0
    has_pt = False
    cmd = None
    i = 0
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        if len(tok) == 1 and tok.isalpha():
            cmd = tok
            i += 1
            if cmd in ("Z", "z"):
                cx, cy = sx, sy
                cmd = None
            continue
        if cmd is None:
            return False
        try:
            if cmd in ("M", "m"):
                if i + 1 >= n:
                    break
                x, y = float(tokens[i]), float(tokens[i + 1])
                i += 2
                if not (math.isfinite(x) and math.isfinite(y)):
                    return False
                if cmd == "m" and has_pt:
                    cx += x
                    cy += y
                else:
                    cx, cy = x, y
                sx, sy = cx, cy
                has_pt = True
                # Per SVG spec, additional coordinate pairs after M/m are implicit L/l
                cmd = "l" if cmd == "m" else "L"
            elif cmd in ("L", "l", "T", "t"):
                if i + 1 >= n:
                    break
                x, y = float(tokens[i]), float(tokens[i + 1])
                i += 2
                if not (math.isfinite(x) and math.isfinite(y)):
                    return False
                nx, ny = (cx + x, cy + y) if cmd.islower() else (x, y)
                if has_pt and (nx != cx or ny != cy):
                    return True
                cx, cy = nx, ny
                has_pt = True
            elif cmd in ("H", "h"):
                x = float(tokens[i])
                i += 1
                if not math.isfinite(x):
                    return False
                nx = cx + x if cmd == "h" else x
                if has_pt and nx != cx:
                    return True
                cx = nx
                has_pt = True
            elif cmd in ("V", "v"):
                y = float(tokens[i])
                i += 1
                if not math.isfinite(y):
                    return False
                ny = cy + y if cmd == "v" else y
                if has_pt and ny != cy:
                    return True
                cy = ny
                has_pt = True
            elif cmd in ("C", "c"):
                if i + 5 >= n:
                    break
                vals = [float(tokens[i + k]) for k in range(6)]
                i += 6
                if not all(math.isfinite(v) for v in vals):
                    return False
                pts = (
                    [
                        (cx + vals[0], cy + vals[1]),
                        (cx + vals[2], cy + vals[3]),
                        (cx + vals[4], cy + vals[5]),
                    ]
                    if cmd == "c"
                    else [(vals[0], vals[1]), (vals[2], vals[3]), (vals[4], vals[5])]
                )
                if has_pt and any(px != cx or py != cy for px, py in pts):
                    return True
                cx, cy = pts[-1]
                has_pt = True
            elif cmd in ("S", "s", "Q", "q"):
                if i + 3 >= n:
                    break
                vals = [float(tokens[i + k]) for k in range(4)]
                i += 4
                if not all(math.isfinite(v) for v in vals):
                    return False
                pts = (
                    [(cx + vals[0], cy + vals[1]), (cx + vals[2], cy + vals[3])]
                    if cmd.islower()
                    else [(vals[0], vals[1]), (vals[2], vals[3])]
                )
                if has_pt and any(px != cx or py != cy for px, py in pts):
                    return True
                cx, cy = pts[-1]
                has_pt = True
            elif cmd in ("A", "a"):
                if i + 6 >= n:
                    break
                vals = [float(tokens[i + k]) for k in range(7)]
                i += 7
                if not all(math.isfinite(v) for v in vals):
                    return False
                nx, ny = (
                    (cx + vals[5], cy + vals[6]) if cmd == "a" else (vals[5], vals[6])
                )
                if has_pt and (nx != cx or ny != cy):
                    return True
                cx, cy = nx, ny
                has_pt = True
            else:
                return False
        except ValueError:
            return False
    return False


def _svg_el_has_geometry(el):
    tag = _ltag(el)
    if tag not in _SVG_DRAW_TAGS:
        return False
    if tag == "path":
        return _svg_path_has_geometry(el.attrib.get("d", ""))
    if tag in ("polygon", "polyline"):
        nums = [float(x) for x in _SVG_NUM_RE.findall(el.attrib.get("points", ""))]
        if len(nums) < 4:
            return False
        pts = [(nums[k], nums[k + 1]) for k in range(0, len(nums) - 1, 2)]
        return len(set(pts)) >= 2
    if tag == "rect":
        w, _ = _parse_svg_dim(el.attrib.get("width"))
        h, _ = _parse_svg_dim(el.attrib.get("height"))
        return w is not None and h is not None and w > 0 and h > 0
    if tag == "circle":
        r, _ = _parse_svg_dim(el.attrib.get("r"))
        return r is not None and r > 0
    if tag == "ellipse":
        rx, _ = _parse_svg_dim(el.attrib.get("rx"))
        ry, _ = _parse_svg_dim(el.attrib.get("ry"))
        return rx is not None and ry is not None and rx > 0 and ry > 0
    if tag == "line":
        x1, _ = _parse_svg_dim(el.attrib.get("x1", "0"))
        y1, _ = _parse_svg_dim(el.attrib.get("y1", "0"))
        x2, _ = _parse_svg_dim(el.attrib.get("x2", "0"))
        y2, _ = _parse_svg_dim(el.attrib.get("y2", "0"))
        return None not in (x1, y1, x2, y2) and (x1 != x2 or y1 != y2)
    return False


def svg_metadata(b):
    """Extract physical dimensions, viewBox, and non-empty vector/image element counts from an SVG."""
    import re
    import xml.etree.ElementTree as ET

    root = ET.fromstring(b)
    if _ltag(root) != "svg":
        raise ValueError(f"root tag is <{_ltag(root)}>, expected <svg>")
    w = _parse_svg_dim(root.attrib.get("width"))
    h = _parse_svg_dim(root.attrib.get("height"))
    vb_raw = root.attrib.get("viewBox")
    vb = None
    if vb_raw is not None:
        parts = re.split(r"[\s,]+", vb_raw.strip())
        if len(parts) != 4:
            raise ValueError(f"invalid SVG viewBox: {vb_raw!r}")
        vb = [float(p) for p in parts]
        if not all(math.isfinite(v) for v in vb):
            raise ValueError(f"non-finite SVG viewBox: {vb_raw!r}")
    draw_count = sum(1 for el in root.iter() if _svg_el_has_geometry(el))
    image_count = sum(1 for el in root.iter() if _ltag(el) == "image")
    return {
        "width": w,
        "height": h,
        "width_raw": root.attrib.get("width"),
        "height_raw": root.attrib.get("height"),
        "viewBox": vb,
        "viewBox_raw": vb_raw,
        "drawable": draw_count,
        "images": image_count,
    }


def cmp_svg_metadata(g, c, tol=1e-3):
    try:
        mg = svg_metadata(g)
    except Exception as e:  # noqa: BLE001
        return None, f"gold SVG metadata unreadable ({e})"
    try:
        mc = svg_metadata(c)
    except Exception as e:  # noqa: BLE001
        return False, f"candidate SVG metadata unreadable: {e}"
    for axis in ("width", "height"):
        gv, gu = mg[axis]
        cv, cu = mc[axis]
        if (gv is None) != (cv is None) or gu != cu:
            return False, f"svg {axis} {mc[axis + '_raw']!r} != {mg[axis + '_raw']!r}"
        if gv is not None and cv is not None and abs(gv - cv) > tol * max(1.0, abs(gv)):
            return False, f"svg {axis} {mc[axis + '_raw']!r} != {mg[axis + '_raw']!r}"
    if (mg["viewBox"] is None) != (mc["viewBox"] is None):
        return False, f"svg viewBox {mc['viewBox_raw']!r} != {mg['viewBox_raw']!r}"
    if mg["viewBox"] is not None and mc["viewBox"] is not None:
        scale = max(1.0, abs(mg["viewBox"][2]), abs(mg["viewBox"][3]))
        if any(abs(a - b) > tol * scale for a, b in zip(mg["viewBox"], mc["viewBox"])):
            return False, f"svg viewBox {mc['viewBox_raw']!r} != {mg['viewBox_raw']!r}"
    if mg["images"] == 0 and mc["images"] > 0:
        return False, "svg contains embedded raster <image> where gold is vector-only"
    if (mg["drawable"] > 0) != (mc["drawable"] > 0):
        return (
            False,
            f"svg vector element count {mc['drawable']} vs gold {mg['drawable']}",
        )
    return True, "svg metadata ok"


def parse_pdfinfo(text):
    """Parse pdfinfo stdout into normalized page count, page size, rotation, and metadata fields."""
    info = {
        "pages": None,
        "page_size": None,
        "page_rot": None,
        "title": "",
        "author": "",
        "subject": "",
        "keywords": "",
    }
    for ln in text.splitlines():
        if ":" not in ln:
            continue
        k, v = ln.split(":", 1)
        k = k.strip().lower()
        v = v.strip()
        if k == "pages":
            try:
                info["pages"] = int(v)
            except ValueError:
                pass
        elif k == "page size":
            m = _PDF_SIZE_RE.search(v)
            if m:
                info["page_size"] = (float(m.group(1)), float(m.group(2)))
        elif k == "page rot":
            try:
                info["page_rot"] = int(v)
            except ValueError:
                pass
        elif k in ("title", "author", "subject", "keywords"):
            info[k] = v
    return info


def pdf_metadata(b):
    p = subprocess.run(
        ["pdfinfo", "-"], input=b, capture_output=True, timeout=30, check=True
    )
    return parse_pdfinfo(p.stdout.decode("utf-8", errors="replace"))


def cmp_pdf_metadata(g, c, size_tol_pts=0.5):
    try:
        mg = pdf_metadata(g)
    except subprocess.TimeoutExpired as e:
        raise GraderError(f"gold pdfinfo timed out: {e}") from e
    except Exception as e:  # noqa: BLE001
        return None, f"gold pdfinfo unreadable ({e})"
    try:
        mc = pdf_metadata(c)
    except Exception as e:  # noqa: BLE001
        return False, f"candidate pdfinfo unreadable: {e}"
    if mg["pages"] != mc["pages"]:
        return False, f"pdf pages {mc['pages']} != {mg['pages']}"
    if (mg["page_size"] is None) != (mc["page_size"] is None):
        return False, f"pdf page size {mc['page_size']} != {mg['page_size']}"
    if (
        mg["page_size"] is not None
        and mc["page_size"] is not None
        and (
            abs(mg["page_size"][0] - mc["page_size"][0]) > size_tol_pts
            or abs(mg["page_size"][1] - mc["page_size"][1]) > size_tol_pts
        )
    ):
        return False, f"pdf page size {mc['page_size']} != {mg['page_size']}"
    if mg["page_rot"] != mc["page_rot"]:
        return False, f"pdf page rotation {mc['page_rot']} != {mg['page_rot']}"
    for field in ("title", "author", "subject", "keywords"):
        if mg[field] != mc[field]:
            return False, f"pdf {field} {mc[field]!r} != {mg[field]!r}"
    return True, "pdf metadata ok"


def raster(b, ext, w=600):
    from PIL import Image

    with tempfile.TemporaryDirectory() as td:
        src = os.path.join(td, "in." + ext)
        with open(src, "wb") as fh:
            fh.write(b)
        if ext == "svg":
            subprocess.run(
                [
                    "rsvg-convert",
                    "-w",
                    str(w),
                    "-b",
                    "#808080",
                    "-o",
                    f"{td}/o.png",
                    src,
                ],
                check=True,
                capture_output=True,
                timeout=60,
            )
            p = f"{td}/o.png"
        else:
            subprocess.run(
                ["pdftoppm", "-png", "-r", "50", "-singlefile", src, f"{td}/o"],
                check=True,
                capture_output=True,
                timeout=60,
            )
            p = f"{td}/o.png"
        return Image.open(p).convert("RGB").copy()


def raster_pdf_pages(b):
    """Render every page of a PDF to RGB PIL Images in page order."""
    import re

    from PIL import Image

    with tempfile.TemporaryDirectory() as td:
        src = os.path.join(td, "in.pdf")
        with open(src, "wb") as fh:
            fh.write(b)
        subprocess.run(
            ["pdftoppm", "-png", "-r", "50", src, f"{td}/o"],
            check=True,
            capture_output=True,
            timeout=60,
        )
        pngs = [f for f in os.listdir(td) if f.startswith("o-") and f.endswith(".png")]
        pngs.sort(key=lambda fn: int(re.search(r"(\d+)\.png$", fn).group(1)))
        if not pngs:
            raise ValueError("pdftoppm produced no pages")
        return [Image.open(os.path.join(td, fn)).convert("RGB").copy() for fn in pngs]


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
    if ext == "svg":
        ok_m, det_m = cmp_svg_metadata(g, c)
        if ok_m is False:
            return False, det_m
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

    # PDF: verify page count, physical page size, rotation, and requested metadata, then every page
    ok_m, det_m = cmp_pdf_metadata(g, c)
    if ok_m is False:
        return False, det_m
    pgs_g = None
    for attempt in range(2):
        try:
            pgs_g = raster_pdf_pages(g)
            break
        except subprocess.TimeoutExpired as e:
            if attempt == 1:
                raise GraderError(f"gold pdf rasterization timed out: {e}") from e
        except Exception as e:  # noqa: BLE001
            return g == c, f"gold unreadable ({e})"
    try:
        pgs_c = raster_pdf_pages(c)
    except Exception as e:  # noqa: BLE001
        return False, f"unreadable: {e}"
    if len(pgs_g) != len(pgs_c):
        return False, f"pdf page count {len(pgs_c)} != {len(pgs_g)}"
    last_det = "pdf ok"
    for idx, (ig, ic) in enumerate(zip(pgs_g, pgs_c), 1):
        ok_p, det_p = cmp_image(ig, ic, 0.99, 0.05)
        if not ok_p:
            return False, f"page {idx}: {det_p}"
        last_det = det_p
    return True, last_det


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
        return (
            False,
            f"candidate: animated/multi-frame PNG ({c_frames} frames) vs static gold",
        )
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
    if ext in EXACT_TEXT:
        return cmp_text(g, c, allow_numeric_tol=False)
    if ext in ("json", "param"):
        return cmp_text(g, c, strict_json=True)
    return cmp_text(g, c)


if __name__ == "__main__":
    import sys

    a, b = sys.argv[1], sys.argv[2]
    with open(a, "rb") as fa, open(b, "rb") as fb:
        print(compare(os.path.basename(a), fa.read(), fb.read()))
