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
import struct
import subprocess
import tempfile
import zipfile
import zlib


class GraderError(RuntimeError):
    """Failure inside the grader itself (not a candidate mismatch)."""


TEXT = {"echo", "ast", "csg", "term", "param", "deps", "scad", "pov", "txt"}
EXACT_TEXT = {"scad", "deps"}
TIMESTAMP_TEXT_EXTS = frozenset({"csg", "ast", "term"})
TIMESTAMP_TEXT_NAMES = frozenset({"csg-tree.txt", "csg-products.txt", "ast.txt"})
NUMERIC_TOL_TEXT_NAMES = frozenset(
    {
        "messages.txt",
        "summary.txt",
        "render-stderr.txt",
        "csg-tree.txt",
        "csg-products.txt",
        "ast.txt",
    }
)
MESH = {"stl", "off", "obj", "wrl", "amf", "3mf", "pov", "asciistl", "binstl"}
# summary JSON: top-level sections emitted by OpenSCAD --summary-file
SUMMARY_TOP_KEYS = frozenset(
    {"time", "cache", "camera", "geometry", "bounding_box", "area"}
)
SUMMARY_DICT_KEYS = frozenset({"time", "cache", "camera", "geometry", "bounding_box"})
# summary JSON: counts inside geometry that depend on the triangulation, not on the shape.
# Core counts (vertices, facets) must be present whenever present in gold; representation-specific
# counts (edges, halfedges, halffacets, triangles) vary across CGAL vs Manifold/clean-room kernels
# and are validated whenever present.
SUMMARY_GEOM_CORE = frozenset({"vertices", "facets"})
SUMMARY_GEOM_SKIP = frozenset(
    {"vertices", "facets", "edges", "halfedges", "halffacets", "triangles"}
)
SUMMARY_TOP_SKIP = frozenset({"cache", "time"})
SUMMARY_TIME_KEYS = frozenset(
    {"time", "total", "milliseconds", "seconds", "minutes", "hours"}
)
VOLATILE_NUM = "<VOLATILE_NUM>"
VOLATILE_TIME = "<VOLATILE_TIME>"
SUMMARY_TIME_STR_RE = __import__("re").compile(r"^\d+:\d{2}:\d{2}\.\d{3}$")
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


def _is_nonneg_finite_num(v):
    return (
        not isinstance(v, bool)
        and isinstance(v, (int, float))
        and math.isfinite(v)
        and v >= 0
    )


def _is_nonneg_int(v):
    return not isinstance(v, bool) and isinstance(v, int) and v >= 0


def _mask_summary_time(obj, *, allow_sentinel=False):
    """Validate a summary JSON 'time' dict strictly and mask volatile leaf values to VOLATILE_TIME.

    Requires the exact 6-field OpenSCAD timing schema (time, total, milliseconds, seconds,
    minutes, hours); sentinels (VOLATILE_TIME) are permitted only for trusted gold recordings
    (allow_sentinel=True), never for candidate outputs.
    """
    if not isinstance(obj, dict) or set(obj.keys()) != SUMMARY_TIME_KEYS:
        return None
    out = {}
    for k, v in obj.items():
        if k == "time":
            if isinstance(v, str) and (
                bool(SUMMARY_TIME_STR_RE.match(v))
                or (allow_sentinel and v == VOLATILE_TIME)
            ):
                out[k] = VOLATILE_TIME
            else:
                return None
        elif _is_nonneg_finite_num(v) or (allow_sentinel and v == VOLATILE_TIME):
            out[k] = VOLATILE_TIME
        else:
            return None
    return out


def _mask_summary_cache(obj, *, allow_sentinel=False):
    """Validate a summary JSON 'cache' dict strictly and mask volatile numeric values to VOLATILE_NUM."""
    if not isinstance(obj, dict) or not obj:
        return None
    out = {}
    for k, v in obj.items():
        if isinstance(v, dict):
            sub = _mask_summary_cache(v, allow_sentinel=allow_sentinel)
            if sub is None:
                return None
            out[k] = sub
        elif _is_nonneg_finite_num(v) or (allow_sentinel and v == VOLATILE_NUM):
            out[k] = VOLATILE_NUM
        else:
            return None
    return out


def _bbox_is_nonempty(bb):
    """True when a summary bounding_box dict describes a positive-extent geometry."""
    if not isinstance(bb, dict):
        return False
    sz = bb.get("size")
    if isinstance(sz, list) and any(
        not isinstance(v, bool)
        and isinstance(v, (int, float))
        and math.isfinite(v)
        and v > 0
        for v in sz
    ):
        return True
    mn, mx = bb.get("min"), bb.get("max")
    if isinstance(mn, list) and isinstance(mx, list) and len(mn) == len(mx):
        return any(
            not isinstance(a, bool)
            and not isinstance(b, bool)
            and isinstance(a, (int, float))
            and isinstance(b, (int, float))
            and math.isfinite(a)
            and math.isfinite(b)
            and b > a
            for a, b in zip(mn, mx)
        )
    return False


def _cmp_summary_geom(ag, bg, rel=1e-6, *, nonempty_hint=False):
    """Compare summary 'geometry' dicts: exact non-volatile fields, required volatile ints masked.

    Preserves triangulation flexibility across backends while requiring strictly positive counts
    whenever gold reports a nonempty mesh/bounding box (and preserving 0 == 0 for empty models).
    """
    if not isinstance(ag, dict) or not isinstance(bg, dict):
        return False
    ka_exact = ag.keys() - SUMMARY_GEOM_SKIP
    kb_exact = bg.keys() - SUMMARY_GEOM_SKIP
    if ka_exact != kb_exact:
        return False
    for k in ka_exact:
        if not _cmp_json_inner(ag[k], bg[k], rel):
            return False
    ka_vol = ag.keys() & SUMMARY_GEOM_SKIP
    kb_vol = bg.keys() & SUMMARY_GEOM_SKIP
    # Core mesh counts (vertices, facets) present in gold MUST be present in candidate.
    if not ((ka_vol & SUMMARY_GEOM_CORE) <= kb_vol):
        return False
    for k in ka_vol:
        if not (_is_nonneg_int(ag[k]) or ag[k] == VOLATILE_NUM):
            return False
    for k in kb_vol:
        if not _is_nonneg_int(bg[k]):
            return False
    gold_nonempty = bool(
        nonempty_hint
        or _bbox_is_nonempty(ag.get("bounding_box"))
        or any(isinstance(ag[k], int) and ag[k] > 0 for k in ka_vol)
    )
    for k in kb_vol:
        gv = ag.get(k)
        cv = bg[k]
        if isinstance(gv, int):
            if gv > 0 and cv <= 0:
                return False
            if gv == 0 and cv != 0:
                return False
        elif gold_nonempty and cv <= 0:
            return False
    return True


def cmp_json(a, b, rel=1e-6, *, allow_legacy_extra_time=False):
    # Legacy already-recorded '--summary time' gold summaries had 'time' stripped to '{}' by
    # older record.py: allow a valid 6-field candidate {"time": {...}} ONLY when the caller
    # confirms --summary time/all was actually requested (allow_legacy_extra_time=True).
    if (
        allow_legacy_extra_time
        and a == {}
        and is_summary_json(b)
        and set(b.keys()) == {"time"}
        and _mask_summary_time(b["time"], allow_sentinel=False) is not None
    ):
        return True
    if is_summary_json(a) and is_summary_json(b):
        # Every section present in gold MUST be present in candidate.
        if not (a.keys() <= b.keys()):
            return False
        extra = b.keys() - a.keys()
        # Allow extra 'time' in candidate ONLY when the caller confirms --summary time/all was
        # requested against a legacy gold recording that had 'time' stripped, and still validate
        # candidate's 6-field 'time' structure strictly.
        if extra and (
            not allow_legacy_extra_time
            or extra != {"time"}
            or _mask_summary_time(b["time"], allow_sentinel=False) is None
        ):
            return False
        top_nonempty = _bbox_is_nonempty(a.get("bounding_box"))
        for k in a:
            if k == "time":
                ma = _mask_summary_time(a["time"], allow_sentinel=True)
                mb = _mask_summary_time(b["time"], allow_sentinel=False)
                if ma is None or mb is None or not _cmp_json_inner(ma, mb, rel):
                    return False
            elif k == "cache":
                ma = _mask_summary_cache(a["cache"], allow_sentinel=True)
                mb = _mask_summary_cache(b["cache"], allow_sentinel=False)
                if ma is None or mb is None or not _cmp_json_inner(ma, mb, rel):
                    return False
            elif k == "geometry":
                if not _cmp_summary_geom(
                    a["geometry"], b["geometry"], rel, nonempty_hint=top_nonempty
                ):
                    return False
            elif not _cmp_json_inner(a[k], b[k], rel):
                return False
        return True
    return _cmp_json_inner(a, b, rel)


# import()/surface() in CSG and AST dumps print the imported file's modification time
TIMESTAMP = __import__("re").compile(rb"timestamp = -?\d+")
_TS_OUTER_TOK = __import__("re").compile(
    rb'(?P<str>"(?:\\.|[^"\\])*")'
    rb"|(?P<lcom>//[^\n]*)"
    rb"|(?P<bcom>/\*.*?\*/)"
    rb"|(?P<call>\b(?:import(?:_[A-Za-z0-9]+)?|surface)\s*\()",
    __import__("re").DOTALL,
)
_TS_INNER_TOK = __import__("re").compile(
    rb'(?P<str>"(?:\\.|[^"\\])*")'
    rb"|(?P<lcom>//[^\n]*)"
    rb"|(?P<bcom>/\*.*?\*/)"
    rb"|(?P<open>\()"
    rb"|(?P<close>\))"
    rb"|(?P<ts>(?<=[,(])\s*timestamp\s*=\s*-?\d+(?=\s*[,)]))",
    __import__("re").DOTALL,
)
_TS_VAL_RE = __import__("re").compile(rb"(timestamp\s*=\s*)-?\d+$")


def _normalize_timestamps(b):
    """Normalize OpenSCAD's generated import*(..., timestamp = <epoch>) / surface(..., timestamp = <epoch>)
    arguments outside double-quoted strings and comments."""
    if b"timestamp" not in b:
        return b
    out = []
    pos = 0
    n = len(b)
    while pos < n:
        m = _TS_OUTER_TOK.search(b, pos)
        if not m:
            out.append(b[pos:])
            break
        out.append(b[pos : m.end()])
        pos = m.end()
        if m.group("call") is None:
            continue
        depth = 1
        while pos < n and depth > 0:
            im = _TS_INNER_TOK.search(b, pos)
            if not im:
                out.append(b[pos:])
                pos = n
                break
            out.append(b[pos : im.start()])
            tok = im.group(0)
            if im.group("open") is not None:
                depth += 1
                out.append(tok)
            elif im.group("close") is not None:
                depth -= 1
                out.append(tok)
            elif im.group("ts") is not None and depth == 1:
                out.append(_TS_VAL_RE.sub(rb"\g<1>T", tok))
            else:
                out.append(tok)
            pos = im.end()
    return b"".join(out)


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


DIAGNOSTIC_TRACE_NAMES = frozenset(
    {"messages.txt", "summary.txt", "render-stderr.txt", "stderr.txt"}
)


def cmp_text(
    g,
    c,
    *,
    allow_numeric_tol=True,
    strict_json=False,
    normalize_timestamp=True,
    normalize_trace=True,
    allow_legacy_extra_time=False,
):
    if normalize_timestamp and not strict_json:
        g, c = _normalize_timestamps(g), _normalize_timestamps(c)
    if normalize_trace and not strict_json:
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
                return (
                    cmp_json(
                        jg,
                        jc,
                        1e-4,
                        allow_legacy_extra_time=allow_legacy_extra_time,
                    ),
                    "json",
                )
        if numbers_close(g, c):
            return True, "numbers within tolerance"
        try:
            jg = json.loads(g)
            jc = json.loads(c, parse_constant=_reject_json_constant)
            return (
                cmp_json(
                    jg,
                    jc,
                    1e-4,
                    allow_legacy_extra_time=allow_legacy_extra_time,
                ),
                "json",
            )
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
def _validate_obj(b):
    """Validate Wavefront OBJ v/vt/vn declarations and f index bounds (including negative indices)."""
    if b"\x00" in b:
        raise ValueError("OBJ file contains NUL bytes")
    txt = b.decode("utf-8", errors="replace")
    nv = 0
    nvt = 0
    nvn = 0
    pending = ""
    for raw_line in txt.splitlines():
        if pending:
            raw_line = pending + raw_line
            pending = ""
        if raw_line.endswith("\\") and "#" not in raw_line:
            pending = raw_line[:-1] + " "
            continue
        s = raw_line.split("#", 1)[0].strip()
        if not s:
            continue
        parts = s.split()
        cmd = parts[0]
        if cmd == "v":
            if len(parts) < 4:
                raise ValueError("OBJ malformed vertex")
            try:
                x, y, z = float(parts[1]), float(parts[2]), float(parts[3])
            except ValueError as e:
                raise ValueError("OBJ non-numeric vertex") from e
            if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
                raise ValueError("OBJ non-finite vertex")
            nv += 1
        elif cmd == "vt":
            if len(parts) < 2:
                raise ValueError("OBJ malformed texcoord")
            try:
                tcoords = [float(c) for c in parts[1:]]
            except ValueError as e:
                raise ValueError("OBJ non-numeric texcoord") from e
            if not all(math.isfinite(c) for c in tcoords):
                raise ValueError("OBJ non-finite texcoord")
            nvt += 1
        elif cmd == "vn":
            if len(parts) < 4:
                raise ValueError("OBJ malformed normal")
            try:
                nx, ny, nz = float(parts[1]), float(parts[2]), float(parts[3])
            except ValueError as e:
                raise ValueError("OBJ non-numeric normal") from e
            if not (math.isfinite(nx) and math.isfinite(ny) and math.isfinite(nz)):
                raise ValueError("OBJ non-finite normal")
            nvn += 1
        elif cmd == "f":
            ftoks = parts[1:]
            if len(ftoks) < 3:
                raise ValueError("OBJ face has fewer than 3 vertices")
            for tok in ftoks:
                if "/" not in tok:
                    try:
                        vi = int(tok)
                    except ValueError as e:
                        raise ValueError(f"OBJ malformed face token {tok!r}") from e
                    if vi == 0 or (vi > 0 and vi > nv) or (vi < 0 and -vi > nv):
                        raise ValueError(f"OBJ face index {vi} out of range (nv={nv})")
                    continue
                fields = tok.split("/")
                if (
                    len(fields) > 3
                    or not fields[0]
                    or (len(fields) == 2 and not fields[1])
                    or (len(fields) == 3 and not fields[2])
                ):
                    raise ValueError(f"OBJ malformed face token {tok!r}")
                try:
                    vi = int(fields[0])
                    vti = int(fields[1]) if len(fields) > 1 and fields[1] else None
                    vni = int(fields[2]) if len(fields) > 2 else None
                except ValueError as e:
                    raise ValueError(f"OBJ malformed face token {tok!r}") from e
                if vi == 0 or (vi > 0 and vi > nv) or (vi < 0 and -vi > nv):
                    raise ValueError(f"OBJ face index {vi} out of range (nv={nv})")
                if vti is not None and (
                    vti == 0 or (vti > 0 and vti > nvt) or (vti < 0 and -vti > nvt)
                ):
                    raise ValueError(
                        f"OBJ texcoord index {vti} out of range (nvt={nvt})"
                    )
                if vni is not None and (
                    vni == 0 or (vni > 0 and vni > nvn) or (vni < 0 and -vni > nvn)
                ):
                    raise ValueError(f"OBJ normal index {vni} out of range (nvn={nvn})")


def _validate_ascii_stl(b):
    """Validate ASCII STL syntax strictly (solid / facet normal / outer loop / 3x vertex / endloop / endfacet / endsolid)."""
    if b"\x00" in b:
        raise ValueError("ASCII STL contains NUL bytes")
    try:
        txt = b.decode("utf-8")
    except UnicodeDecodeError as e:
        raise ValueError(f"ASCII STL invalid UTF-8: {e}") from e
    state = "start"
    tri_verts = 0
    for raw_line in txt.splitlines():
        s = raw_line.strip()
        if not s:
            continue
        parts = s.split()
        head_tok = parts[0].lower()
        if state == "start":
            if head_tok != "solid":
                raise ValueError("ASCII STL must start with solid")
            state = "solid"
        elif state == "solid":
            if head_tok == "facet":
                if len(parts) != 5 or parts[1].lower() != "normal":
                    raise ValueError(f"malformed ASCII STL facet line: {s[:60]}")
                try:
                    nvals = [float(parts[2]), float(parts[3]), float(parts[4])]
                except ValueError as e:
                    raise ValueError(f"non-numeric ASCII STL normal: {s[:60]}") from e
                if not all(math.isfinite(v) for v in nvals):
                    raise ValueError("ASCII STL contains non-finite normal")
                state = "facet"
            elif head_tok == "endsolid":
                state = "done"
            else:
                raise ValueError(f"unexpected ASCII STL line outside facet: {s[:60]}")
        elif state == "facet":
            if (
                len(parts) == 2
                and parts[0].lower() == "outer"
                and parts[1].lower() == "loop"
            ):
                tri_verts = 0
                state = "loop"
            else:
                raise ValueError(f"ASCII STL expected 'outer loop', got: {s[:60]}")
        elif state == "loop":
            if head_tok == "vertex":
                if len(parts) != 4:
                    raise ValueError(f"malformed ASCII STL vertex line: {s[:60]}")
                try:
                    coords = [float(parts[1]), float(parts[2]), float(parts[3])]
                except ValueError as e:
                    raise ValueError(f"non-numeric ASCII STL vertex: {s[:60]}") from e
                if not all(math.isfinite(v) for v in coords):
                    raise ValueError("ASCII STL contains non-finite coordinates")
                tri_verts += 1
            elif head_tok == "endloop" and len(parts) == 1:
                if tri_verts != 3:
                    raise ValueError(
                        f"ASCII STL facet has {tri_verts} vertices (expected 3)"
                    )
                state = "after_loop"
            else:
                raise ValueError(f"unexpected ASCII STL line in loop: {s[:60]}")
        elif state == "after_loop":
            if head_tok == "endfacet" and len(parts) == 1:
                state = "solid"
            else:
                raise ValueError(f"ASCII STL expected 'endfacet', got: {s[:60]}")
        elif state == "done":
            if head_tok == "solid":
                state = "solid"
            else:
                raise ValueError(f"trailing garbage after endsolid: {s[:60]}")
    if state != "done":
        raise ValueError(f"ASCII STL incomplete (state={state})")


def _validate_binary_stl(b):
    """Validate binary STL record length (84 + 50*n) and finite triangle floats."""
    if len(b) < 84:
        raise ValueError(f"binary STL truncated ({len(b)} bytes < 84)")
    ntris = struct.unpack_from("<I", b, 80)[0]
    expected = 84 + 50 * ntris
    if len(b) != expected:
        raise ValueError(
            f"binary STL size mismatch ({len(b)} bytes != 84 + 50*{ntris}={expected})"
        )
    off = 84
    for _ in range(ntris):
        vals = struct.unpack_from("<12f", b, off)
        off += 50
        if not all(math.isfinite(v) for v in vals):
            raise ValueError("binary STL contains non-finite coordinates")


def _validate_stl(b, ext="stl"):
    """Validate STL bytes strictly according to binary/ASCII structure before trimesh loading."""
    if ext == "asciistl":
        _validate_ascii_stl(b)
        return
    if ext == "binstl":
        _validate_binary_stl(b)
        return
    # Generic .stl: determine whether binary or ASCII cleanly
    is_bin_len = len(b) >= 84 and len(b) == 84 + 50 * struct.unpack_from("<I", b, 80)[0]
    looks_ascii = b"\x00" not in b and b.lstrip().lower().startswith(b"solid")
    if looks_ascii:
        try:
            _validate_ascii_stl(b)
            return
        except ValueError:
            if is_bin_len:
                _validate_binary_stl(b)
                return
            raise
    if is_bin_len:
        _validate_binary_stl(b)
        return
    _validate_ascii_stl(b)


def load_mesh(b, ext):
    import trimesh

    raw_ext = ext
    if ext in ("asciistl", "binstl"):
        ext = "stl"
    if ext == "stl":
        _validate_stl(b, raw_ext)
    if ext == "pov":
        return load_pov(b)
    if ext == "3mf":
        return _parse_3mf_package(b)["mesh"]
    if ext == "wrl":
        return load_wrl(b)
    if ext == "amf":
        return load_amf(b)
    if ext == "obj":
        _validate_obj(b)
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


def _wrl_extract_named_block(text, field_name, node_type, defs):
    """Extract the body of a top-level `<field_name> [DEF name] <node_type> { ... }` or `<field_name> USE <name>`."""
    import re

    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        if ch == '"':
            i += 1
            while i < n:
                if text[i] == "\\":
                    i += 2
                elif text[i] == '"':
                    i += 1
                    break
                else:
                    i += 1
            continue
        if ch == "{":
            i = _wrl_find_matching(text, i, "{", "}") + 1
            continue
        if ch == "[":
            i = _wrl_find_matching(text, i, "[", "]") + 1
            continue
        m = re.match(rf"\b{field_name}\b", text[i:])
        if m and (i == 0 or not (text[i - 1].isalnum() or text[i - 1] == "_")):
            j = i + m.end()
            while j < n and text[j] in " \t\r\n,":
                j += 1
            m_use = re.match(r'USE\s+([^\s,{}[\]"]+)', text[j:])
            if m_use:
                target = defs.get(m_use.group(1), "")
                mt = re.search(rf"\b{node_type}\s*\{{", target)
                if mt:
                    op = mt.end() - 1
                    cp = _wrl_find_matching(target, op, "{", "}")
                    return target[op + 1 : cp]
                return None
            m_def = re.match(
                rf'(?:DEF\s+([^\s,{{}}[\]"]+)\s+)?{node_type}\s*\{{', text[j:]
            )
            if m_def:
                op = j + m_def.end() - 1
                cp = _wrl_find_matching(text, op, "{", "}")
                if m_def.group(1):
                    defs[m_def.group(1)] = text[j + m_def.start(0) : cp + 1].split(
                        None, 2
                    )[-1]
                return text[op + 1 : cp]
        i += 1
    return None


def _wrl_extract_shape_diffuse(shape_body, defs):
    """Extract effective Material.diffuseColor RGB tuple from a Shape's Appearance, or None."""
    import re

    app_body = _wrl_extract_named_block(shape_body, "appearance", "Appearance", defs)
    if app_body is None:
        return None
    _wrl_collect_defs(app_body, defs)
    mat_body = _wrl_extract_named_block(app_body, "material", "Material", defs)
    if mat_body is None:
        return None
    top = _wrl_top_level_fields(mat_body)
    m = re.search(
        r"\bdiffuseColor\s+([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)"
        r"[\s,]+([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)"
        r"[\s,]+([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)",
        top,
    )
    if m:
        return (float(m.group(1)), float(m.group(2)), float(m.group(3)))
    return (0.8, 0.8, 0.8)


def _wrl_walk_nodes(
    text,
    cur_xform,
    out,
    state=None,
    *,
    active_uses=frozenset(),
    depth=0,
    record_defs=True,
    cur_appearance_color=None,
):
    """Recursively walk VRML2 Transform, Switch, Shape, IndexedFaceSet, DEF, and USE blocks."""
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
        r"|\b(Transform|Switch|Shape|IndexedFaceSet|Sphere|Box|Cylinder|Cone)\s*\{"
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
                cur_appearance_color=cur_appearance_color,
            )
        elif kind == "Shape":
            shape_col = _wrl_extract_shape_diffuse(body, state["defs"])
            _wrl_walk_nodes(
                body,
                cur_xform,
                out,
                state,
                active_uses=next_active,
                depth=depth + 1,
                record_defs=record_defs,
                cur_appearance_color=shape_col,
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
                        cur_appearance_color=cur_appearance_color,
                    )
                elif record_defs and ch:
                    _wrl_collect_defs(ch, state["defs"])
        elif kind == "IndexedFaceSet":
            if record_defs:
                _wrl_collect_defs(body, state["defs"])
            out.append((body, cur_xform, dict(state["defs"]), cur_appearance_color))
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
                cur_appearance_color=cur_appearance_color,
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
                    cur_appearance_color=cur_appearance_color,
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


_WRL_DEFAULT_YELLOW = (0.97647, 0.843137, 0.172549)


def _wrl_is_default_color(col):
    return (
        col is None
        or max(abs(a - b) for a, b in zip(col, _WRL_DEFAULT_YELLOW)) <= 0.005
    )


def _wrl_color_close(a, b, tol=0.015):
    if a is None and b is None:
        return True
    if a is None or b is None:
        return _wrl_is_default_color(a) and _wrl_is_default_color(b)
    return max(abs(x - y) for x, y in zip(a, b)) <= tol


def _parse_wrl_scene(b):
    """Parse VRML2 geometry and effective face/vertex RGB colors for spatial material comparison."""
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

    mat_to_id = {}
    mat_table = []

    def intern_wrl_col(col):
        key = None if col is None else tuple(round(float(v), 5) for v in col)
        mid = mat_to_id.get(key)
        if mid is None:
            mid = len(mat_table)
            mat_to_id[key] = mid
            mat_table.append(key)
        return mid

    pairs = []
    for blk, xform, defs_snap, shape_col in blocks:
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
            color_per_vertex = not bool(
                re.search(r"\bcolorPerVertex\s+FALSE\b", top_fields)
            )
            col_body = _wrl_extract_named_block(blk, "color", "Color", defs_snap)
            colors = []
            if col_body is not None:
                mcol = re.search(r"\bcolor\s*\[([^\]]*)\]", col_body, re.DOTALL)
                if mcol:
                    cvals = [
                        float(x)
                        for x in re.split(r"[\s,]+", mcol.group(1).strip())
                        if x
                    ]
                    for k in range(0, len(cvals) - 2, 3):
                        colors.append((cvals[k], cvals[k + 1], cvals[k + 2]))
            mci = re.search(r"\bcolorIndex\s*\[([^\]]*)\]", blk, re.DOTALL)
            cidx = (
                [int(x) for x in re.split(r"[\s,]+", mci.group(1).strip()) if x]
                if mci
                else []
            )
            pairs.append(
                (
                    mp.group(1),
                    mc.group(1),
                    xform,
                    ccw,
                    shape_col,
                    colors,
                    color_per_vertex,
                    cidx,
                )
            )
    if not pairs and not state["saw_switch"]:
        eye = np.eye(4, dtype=float)
        for m in re.finditer(
            r"\bpoint\s*\[([^\]]*)\].*?\bcoordIndex\s*\[([^\]]*)\]", clean, re.DOTALL
        ):
            pairs.append((m.group(1), m.group(2), eye, True, None, [], True, []))

    meshes = []
    all_tris = []
    all_tri_mids = []
    for pts_s, idx_s, xform, ccw, shape_col, colors, color_per_vertex, cidx in pairs:
        pts_vals = [float(x) for x in re.split(r"[\s,]+", pts_s.strip()) if x]
        if not pts_vals:
            continue
        pts = np.array(pts_vals, dtype=float).reshape(-1, 3)
        pts = (pts @ xform[:3, :3].T) + xform[:3, 3]
        idx = [int(x) for x in re.split(r"[\s,]+", idx_s.strip()) if x]

        # Split coordIndex into polygons
        polys = []
        cur = []
        for i in idx:
            if i == -1:
                if len(cur) >= 3:
                    polys.append(cur)
                cur = []
            else:
                cur.append(i)
        if len(cur) >= 3:
            polys.append(cur)

        # Split colorIndex into per-polygon lists when colorPerVertex is TRUE
        cpolys = []
        if colors and color_per_vertex and cidx:
            ccur = []
            for ci in cidx:
                if ci == -1:
                    cpolys.append(ccur)
                    ccur = []
                else:
                    ccur.append(ci)
            if ccur:
                cpolys.append(ccur)

        faces = []
        face_mids = []
        shape_mid = intern_wrl_col(shape_col)
        for fi, poly in enumerate(polys):
            if colors and not color_per_vertex:
                ci = cidx[fi] if (cidx and fi < len(cidx)) else (fi if not cidx else -1)
                fcol = colors[ci] if 0 <= ci < len(colors) else shape_col
                fmid = intern_wrl_col(fcol)
                for k in range(1, len(poly) - 1):
                    tri_i = (
                        [poly[0], poly[k], poly[k + 1]]
                        if ccw
                        else [poly[0], poly[k + 1], poly[k]]
                    )
                    faces.append(tri_i)
                    face_mids.append((fmid, fmid, fmid))
            elif colors and color_per_vertex:
                cpoly = cpolys[fi] if (cidx and fi < len(cpolys)) else None
                vmids = []
                for vi_pos in range(len(poly)):
                    if cidx:
                        ci = (
                            cpoly[vi_pos]
                            if (cpoly is not None and vi_pos < len(cpoly))
                            else -1
                        )
                    else:
                        ci = poly[vi_pos]
                    vcol = colors[ci] if 0 <= ci < len(colors) else shape_col
                    vmids.append(intern_wrl_col(vcol))

                m0 = vmids[0]
                for k in range(1, len(poly) - 1):
                    mk = vmids[k]
                    mk1 = vmids[k + 1]
                    if ccw:
                        faces.append([poly[0], poly[k], poly[k + 1]])
                        face_mids.append((m0, mk, mk1))
                    else:
                        faces.append([poly[0], poly[k + 1], poly[k]])
                        face_mids.append((m0, mk1, mk))
            else:
                for k in range(1, len(poly) - 1):
                    tri_i = (
                        [poly[0], poly[k], poly[k + 1]]
                        if ccw
                        else [poly[0], poly[k + 1], poly[k]]
                    )
                    faces.append(tri_i)
                    face_mids.append((shape_mid, shape_mid, shape_mid))

        if faces:
            faces_arr = np.asarray(faces, dtype=np.int64)
            meshes.append(trimesh.Trimesh(pts, faces_arr, process=False))
            all_tris.append(pts[faces_arr])
            all_tri_mids.append(np.asarray(face_mids, dtype=np.int32))

    mesh = trimesh.util.concatenate(meshes) if meshes else trimesh.Trimesh()
    tris = np.vstack(all_tris) if all_tris else np.zeros((0, 3, 3), dtype=np.float64)
    tri_mat_ids = (
        np.vstack(all_tri_mids) if all_tri_mids else np.zeros((0, 3), dtype=np.int32)
    )
    has_nondefault_color = any(not _wrl_is_default_color(c) for c in mat_table)
    return {
        "mesh": mesh,
        "tris": tris,
        "tri_mat_ids": tri_mat_ids,
        "mat_table": mat_table,
        "has_nondefault_color": has_nondefault_color,
    }


def load_wrl(b):
    return _parse_wrl_scene(b)["mesh"]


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


def _point_to_triangle_dist_bary(p, tris):
    """Vectorized exact point-to-triangle Euclidean distance and barycentric coordinates.

    Supports broadcasting p of shape (..., 3) against tris of shape (..., 3, 3).
    Returns (dists, bary) where dists has shape (...) and bary has shape (..., 3).
    """
    import numpy as np

    a = tris[..., 0, :]
    b = tris[..., 1, :]
    c = tris[..., 2, :]
    ab = b - a
    ac = c - a
    ap = p - a

    d1 = np.sum(ab * ap, axis=-1)
    d2 = np.sum(ac * ap, axis=-1)

    bp = p - b
    d3 = np.sum(ab * bp, axis=-1)
    d4 = np.sum(ac * bp, axis=-1)

    cp = p - c
    d5 = np.sum(ab * cp, axis=-1)
    d6 = np.sum(ac * cp, axis=-1)

    vc = d1 * d4 - d3 * d2
    vb = d5 * d2 - d1 * d6
    va = d3 * d6 - d5 * d4

    # Default: face interior (region 7)
    s_abc = va + vb + vc
    safe_s = np.where(np.abs(s_abc) > 1e-30, s_abc, 1.0)
    v_face = vb / safe_s
    w_face = vc / safe_s
    w0 = 1.0 - v_face - w_face
    w1 = v_face
    w2 = w_face

    # Region 6: edge BC
    d43 = d4 - d3
    d56 = d5 - d6
    m_bc = (va <= 0.0) & (d43 >= 0.0) & (d56 >= 0.0)
    denom_bc = d43 + d56
    t_bc = np.where(
        denom_bc > 1e-30, d43 / np.where(denom_bc > 1e-30, denom_bc, 1.0), 0.0
    )
    w0 = np.where(m_bc, 0.0, w0)
    w1 = np.where(m_bc, 1.0 - t_bc, w1)
    w2 = np.where(m_bc, t_bc, w2)

    # Region 5: edge AC
    m_ac = (vb <= 0.0) & (d2 >= 0.0) & (d6 <= 0.0)
    denom_ac = d2 - d6
    t_ac = np.where(
        denom_ac > 1e-30, d2 / np.where(denom_ac > 1e-30, denom_ac, 1.0), 0.0
    )
    w0 = np.where(m_ac, 1.0 - t_ac, w0)
    w1 = np.where(m_ac, 0.0, w1)
    w2 = np.where(m_ac, t_ac, w2)

    # Region 4: vertex C
    m_c = (d6 >= 0.0) & (d5 <= d6)
    w0 = np.where(m_c, 0.0, w0)
    w1 = np.where(m_c, 0.0, w1)
    w2 = np.where(m_c, 1.0, w2)

    # Region 3: edge AB
    m_ab = (vc <= 0.0) & (d1 >= 0.0) & (d3 <= 0.0)
    denom_ab = d1 - d3
    t_ab = np.where(
        denom_ab > 1e-30, d1 / np.where(denom_ab > 1e-30, denom_ab, 1.0), 0.0
    )
    w0 = np.where(m_ab, 1.0 - t_ab, w0)
    w1 = np.where(m_ab, t_ab, w1)
    w2 = np.where(m_ab, 0.0, w2)

    # Region 2: vertex B
    m_b = (d3 >= 0.0) & (d4 <= d3)
    w0 = np.where(m_b, 0.0, w0)
    w1 = np.where(m_b, 1.0, w1)
    w2 = np.where(m_b, 0.0, w2)

    # Region 1: vertex A
    m_a = (d1 <= 0.0) & (d2 <= 0.0)
    w0 = np.where(m_a, 1.0, w0)
    w1 = np.where(m_a, 0.0, w1)
    w2 = np.where(m_a, 0.0, w2)

    closest = w0[..., None] * a + w1[..., None] * b + w2[..., None] * c
    dists = np.linalg.norm(p - closest, axis=-1)
    bary = np.stack([w0, w1, w2], axis=-1)
    return dists, bary


def _build_spatial_surface(tris, mats, diag):
    """Prepare non-degenerate triangles, normals, altitudes, and interior sample points."""
    import numpy as np

    tris = np.asarray(tris, dtype=np.float64)
    mats = np.asarray(mats, dtype=np.int32)
    if len(tris) == 0:
        return None
    e1 = tris[:, 1] - tris[:, 0]
    e2 = tris[:, 2] - tris[:, 0]
    cross = np.cross(e1, e2)
    dbl_area = np.linalg.norm(cross, axis=1)
    keep = dbl_area > 1e-15 * (diag * diag)
    if not np.any(keep):
        return None
    tris = tris[keep]
    mats = mats[keep]
    dbl_area = dbl_area[keep]
    areas = 0.5 * dbl_area
    normals = cross[keep] / dbl_area[:, None]
    centroids = tris.mean(axis=1)

    l0 = np.linalg.norm(tris[:, 2] - tris[:, 1], axis=1)
    l1 = np.linalg.norm(tris[:, 0] - tris[:, 2], axis=1)
    l2 = np.linalg.norm(tris[:, 1] - tris[:, 0], axis=1)
    altitudes = np.column_stack(
        [
            dbl_area / np.maximum(l0, 1e-30),
            dbl_area / np.maximum(l1, 1e-30),
            dbl_area / np.maximum(l2, 1e-30),
        ]
    )

    is_per_vertex = mats.ndim == 2 and bool(
        np.any((mats[:, 0] != mats[:, 1]) | (mats[:, 0] != mats[:, 2]))
    )
    n_tris = len(tris)
    if n_tris <= 10000:
        # 3 interior points per triangle: avoids landing on opposite quad diagonals and
        # directly captures per-vertex material gradients (e.g. 3MF p1/p2/p3).
        p0, p1, p2 = tris[:, 0], tris[:, 1], tris[:, 2]
        q_pts = np.vstack(
            [
                0.5 * p0 + 0.25 * p1 + 0.25 * p2,
                0.25 * p0 + 0.5 * p1 + 0.25 * p2,
                0.25 * p0 + 0.25 * p1 + 0.5 * p2,
            ]
        )
        q_normals = np.vstack([normals, normals, normals])
        a3 = areas / 3.0
        q_areas = np.concatenate([a3, a3, a3])
        if mats.ndim == 2:
            q_mats = np.concatenate([mats[:, 0], mats[:, 1], mats[:, 2]])
        else:
            q_mats = np.concatenate([mats, mats, mats])
    else:
        max_pts = 40000
        if is_per_vertex:
            p0, p1, p2 = tris[:, 0], tris[:, 1], tris[:, 2]
            uni = (mats[:, 0] == mats[:, 1]) & (mats[:, 0] == mats[:, 2])
            parts_pts, parts_n, parts_a, parts_m = [], [], [], []
            if np.any(uni):
                parts_pts.append(centroids[uni])
                parts_n.append(normals[uni])
                parts_a.append(areas[uni])
                parts_m.append(mats[uni, 0])
            if np.any(~uni):
                nu = ~uni
                a3 = areas[nu] / 3.0
                parts_pts.extend(
                    [
                        0.5 * p0[nu] + 0.25 * p1[nu] + 0.25 * p2[nu],
                        0.25 * p0[nu] + 0.5 * p1[nu] + 0.25 * p2[nu],
                        0.25 * p0[nu] + 0.25 * p1[nu] + 0.5 * p2[nu],
                    ]
                )
                parts_n.extend([normals[nu], normals[nu], normals[nu]])
                parts_a.extend([a3, a3, a3])
                parts_m.extend([mats[nu, 0], mats[nu, 1], mats[nu, 2]])
            q_pts = np.vstack(parts_pts)
            q_normals = np.vstack(parts_n)
            q_areas = np.concatenate(parts_a)
            q_mats = np.concatenate(parts_m)
        else:
            q_pts = centroids
            q_normals = normals
            q_areas = areas
            q_mats = mats[:, 0] if mats.ndim == 2 else mats

        if len(q_pts) > max_pts:
            # Deterministic stratified subsample across material buckets
            uniq_m = np.unique(q_mats)
            sel = []
            for m in uniq_m:
                idx = np.flatnonzero(q_mats == m)
                quota = max(1, round(max_pts * len(idx) / len(q_pts)))
                if len(idx) <= quota:
                    sel.append(idx)
                else:
                    pick = np.linspace(0, len(idx) - 1, quota, dtype=np.int64)
                    sel.append(idx[pick])
            keep_q = np.concatenate(sel)
            q_pts = q_pts[keep_q]
            q_normals = q_normals[keep_q]
            q_areas = q_areas[keep_q]
            q_mats = q_mats[keep_q]

    return {
        "tris": tris,
        "mats": mats,
        "normals": normals,
        "centroids": centroids,
        "altitudes": altitudes,
        "is_per_vertex": is_per_vertex,
        "q_pts": q_pts,
        "q_normals": q_normals,
        "q_areas": q_areas,
        "q_mats": q_mats,
    }


def _tri_mat_matches(qm, tri_idx, bary, dst_mats, compat):
    if dst_mats.ndim == 1:
        return bool(compat[qm, dst_mats[tri_idx]])
    m0 = int(dst_mats[tri_idx, 0])
    m1 = int(dst_mats[tri_idx, 1])
    m2 = int(dst_mats[tri_idx, 2])
    if m0 == m1 == m2:
        return bool(compat[qm, m0])
    wmax = float(max(bary[0], bary[1], bary[2]))
    thr = wmax - 1e-4
    return (
        (bary[0] >= thr and bool(compat[qm, m0]))
        or (bary[1] >= thr and bool(compat[qm, m1]))
        or (bary[2] >= thr and bool(compat[qm, m2]))
    )


def _check_spatial_one_way(src, dst, compat, diag, label):
    import numpy as np
    from scipy.spatial import cKDTree

    q_pts = src["q_pts"]
    q_normals = src["q_normals"]
    q_areas = src["q_areas"]
    q_mats = src["q_mats"]
    k_pts = len(q_pts)
    if k_pts == 0:
        return True, f"{label} spatial materials match"

    b_tris = dst["tris"]
    b_normals = dst["normals"]
    b_centroids = dst["centroids"]
    b_altitudes = dst["altitudes"]
    b_mats = dst["mats"]
    m_tris = len(b_tris)

    surf_tol = max(1e-3 * diag, 1e-7)
    eps_tie = max(1e-5 * diag, 1e-7)

    # Stage 1: fast O(N log N) cKDTree lookup on candidate triangle centroids
    k = min(8, m_tris)
    tree_k = cKDTree(b_centroids)
    _, knn_idx = tree_k.query(q_pts, k=k)
    if k == 1:
        knn_idx = knn_idx[:, None]

    dists, bary = _point_to_triangle_dist_bary(q_pts[:, None, :], b_tris[knn_idx])
    dots = np.einsum("ij,ikj->ik", q_normals, b_normals[knn_idx])
    edge_dist = np.min(bary * b_altitudes[knn_idx], axis=2)

    on_surf = (dists <= eps_tie) & (dots >= 0.5)
    strict_ok = on_surf & (edge_dist > eps_tie)
    resolved = np.zeros(k_pts, dtype=bool)
    matched = np.zeros(k_pts, dtype=bool)

    if b_mats.ndim == 1 or not dst["is_per_vertex"]:
        dst_m_all = b_mats[knn_idx] if b_mats.ndim == 1 else b_mats[knn_idx, 0]
        mat_ok_all = compat[q_mats[:, None], dst_m_all]
        # Any compatible-normal covering triangle within eps_tie matching q_mats[i] is guaranteed
        # to survive Stage 2's `ds <= dmin + eps_tie` (since dmin >= 0), so resolve immediately.
        fast_match = np.any(on_surf & mat_ok_all, axis=1)
        matched[fast_match] = True
        resolved[fast_match] = True
        # Strictly interior non-matching hits resolve as definite mismatches.
        strict_rem = (~resolved) & np.any(strict_ok, axis=1)
        if np.any(strict_rem):
            res_idx = np.flatnonzero(strict_rem)
            d_masked = np.where(strict_ok[res_idx], dists[res_idx], np.inf)
            best_col = np.argmin(d_masked, axis=1)
            matched[res_idx] = mat_ok_all[res_idx, best_col]
            resolved[res_idx] = True
    else:
        any_surf = np.any(on_surf, axis=1)
        for qi in np.flatnonzero(any_surf):
            qm = int(q_mats[qi])
            hit_cols = np.flatnonzero(on_surf[qi])
            if any(
                _tri_mat_matches(qm, int(knn_idx[qi, c]), bary[qi, c], b_mats, compat)
                for c in hit_cols
            ):
                matched[qi] = True
                resolved[qi] = True
            else:
                strict_cols = np.flatnonzero(strict_ok[qi])
                if len(strict_cols) > 0:
                    best_c = strict_cols[int(np.argmin(dists[qi, strict_cols]))]
                    matched[qi] = _tri_mat_matches(
                        qm, int(knn_idx[qi, best_c]), bary[qi, best_c], b_mats, compat
                    )
                    resolved[qi] = True

    # Stage 2: exact AABB R-tree lookup for unresolved points (coarse/fine re-triangulation,
    # points on diagonal edges, or slight floating-point offsets).
    rem = np.flatnonzero(~resolved)
    if len(rem) > 0:
        rt = None
        try:
            from rtree import index as rtree_index

            props = rtree_index.Property()
            props.dimension = 3
            bmin = b_tris.min(axis=1)
            bmax = b_tris.max(axis=1)
            rt = rtree_index.Index(
                (
                    (
                        idx,
                        (
                            float(bmin[idx, 0]),
                            float(bmin[idx, 1]),
                            float(bmin[idx, 2]),
                            float(bmax[idx, 0]),
                            float(bmax[idx, 1]),
                            float(bmax[idx, 2]),
                        ),
                        None,
                    )
                    for idx in range(m_tris)
                ),
                properties=props,
            )
        except ImportError:
            rt = None

        all_ids = np.arange(m_tris, dtype=np.int64) if rt is None else None
        for qi in rem:
            p = q_pts[qi]
            if rt is not None:
                cand_ids = list(
                    rt.intersection(
                        (
                            float(p[0] - surf_tol),
                            float(p[1] - surf_tol),
                            float(p[2] - surf_tol),
                            float(p[0] + surf_tol),
                            float(p[1] + surf_tol),
                            float(p[2] + surf_tol),
                        )
                    )
                )
                if not cand_ids:
                    matched[qi] = False
                    continue
                cand_arr = np.asarray(cand_ids, dtype=np.int64)
            elif m_tris <= 1024:
                cand_arr = all_ids
            else:
                k_fb = min(64, m_tris)
                _, fb_idx = tree_k.query(p, k=k_fb)
                cand_arr = np.atleast_1d(fb_idx).astype(np.int64)

            ds, bs = _point_to_triangle_dist_bary(p, b_tris[cand_arr])
            in_tol = ds <= surf_tol
            if not np.any(in_tol):
                matched[qi] = False
                continue
            cand_arr = cand_arr[in_tol]
            ds = ds[in_tol]
            bs = bs[in_tol]

            ndots = b_normals[cand_arr] @ q_normals[qi]
            compat_n = ndots >= 0.5
            if np.any(compat_n):
                cand_arr = cand_arr[compat_n]
                ds = ds[compat_n]
                bs = bs[compat_n]

            dmin = float(ds.min())
            near = ds <= dmin + eps_tie
            cand_arr = cand_arr[near]
            bs = bs[near]
            qm = int(q_mats[qi])
            ok_q = False
            for t_idx, b_vec in zip(cand_arr, bs):
                if _tri_mat_matches(qm, int(t_idx), b_vec, b_mats, compat):
                    ok_q = True
                    break
            matched[qi] = ok_q

    total_area = float(q_areas.sum())
    if total_area <= 0.0:
        return True, f"{label} spatial materials match"
    bad_mask = ~matched
    bad_area = float(q_areas[bad_mask].sum())
    if bad_area > 1e-3 * total_area:
        return (
            False,
            f"{label} spatial material placement differs ({100.0 * bad_area / total_area:.2f}% area mismatched)",
        )
    for m in np.unique(q_mats):
        m_mask = q_mats == m
        m_area = float(q_areas[m_mask].sum())
        if m_area > 1e-9 * total_area:
            m_bad = float(q_areas[m_mask & bad_mask].sum())
            if m_bad > 1e-2 * m_area:
                return (
                    False,
                    f"{label} spatial material placement differs ({100.0 * m_bad / m_area:.2f}% of material area mismatched)",
                )
    return True, f"{label} spatial materials match"


def _match_spatial_materials(g_tris, g_mats, c_tris, c_mats, compat, diag, label):
    """Symmetric spatial material correspondence between two triangulated meshes."""
    import numpy as np

    g_surf = _build_spatial_surface(g_tris, g_mats, diag)
    c_surf = _build_spatial_surface(c_tris, c_mats, diag)
    if g_surf is None and c_surf is None:
        return True, f"{label} spatial materials match (empty)"
    if g_surf is None or c_surf is None:
        return False, f"{label} spatial materials mismatch (empty vs non-empty)"

    ug = np.unique(g_surf["mats"])
    uc = np.unique(c_surf["mats"])
    if len(ug) == 1 and len(uc) == 1:
        if bool(compat[int(ug[0]), int(uc[0])]):
            return True, f"{label} spatial materials match (single material)"
        return False, f"{label} spatial material differs"

    ok1, det1 = _check_spatial_one_way(g_surf, c_surf, compat, diag, label)
    if not ok1:
        return False, det1
    ok2, det2 = _check_spatial_one_way(c_surf, g_surf, compat.T, diag, label)
    if not ok2:
        return False, det2
    return True, f"{label} spatial materials match"


def _pov_polygon_materials(polygons):
    """Aggregate per-material stats and triangulated spatial material data over POV-Ray polygons."""
    import numpy as np

    if not polygons:
        return (
            1.0,
            0.0,
            [],
            np.zeros((0, 3, 3), dtype=np.float64),
            np.zeros(0, dtype=np.int32),
        )
    all_pts = []
    exact_groups = {}
    raw_tris = []
    raw_sigs = []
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
            raw_tris.append((vs[0], vs[k], vs[k + 1]))
            raw_sigs.append(sig)

    if all_pts:
        arr = np.array(all_pts, dtype=float)
        diag = float(np.linalg.norm(arr.max(axis=0) - arr.min(axis=0))) or 1.0
    else:
        diag = 1.0

    # Merge exact signatures within the same file whose numeric values are within rounding tol
    clusters = []
    sig_to_cluster = {}
    for sig, rec in exact_groups.items():
        merged = False
        for cid, cl in enumerate(clusters):
            if _pov_sig_close(cl[0], sig, tol=1e-4):
                cl[1] += rec[0]
                cl[2] += rec[1]
                cl[3] += rec[2]
                cl[4] += rec[3]
                sig_to_cluster[sig] = cid
                merged = True
                break
        if not merged:
            sig_to_cluster[sig] = len(clusters)
            clusters.append([sig, rec[0], rec[1].copy(), rec[2].copy(), rec[3]])

    total_area = sum(cl[1] for cl in clusters)
    items = []
    for cid, (sig, area, wctr, dir_abs, count) in enumerate(clusters):
        if total_area > 0.0 and area > 0.0:
            items.append(
                (
                    sig,
                    area / total_area,
                    (wctr / area).tolist(),
                    (dir_abs / total_area).tolist(),
                    count,
                    cid,
                )
            )
        else:
            items.append((sig, 0.0, [0.0, 0.0, 0.0], [0.0, 0.0, 0.0], count, cid))
    items.sort(key=lambda it: (-it[1], -it[4]))
    old_to_new = {it[5]: new_id for new_id, it in enumerate(items)}
    clean_items = [it[:5] for it in items]
    tris_arr = (
        np.array(raw_tris, dtype=np.float64)
        if raw_tris
        else np.zeros((0, 3, 3), dtype=np.float64)
    )
    mats_arr = (
        np.array([old_to_new[sig_to_cluster[s]] for s in raw_sigs], dtype=np.int32)
        if raw_sigs
        else np.zeros(0, dtype=np.int32)
    )
    return diag, total_area, clean_items, tris_arr, mats_arr


def _match_pov_materials(g_info, c_info):
    import numpy as np

    diag, total_g, items_g, tris_g, mats_g = g_info
    _, total_c, items_c, tris_c, mats_c = c_info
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
    if check_geom and len(tris_g) > 0 and len(tris_c) > 0:
        compat = np.zeros((len(items_g), len(items_c)), dtype=bool)
        for ig, it_g in enumerate(items_g):
            for ic, it_c in enumerate(items_c):
                if _pov_sig_close(it_g[0], it_c[0], tol=1e-4):
                    compat[ig, ic] = True
        ok_s, det_s = _match_spatial_materials(
            tris_g, mats_g, tris_c, mats_c, compat, diag, "pov"
        )
        if not ok_s:
            return False, det_s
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


_THREE_MF_CORE_NS = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
_THREE_MF_CORE_GEOM_TAGS = frozenset(
    {
        "model",
        "resources",
        "object",
        "mesh",
        "vertices",
        "vertex",
        "triangles",
        "triangle",
        "components",
        "component",
        "build",
        "item",
    }
)


def _tag_ns_local(el):
    tag = el.tag
    if isinstance(tag, str) and tag.startswith("{") and "}" in tag:
        ns, local = tag[1:].split("}", 1)
        return ns, local.lower()
    return "", str(tag).lower()


def _validate_3mf_part_ns(part_root, part_label):
    ns, local = _tag_ns_local(part_root)
    if local != "model":
        raise ValueError(
            f"invalid 3MF model root <{local}> in {part_label!r} (expected <model>)"
        )
    if ns != _THREE_MF_CORE_NS:
        raise ValueError(
            f"invalid 3MF core XML namespace {ns!r} on <model> in {part_label!r} "
            f"(expected {_THREE_MF_CORE_NS!r})"
        )
    for el in part_root.iter():
        ens, eloc = _tag_ns_local(el)
        if eloc in _THREE_MF_CORE_GEOM_TAGS and ens != _THREE_MF_CORE_NS:
            raise ValueError(
                f"invalid 3MF core XML namespace {ens!r} on <{eloc}> in {part_label!r} "
                f"(expected {_THREE_MF_CORE_NS!r})"
            )


def _ltag(el):
    return el.tag.split("}", 1)[-1].lower()


def _parse_3mf_transform(s):
    import numpy as np

    if not s or not s.strip():
        return np.eye(4, dtype=float)
    vals = [float(x) for x in s.split()]
    if len(vals) != 12 or not all(math.isfinite(v) for v in vals):
        raise ValueError(f"invalid 3MF transform: {s!r}")
    m = np.eye(4, dtype=float)
    # 3MF stores a 4x3 row-vector affine matrix: m00 m01 m02 m10 m11 m12 m20 m21 m22 m30 m31 m32
    m[0, :3] = vals[0:3]
    m[1, :3] = vals[3:6]
    m[2, :3] = vals[6:9]
    m[3, :3] = vals[9:12]
    return m


_UNCOLORED_3MF = ("uncolored", "")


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
    if isinstance(a, tuple) or isinstance(b, tuple):
        if not (
            isinstance(a, tuple)
            and isinstance(b, tuple)
            and len(a) == 2
            and len(b) == 2
        ):
            return False
        if a[0] != b[0]:
            return False
        if a[0] == "uncolored":
            return True
        a, b = a[1], b[1]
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
    from urllib.parse import urlsplit

    rels_ns = "http://schemas.openxmlformats.org/package/2006/relationships"
    expected_root_tag = f"{{{rels_ns}}}Relationships"
    if root.tag != expected_root_tag:
        return (
            None,
            f"invalid _rels/.rels root <{root.tag}> (expected <{expected_root_tag}>)",
        )
    expected_rel_tag = f"{{{rels_ns}}}Relationship"

    def _is_3mf_model_rel_type(raw_val: str) -> bool:
        val = raw_val.strip()
        if not val or "?" in val or "#" in val:
            return False
        try:
            parsed = urlsplit(val)
            port = parsed.port
            host = parsed.hostname or ""
        except ValueError:
            return False
        return (
            parsed.scheme.lower() == "http"
            and host.lower() == "schemas.microsoft.com"
            and port is None
            and not parsed.username
            and not parsed.password
            and parsed.path == "/3dmanufacturing/2013/01/3dmodel"
        )

    targets = []
    for el in root:
        if el.tag != expected_rel_tag:
            continue
        rtype = el.attrib.get("Type") or ""
        if not _is_3mf_model_rel_type(rtype):
            continue
        tmode = el.attrib.get("TargetMode")
        if tmode is not None and tmode.strip() != "Internal":
            return (
                None,
                f"3dmodel Relationship in _rels/.rels has non-Internal TargetMode {tmode!r}",
            )
        raw_t = (el.attrib.get("Target") or "").strip()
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


def _parse_3mf_package(b):
    """Parse a 3MF OPC archive from its resolved _rels/.rels 3dmodel target (and external p:path parts).

    Returns a dict with:
      - mesh: trimesh.Trimesh built strictly from the resolved OPC target and its build/component tree
      - unit: model unit attribute
      - cols: sorted deduplicated (palette_kind, #RRGGBBFF) tuples distinguishing colorgroup vs basematerials
      - meta: sorted (name, text) non-date metadata tuples
      - bindings: {(palette_kind, #RRGGBBFF) or ("uncolored", ""): (area_share, centroid_xyz)}
                  normalized over TOTAL mesh area
      - tris: (N, 3, 3) float64 world-space triangles
      - tri_mat_ids: (N, 3) int32 indices into mat_table
      - mat_table: list of unique material tuples used on triangles
    """
    import xml.etree.ElementTree as ET

    import numpy as np
    import trimesh

    with zipfile.ZipFile(io.BytesIO(b)) as z:
        model, opc_err = _resolve_3mf_rels_target(z)
        if opc_err is not None or model is None:
            raise ValueError(f"invalid 3MF OPC package: {opc_err}")
        names = set(z.namelist())
        root = ET.fromstring(z.read(model))
        _validate_3mf_part_ns(root, model)
        unit = root.attrib.get("unit", "millimeter")
        meta = sorted(
            (el.attrib.get("name", ""), el.text or "")
            for el in root.iter()
            if _tag_ns_local(el) == (_THREE_MF_CORE_NS, "metadata")
            and el.attrib.get("name", "").lower()
            not in ("creationdate", "modificationdate")
        )

        palettes_by_part = {}
        loose_cols = []
        objects = {}
        parsed_parts = set()

        def _resolve_ext_path(attrib, default_part):
            c_part = default_part
            ext_p = None
            for ak, av in attrib.items():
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
                        ext_p = norm_p
            return c_part, ext_p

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
                _validate_3mf_part_ns(part_root, part_path)
            pals = {}
            palettes_by_part[part_path] = pals
            for el in part_root.iter():
                lt = _ltag(el)
                if lt == "colorgroup":
                    entries = [
                        ("colorgroup", _norm_3mf_color(c.attrib.get("color", "")))
                        for c in el
                        if _ltag(c) == "color"
                    ]
                    valid_entries = [e for e in entries if e[1]]
                    if "id" in el.attrib:
                        pals[el.attrib["id"]] = [e if e[1] else None for e in entries]
                    else:
                        loose_cols.extend(valid_entries)
                elif lt == "basematerials":
                    entries = [
                        (
                            "basematerials",
                            _norm_3mf_color(c.attrib.get("displaycolor", "")),
                        )
                        for c in el
                        if _ltag(c) == "base"
                    ]
                    valid_entries = [e for e in entries if e[1]]
                    if "id" in el.attrib:
                        pals[el.attrib["id"]] = [e if e[1] else None for e in entries]
                    else:
                        loose_cols.extend(valid_entries)

            external_parts = []
            for el in part_root.iter():
                if _ltag(el) != "object" or "id" not in el.attrib:
                    continue
                oid = el.attrib["id"]
                opid = el.attrib.get("pid")
                opidx = el.attrib.get("pindex", "0")
                obj_default_mat = lookup(part_path, opid, opidx)
                verts = None
                face_idx = None
                tri_mats = None
                comps = []
                for ch in el:
                    clt = _ltag(ch)
                    if clt == "mesh":
                        vs = []
                        t_faces = []
                        t_mats = []
                        for mch in ch:
                            mlt = _ltag(mch)
                            if mlt == "vertices":
                                for v in mch:
                                    if _ltag(v) == "vertex":
                                        vx = float(v.attrib["x"])
                                        vy = float(v.attrib["y"])
                                        vz = float(v.attrib["z"])
                                        if not (
                                            math.isfinite(vx)
                                            and math.isfinite(vy)
                                            and math.isfinite(vz)
                                        ):
                                            raise ValueError("non-finite 3MF vertex")
                                        vs.append((vx, vy, vz))
                            elif mlt == "triangles":
                                for t in mch:
                                    if _ltag(t) == "triangle":
                                        ta = t.attrib
                                        t_faces.append(
                                            (
                                                int(ta["v1"]),
                                                int(ta["v2"]),
                                                int(ta["v3"]),
                                            )
                                        )
                                        if (
                                            "pid" not in ta
                                            and "p1" not in ta
                                            and "p2" not in ta
                                            and "p3" not in ta
                                        ):
                                            t_mats.append(
                                                (
                                                    obj_default_mat,
                                                    obj_default_mat,
                                                    obj_default_mat,
                                                )
                                            )
                                        else:
                                            tpid = ta.get("pid", opid)
                                            default_p1 = opidx if tpid == opid else "0"
                                            tp1 = ta.get("p1", default_p1)
                                            tp2 = ta.get("p2", tp1)
                                            tp3 = ta.get("p3", tp1)
                                            m1 = lookup(part_path, tpid, tp1)
                                            m2 = (
                                                m1
                                                if tp2 == tp1
                                                else lookup(part_path, tpid, tp2)
                                            )
                                            m3 = (
                                                m1
                                                if tp3 == tp1
                                                else (
                                                    m2
                                                    if tp3 == tp2
                                                    else lookup(part_path, tpid, tp3)
                                                )
                                            )
                                            t_mats.append((m1, m2, m3))
                        nv = len(vs)
                        f_arr = (
                            np.array(t_faces, dtype=np.int64)
                            if t_faces
                            else np.zeros((0, 3), dtype=np.int64)
                        )
                        if len(f_arr) and (f_arr.min() < 0 or f_arr.max() >= nv):
                            raise ValueError("3MF triangle index out of range")
                        verts = (
                            np.array(vs, dtype=np.float64)
                            if vs
                            else np.zeros((0, 3), dtype=np.float64)
                        )
                        face_idx = f_arr
                        tri_mats = t_mats
                    elif clt == "components":
                        for c in ch:
                            if _ltag(c) == "component":
                                raw_cid = (c.attrib.get("objectid") or "").strip()
                                if not raw_cid:
                                    raise ValueError("3MF <component> missing objectid")
                                c_part, ext_p = _resolve_ext_path(c.attrib, part_path)
                                if ext_p is not None:
                                    external_parts.append(ext_p)
                                comps.append(
                                    (
                                        c_part,
                                        raw_cid,
                                        _parse_3mf_transform(c.attrib.get("transform")),
                                    )
                                )
                objects[(part_path, oid)] = (
                    verts,
                    face_idx,
                    tri_mats,
                    opid,
                    opidx,
                    comps,
                )

            for ep in external_parts:
                parse_part(ep)

        parse_part(model, root)

        build_items = []
        build_ext_parts = []
        for el in root.iter():
            if _ltag(el) == "build":
                for it in el:
                    if _ltag(it) == "item":
                        raw_oid = (it.attrib.get("objectid") or "").strip()
                        if not raw_oid:
                            raise ValueError("3MF <build><item> missing objectid")
                        b_part, ext_p = _resolve_ext_path(it.attrib, model)
                        if ext_p is not None:
                            build_ext_parts.append(ext_p)
                        build_items.append(
                            (
                                b_part,
                                raw_oid,
                                _parse_3mf_transform(it.attrib.get("transform")),
                            )
                        )
        for ep in build_ext_parts:
            parse_part(ep)

    cols = sorted(
        set(
            loose_cols
            + [
                c
                for pals in palettes_by_part.values()
                for p in pals.values()
                for c in p
                if c is not None
            ]
        )
    )

    mat_to_id = {}
    mat_table = []

    def intern_mat(m):
        val = m if m is not None else _UNCOLORED_3MF
        mid = mat_to_id.get(val)
        if mid is None:
            mid = len(mat_table)
            mat_to_id[val] = mid
            mat_table.append(val)
        return mid

    mesh_verts = []
    mesh_faces = []
    v_offset = 0
    all_tri_coords = []
    all_tri_mat_ids = []

    def walk(key, xform, inherited_col, seen):
        nonlocal v_offset
        if key not in objects:
            raise ValueError(f"3MF references nonexistent objectid={key[1]!r}")
        if key in seen:
            return
        seen = seen | {key}
        part_path = key[0]
        verts, face_idx, tri_mats, opid, opidx, comps = objects[key]
        obj_col = lookup(part_path, opid, opidx) or inherited_col
        if (
            verts is not None
            and face_idx is not None
            and len(verts) > 0
            and len(face_idx) > 0
        ):
            tv = (verts @ xform[:3, :3]) + xform[3, :3]
            mirrored = float(np.linalg.det(xform[:3, :3])) < 0.0
            f_idx = face_idx[:, [0, 2, 1]] if mirrored else face_idx
            mesh_verts.append(tv)
            mesh_faces.append(f_idx + v_offset)
            v_offset += len(tv)
            all_tri_coords.append(tv[f_idx])
            mids = [
                (
                    intern_mat(tc1 if tc1 is not None else obj_col),
                    intern_mat(tc2 if tc2 is not None else obj_col),
                    intern_mat(tc3 if tc3 is not None else obj_col),
                )
                for tc1, tc2, tc3 in tri_mats
            ]
            mid_arr = np.array(mids, dtype=np.int32)
            all_tri_mat_ids.append(mid_arr[:, [0, 2, 1]] if mirrored else mid_arr)
        for c_part, cid, cx in comps:
            walk((c_part, cid), cx @ xform, obj_col, seen)

    for b_part, oid, xf in build_items:
        walk((b_part, oid), xf, None, set())

    if mesh_verts:
        merged_v = np.vstack(mesh_verts)
        merged_f = np.vstack(mesh_faces)
        mesh = trimesh.Trimesh(vertices=merged_v, faces=merged_f, process=False)
        tris = np.vstack(all_tri_coords)
        tri_mat_ids = np.vstack(all_tri_mat_ids)
    else:
        mesh = trimesh.Trimesh()
        tris = np.zeros((0, 3, 3), dtype=np.float64)
        tri_mat_ids = np.zeros((0, 3), dtype=np.int32)

    bindings = {}
    if len(tris) > 0:
        p0, p1, p2 = tris[:, 0], tris[:, 1], tris[:, 2]
        areas = 0.5 * np.linalg.norm(np.cross(p1 - p0, p2 - p0), axis=1)
        pos = areas > 0.0
        if np.any(pos):
            p0, p1, p2 = p0[pos], p1[pos], p2[pos]
            areas = areas[pos]
            mids = tri_mat_ids[pos]
            n_mats = len(mat_table)
            area_acc = np.zeros(n_mats, dtype=np.float64)
            wctr_acc = np.zeros((n_mats, 3), dtype=np.float64)

            uni = (mids[:, 0] == mids[:, 1]) & (mids[:, 0] == mids[:, 2])
            if np.any(uni):
                um = mids[uni, 0]
                ua = areas[uni]
                uctr = (p0[uni] + p1[uni] + p2[uni]) / 3.0
                area_acc += np.bincount(um, weights=ua, minlength=n_mats)
                for ax in range(3):
                    wctr_acc[:, ax] += np.bincount(
                        um, weights=ua * uctr[:, ax], minlength=n_mats
                    )
            if np.any(~uni):
                nu = ~uni
                a3 = areas[nu] / 3.0
                for col_i, w_pts in (
                    (0, 0.5 * p0[nu] + 0.25 * p1[nu] + 0.25 * p2[nu]),
                    (1, 0.25 * p0[nu] + 0.5 * p1[nu] + 0.25 * p2[nu]),
                    (2, 0.25 * p0[nu] + 0.25 * p1[nu] + 0.5 * p2[nu]),
                ):
                    cm = mids[nu, col_i]
                    area_acc += np.bincount(cm, weights=a3, minlength=n_mats)
                    for ax in range(3):
                        wctr_acc[:, ax] += np.bincount(
                            cm, weights=a3 * w_pts[:, ax], minlength=n_mats
                        )

            total_a = float(area_acc.sum()) or 1.0
            for mid, mat_val in enumerate(mat_table):
                if area_acc[mid] > 0.0:
                    bindings[mat_val] = (
                        float(area_acc[mid] / total_a),
                        (wctr_acc[mid] / area_acc[mid]).tolist(),
                    )

    return {
        "mesh": mesh,
        "unit": unit,
        "cols": cols,
        "meta": meta,
        "bindings": bindings,
        "tris": tris,
        "tri_mat_ids": tri_mat_ids,
        "mat_table": mat_table,
    }


def colours_3mf(b):
    """Parsed 3MF (unit, sorted deduplicated (kind, #RRGGBBFF) colours, metadata, per-material area and centroid).

    Validates OPC package structure ([Content_Types].xml, _rels/.rels, 3D model relationship targets,
    and build/component object references), distinguishes colorgroup vs basematerials palettes,
    and normalizes bindings over TOTAL mesh area (including uncolored faces).
    """
    pkg = _parse_3mf_package(b)
    return pkg["unit"], pkg["cols"], pkg["meta"], pkg["bindings"]


def _parse_off_materials(b):
    """Parse OFF/COFF face colours and triangulated geometry for area-share and spatial checks."""
    import numpy as np

    lines = [l.split("#")[0].split() for l in b.decode("utf-8", "replace").splitlines()]
    lines = [l for l in lines if l]
    if not lines or not lines[0][0].endswith("OFF"):
        return {
            "area_shares": {},
            "has_color": False,
            "tris": np.zeros((0, 3, 3), dtype=np.float64),
            "mat_ids": np.zeros(0, dtype=np.int32),
            "mat_table": [],
        }
    head = lines[0][1:] or lines[1]
    off = 1 if lines[0][1:] else 2
    nv, nf = int(head[0]), int(head[1])
    verts = np.array(
        [[float(x) for x in l[:3]] for l in lines[off : off + nv]] or [[0, 0, 0]],
        dtype=np.float64,
    )
    area = {}
    has_color = False
    mat_to_id = {}
    mat_table = []
    raw_tris = []
    raw_mids = []

    def intern_off_mat(col):
        mid = mat_to_id.get(col)
        if mid is None:
            mid = len(mat_table)
            mat_to_id[col] = mid
            mat_table.append(col)
        return mid

    for l in lines[off + nv : off + nv + nf]:
        n = int(l[0])
        if n < 3:
            continue
        if len(l) > n + 1:
            col = tuple(round(float(v), 3) for v in l[n + 1 :])
            has_color = True
        else:
            col = None
        fidx = [int(i) for i in l[1 : n + 1]]
        p = verts[fidx]
        a = 0.5 * float(
            np.linalg.norm(
                sum(np.cross(p[0] - p[k], p[0] - p[k + 1]) for k in range(1, n - 1))
            )
        )
        if a > 0.0:
            area[col] = area.get(col, 0.0) + a
        mid = intern_off_mat(col)
        p0 = p[0]
        for k in range(1, n - 1):
            raw_tris.append((p0, p[k], p[k + 1]))
            raw_mids.append(mid)

    if not has_color:
        area_shares = {}
    else:
        total = sum(area.values()) or 1.0
        area_shares = {k: v / total for k, v in area.items()}

    tris = (
        np.array(raw_tris, dtype=np.float64)
        if raw_tris
        else np.zeros((0, 3, 3), dtype=np.float64)
    )
    mat_ids = (
        np.array(raw_mids, dtype=np.int32) if raw_mids else np.zeros(0, dtype=np.int32)
    )
    return {
        "area_shares": area_shares,
        "has_color": has_color,
        "tris": tris,
        "mat_ids": mat_ids,
        "mat_table": mat_table,
    }


def colours_off(b):
    """Share of the TOTAL surface area per face colour of a COFF/OFF with colours ({} when plain).
    Includes uncolored faces as None when any face is colored, so stripped colors are caught."""
    return _parse_off_materials(b)["area_shares"]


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


def _count_strict_degenerate_faces(mesh, diag):
    """Count total triangles and strictly collapsed / zero-area triangles with conservative tolerances.

    Distinguishes genuinely tiny non-degenerate triangles from repeated-vertex or collinear
    zero-area facets (v_eps = 1e-12 * diag, area_eps = 1e-14 * diag^2).
    """
    import numpy as np

    tris = np.asarray(mesh.triangles, dtype=float)
    n = len(tris)
    if n == 0:
        return 0, 0
    if not np.isfinite(tris).all():
        return n, n
    e1 = tris[:, 1] - tris[:, 0]
    e2 = tris[:, 2] - tris[:, 0]
    e3 = tris[:, 2] - tris[:, 1]
    areas = 0.5 * np.linalg.norm(np.cross(e1, e2), axis=1)
    d01 = np.linalg.norm(e1, axis=1)
    d20 = np.linalg.norm(e2, axis=1)
    d12 = np.linalg.norm(e3, axis=1)
    v_eps = 1e-12 * diag
    area_eps = 1e-14 * diag * diag
    degen = (d01 <= v_eps) | (d12 <= v_eps) | (d20 <= v_eps) | (areas <= area_eps)
    return n, int(degen.sum())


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
    pkg_g = pkg_c = None
    off_g = off_c = None
    wrl_g = wrl_c = None
    try:
        if ext == "3mf":
            pkg_g = _parse_3mf_package(g)
            mg = pkg_g["mesh"]
        elif ext == "wrl":
            wrl_g = _parse_wrl_scene(g)
            mg = wrl_g["mesh"]
        else:
            mg = load_mesh(g, ext)
    except Exception as e:  # noqa: BLE001
        return (g == c), f"gold unreadable ({e}); bytes compared"
    try:
        if ext == "3mf":
            pkg_c = _parse_3mf_package(c)
            mc = pkg_c["mesh"]
        elif ext == "wrl":
            wrl_c = _parse_wrl_scene(c)
            mc = wrl_c["mesh"]
        else:
            mc = load_mesh(c, ext)
    except Exception as e:  # noqa: BLE001
        return False, f"unreadable: {e}"
    try:
        if ext == "pov":
            ok, det = pov_scene(g, c)
            if not ok:
                return False, det
        if ext == "3mf":
            if pkg_g["unit"] != pkg_c["unit"] or pkg_g["meta"] != pkg_c["meta"]:
                return (
                    False,
                    f"3mf unit/metadata {(pkg_g['unit'], pkg_g['meta'])} != {(pkg_c['unit'], pkg_c['meta'])}"[
                        :300
                    ],
                )
            if not _match_3mf_palettes(pkg_g["cols"], pkg_c["cols"]):
                return False, f"3mf colours {pkg_g['cols']} != {pkg_c['cols']}"[:300]
        if ext == "off":
            off_g = _parse_off_materials(g)
            off_c = _parse_off_materials(c)
            if not colours_match(off_g["area_shares"], off_c["area_shares"]):
                return False, "face colours differ (area per colour)"
    except Exception as e:  # noqa: BLE001
        return False, f"unreadable colours: {e}"
    if len(mg.faces) == 0 or len(mc.faces) == 0:
        return (len(mg.faces) == 0) == (len(mc.faces) == 0), "empty"
    diag = float(np.linalg.norm(mg.bounds[1] - mg.bounds[0])) or 1.0
    ng_f, dg_f = _count_strict_degenerate_faces(mg, diag)
    nc_f, dc_f = _count_strict_degenerate_faces(mc, diag)
    if nc_f > 0 and dc_f == nc_f and not (ng_f > 0 and dg_f == ng_f):
        return False, f"all {nc_f} face(s) are degenerate / zero-area"
    if dg_f == 0 and dc_f > 0 and (dc_f / nc_f) > 0.005:
        return (
            False,
            f"mesh has {dc_f} degenerate/zero-area face(s) ({dc_f / nc_f:.2%}) on clean reference",
        )
    if ext == "3mf" and (pkg_g["bindings"] or pkg_c["bindings"]):
        ok_b, det_b = _match_3mf_bindings(pkg_g["bindings"], pkg_c["bindings"], diag)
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

    # Spatial material/color correspondence (runs BEFORE identical-triangle fast path)
    if ext == "3mf" and len(pkg_g["tris"]) > 0 and len(pkg_c["tris"]) > 0:
        mt_g, mt_c = pkg_g["mat_table"], pkg_c["mat_table"]
        compat = np.zeros((len(mt_g), len(mt_c)), dtype=bool)
        for ig, mg_val in enumerate(mt_g):
            for ic, mc_val in enumerate(mt_c):
                if _3mf_color_close(mg_val, mc_val, max_lsb=1):
                    compat[ig, ic] = True
        ok_s, det_s = _match_spatial_materials(
            pkg_g["tris"],
            pkg_g["tri_mat_ids"],
            pkg_c["tris"],
            pkg_c["tri_mat_ids"],
            compat,
            diag,
            "3mf",
        )
        if not ok_s:
            return False, det_s
    if ext == "off" and (off_g["has_color"] or off_c["has_color"]):
        mt_g, mt_c = off_g["mat_table"], off_c["mat_table"]
        compat = np.zeros((len(mt_g), len(mt_c)), dtype=bool)
        for ig, mg_val in enumerate(mt_g):
            for ic, mc_val in enumerate(mt_c):
                if mg_val == mc_val:
                    compat[ig, ic] = True
        ok_s, det_s = _match_spatial_materials(
            off_g["tris"],
            off_g["mat_ids"],
            off_c["tris"],
            off_c["mat_ids"],
            compat,
            diag,
            "off",
        )
        if not ok_s:
            return False, det_s
    if (
        ext == "wrl"
        and wrl_g is not None
        and wrl_c is not None
        and (wrl_g["has_nondefault_color"] or wrl_c["has_nondefault_color"])
        and len(wrl_g["tris"]) > 0
        and len(wrl_c["tris"]) > 0
    ):
        mt_g, mt_c = wrl_g["mat_table"], wrl_c["mat_table"]
        compat = np.zeros((len(mt_g), len(mt_c)), dtype=bool)
        for ig, mg_val in enumerate(mt_g):
            for ic, mc_val in enumerate(mt_c):
                if _wrl_color_close(mg_val, mc_val):
                    compat[ig, ic] = True
        ok_s, det_s = _match_spatial_materials(
            wrl_g["tris"],
            wrl_g["tri_mat_ids"],
            wrl_c["tris"],
            wrl_c["tri_mat_ids"],
            compat,
            diag,
            "wrl",
        )
        if not ok_s:
            return False, det_s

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
            # Rasterize to transparent RGBA (no opaque gray backdrop) so gray strokes (#808080,
            # #7f7f7f) and transparent opacity="0" paths are cleanly distinguished by alpha + RGB.
            subprocess.run(
                [
                    "rsvg-convert",
                    "-w",
                    str(w),
                    "-o",
                    f"{td}/o.png",
                    src,
                ],
                check=True,
                capture_output=True,
                timeout=60,
            )
            p = f"{td}/o.png"
            return Image.open(p).convert("RGBA").copy()
        else:
            subprocess.run(
                ["pdftoppm", "-png", "-r", "50", "-singlefile", src, f"{td}/o"],
                check=True,
                capture_output=True,
                timeout=60,
            )
            p = f"{td}/o.png"
            return Image.open(p).convert("RGB").copy()


def cmp_svg_rgba(ig_rgba, ic_rgba, iou_min=0.99, col_max=0.05):
    """Compare two transparent RGBA SVG rasterizations via painted alpha coverage and contrasting backgrounds."""
    import numpy as np

    if ig_rgba.size != ic_rgba.size:
        return False, f"size {ig_rgba.size} != {ic_rgba.size}"
    ag = np.asarray(ig_rgba, dtype=int)[:, :, 3]
    ac = np.asarray(ic_rgba, dtype=int)[:, :, 3]
    mg = ag > 8
    mc = ac > 8
    union = mg | mc
    if not union.any():
        return True, "both empty"
    if not mc.any():
        return False, f"candidate blank (0 painted px vs {int(mg.sum())} gold px)"
    if not mg.any():
        return False, f"candidate painted {int(mc.sum())} px on blank gold"
    alpha_iou = float((mg & mc).sum()) / float(union.sum())
    alpha_diff = float(np.abs(ag - ac)[union].mean()) / 255.0
    wg = _composite_rgb(ig_rgba, (255, 255, 255, 255))
    wc = _composite_rgb(ic_rgba, (255, 255, 255, 255))
    bg = _composite_rgb(ig_rgba, (0, 0, 0, 255))
    bc = _composite_rgb(ic_rgba, (0, 0, 0, 255))
    col_w = (
        float(
            np.abs(np.asarray(wg, dtype=int) - np.asarray(wc, dtype=int))[union].mean()
        )
        / 255.0
    )
    col_b = (
        float(
            np.abs(np.asarray(bg, dtype=int) - np.asarray(bc, dtype=int))[union].mean()
        )
        / 255.0
    )
    col = max(col_w, col_b)
    if alpha_iou < iou_min or alpha_diff > col_max or col > col_max:
        return (
            False,
            f"alpha_iou {alpha_iou:.4f} alpha_diff {alpha_diff:.3f} colour {col:.3f}",
        )
    # If an SVG paints an opaque backdrop covering most of the canvas, also compare foreground
    # contrast over both white and black composites so missing shapes over a solid rect still fail.
    if mg.mean() > 0.5 or mc.mean() > 0.5:
        ok_w, det_w = cmp_image(wg, wc, iou_min, col_max)
        if not ok_w:
            return False, f"on-white: {det_w}"
        ok_b, det_b = cmp_image(bg, bc, iou_min, col_max)
        if not ok_b:
            return False, f"on-black: {det_b}"
    return True, f"alpha_iou {alpha_iou:.4f} colour {col:.3f}"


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
        return cmp_svg_rgba(ig, ic, 0.99, 0.05)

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


_PNG_KNOWN_CRITICAL = frozenset({b"IHDR", b"PLTE", b"IDAT", b"IEND"})
_PNG_COLOR_CHANNELS = {
    0: (1, frozenset({1, 2, 4, 8, 16})),
    2: (3, frozenset({8, 16})),
    3: (1, frozenset({1, 2, 4, 8})),
    4: (2, frozenset({8, 16})),
    6: (4, frozenset({8, 16})),
}
_PNG_ADAM7_PASSES = (
    (0, 8, 0, 8),
    (4, 8, 0, 8),
    (0, 4, 4, 8),
    (2, 4, 0, 4),
    (0, 2, 2, 4),
    (1, 2, 0, 2),
    (0, 1, 1, 2),
)


def _png_expected_decompressed_len(
    width: int, height: int, bit_depth: int, color_type: int, interlace: int
) -> tuple[int | None, str | None]:
    if width <= 0 or width > 0x7FFFFFFF or height <= 0 or height > 0x7FFFFFFF:
        return None, f"invalid PNG IHDR dimensions {width}x{height}"
    spec = _PNG_COLOR_CHANNELS.get(color_type)
    if spec is None:
        return None, f"invalid PNG IHDR color type {color_type}"
    channels, valid_depths = spec
    if bit_depth not in valid_depths:
        return (
            None,
            f"invalid PNG IHDR bit depth {bit_depth} for color type {color_type}",
        )
    bpp_bits = channels * bit_depth
    if interlace == 0:
        row_bytes = (width * bpp_bits + 7) // 8
        return height * (1 + row_bytes), None
    if interlace == 1:
        total = 0
        for xs, xstep, ys, ystep in _PNG_ADAM7_PASSES:
            pw = (width - xs + xstep - 1) // xstep if width > xs else 0
            ph = (height - ys + ystep - 1) // ystep if height > ys else 0
            if pw > 0 and ph > 0:
                total += ph * (1 + (pw * bpp_bits + 7) // 8)
        return total, None
    return None, f"invalid PNG IHDR interlace method {interlace} (expected 0 or 1)"


def _validate_png_chunks(data: bytes) -> str | None:
    """Validate PNG signature, chunk framing, critical chunks, IHDR/IDAT/IEND, CRCs, and exact scanline length."""
    if not data.startswith(PNG_SIGNATURE):
        return "not a PNG (missing PNG signature)"
    mv = memoryview(data)
    pos = 8
    total = len(data)
    saw_ihdr = False
    saw_idat = False
    saw_iend = False
    expected_decompressed: int | None = None
    ihdr_meta: tuple[int, int, int, int, int] | None = None
    idat_slices = []
    chunk_idx = 0
    while pos < total:
        if pos + 12 > total:
            return f"truncated PNG chunk header at byte {pos}"
        length = struct.unpack(">I", mv[pos : pos + 4])[0]
        if length > 0x7FFFFFFF:
            return f"invalid PNG chunk length {length} at byte {pos}"
        ctype = data[pos + 4 : pos + 8]
        if not all((65 <= b <= 90) or (97 <= b <= 122) for b in ctype):
            return f"invalid PNG chunk type {ctype!r} at byte {pos}"
        if (ctype[0] & 0x20) == 0 and ctype not in _PNG_KNOWN_CRITICAL:
            return f"unknown critical PNG chunk {ctype.decode('ascii')} at byte {pos}"
        end_payload = pos + 8 + length
        end_chunk = end_payload + 4
        if end_chunk > total:
            return f"truncated PNG {ctype.decode('ascii')} chunk at byte {pos}"
        expected_crc = struct.unpack(">I", mv[end_payload:end_chunk])[0]
        actual_crc = zlib.crc32(mv[pos + 4 : end_payload]) & 0xFFFFFFFF
        if actual_crc != expected_crc:
            return f"corrupted PNG CRC in {ctype.decode('ascii')} chunk at byte {pos}"
        if chunk_idx == 0:
            if ctype != b"IHDR" or length != 13:
                return f"invalid initial PNG chunk {ctype.decode('ascii')} (expected 13-byte IHDR)"
            ihdr = data[pos + 8 : end_payload]
            width, height = struct.unpack(">II", ihdr[0:8])
            bit_depth, color_type = ihdr[8], ihdr[9]
            if ihdr[10] != 0:
                return f"invalid PNG IHDR compression method {ihdr[10]} (expected 0)"
            if ihdr[11] != 0:
                return f"invalid PNG IHDR filter method {ihdr[11]} (expected 0)"
            if ihdr[12] not in (0, 1):
                return f"invalid PNG IHDR interlace method {ihdr[12]} (expected 0 or 1)"
            expected_decompressed, ihdr_err = _png_expected_decompressed_len(
                width, height, bit_depth, color_type, ihdr[12]
            )
            if ihdr_err is not None:
                return ihdr_err
            ihdr_meta = (width, height, bit_depth, color_type, ihdr[12])
            saw_ihdr = True
        elif ctype == b"IHDR":
            return "duplicate PNG IHDR chunk"
        elif ctype == b"IDAT":
            saw_idat = True
            idat_slices.append(mv[pos + 8 : end_payload])
        elif ctype == b"IEND":
            if length != 0:
                return f"invalid PNG IEND chunk length {length} (expected 0)"
            saw_iend = True
            pos = end_chunk
            break
        pos = end_chunk
        chunk_idx += 1
    if not saw_ihdr:
        return "missing PNG IHDR chunk"
    if not saw_idat:
        return "missing PNG IDAT chunk"
    if not saw_iend:
        return "truncated PNG (missing terminal IEND chunk)"
    if pos != total:
        return f"trailing {total - pos} byte(s) after PNG IEND chunk"
    decomp = zlib.decompressobj()
    total_out = 0
    max_uncompressed = 128 << 20
    if expected_decompressed is not None and expected_decompressed > max_uncompressed:
        return "PNG IHDR dimensions exceed bounded decompression limit"
    try:
        for sl in idat_slices:
            if decomp.eof and len(sl) > 0:
                return "trailing data after PNG IDAT zlib stream"
            out = decomp.decompress(sl, max_uncompressed - total_out + 1)
            total_out += len(out)
            if total_out > max_uncompressed:
                return "PNG IDAT stream exceeds bounded decompression limit"
        tail = decomp.flush()
        total_out += len(tail)
        if total_out > max_uncompressed:
            return "PNG IDAT stream exceeds bounded decompression limit"
    except zlib.error as e:
        return f"corrupted PNG IDAT zlib stream ({e})"
    if not decomp.eof:
        return "truncated PNG IDAT zlib stream (missing zlib end-of-stream trailer)"
    if decomp.unused_data:
        return f"trailing {len(decomp.unused_data)} byte(s) after PNG IDAT zlib stream"
    if expected_decompressed is not None and total_out != expected_decompressed:
        w_, h_, bd_, ct_, il_ = ihdr_meta
        return (
            f"PNG IDAT decompressed scanline length {total_out} != expected "
            f"{expected_decompressed} for {w_}x{h_} (color_type={ct_}, bit_depth={bd_}, interlace={il_})"
        )
    return None


def _decode_png_rgba(b, label):
    from PIL import Image

    chunk_err = _validate_png_chunks(b)
    if chunk_err is not None:
        return None, 0, f"{label}: {chunk_err}"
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
def compare(name, g, c, *, allow_legacy_extra_time=False):
    if c is None:
        return False, "missing"
    if g == c:
        return True, "identical bytes"
    return _guarded(_compare, name, g, c, allow_legacy_extra_time)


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


def _compare(name, g, c, allow_legacy_extra_time=False):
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
        return cmp_text(g, c, allow_legacy_extra_time=allow_legacy_extra_time)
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
        return cmp_text(
            g,
            c,
            allow_numeric_tol=False,
            normalize_timestamp=False,
            normalize_trace=False,
        )
    if ext in ("json", "param"):
        return cmp_text(
            g,
            c,
            strict_json=True,
            normalize_timestamp=False,
            normalize_trace=False,
            allow_legacy_extra_time=allow_legacy_extra_time,
        )
    base = os.path.basename(name).lower()
    if ext in TIMESTAMP_TEXT_EXTS or base in TIMESTAMP_TEXT_NAMES:
        return cmp_text(
            g,
            c,
            allow_numeric_tol=True,
            normalize_timestamp=True,
            normalize_trace=False,
        )
    if (
        ext == "echo"
        or base in NUMERIC_TOL_TEXT_NAMES
        or base.startswith(("console-", "tree-"))
        or base.endswith(("-vpr.txt", "-vpt.txt", "-vpd.txt", "-vpf.txt"))
    ):
        is_diag_trace = (
            ext == "echo"
            or base in DIAGNOSTIC_TRACE_NAMES
            or base.startswith("console-")
        )
        return cmp_text(
            g,
            c,
            allow_numeric_tol=True,
            normalize_timestamp=False,
            normalize_trace=is_diag_trace,
        )
    if ext == "txt":
        return cmp_text(
            g,
            c,
            allow_numeric_tol=False,
            normalize_timestamp=False,
            normalize_trace=False,
        )
    return cmp_text(
        g, c, allow_numeric_tol=True, normalize_timestamp=False, normalize_trace=False
    )


if __name__ == "__main__":
    import sys

    a, b = sys.argv[1], sys.argv[2]
    with open(a, "rb") as fa, open(b, "rb") as fb:
        print(compare(os.path.basename(a), fa.read(), fb.read()))
