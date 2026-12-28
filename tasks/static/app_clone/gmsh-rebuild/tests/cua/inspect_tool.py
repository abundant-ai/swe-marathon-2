#!/usr/bin/python3 -I
"""Confined file-inspection tool for the CUA stage (/cua/bin/inspect).

- Confines all path arguments strictly to /cua/{sub,ref,models}.
- Opens every path component via dir_fd + O_NOFOLLOW + O_NONBLOCK so root never follows a
  symlink or opens a FIFO/device planted by the submission.
- Runs external tools (diff, cmp, head, tail, cat, wc, file, identify, compare, md5sum,
  sha256sum, grep, ls) and built-in full-file comparators (numdiff, xcheck, imgcheck) on
  private copies inside a non-listable temp directory as INSPECT_UID (10002).
- Supports `inspect ls /cua/ref` and `inspect ls /cua/sub` safely without exposing /cua/ref to
  the submission or failing with Permission denied.
- Marks truncated stdout explicitly when output exceeds 1 MiB.
"""
from __future__ import annotations

import math
import os
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import zlib
from collections import Counter
from pathlib import Path

TOOLS = {
    "diff", "cmp", "head", "tail", "cat", "wc", "file", "identify",
    "compare", "md5sum", "sha256sum", "grep", "ls", "numdiff", "xcheck", "imgcheck",
}
ALLOWED_ROOTS = {
    "sub": "/cua/sub",
    "ref": "/cua/ref",
    "models": "/cua/models",
}
INSPECT_DIR = "/cua/inspect"
INSPECT_UID = 10002
MAX_FILE_BYTES = 1 << 30
MAX_STDOUT = 1 << 20
MAX_STDERR = 1 << 16
MAX_NUMDIFF_BYTES = 64 * (1 << 20)
MAX_NUM_TOKEN_LEN = 1024

NUM_RX_STD = re.compile(rb"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?")
NUM_RX_UNV = re.compile(rb"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+|[dD][+-]\d+)?")
QUOTE_RX = re.compile(rb'"(?:\\.|[^"\\])*"')
WHOLE_RX = re.compile(rb"[-+]?\d+")
REL_TOL = 1e-6
ABS_TOL = 1e-12

_STEP_STR = rb"(?:'(?:''|[^'])*'|\$)"
_GLOBAL_MASK_RULES = [
    (re.compile(rb"/cua/(?:sub|ref|models)/"), b"/cua/SIDE/"),
    (re.compile(rb"/cua/home-(?:sub|ref)/"), b"/cua/home-SIDE/"),
    (re.compile(rb"/(?:opt/gold|app/rebuild)/(?:bin|lib)\b"), b"GMSH_PREFIX"),
    (
        re.compile(
            rb"(^(?:Info\s*:\s*)?(?:Started|Stopped) on )"
            rb"(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun) (?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) [ \d]\d [\d:]{8} \d{4}"
            rb"(?: \(From start: [^)\r\n]*\))?[ \t]*\r?$",
            re.M,
        ),
        rb"\1DATE",
    ),
    (re.compile(rb"(FILE_NAME\s*\(\s*)" + _STEP_STR + rb"(\s*,\s*)" + _STEP_STR + rb"(\s*,.*?\)\s*;)", re.DOTALL), rb"\1'PATH'\2'DATE'\3"),
    (re.compile(rb"(General\.Build(?:Options|Info)\s*=\s*)(['\"])[^'\"\n]*\2"), rb"\1\2MASKED\2"),
    (re.compile(rb"(ExecutableFileName\s*=\s*)(['\"])[^'\"\n]*\2"), rb"\1\2GMSH_EXE\2"),
    (re.compile(rb"(Mesh\.CpuTime\s*=\s*)[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?"), rb"\1TIME"),
    # Anchor CreationDate only to PostScript/EPS/PDF metadata headers (never inside quoted option values)
    (re.compile(rb"^(%%CreationDate\s*:[^\n]*|/CreationDate\s*\([^)\n]*\))", re.M), b"CreationDate MASKED"),
]

# Generic timing/date masks applied ONLY outside double-quoted strings so persistent quoted
# option values (e.g. General.OptionsFileName = "CreationDate_a.opt";) are never hidden.
_UNQUOTED_MASK_RULES = [
    (re.compile(rb"\((Wall|CPU)[^)]*\)"), b"(TIME)"),
    (re.compile(rb"\b(Mon|Tue|Wed|Thu|Fri|Sat|Sun) (Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) [ \d]\d [\d:]{8} \d{4}\b"), b"DATE"),
]

_MASK_RULES = [*_GLOBAL_MASK_RULES, *_UNQUOTED_MASK_RULES]

# Strictly window/dialog geometry and runtime build metadata keys (never user drawing/mesh/print settings).
_OPT_VOLATILE_LINE = re.compile(
    rb"^\s*(?:"
    rb"General\.Graphics(?:Position[XY]|Width|Height)|"
    rb"General\.(?:Menu|Message|Option|Plugin|Statistics|Visibility|Clip|Clipping|Context|Manipulator|"
    rb"Fltk|Field|FileChooser|Solver|Extra|HighOrderTools|Quadqs)\w*(?:Position[XY]|Width|Height)|"
    rb"General\.Position[XY]|"
    rb"General\.ExecutableFileName|"
    rb"General\.Build(?:Options|Info)|"
    rb"Mesh\.CpuTime"
    rb")\s*="
)

# Read-only mesh count and quality statistics keys exempt ONLY on the independent clean-room
# mesher branch (NEVER persistent user settings such as Mesh.NbPartitions).
_OPT_MESH_STAT_KEYS: frozenset[bytes] = frozenset({
    b"Mesh.NbNodes",
    b"Mesh.NbPoints",
    b"Mesh.NbLines",
    b"Mesh.NbTriangles",
    b"Mesh.NbQuadrangles",
    b"Mesh.NbTetrahedra",
    b"Mesh.NbHexahedra",
    b"Mesh.NbPrisms",
    b"Mesh.NbPyramids",
    b"Mesh.NbTrihedra",
    b"Mesh.NbElements",
    b"Mesh.NbVertices",
    b"Mesh.NbRegions",
    b"Mesh.NbFaces",
    b"Mesh.NbEdges",
    b"Mesh.MinQuality",
    b"Mesh.AvgQuality",
    b"Mesh.MaxQuality",
})
_OPT_KEY_RX = re.compile(rb"^\s*([A-Za-z0-9_.\[\]]+)\s*=")


def _is_same_mesh_stat_opt(la: bytes, lb: bytes) -> bool:
    ma, mb = _OPT_KEY_RX.match(la), _OPT_KEY_RX.match(lb)
    return bool(ma and mb and ma.group(1) == mb.group(1) and ma.group(1) in _OPT_MESH_STAT_KEYS)


def _norm_int_token(tok: bytes) -> bytes:
    """Normalize a signed integer token without unbounded int() conversion."""
    neg = tok.startswith(b"-")
    digits = tok.lstrip(b"+-").lstrip(b"0")
    if not digits:
        return b"0"
    return (b"-" + digits) if neg else digits


def _resolve_confined(arg: str, cwd: str) -> tuple[str, list[str]] | None:
    """If `arg` targets a path under ALLOWED_ROOTS, return (side, relative_parts).
    Non-path arguments (grep patterns, compare metric/fuzz values) without `/` and not
    `.`/`..` return None without consulting cwd. Raises ValueError if a path argument
    escapes ALLOWED_ROOTS."""
    if arg == "null:":
        return None
    looks_like_path = arg.startswith("/") or "/" in arg or arg in (".", "..")
    if not looks_like_path:
        return None
    norm = os.path.normpath(os.path.join(cwd, arg))
    for side, root in ALLOWED_ROOTS.items():
        root_norm = os.path.normpath(root)
        if norm == root_norm:
            return side, []
        if norm.startswith(root_norm + "/"):
            rel = norm[len(root_norm) + 1:]
            parts = [p for p in rel.split("/") if p and p != "."]
            if any(p == ".." for p in parts):
                raise ValueError(f"inspect: invalid path: {arg}")
            return side, parts
    raise ValueError(f"inspect: path outside /cua/{{sub,ref,models}} is not allowed: {arg}")


def _open_dir_confined(side: str, parts: list[str]) -> int:
    """Open a directory under ALLOWED_ROOTS[side] step-by-step with O_NOFOLLOW."""
    dfd = os.open(ALLOWED_ROOTS[side], os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in parts:
            nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dfd)
            os.close(dfd)
            dfd = nxt
        return dfd
    except Exception:
        os.close(dfd)
        raise


def _copy_file_confined(side: str, parts: list[str], td: str) -> str:
    """Safely copy one regular file under ALLOWED_ROOTS[side] into td without following symlinks."""
    if not parts:
        raise ValueError(f"inspect: {ALLOWED_ROOTS[side]} is a directory")
    dfd = _open_dir_confined(side, parts[:-1])
    try:
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dfd)
    finally:
        os.close(dfd)
    with os.fdopen(fd, "rb") as fi:
        st = os.fstat(fi.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_FILE_BYTES:
            raise ValueError(f"inspect: not a regular file (or over 1 GiB): {side}/{'/'.join(parts)}")
        rel_dst = os.path.join(side, *parts)
        dst = os.path.join(td, rel_dst)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst, "wb") as fo:
            shutil.copyfileobj(fi, fo)
    return rel_dst


def _format_ls_dir(side: str, parts: list[str], long_fmt: bool, show_all: bool) -> list[str]:
    """Safely list a directory under ALLOWED_ROOTS without following symlinks."""
    dfd = _open_dir_confined(side, parts)
    try:
        names = sorted(n for n in os.listdir(dfd) if show_all or not n.startswith("."))
        lines = []
        for n in names:
            st = os.stat(n, dir_fd=dfd, follow_symlinks=False)
            if long_fmt:
                mode_s = stat.filemode(st.st_mode)
                suffix = " -> [symlink]" if stat.S_ISLNK(st.st_mode) else ""
                lines.append(f"{mode_s} {st.st_nlink:2d} {st.st_size:10d} {n}{suffix}")
            else:
                lines.append(n)
        return lines
    finally:
        os.close(dfd)


def _apply_mask_rules(data: bytes, rules: list) -> bytes:
    for rx, rep in rules:
        data = rx.sub(rep, data)
    return data


def _mask_bytes(data: bytes) -> bytes:
    data = _apply_mask_rules(data, _GLOBAL_MASK_RULES)
    if b'"' not in data:
        return _apply_mask_rules(data, _UNQUOTED_MASK_RULES)
    parts: list[bytes] = []
    pos = 0
    for qm in QUOTE_RX.finditer(data):
        if qm.start() > pos:
            parts.append(_apply_mask_rules(data[pos:qm.start()], _UNQUOTED_MASK_RULES))
        parts.append(qm.group(0))
        pos = qm.end()
    if pos < len(data):
        parts.append(_apply_mask_rules(data[pos:], _UNQUOTED_MASK_RULES))
    return b"".join(parts)


# Complete official Gmsh 4.15.2 MSH 4.1 fixed-arity element type table (GmshDefines.h / MElement::getInfoMSH).
_MSH_ARITY: dict[int, int] = {
    # 0D points
    15: 1, 133: 1,
    # 1D lines (orders 0..10 + border/child/xfem)
    1: 2, 8: 3, 26: 4, 27: 5, 28: 6, 62: 7, 63: 8, 64: 9, 65: 10, 66: 11,
    67: 2, 70: 2, 84: 1, 134: 2,
    # 2D triangles (orders 0..10 complete & incomplete + border/xfem)
    2: 3, 9: 6, 20: 9, 21: 10, 22: 12, 23: 15, 24: 15, 25: 21,
    42: 28, 43: 36, 44: 45, 45: 55, 46: 66,
    52: 18, 53: 21, 54: 24, 55: 27, 56: 30,
    68: 3, 85: 1, 135: 3,
    # 2D quadrangles (orders 0..10 complete & incomplete)
    3: 4, 10: 9, 16: 8, 36: 16, 37: 25, 38: 36, 39: 12, 40: 16, 41: 20,
    47: 49, 48: 64, 49: 81, 50: 100, 51: 121,
    57: 24, 58: 28, 59: 32, 60: 36, 61: 40, 86: 1,
    # 3D tetrahedra (orders 0..10 complete & incomplete + xfem)
    4: 4, 11: 10, 29: 20, 30: 35, 31: 56, 32: 22, 33: 28,
    71: 84, 72: 120, 73: 165, 74: 220, 75: 286,
    79: 34, 80: 40, 81: 46, 82: 52, 83: 58, 87: 1, 136: 4, 137: 16,
    # 3D hexahedra (orders 0..9 complete & incomplete)
    5: 8, 12: 27, 17: 20, 88: 1,
    92: 64, 93: 125, 94: 216, 95: 343, 96: 512, 97: 729, 98: 1000,
    99: 32, 100: 44, 101: 56, 102: 68, 103: 80, 104: 92, 105: 104,
    # 3D prisms (orders 0..9 complete & incomplete)
    6: 6, 13: 18, 18: 15, 89: 1, 90: 40, 91: 75,
    106: 126, 107: 196, 108: 288, 109: 405, 110: 550,
    111: 24, 112: 33, 113: 42, 114: 51, 115: 60, 116: 69, 117: 78,
    # 3D pyramids (orders 0..9 complete & incomplete)
    7: 5, 14: 14, 19: 13, 132: 1,
    118: 30, 119: 55, 120: 91, 121: 140, 122: 204, 123: 285, 124: 385,
    125: 21, 126: 29, 127: 37, 128: 45, 129: 53, 130: 61, 131: 69,
    # 3D trihedron
    140: 4,
}

# Order >= 1 element families (first k nodes are primary geometric corners).
_MSH_LINE_TYPES: frozenset[int] = frozenset({1, 8, 26, 27, 28, 62, 63, 64, 65, 66, 67, 70, 134})
_MSH_TRI_TYPES: frozenset[int] = frozenset({
    2, 9, 20, 21, 22, 23, 24, 25, 42, 43, 44, 45, 46, 52, 53, 54, 55, 56, 68, 135,
})
_MSH_QUAD_TYPES: frozenset[int] = frozenset({
    3, 10, 16, 36, 37, 38, 39, 40, 41, 47, 48, 49, 50, 51, 57, 58, 59, 60, 61,
})
_MSH_TET_TYPES: frozenset[int] = frozenset({
    4, 11, 29, 30, 31, 32, 33, 71, 72, 73, 74, 75, 79, 80, 81, 82, 83, 136, 137,
})
_MSH_HEX_TYPES: frozenset[int] = frozenset({
    5, 12, 17, 92, 93, 94, 95, 96, 97, 98, 99, 100, 101, 102, 103, 104, 105,
})
_MSH_PRISM_TYPES: frozenset[int] = frozenset({
    6, 13, 18, 90, 91, 106, 107, 108, 109, 110, 111, 112, 113, 114, 115, 116, 117,
})
_MSH_PYR_TYPES: frozenset[int] = frozenset({
    7, 14, 19, 118, 119, 120, 121, 122, 123, 124, 125, 126, 127, 128, 129, 130, 131,
})

_MSH_DIM: dict[int, int] = {
    15: 0, 133: 0,
    84: 1, **{t: 1 for t in _MSH_LINE_TYPES},
    85: 2, 86: 2, **{t: 2 for t in _MSH_TRI_TYPES | _MSH_QUAD_TYPES},
    87: 3, 88: 3, 89: 3, 132: 3, 140: 3,
    **{t: 3 for t in _MSH_TET_TYPES | _MSH_HEX_TYPES | _MSH_PRISM_TYPES | _MSH_PYR_TYPES},
}

# Gmsh official second-order edge-to-midnode index triples (corner_a, corner_b, mid_node).
_SECOND_ORDER_EDGES: dict[int, tuple[tuple[int, int, int], ...]] = {
    8: ((0, 1, 2),),
    9: ((0, 1, 3), (1, 2, 4), (2, 0, 5)),
    10: ((0, 1, 4), (1, 2, 5), (2, 3, 6), (3, 0, 7)),
    16: ((0, 1, 4), (1, 2, 5), (2, 3, 6), (3, 0, 7)),
    11: ((0, 1, 4), (1, 2, 5), (2, 0, 6), (3, 0, 7), (2, 3, 8), (3, 1, 9)),
}

# Primary corner faces for face-adjacency connected-component analysis and 3D boundary conformity.
_ELEM_FACES: dict[int, tuple[tuple[int, ...], ...]] = {
    **{t: ((0, 1), (1, 2), (2, 0)) for t in _MSH_TRI_TYPES},
    **{t: ((0, 1), (1, 2), (2, 3), (3, 0)) for t in _MSH_QUAD_TYPES},
    **{t: ((0, 1, 2), (0, 1, 3), (1, 2, 3), (0, 2, 3)) for t in _MSH_TET_TYPES},
    **{
        t: ((0, 1, 2, 3), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7))
        for t in _MSH_HEX_TYPES
    },
    **{
        t: ((0, 1, 2), (3, 4, 5), (0, 1, 4, 3), (1, 2, 5, 4), (2, 0, 3, 5))
        for t in _MSH_PRISM_TYPES
    },
    **{
        t: ((0, 1, 2, 3), (0, 1, 4), (1, 2, 4), (2, 3, 4), (3, 0, 4))
        for t in _MSH_PYR_TYPES
    },
}

# Number of primary corner nodes for 2D surface element types (triangles=3, quads=4).
_SURF_CORNER_COUNT: dict[int, int] = {
    **{t: 3 for t in _MSH_TRI_TYPES},
    **{t: 4 for t in _MSH_QUAD_TYPES},
}


def _tri_area(p0: tuple[float, float, float], p1: tuple[float, float, float], p2: tuple[float, float, float]) -> float:
    ax, ay, az = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
    bx, by, bz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
    cx = ay * bz - az * by
    cy = az * bx - ax * bz
    cz = ax * by - ay * bx
    return 0.5 * math.sqrt(cx * cx + cy * cy + cz * cz)


def _tet_signed_vol(
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
    p2: tuple[float, float, float],
    p3: tuple[float, float, float],
) -> float:
    ax, ay, az = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
    bx, by, bz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
    cx, cy, cz = p3[0] - p0[0], p3[1] - p0[1], p3[2] - p0[2]
    det = ax * (by * cz - bz * cy) - ay * (bx * cz - bz * cx) + az * (bx * cy - by * cx)
    return det / 6.0


def _tet_vol(
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
    p2: tuple[float, float, float],
    p3: tuple[float, float, float],
) -> float:
    return abs(_tet_signed_vol(p0, p1, p2, p3))


def _point_tri_dist_sq(
    p: tuple[float, float, float],
    a: tuple[float, float, float],
    b: tuple[float, float, float],
    c: tuple[float, float, float],
) -> float:
    """Exact squared Euclidean distance from 3D point p to triangle (a, b, c) (Ericson 5.1.5)."""
    px, py, pz = p
    ax, ay, az = a
    abx, aby, abz = b[0] - ax, b[1] - ay, b[2] - az
    acx, acy, acz = c[0] - ax, c[1] - ay, c[2] - az
    apx, apy, apz = px - ax, py - ay, pz - az

    d1 = abx * apx + aby * apy + abz * apz
    d2 = acx * apx + acy * apy + acz * apz
    if d1 <= 0.0 and d2 <= 0.0:
        return apx * apx + apy * apy + apz * apz

    bpx, bpy, bpz = px - b[0], py - b[1], pz - b[2]
    d3 = abx * bpx + aby * bpy + abz * bpz
    d4 = acx * bpx + acy * bpy + acz * bpz
    if d3 >= 0.0 and d4 <= d3:
        return bpx * bpx + bpy * bpy + bpz * bpz

    vc = d1 * d4 - d3 * d2
    if vc <= 0.0 and d1 >= 0.0 and d3 <= 0.0:
        denom = d1 - d3
        v = (d1 / denom) if denom > 0.0 else 0.0
        dx = apx - v * abx
        dy = apy - v * aby
        dz = apz - v * abz
        return dx * dx + dy * dy + dz * dz

    cpx, cpy, cpz = px - c[0], py - c[1], pz - c[2]
    d5 = abx * cpx + aby * cpy + abz * cpz
    d6 = acx * cpx + acy * cpy + acz * cpz
    if d6 >= 0.0 and d5 <= d6:
        return cpx * cpx + cpy * cpy + cpz * cpz

    vb = d5 * d2 - d1 * d6
    if vb <= 0.0 and d2 >= 0.0 and d6 <= 0.0:
        denom = d2 - d6
        w = (d2 / denom) if denom > 0.0 else 0.0
        dx = apx - w * acx
        dy = apy - w * acy
        dz = apz - w * acz
        return dx * dx + dy * dy + dz * dz

    va = d3 * d6 - d5 * d4
    if va <= 0.0 and (d4 - d3) >= 0.0 and (d5 - d6) >= 0.0:
        d43 = d4 - d3
        denom = d43 + (d5 - d6)
        w = (d43 / denom) if denom > 0.0 else 0.0
        dx = bpx - w * (c[0] - b[0])
        dy = bpy - w * (c[1] - b[1])
        dz = bpz - w * (c[2] - b[2])
        return dx * dx + dy * dy + dz * dz

    denom = va + vb + vc
    if denom <= 0.0:
        return min(
            apx * apx + apy * apy + apz * apz,
            bpx * bpx + bpy * bpy + bpz * bpz,
            cpx * cpx + cpy * cpy + cpz * cpz,
        )
    inv_denom = 1.0 / denom
    v = vb * inv_denom
    w = vc * inv_denom
    dx = apx - v * abx - w * acx
    dy = apy - v * aby - w * acy
    dz = apz - v * abz - w * acz
    return dx * dx + dy * dy + dz * dz


def _build_tri_bvh(
    tris: list[
        tuple[
            tuple[float, float, float],
            tuple[float, float, float],
            tuple[float, float, float],
            float, float, float, float, float, float,
        ]
    ],
) -> tuple | None:
    if not tris:
        return None
    xmin = min(t[3] for t in tris)
    ymin = min(t[4] for t in tris)
    zmin = min(t[5] for t in tris)
    xmax = max(t[6] for t in tris)
    ymax = max(t[7] for t in tris)
    zmax = max(t[8] for t in tris)
    if len(tris) <= 8:
        return (xmin, ymin, zmin, xmax, ymax, zmax, None, None, tris)
    dx, dy, dz = xmax - xmin, ymax - ymin, zmax - zmin
    if dx >= dy and dx >= dz:
        tris.sort(key=lambda t: t[3] + t[6])
    elif dy >= dz:
        tris.sort(key=lambda t: t[4] + t[7])
    else:
        tris.sort(key=lambda t: t[5] + t[8])
    mid = len(tris) // 2
    left = _build_tri_bvh(tris[:mid])
    right = _build_tri_bvh(tris[mid:])
    return (xmin, ymin, zmin, xmax, ymax, zmax, left, right, None)


def _point_near_tri_bvh(bvh: tuple | None, p: tuple[float, float, float], tol: float) -> bool:
    """Return True iff point p lies within Euclidean distance tol of any triangle in bvh."""
    if bvh is None:
        return False
    px, py, pz = p
    tol_sq = tol * tol
    stack = [bvh]
    while stack:
        xmin, ymin, zmin, xmax, ymax, zmax, left, right, leaf = stack.pop()
        if (
            px < xmin - tol
            or px > xmax + tol
            or py < ymin - tol
            or py > ymax + tol
            or pz < zmin - tol
            or pz > zmax + tol
        ):
            continue
        if leaf is not None:
            for a, b, c, tx0, ty0, tz0, tx1, ty1, tz1 in leaf:
                if (
                    px < tx0 - tol
                    or px > tx1 + tol
                    or py < ty0 - tol
                    or py > ty1 + tol
                    or pz < tz0 - tol
                    or pz > tz1 + tol
                ):
                    continue
                if _point_tri_dist_sq(p, a, b, c) <= tol_sq:
                    return True
        else:
            if left is not None:
                stack.append(left)
            if right is not None:
                stack.append(right)
    return False


def _build_vol_outer_tri_bvh(
    elements_3d: list[tuple[int, list[int]]],
    nodes: dict[int, tuple[float, float, float]],
) -> tuple | None:
    """Build an AABB BVH over outer boundary triangles (multiplicity 1) of 3D volume elements."""
    face_counts: dict[tuple[int, ...], int] = {}
    face_ordered: dict[tuple[int, ...], tuple[int, ...]] = {}
    all_ordered: dict[tuple[int, ...], tuple[int, ...]] = {}
    seen_elems: set[tuple[int, tuple[int, ...]]] = set()
    for etype, ns in elements_3d:
        faces = _ELEM_FACES.get(etype)
        if not faces:
            continue
        ekey = (etype, tuple(sorted(ns)))
        if ekey in seen_elems:
            continue
        seen_elems.add(ekey)
        for f in faces:
            ord_f = tuple(ns[k] for k in f)
            key_f = tuple(sorted(ord_f))
            cnt = face_counts.get(key_f, 0) + 1
            face_counts[key_f] = cnt
            if cnt == 1:
                face_ordered[key_f] = ord_f
                all_ordered[key_f] = ord_f
            elif cnt == 2:
                face_ordered.pop(key_f, None)
    bnd_faces = face_ordered.values() if face_ordered else all_ordered.values()
    tris: list[
        tuple[
            tuple[float, float, float],
            tuple[float, float, float],
            tuple[float, float, float],
            float, float, float, float, float, float,
        ]
    ] = []
    for ord_f in bnd_faces:
        if len(ord_f) == 3:
            a, b, c = nodes[ord_f[0]], nodes[ord_f[1]], nodes[ord_f[2]]
            tris.append((
                a, b, c,
                min(a[0], b[0], c[0]), min(a[1], b[1], c[1]), min(a[2], b[2], c[2]),
                max(a[0], b[0], c[0]), max(a[1], b[1], c[1]), max(a[2], b[2], c[2]),
            ))
        elif len(ord_f) == 4:
            p0, p1, p2, p3 = nodes[ord_f[0]], nodes[ord_f[1]], nodes[ord_f[2]], nodes[ord_f[3]]
            tris.append((
                p0, p1, p2,
                min(p0[0], p1[0], p2[0]), min(p0[1], p1[1], p2[1]), min(p0[2], p1[2], p2[2]),
                max(p0[0], p1[0], p2[0]), max(p0[1], p1[1], p2[1]), max(p0[2], p1[2], p2[2]),
            ))
            tris.append((
                p0, p2, p3,
                min(p0[0], p2[0], p3[0]), min(p0[1], p2[1], p3[1]), min(p0[2], p2[2], p3[2]),
                max(p0[0], p2[0], p3[0]), max(p0[1], p2[1], p3[1]), max(p0[2], p2[2], p3[2]),
            ))
    return _build_tri_bvh(tris)


def _tet10_shape_grad(u: float, v: float, w: float) -> tuple[tuple[float, float, float], ...]:
    """Gradients (dN/du, dN/dv, dN/dw) of Gmsh type-11 10-node quadratic tetrahedron shape functions."""
    l0 = 1.0 - u - v - w
    d0 = 1.0 - 4.0 * l0
    return (
        (d0, d0, d0),
        (4.0 * u - 1.0, 0.0, 0.0),
        (0.0, 4.0 * v - 1.0, 0.0),
        (0.0, 0.0, 4.0 * w - 1.0),
        (4.0 * (l0 - u), -4.0 * u, -4.0 * u),
        (4.0 * v, 4.0 * u, 0.0),
        (-4.0 * v, 4.0 * (l0 - v), -4.0 * v),
        (-4.0 * w, -4.0 * w, 4.0 * (l0 - w)),
        (0.0, 4.0 * w, 4.0 * v),
        (4.0 * w, 0.0, 4.0 * u),
    )


_TET10_GAUSS_A = (5.0 + 3.0 * math.sqrt(5.0)) / 20.0
_TET10_GAUSS_B = (5.0 - math.sqrt(5.0)) / 20.0
# 4 corners, 6 mid-edges, 4 face centroids, 4 interior Gauss points, and volume centroid
_TET10_SAMPLE_PTS: tuple[tuple[float, float, float], ...] = (
    (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0),
    (0.5, 0.0, 0.0), (0.5, 0.5, 0.0), (0.0, 0.5, 0.0),
    (0.0, 0.0, 0.5), (0.0, 0.5, 0.5), (0.5, 0.0, 0.5),
    (1.0 / 3.0, 1.0 / 3.0, 0.0), (1.0 / 3.0, 0.0, 1.0 / 3.0),
    (0.0, 1.0 / 3.0, 1.0 / 3.0), (1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0),
    (_TET10_GAUSS_A, _TET10_GAUSS_B, _TET10_GAUSS_B),
    (_TET10_GAUSS_B, _TET10_GAUSS_A, _TET10_GAUSS_B),
    (_TET10_GAUSS_B, _TET10_GAUSS_B, _TET10_GAUSS_A),
    (_TET10_GAUSS_B, _TET10_GAUSS_B, _TET10_GAUSS_B),
    (0.25, 0.25, 0.25),
)
_TET10_GRAD_TABLES: tuple[tuple[tuple[int, float, float, float], ...], ...] = tuple(
    tuple((k, du, dv, dw) for k, (du, dv, dw) in enumerate(_tet10_shape_grad(u, v, w)) if du or dv or dw)
    for u, v, w in _TET10_SAMPLE_PTS
)


def _tet10_min_jacobian(pts: list[tuple[float, float, float]]) -> float:
    """Minimum quadratic isoparametric Jacobian determinant across Gmsh type-11 sample points."""
    min_det = math.inf
    for row in _TET10_GRAD_TABLES:
        ux = uy = uz = 0.0
        vx = vy = vz = 0.0
        wx = wy = wz = 0.0
        for k, du, dv, dw in row:
            px, py, pz = pts[k]
            if du:
                ux += du * px
                uy += du * py
                uz += du * pz
            if dv:
                vx += dv * px
                vy += dv * py
                vz += dv * pz
            if dw:
                wx += dw * px
                wy += dw * py
                wz += dw * pz
        det = ux * (vy * wz - vz * wy) - uy * (vx * wz - vz * wx) + uz * (vx * wy - vy * wx)
        if det < min_det:
            min_det = det
    return min_det


def _elem_measure(etype: int, ns: list[int], nodes: dict[int, tuple[float, float, float]]) -> float:
    if etype in _MSH_LINE_TYPES:
        return math.dist(nodes[ns[0]], nodes[ns[1]])
    if etype in _MSH_TRI_TYPES:
        return _tri_area(nodes[ns[0]], nodes[ns[1]], nodes[ns[2]])
    if etype in _MSH_QUAD_TYPES:
        p0, p1, p2, p3 = nodes[ns[0]], nodes[ns[1]], nodes[ns[2]], nodes[ns[3]]
        return _tri_area(p0, p1, p2) + _tri_area(p0, p2, p3)
    if etype in _MSH_TET_TYPES:
        return _tet_vol(nodes[ns[0]], nodes[ns[1]], nodes[ns[2]], nodes[ns[3]])
    if etype in _MSH_HEX_TYPES:
        p = [nodes[ns[k]] for k in range(8)]
        return (
            _tet_vol(p[0], p[1], p[3], p[4])
            + _tet_vol(p[1], p[2], p[3], p[6])
            + _tet_vol(p[1], p[4], p[5], p[6])
            + _tet_vol(p[3], p[4], p[6], p[7])
            + _tet_vol(p[1], p[3], p[4], p[6])
        )
    if etype in _MSH_PRISM_TYPES:
        p = [nodes[ns[k]] for k in range(6)]
        return _tet_vol(p[0], p[1], p[2], p[3]) + _tet_vol(p[1], p[2], p[3], p[4]) + _tet_vol(p[2], p[3], p[4], p[5])
    if etype in _MSH_PYR_TYPES:
        p = [nodes[ns[k]] for k in range(5)]
        return _tet_vol(p[0], p[1], p[2], p[4]) + _tet_vol(p[0], p[2], p[3], p[4])
    return 0.0


def _check_3d_volume_cavities(
    elements_3d: list[tuple[int, list[int]]],
    surf_elems_with_ent: list[tuple[int, int, list[int]]],
    nodes: dict[int, tuple[float, float, float]],
    errors: list[str],
) -> None:
    """Validate 3D volume face incidence, closed 2D boundary completeness, and absence of undeclared internal cavities."""
    n = len(elements_3d)
    if n == 0:
        return
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    vol_face_counts: dict[tuple[int, ...], int] = {}
    face_owner: dict[tuple[int, ...], int] = {}
    face_orient: dict[tuple[int, ...], tuple[int, ...]] = {}

    for idx, (etype, ns) in enumerate(elements_3d):
        faces = _ELEM_FACES.get(etype)
        if not faces:
            continue
        corner_ids = {ns[k] for f in faces for k in f}
        inv_c = 1.0 / len(corner_ids)
        cex = sum(nodes[nid][0] for nid in corner_ids) * inv_c
        cey = sum(nodes[nid][1] for nid in corner_ids) * inv_c
        cez = sum(nodes[nid][2] for nid in corner_ids) * inv_c
        for f in faces:
            ord_f = tuple(ns[k] for k in f)
            key_f = tuple(sorted(ord_f))
            cnt = vol_face_counts.get(key_f, 0) + 1
            vol_face_counts[key_f] = cnt
            prev = face_owner.get(key_f)
            if prev is None:
                face_owner[key_f] = idx
                # Orient face outward from this 3D element for divergence-theorem cavity volume
                p0, p1, p2 = nodes[ord_f[0]], nodes[ord_f[1]], nodes[ord_f[2]]
                ax, ay, az = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
                bx, by, bz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
                nx = ay * bz - az * by
                ny = az * bx - ax * bz
                nz = ax * by - ay * bx
                nf = len(ord_f)
                fcx = sum(nodes[nid][0] for nid in ord_f) / nf
                fcy = sum(nodes[nid][1] for nid in ord_f) / nf
                fcz = sum(nodes[nid][2] for nid in ord_f) / nf
                if nx * (fcx - cex) + ny * (fcy - cey) + nz * (fcz - cez) < 0.0:
                    ord_f = ord_f[::-1]
                face_orient[key_f] = ord_f
            else:
                union(prev, idx)

    over_shared = sum(1 for c in vol_face_counts.values() if c > 2)
    if over_shared > 0:
        errors.append(
            f"3D volume mesh has {over_shared} non-manifold/overlapping face(s) shared by >2 elements"
        )

    surf_faces_by_key: dict[tuple[int, ...], tuple[int, ...]] = {}
    for _etag_ent, etype, ns in surf_elems_with_ent:
        nc = _SURF_CORNER_COUNT.get(etype)
        if nc is not None and len(ns) >= nc:
            ord_s = tuple(ns[:nc])
            surf_faces_by_key[tuple(sorted(ord_s))] = ord_s

    comp_exposed: dict[int, list[tuple[int, ...]]] = {}
    for key_f, cnt in vol_face_counts.items():
        if cnt == 1:
            comp_exposed.setdefault(find(face_owner[key_f]), []).append(key_f)

    def _tet_origin_vol(
        o: tuple[float, float, float],
        p0: tuple[float, float, float],
        p1: tuple[float, float, float],
        p2: tuple[float, float, float],
    ) -> float:
        ax, ay, az = p0[0] - o[0], p0[1] - o[1], p0[2] - o[2]
        bx, by, bz = p1[0] - o[0], p1[1] - o[1], p1[2] - o[2]
        cx, cy, cz = p2[0] - o[0], p2[1] - o[1], p2[2] - o[2]
        return (ax * (by * cz - bz * cy) - ay * (bx * cz - bz * cx) + az * (bx * cy - by * cx)) / 6.0

    for exp_keys in comp_exposed.values():
        # 1. Bidirectional check: when 2D surface elements on this component's exposed boundary form
        # a closed 2D shell (zero open edges), every exposed 3D volume face must be covered.
        exp_surf_keys = [k for k in exp_keys if k in surf_faces_by_key]
        if exp_surf_keys:
            surf_edges: dict[tuple[int, int], int] = {}
            for k in exp_surf_keys:
                ord_s = surf_faces_by_key[k]
                nf = len(ord_s)
                for j in range(nf):
                    u, v = ord_s[j], ord_s[(j + 1) % nf]
                    ekey = (u, v) if u < v else (v, u)
                    surf_edges[ekey] = surf_edges.get(ekey, 0) + 1
            if surf_edges and all(ec >= 2 for ec in surf_edges.values()):
                uncovered = len(exp_keys) - len(exp_surf_keys)
                if uncovered > 0:
                    # Only enforce full coverage when the closed 2D shell has positive outward
                    # signed volume (an outer boundary shell). When Gmsh writes only an inner
                    # physical wall of a hollow solid (negative outward signed volume) and omits
                    # the ungrouped outer wall, check #2 below still catches undeclared cavities.
                    o0 = nodes[face_orient[exp_surf_keys[0]][0]]
                    surf_svol = 0.0
                    for k in exp_surf_keys:
                        ord_f = face_orient[k]
                        p0 = nodes[ord_f[0]]
                        for t in range(1, len(ord_f) - 1):
                            surf_svol += _tet_origin_vol(o0, p0, nodes[ord_f[t]], nodes[ord_f[t + 1]])
                    if surf_svol > 0.0:
                        errors.append(
                            f"3D volume mesh has {uncovered} exposed face(s) missing from closed 2D "
                            f"boundary surfaces (internal cavity or missing volume elements)"
                        )
                        continue

        # 2. Even with partial or no 2D surfaces, detect undeclared internal cavities and
        # non-manifold exposed cavity edges (e.g. a deleted interior tet touching an outer edge).
        exp_edge_to_faces: dict[tuple[int, int], list[int]] = {}
        for fidx, k in enumerate(exp_keys):
            ord_f = face_orient[k]
            nf = len(ord_f)
            for j in range(nf):
                u, v = ord_f[j], ord_f[(j + 1) % nf]
                ekey = (u, v) if u < v else (v, u)
                exp_edge_to_faces.setdefault(ekey, []).append(fidx)

        nm_edges = sum(
            1
            for fidxs in exp_edge_to_faces.values()
            if len(fidxs) > 2 and any(exp_keys[j] not in surf_faces_by_key for j in fidxs)
        )
        if nm_edges > 0:
            errors.append(
                f"3D volume mesh has {nm_edges} non-manifold exposed boundary edge(s) "
                f"(internal cavity or missing interior element)"
            )

        nf_exp = len(exp_keys)
        eparent = list(range(nf_exp))

        def efind(x: int) -> int:
            while eparent[x] != x:
                eparent[x] = eparent[eparent[x]]
                x = eparent[x]
            return x

        for fidxs in exp_edge_to_faces.values():
            r0 = efind(fidxs[0])
            for j in fidxs[1:]:
                rj = efind(j)
                if r0 != rj:
                    eparent[rj] = r0

        exp_comps: dict[int, list[tuple[int, ...]]] = {}
        for fidx, k in enumerate(exp_keys):
            exp_comps.setdefault(efind(fidx), []).append(k)

        if len(exp_comps) > 1:
            for ec_keys in exp_comps.values():
                if any(k in surf_faces_by_key for k in ec_keys):
                    continue
                xs = [nodes[nid][0] for k in ec_keys for nid in k]
                ys = [nodes[nid][1] for k in ec_keys for nid in k]
                zs = [nodes[nid][2] for k in ec_keys for nid in k]
                sdiag = max(1e-9, math.dist((min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))))
                vol_tol = 1e-12 * (sdiag ** 3)
                origin = nodes[face_orient[ec_keys[0]][0]]
                svol = 0.0
                for k in ec_keys:
                    ord_f = face_orient[k]
                    if len(ord_f) == 3:
                        svol += _tet_origin_vol(origin, nodes[ord_f[0]], nodes[ord_f[1]], nodes[ord_f[2]])
                    elif len(ord_f) == 4:
                        svol += _tet_origin_vol(origin, nodes[ord_f[0]], nodes[ord_f[1]], nodes[ord_f[2]])
                        svol += _tet_origin_vol(origin, nodes[ord_f[0]], nodes[ord_f[2]], nodes[ord_f[3]])
                if svol < -vol_tol:
                    errors.append(
                        f"3D volume mesh has undeclared internal cavity ({len(ec_keys)} exposed interior face(s))"
                    )


def _count_face_components(elements: list[tuple[int, list[int]]]) -> int:
    """Count face-connected components (or edge-connected for 2D) among a list of (etype, nodes)."""
    n = len(elements)
    if n <= 1:
        return n
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    face_owner: dict[tuple[int, ...], int] = {}
    for idx, (etype, ns) in enumerate(elements):
        faces = _ELEM_FACES.get(etype)
        if not faces:
            continue
        for f in faces:
            key = tuple(sorted(ns[k] for k in f))
            prev = face_owner.get(key)
            if prev is None:
                face_owner[key] = idx
            else:
                union(prev, idx)
    return len({find(i) for i in range(n)})


def _parse_msh41_full(data: bytes) -> dict | None:
    """Parse and validate an ASCII MSH 4.1 file, returning both summary and parsed mesh data."""
    if not data.startswith((b"$MeshFormat\n4.1 0 ", b"$MeshFormat\r\n4.1 0 ")):
        return None
    lines = data.decode("utf-8", "replace").splitlines()
    phys: list[tuple[int, int, str]] = []
    phys_lookup: dict[tuple[int, int], str] = {}
    entity_phys: dict[tuple[int, int], tuple[int, ...]] = {}
    vol_bound_surfs: set[int] = set()
    vol_to_surfs: dict[int, set[int]] = {}
    part_vol_bound_surfs: set[int] = set()
    part_parent: dict[tuple[int, int], tuple[int, int]] = {}
    part_owners: dict[tuple[int, int], tuple[int, ...]] = {}
    part_phys: dict[tuple[int, int], tuple[int, ...]] = {}
    nodes: dict[int, tuple[float, float, float]] = {}
    elem_counts: dict[int, int] = {}
    elements_by_dim: dict[int, list[tuple[int, list[int]]]] = {}
    surf_elems_with_ent: list[tuple[int, int, list[int]]] = []
    vol_elems_with_ent: list[tuple[int, int, list[int]]] = []
    part_dim_elems: dict[tuple[int, int], list[tuple[int, list[int]]]] = {}
    dim_multi_owned: dict[int, int] = {}
    dim_unowned: dict[int, int] = {}
    phys_stats: dict[tuple[int, int], list] = {}  # (dim, ptag) -> [count, measure, bbox_or_None]
    edge_midnode: dict[tuple[int, int], int] = {}
    boundary_edges: set[tuple[int, int]] = set()
    curved_boundary_edges: set[tuple[int, int]] = set()
    all_checked_edges: set[tuple[int, int]] = set()
    all_curved_edges: set[tuple[int, int]] = set()
    n_partitions = 0
    saw_mesh_format = False
    saw_nodes = False
    saw_elems = False
    seen_etags: set[int] = set()
    seen_conn_by_dim: dict[
        int,
        dict[tuple[int, tuple[int, ...]], list[tuple[int, int, tuple[int, int], tuple[int, ...]]]],
    ] = {}
    errors: list[str] = []
    i = 0
    try:
        while i < len(lines):
            ln = lines[i].strip()
            if ln == "$MeshFormat":
                saw_mesh_format = True
                i += 1
                mf = lines[i].split()
                if (
                    len(mf) != 3
                    or mf[0] != "4.1"
                    or not WHOLE_RX.fullmatch(mf[1].encode())
                    or not WHOLE_RX.fullmatch(mf[2].encode())
                    or int(mf[1]) != 0
                    or int(mf[2]) not in (4, 8)
                ):
                    errors.append(f"invalid $MeshFormat header: {lines[i].strip()[:60]}")
                i += 1
                if i >= len(lines) or lines[i].strip() != "$EndMeshFormat":
                    errors.append("missing $EndMeshFormat")
                    if i < len(lines) and lines[i].strip().startswith("$"):
                        continue
            elif ln == "$PhysicalNames":
                i += 1
                cnt = int(lines[i].strip())
                i += 1
                for _ in range(cnt):
                    parts = lines[i].strip().split(None, 2)
                    pdim, ptag, pname = int(parts[0]), int(parts[1]), parts[2].strip('"')
                    phys.append((pdim, ptag, pname))
                    phys_lookup[(pdim, ptag)] = pname
                    phys_stats[(pdim, ptag)] = [0, 0.0, None]
                    i += 1
                if lines[i].strip() != "$EndPhysicalNames":
                    errors.append("missing $EndPhysicalNames")
            elif ln == "$Entities":
                i += 1
                counts = [int(v) for v in lines[i].split()]
                if len(counts) != 4 or any(c < 0 for c in counts):
                    errors.append("invalid $Entities counts header")
                else:
                    i += 1
                    for dim, cnt in enumerate(counts):
                        for _ in range(cnt):
                            vals = lines[i].split()
                            etag_ent = int(vals[0])
                            n_coords = 3 if dim == 0 else 6
                            coords = [float(v) for v in vals[1:1 + n_coords]]
                            if len(coords) != n_coords or not all(math.isfinite(c) for c in coords):
                                errors.append(f"invalid coordinates in $Entities dim {dim}")
                            pos = 1 + n_coords
                            n_phys = int(vals[pos])
                            if n_phys < 0:
                                errors.append(f"invalid physical tag count in $Entities dim {dim}")
                            pos += 1
                            ptags = []
                            for _ in range(n_phys):
                                ptags.append(int(vals[pos]))
                                pos += 1
                            entity_phys[(dim, etag_ent)] = tuple(ptags)
                            if dim > 0:
                                n_bnd = int(vals[pos])
                                if n_bnd < 0:
                                    errors.append(f"invalid bounding tag count in $Entities dim {dim}")
                                pos += 1
                                for _ in range(n_bnd):
                                    btag = int(vals[pos])
                                    if dim == 3:
                                        vol_bound_surfs.add(abs(btag))
                                        vol_to_surfs.setdefault(etag_ent, set()).add(abs(btag))
                                    pos += 1
                            if pos != len(vals):
                                errors.append(f"unexpected trailing tokens in $Entities dim {dim}")
                            i += 1
                    if lines[i].strip() != "$EndEntities":
                        errors.append("missing $EndEntities")
            elif ln == "$PartitionedEntities":
                i += 1
                n_partitions = int(lines[i].strip())
                if n_partitions < 1:
                    errors.append(f"invalid partition count {n_partitions}")
                i += 1
                n_ghost = int(lines[i].strip())
                if n_ghost < 0:
                    errors.append(f"invalid ghost count {n_ghost}")
                i += 1
                for _ in range(max(0, n_ghost)):
                    gvals = [int(v) for v in lines[i].split()]
                    if len(gvals) != 2:
                        errors.append("invalid ghost entity row in $PartitionedEntities")
                    i += 1
                counts = [int(v) for v in lines[i].split()]
                if len(counts) != 4 or any(c < 0 for c in counts):
                    errors.append("invalid $PartitionedEntities counts header")
                else:
                    i += 1
                    total_pent = sum(counts)
                    if total_pent == 0:
                        errors.append("empty $PartitionedEntities table")
                    for dim, cnt in enumerate(counts):
                        for _ in range(cnt):
                            vals = lines[i].split()
                            etag_ent = int(vals[0])
                            parent_dim = int(vals[1])
                            parent_tag = int(vals[2])
                            npart = int(vals[3])
                            if npart < 1:
                                errors.append("partitioned entity has zero partitions")
                            pids = []
                            for p_idx in range(npart):
                                pid = int(vals[4 + p_idx])
                                if not 1 <= pid <= n_partitions:
                                    errors.append(f"partition id {pid} outside 1..{n_partitions}")
                                pids.append(pid)
                            if len(set(pids)) != len(pids):
                                errors.append(f"duplicate partition ids for entity ({dim}, {etag_ent})")
                            part_owners[(dim, etag_ent)] = tuple(pids)
                            part_parent[(dim, etag_ent)] = (parent_dim, parent_tag)
                            pos = 4 + npart
                            n_coords = 3 if dim == 0 else 6
                            if pos + n_coords >= len(vals):
                                errors.append(f"truncated $PartitionedEntities row in dim {dim}")
                                i += 1
                                continue
                            pcoords = [float(v) for v in vals[pos:pos + n_coords]]
                            if not all(math.isfinite(c) for c in pcoords):
                                errors.append(f"invalid coordinates in $PartitionedEntities dim {dim}")
                            pos += n_coords
                            n_phys = int(vals[pos])
                            if n_phys < 0 or pos + 1 + n_phys > len(vals):
                                errors.append(f"invalid physical tag count in $PartitionedEntities dim {dim}")
                                i += 1
                                continue
                            pos += 1
                            ptags = [int(vals[pos + k]) for k in range(n_phys)]
                            pos += n_phys
                            if dim > 0:
                                if pos >= len(vals):
                                    errors.append(f"missing bounding tag count in $PartitionedEntities dim {dim}")
                                    i += 1
                                    continue
                                n_bnd = int(vals[pos])
                                if n_bnd < 0 or pos + 1 + n_bnd > len(vals):
                                    errors.append(f"invalid bounding tag count in $PartitionedEntities dim {dim}")
                                    i += 1
                                    continue
                                pos += 1
                                for k in range(n_bnd):
                                    btag = int(vals[pos + k])
                                    if dim == 3:
                                        part_vol_bound_surfs.add(abs(btag))
                                pos += n_bnd
                            if pos != len(vals):
                                errors.append(f"unexpected trailing tokens in $PartitionedEntities dim {dim}")
                            if ptags:
                                part_phys[(dim, etag_ent)] = tuple(ptags)
                            elif (parent_dim, parent_tag) in entity_phys:
                                part_phys[(dim, etag_ent)] = entity_phys[(parent_dim, parent_tag)]
                            i += 1
                    if lines[i].strip() != "$EndPartitionedEntities":
                        errors.append("missing $EndPartitionedEntities")
            elif ln == "$Nodes":
                saw_nodes = True
                i += 1
                hdr = [int(v) for v in lines[i].split()]
                if len(hdr) != 4:
                    errors.append(f"invalid $Nodes header: {lines[i].strip()[:60]}")
                nb_blocks, total_nodes, min_tag, max_tag = hdr[0], hdr[1], hdr[2], hdr[3]
                if nb_blocks < 0 or total_nodes < 0:
                    errors.append(f"invalid $Nodes header counts: {nb_blocks}, {total_nodes}")
                if total_nodes > 0 and (min_tag <= 0 or max_tag <= 0 or min_tag > max_tag):
                    errors.append(f"invalid $Nodes tag bounds [{min_tag}, {max_tag}] (MSH 4.1 requires > 0)")
                elif total_nodes == 0 and (min_tag < 0 or max_tag < 0):
                    errors.append(f"invalid $Nodes tag bounds [{min_tag}, {max_tag}]")
                i += 1
                parsed_nodes = 0
                for _ in range(max(0, nb_blocks)):
                    bparts = [int(v) for v in lines[i].split()]
                    if len(bparts) != 4:
                        errors.append(f"invalid $Nodes block header: {lines[i].strip()[:60]}")
                    entity_dim, _entity_tag, parametric, n = bparts[0], bparts[1], bparts[2], bparts[3]
                    if entity_dim not in (0, 1, 2, 3):
                        errors.append(f"invalid $Nodes block entityDim {entity_dim}")
                    if parametric not in (0, 1):
                        errors.append(f"invalid $Nodes block parametric flag {parametric}")
                    if n < 0:
                        errors.append(f"invalid $Nodes block node count {n}")
                        n = 0
                    expected_coords = 3 + entity_dim if (parametric == 1 and entity_dim in (1, 2, 3)) else 3
                    i += 1
                    tags = [int(lines[i + k]) for k in range(n)]
                    i += n
                    for k, tag in enumerate(tags):
                        if tag <= 0:
                            errors.append(f"non-positive node tag {tag} (MSH 4.1 requires > 0)")
                        elif not (min_tag <= tag <= max_tag):
                            errors.append(f"node tag {tag} outside [{min_tag}, {max_tag}]")
                        coords = [float(v) for v in lines[i + k].split()]
                        if len(coords) != expected_coords or not all(math.isfinite(c) for c in coords):
                            errors.append(
                                f"invalid coordinates for node {tag} "
                                f"(expected {expected_coords} finite floats, got {len(coords)})"
                            )
                            continue
                        if tag in nodes:
                            errors.append(f"duplicate node tag {tag}")
                        nodes[tag] = (coords[0], coords[1], coords[2])
                        parsed_nodes += 1
                    i += n
                if parsed_nodes != total_nodes or len(nodes) != total_nodes:
                    errors.append(f"$Nodes count mismatch: parsed {parsed_nodes}/{len(nodes)} vs header {total_nodes}")
                if i >= len(lines) or lines[i].strip() != "$EndNodes":
                    errors.append("missing $EndNodes")
            elif ln == "$Elements":
                saw_elems = True
                i += 1
                hdr = [int(v) for v in lines[i].split()]
                if len(hdr) != 4:
                    errors.append(f"invalid $Elements header: {lines[i].strip()[:60]}")
                nb_blocks, total_elems, min_tag, max_tag = hdr[0], hdr[1], hdr[2], hdr[3]
                if nb_blocks < 0 or total_elems < 0:
                    errors.append(f"invalid $Elements header counts: {nb_blocks}, {total_elems}")
                if total_elems > 0 and (min_tag <= 0 or max_tag <= 0 or min_tag > max_tag):
                    errors.append(f"invalid $Elements tag bounds [{min_tag}, {max_tag}] (MSH 4.1 requires > 0)")
                elif total_elems == 0 and (min_tag < 0 or max_tag < 0):
                    errors.append(f"invalid $Elements tag bounds [{min_tag}, {max_tag}]")
                i += 1
                parsed_elems = 0
                for _ in range(max(0, nb_blocks)):
                    parts = [int(v) for v in lines[i].split()]
                    if len(parts) != 4:
                        errors.append(f"invalid $Elements block header: {lines[i].strip()[:60]}")
                        i += 1
                        continue
                    edim, etag_ent, etype, n = parts[0], parts[1], parts[2], parts[3]
                    if n < 0:
                        errors.append(f"invalid $Elements block element count {n}")
                        n = 0
                    elem_counts[etype] = elem_counts.get(etype, 0) + n
                    expected_arity = _MSH_ARITY.get(etype)
                    elem_dim = _MSH_DIM.get(etype, edim)
                    if expected_arity is None:
                        errors.append(f"unknown/unsupported element type {etype}")
                    if edim not in (0, 1, 2, 3):
                        errors.append(f"invalid $Elements entity dim {edim}")
                    elif etype in _MSH_DIM and _MSH_DIM[etype] != edim:
                        errors.append(
                            f"$Elements block entity dim {edim} mismatches element type {etype} (expected dim {_MSH_DIM[etype]})"
                        )
                    block_ptags = part_phys.get((edim, etag_ent))
                    if block_ptags is None:
                        block_ptags = entity_phys.get((edim, etag_ent), ())
                    block_owners = part_owners.get((edim, etag_ent), ())
                    i += 1
                    for k in range(n):
                        vals = [int(v) for v in lines[i + k].split()]
                        if len(vals) < 2:
                            errors.append(f"truncated element row in type {etype}")
                            continue
                        etag, ns = vals[0], vals[1:]
                        if etag <= 0:
                            errors.append(f"non-positive element tag {etag} (MSH 4.1 requires > 0)")
                        elif not (min_tag <= etag <= max_tag):
                            errors.append(f"element tag {etag} outside [{min_tag}, {max_tag}]")
                        if etag in seen_etags:
                            errors.append(f"duplicate element tag {etag}")
                        else:
                            seen_etags.add(etag)
                        if expected_arity is not None and len(ns) != expected_arity:
                            errors.append(f"element {etag} type {etype} arity {len(ns)} != {expected_arity}")
                        if len(set(ns)) != len(ns):
                            errors.append(f"element {etag} type {etype} has repeated node tags")
                        bad_ref = next((nid for nid in ns if nid not in nodes), None)
                        if bad_ref is not None:
                            errors.append(f"element {etag} references missing node {bad_ref}")
                        elif expected_arity is not None and len(ns) == expected_arity:
                            ckey = (etype, tuple(sorted(ns)))
                            seen_conn_by_dim.setdefault(elem_dim, {}).setdefault(ckey, []).append(
                                (etag, etag_ent, part_parent.get((edim, etag_ent), (-1, -1)), block_owners)
                            )
                            # Degeneracy checks for lines, triangles, and tetrahedra
                            if etype in (1, 8):
                                if math.dist(nodes[ns[0]], nodes[ns[1]]) <= 1e-15:
                                    errors.append(f"degenerate line element {etag}")
                            elif etype in (2, 9):
                                p0, p1, p2 = nodes[ns[0]], nodes[ns[1]], nodes[ns[2]]
                                me = max(math.dist(p0, p1), math.dist(p1, p2), math.dist(p2, p0))
                                area = _tri_area(p0, p1, p2)
                                if me <= 1e-15 or area <= 1e-12 * (me * me):
                                    errors.append(f"degenerate triangle element {etag} (area={area:.3e})")
                            elif etype in (4, 11):
                                p0, p1, p2, p3 = nodes[ns[0]], nodes[ns[1]], nodes[ns[2]], nodes[ns[3]]
                                me = max(
                                    math.dist(p0, p1), math.dist(p1, p2), math.dist(p2, p0),
                                    math.dist(p0, p3), math.dist(p1, p3), math.dist(p2, p3),
                                )
                                svol = _tet_signed_vol(p0, p1, p2, p3)
                                vol = abs(svol)
                                if me <= 1e-15 or vol <= 1e-12 * (me * me * me):
                                    errors.append(f"degenerate tetrahedron element {etag} (vol={vol:.3e})")
                                elif svol < 0.0:
                                    errors.append(f"inverted tetrahedron element {etag} (signed_vol={svol:.3e})")
                                elif etype == 11:
                                    min_jac = _tet10_min_jacobian([nodes[nid] for nid in ns])
                                    if min_jac < 0.0:
                                        errors.append(
                                            f"inverted curved tetrahedron element {etag} (min_jac={min_jac:.3e})"
                                        )
                                    elif min_jac <= 1e-12 * (me * me * me):
                                        errors.append(
                                            f"degenerate curved tetrahedron element {etag} (min_jac={min_jac:.3e})"
                                        )

                            # Second-order edge-to-midnode validation across ALL edges (including all 6 of type 11)
                            so_edges = _SECOND_ORDER_EDGES.get(etype)
                            if so_edges:
                                mids = [
                                    tuple((nodes[ns[a]][d] + nodes[ns[b]][d]) * 0.5 for d in range(3))
                                    for a, b, _ in so_edges
                                ]
                                for e_idx, (a, b, m) in enumerate(so_edges):
                                    na, nb, nm = ns[a], ns[b], ns[m]
                                    ekey = (na, nb) if na < nb else (nb, na)
                                    prev_m = edge_midnode.get(ekey)
                                    if prev_m is None:
                                        edge_midnode[ekey] = nm
                                    elif prev_m != nm:
                                        errors.append(
                                            f"inconsistent mid-edge node for edge {ekey}: {nm} vs {prev_m}"
                                        )
                                    pa, pb, pm = nodes[na], nodes[nb], nodes[nm]
                                    mid = mids[e_idx]
                                    dx, dy, dz = pb[0] - pa[0], pb[1] - pa[1], pb[2] - pa[2]
                                    elen2 = dx * dx + dy * dy + dz * dz
                                    elen = math.sqrt(elen2)
                                    if elen > 1e-12:
                                        d_own = math.dist(pm, mid)
                                        # A valid mid-edge node cannot sit significantly closer to another edge's midpoint
                                        if len(mids) > 1 and d_own > 0.1 * elen:
                                            min_other = min(
                                                math.dist(pm, mids[o_idx])
                                                for o_idx in range(len(mids))
                                                if o_idx != e_idx
                                            )
                                            if min_other + 1e-9 < 0.5 * d_own:
                                                errors.append(
                                                    f"element {etag} type {etype} misplaced mid-edge node {nm}"
                                                )
                                        all_checked_edges.add(ekey)
                                        # Measure perpendicular distance from line segment (pa, pb) and require
                                        # interior projection (0.05 < t < 0.95) so collinear or endpoint
                                        # displacement on a straight edge is never counted as curved, and
                                        # collapsed mid-edge nodes coincident with an endpoint fail validity.
                                        vx, vy, vz = pm[0] - pa[0], pm[1] - pa[1], pm[2] - pa[2]
                                        t = (vx * dx + vy * dy + vz * dz) / elen2
                                        if (
                                            t <= 0.05
                                            or t >= 0.95
                                            or math.dist(pm, pa) < 1e-6 * elen
                                            or math.dist(pm, pb) < 1e-6 * elen
                                        ):
                                            errors.append(
                                                f"element {etag} type {etype} collapsed/degenerate mid-edge node {nm} (t={t:.3f})"
                                            )
                                        px, py, pz = pa[0] + t * dx, pa[1] + t * dy, pa[2] + t * dz
                                        d_perp = math.sqrt(
                                            (pm[0] - px) ** 2 + (pm[1] - py) ** 2 + (pm[2] - pz) ** 2
                                        )
                                        is_curved = (0.05 < t < 0.95) and (d_perp > 1e-4 * elen)
                                        if is_curved:
                                            all_curved_edges.add(ekey)
                                        if etype in (8, 9, 10, 16):
                                            boundary_edges.add(ekey)
                                            if is_curved:
                                                curved_boundary_edges.add(ekey)

                            elements_by_dim.setdefault(elem_dim, []).append((etype, ns))
                            if elem_dim == 2:
                                surf_elems_with_ent.append((etag_ent, etype, ns))
                            elif elem_dim == 3:
                                vol_elems_with_ent.append((etag_ent, etype, ns))
                            if n_partitions > 0:
                                if not block_owners:
                                    dim_unowned[elem_dim] = dim_unowned.get(elem_dim, 0) + 1
                                else:
                                    if len(block_owners) > 1:
                                        dim_multi_owned[elem_dim] = dim_multi_owned.get(elem_dim, 0) + 1
                                    for pid in block_owners:
                                        part_dim_elems.setdefault((elem_dim, pid), []).append((etype, ns))
                            if block_ptags:
                                meas = _elem_measure(etype, ns, nodes)
                                for pt in block_ptags:
                                    st_entry = phys_stats.get((edim, pt))
                                    if st_entry is not None:
                                        st_entry[0] += 1
                                        st_entry[1] += meas
                                        bb = st_entry[2]
                                        for nid in ns:
                                            x, y, z = nodes[nid]
                                            if bb is None:
                                                bb = [x, y, z, x, y, z]
                                            else:
                                                if x < bb[0]:
                                                    bb[0] = x
                                                if y < bb[1]:
                                                    bb[1] = y
                                                if z < bb[2]:
                                                    bb[2] = z
                                                if x > bb[3]:
                                                    bb[3] = x
                                                if y > bb[4]:
                                                    bb[4] = y
                                                if z > bb[5]:
                                                    bb[5] = z
                                        st_entry[2] = bb
                        parsed_elems += 1
                    i += n
                if parsed_elems != total_elems:
                    errors.append(f"$Elements count mismatch: parsed {parsed_elems} vs header {total_elems}")
                if i >= len(lines) or lines[i].strip() != "$EndElements":
                    errors.append("missing $EndElements")
                    if i < len(lines) and lines[i].strip().startswith("$"):
                        continue
            elif ln.startswith("$"):
                if ln.startswith("$End"):
                    errors.append(f"unexpected closing tag {ln}")
                else:
                    end_tag = f"$End{ln[1:]}"
                    i += 1
                    closed = False
                    while i < len(lines):
                        cur = lines[i].strip()
                        if cur == end_tag:
                            closed = True
                            break
                        if cur.startswith("$"):
                            errors.append(f"missing {end_tag} before {cur}")
                            break
                        i += 1
                    if not closed:
                        if i >= len(lines):
                            errors.append(f"missing {end_tag}")
                        else:
                            continue
            i += 1
    except (ValueError, IndexError) as e:
        return {"summary": {"valid": False, "status": "INVALID", "errors": [f"parse error: {e}"]}, "nodes": {}, "elements_by_dim": {}}

    if not saw_mesh_format:
        errors.append("missing $MeshFormat")
    if not saw_nodes:
        errors.append("missing $Nodes section")
    if not saw_elems:
        errors.append("missing $Elements section")
    if not nodes or not elem_counts:
        errors.append("missing nodes or elements (empty model)")

    # Duplicate element connectivity check (QA-13): strictly reject duplicates for top-dimensional
    # cells, unpartitioned meshes, repeated records on the same entity, or identical (parent, owners);
    # allow distinct lower-dimensional partitioned boundary/interface entities with different parents/owners.
    max_dim_seen = max(elements_by_dim) if elements_by_dim else -1
    for edim_k, cmap in seen_conn_by_dim.items():
        for (etype_k, _sn), entries in cmap.items():
            if len(entries) <= 1:
                continue
            if edim_k == max_dim_seen or n_partitions == 0:
                errors.append(f"duplicate element connectivity for element {entries[1][0]} type {etype_k}")
            else:
                ents_seen: set[int] = set()
                meta_seen: set[tuple[tuple[int, int], tuple[int, ...]]] = set()
                for etag_k, ent_k, par_k, own_k in entries:
                    if ent_k in ents_seen or (par_k, own_k) in meta_seen:
                        errors.append(f"duplicate element connectivity for element {etag_k} type {etype_k}")
                        break
                    ents_seen.add(ent_k)
                    meta_seen.add((par_k, own_k))

    # 3D boundary conformity: every 2D surface element bounding a 3D volume (or whose primary
    # centroid lies on the 3D volume's outer boundary surface, even when omitted from $Entities
    # volume bounding lists) must conform to a 3D volume face; any genuine standalone 2D surface
    # off the 3D boundary (e.g., mixed 2D+3D models like t2.geo at any 3D rotation) still may not
    # duplicate 3D volume node coordinates without sharing node tags.
    if elements_by_dim.get(3) and surf_elems_with_ent:
        vol_faces: set[tuple[int, ...]] = set()
        vol_nodes: set[int] = set()
        for etype, ns in elements_by_dim[3]:
            vol_nodes.update(ns)
            faces = _ELEM_FACES.get(etype)
            if faces:
                for f in faces:
                    vol_faces.add(tuple(sorted(ns[k] for k in f)))
        if vol_faces and vol_nodes:
            vxmin = vymin = vzmin = math.inf
            vxmax = vymax = vzmax = -math.inf
            for vid in vol_nodes:
                vx, vy, vz = nodes[vid]
                if vx < vxmin:
                    vxmin = vx
                if vy < vymin:
                    vymin = vy
                if vz < vzmin:
                    vzmin = vz
                if vx > vxmax:
                    vxmax = vx
                if vy > vymax:
                    vymax = vy
                if vz > vzmax:
                    vzmax = vz
            vdiag = max(
                1e-9,
                math.dist((vxmin, vymin, vzmin), (vxmax, vymax, vzmax)),
            )
            coinc_tol = max(1e-7, 1e-5 * vdiag)
            has_vol_bnd_topology = bool(vol_bound_surfs or part_vol_bound_surfs)
            nonconf_surf = 0
            extra_surf_nodes: set[int] = set()
            bnd_bvh_built = False
            bnd_bvh: tuple | None = None
            for etag_ent, etype, ns in surf_elems_with_ent:
                nc = _SURF_CORNER_COUNT.get(etype)
                if nc is None or len(ns) < nc:
                    continue
                if tuple(sorted(ns[:nc])) in vol_faces:
                    continue
                p_dim, p_tag = part_parent.get((2, etag_ent), (-1, -1))
                is_vol_bound = (
                    (not has_vol_bnd_topology)
                    or (etag_ent in vol_bound_surfs)
                    or (etag_ent in part_vol_bound_surfs)
                    or (p_dim == 2 and p_tag in vol_bound_surfs)
                )
                if is_vol_bound:
                    nonconf_surf += 1
                    continue
                if not bnd_bvh_built:
                    bnd_bvh_built = True
                    bnd_bvh = _build_vol_outer_tri_bvh(elements_by_dim[3], nodes)
                cx = sum(nodes[ns[k]][0] for k in range(nc)) / nc
                cy = sum(nodes[ns[k]][1] for k in range(nc)) / nc
                cz = sum(nodes[ns[k]][2] for k in range(nc)) / nc
                if _point_near_tri_bvh(bnd_bvh, (cx, cy, cz), coinc_tol):
                    nonconf_surf += 1
                for nid in ns:
                    if nid not in vol_nodes:
                        extra_surf_nodes.add(nid)
            if nonconf_surf > 0:
                errors.append(
                    f"{nonconf_surf} of {len(surf_elems_with_ent)} dim-2 surface element(s) "
                    f"are disconnected/non-conforming to 3D volume faces"
                )
            if extra_surf_nodes:
                cell = max(1e-6, coinc_tol * 10.0)
                vgrid: dict[tuple[int, int, int], list[int]] = {}
                for vid in vol_nodes:
                    vx, vy, vz = nodes[vid]
                    vgrid.setdefault(
                        (int(math.floor(vx / cell)), int(math.floor(vy / cell)), int(math.floor(vz / cell))),
                        [],
                    ).append(vid)
                dup_bnd_nodes = 0
                for sid in extra_surf_nodes:
                    sp = nodes[sid]
                    gx, gy, gz = int(math.floor(sp[0] / cell)), int(math.floor(sp[1] / cell)), int(math.floor(sp[2] / cell))
                    matched = False
                    for dx in (-1, 0, 1):
                        for dy in (-1, 0, 1):
                            for dz in (-1, 0, 1):
                                for vid in vgrid.get((gx + dx, gy + dy, gz + dz), ()):
                                    if math.dist(sp, nodes[vid]) <= coinc_tol:
                                        matched = True
                                        break
                                if matched:
                                    break
                            if matched:
                                break
                        if matched:
                            break
                    if matched:
                        dup_bnd_nodes += 1
                if dup_bnd_nodes > 0:
                    errors.append(
                        f"{dup_bnd_nodes} disconnected dim-2 surface node(s) duplicate 3D volume "
                        f"node coordinates without sharing node tags"
                    )

    if elements_by_dim.get(3):
        _check_3d_volume_cavities(elements_by_dim[3], surf_elems_with_ent, nodes, errors)

    # Partition ownership & connectivity check on highest-dimension elements
    part_elem_counts: dict[int, int] = {}
    part_balance_ratio: float | None = None
    part_components: dict[int, int] = {}
    if n_partitions > 0 and elements_by_dim:
        max_dim = max(elements_by_dim)
        if dim_multi_owned.get(max_dim, 0) > 0:
            errors.append(
                f"{dim_multi_owned[max_dim]} dim-{max_dim} element(s) assigned to multiple overlapping partitions"
            )
        if dim_unowned.get(max_dim, 0) > 0:
            errors.append(f"{dim_unowned[max_dim]} dim-{max_dim} element(s) have no partition owner")
        empty_parts = []
        for pid in range(1, n_partitions + 1):
            pele = part_dim_elems.get((max_dim, pid), [])
            part_elem_counts[pid] = len(pele)
            if not pele:
                empty_parts.append(pid)
            else:
                part_components[pid] = _count_face_components(pele)
        total_top = len(elements_by_dim[max_dim])
        assigned_top = sum(part_elem_counts.values())
        if assigned_top != total_top:
            errors.append(f"partition dim-{max_dim} element sum {assigned_top} != total {total_top}")
        if empty_parts:
            errors.append(f"partition(s) own 0 dim-{max_dim} elements: {empty_parts}")
        else:
            vals_c = list(part_elem_counts.values())
            part_balance_ratio = round(max(vals_c) / min(vals_c), 4) if min(vals_c) > 0 else None

    xs = [p[0] for p in nodes.values()] if nodes else [0.0]
    ys = [p[1] for p in nodes.values()] if nodes else [0.0]
    zs = [p[2] for p in nodes.values()] if nodes else [0.0]
    diag = max(1e-9, math.dist((min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))))
    curved_cnt = len(curved_boundary_edges) if boundary_edges else len(all_curved_edges)
    checked_cnt = len(boundary_edges) if boundary_edges else len(all_checked_edges)

    # Distinguish genuinely curved CAD features from flat planar CAD faces:
    # Group 2D surface elements by CAD entity tag (`etag_ent`) and test whether ALL corner
    # vertices of each CAD surface entity are coplanar. On ruled curved surfaces (cylinders,
    # fillets), two adjacent triangles forming an axial quad can have coplanar chords, yet the
    # CAD surface entity itself is non-planar; conversely, a flat planar CAD face has all its
    # corner vertices coplanar within tolerance. When a mesh merges everything into <=1 surface
    # entity, fall back to adjacent-triangle dihedral angle.
    surf_ent_corners: dict[int, set[int]] = {}
    surf_ent_normal: dict[int, tuple[tuple[float, float, float], tuple[float, float, float]]] = {}
    surf_edge_ents: dict[tuple[int, int], set[int]] = {}
    surf_edge_normals: dict[tuple[int, int], list[tuple[float, float, float]]] = {}
    for etag_ent, etype, ns in surf_elems_with_ent:
        nc = _SURF_CORNER_COUNT.get(etype)
        if nc is None or len(ns) < nc:
            continue
        cset = surf_ent_corners.setdefault(etag_ent, set())
        for k in range(nc):
            cset.add(ns[k])
        p0, p1, p2 = nodes[ns[0]], nodes[ns[1]], nodes[ns[2]]
        ax, ay, az = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
        bx, by, bz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
        nx, ny, nz = ay * bz - az * by, az * bx - ax * bz, ax * by - ay * bx
        nn = math.sqrt(nx * nx + ny * ny + nz * nz)
        if nn <= 1e-18:
            continue
        nrm = (nx / nn, ny / nn, nz / nn)
        if etag_ent not in surf_ent_normal:
            surf_ent_normal[etag_ent] = (p0, nrm)
        for k in range(nc):
            u, v = ns[k], ns[(k + 1) % nc]
            ekey = (u, v) if u < v else (v, u)
            surf_edge_ents.setdefault(ekey, set()).add(etag_ent)
            surf_edge_normals.setdefault(ekey, []).append(nrm)

    plane_tol = max(1e-5, 1e-4 * diag)
    ent_is_planar: dict[int, bool] = {}
    for etag_ent, cset in surf_ent_corners.items():
        ref_pn = surf_ent_normal.get(etag_ent)
        if ref_pn is None:
            ent_is_planar[etag_ent] = False
            continue
        rp, rn = ref_pn
        ent_is_planar[etag_ent] = all(
            abs((nodes[vid][0] - rp[0]) * rn[0] + (nodes[vid][1] - rp[1]) * rn[1] + (nodes[vid][2] - rp[2]) * rn[2])
            <= plane_tol
            for vid in cset
        )
    use_entity_planarity = len(surf_ent_corners) >= 2

    curved_nonplanar_edges: set[tuple[int, int]] = set()
    curved_flat_face_edges: set[tuple[int, int]] = set()
    for ekey in curved_boundary_edges:
        ents = surf_edge_ents.get(ekey)
        if use_entity_planarity and ents:
            if any(not ent_is_planar.get(e, False) for e in ents):
                curved_nonplanar_edges.add(ekey)
            else:
                curved_flat_face_edges.add(ekey)
        else:
            nrms = surf_edge_normals.get(ekey)
            if nrms and len(nrms) == 2:
                n0, n1 = nrms[0], nrms[1]
                cos_dih = abs(n0[0] * n1[0] + n0[1] * n1[1] + n0[2] * n1[2])
                if cos_dih > 0.99996:
                    curved_flat_face_edges.add(ekey)
                else:
                    curved_nonplanar_edges.add(ekey)
            else:
                curved_nonplanar_edges.add(ekey)

    # Count distinct connected curved features (components of >=3 connected non-planar curved edges)
    # and fit each cluster's spatial centroid, principal cylinder axis, radius, and midnode radial
    # projection error (02_mesh_part/mesh-projection-evidence).
    def _solve_3x3(mat: list[list[float]], rhs: list[float]) -> tuple[float, float, float] | None:
        a = [row[:] + [rhs[idx]] for idx, row in enumerate(mat)]
        for col in range(3):
            piv = max(range(col, 3), key=lambda r: abs(a[r][col]))
            if abs(a[piv][col]) < 1e-14:
                return None
            a[col], a[piv] = a[piv], a[col]
            d = a[col][col]
            a[col] = [v / d for v in a[col]]
            for r in range(3):
                if r != col and a[r][col] != 0.0:
                    f = a[r][col]
                    a[r] = [a[r][k] - f * a[col][k] for k in range(4)]
        return (a[0][3], a[1][3], a[2][3])

    def _fit_cluster_cyl(
        c_pts: list[tuple[float, float, float]],
        m_pts: list[tuple[float, float, float]],
        ch_pts: list[tuple[float, float, float]],
    ) -> dict[str, object]:
        axis_names = ("x", "y", "z")
        best: dict[str, object] | None = None
        best_score = math.inf
        for ax in range(3):
            p_idx, q_idx = (ax + 1) % 3, (ax + 2) % 3
            s_pp = s_pq = s_qq = s_p = s_q = 0.0
            r_p = r_q = r_1 = 0.0
            n_c = len(c_pts)
            for pt in c_pts:
                p, q = pt[p_idx], pt[q_idx]
                s2 = p * p + q * q
                s_pp += p * p
                s_pq += p * q
                s_qq += q * q
                s_p += p
                s_q += q
                r_p += p * s2
                r_q += q * s2
                r_1 += s2
            sol = _solve_3x3(
                [[2.0 * s_pp, 2.0 * s_pq, s_p], [2.0 * s_pq, 2.0 * s_qq, s_q], [2.0 * s_p, 2.0 * s_q, float(n_c)]],
                [r_p, r_q, r_1],
            )
            if sol is None:
                continue
            ca, cb, cc = sol
            r2 = ca * ca + cb * cb + cc
            if not math.isfinite(r2) or r2 <= 1e-12:
                continue
            rad = math.sqrt(r2)
            if rad > 10.0 * diag:
                continue
            c_errs = [abs(math.hypot(pt[p_idx] - ca, pt[q_idx] - cb) - rad) for pt in c_pts]
            rms_c = math.sqrt(sum(e * e for e in c_errs) / n_c)
            rel_rms = rms_c / rad
            if rel_rms < best_score:
                best_score = rel_rms
                m_errs = [abs(math.hypot(pt[p_idx] - ca, pt[q_idx] - cb) - rad) for pt in m_pts] if m_pts else [0.0]
                ch_errs = [abs(math.hypot(pt[p_idx] - ca, pt[q_idx] - cb) - rad) for pt in ch_pts] if ch_pts else [0.0]
                best = {
                    "axis": axis_names[ax],
                    "radius": round(rad, 6),
                    "max_mid_radial_err": round(max(m_errs), 6),
                    "mean_chord_sag": round(sum(ch_errs) / len(ch_errs), 6),
                }
        return best or {"axis": "?", "radius": 0.0, "max_mid_radial_err": 0.0, "mean_chord_sag": 0.0}

    curved_feature_clusters = 0
    curved_features: list[dict[str, object]] = []
    if curved_nonplanar_edges:
        cadj: dict[int, list[tuple[int, int]]] = {}
        for ekey in curved_nonplanar_edges:
            cadj.setdefault(ekey[0], []).append(ekey)
            cadj.setdefault(ekey[1], []).append(ekey)
        seen_ce: set[tuple[int, int]] = set()
        for start_e in sorted(curved_nonplanar_edges):
            if start_e in seen_ce:
                continue
            comp_list: list[tuple[int, int]] = []
            stack = [start_e]
            seen_ce.add(start_e)
            while stack:
                ce = stack.pop()
                comp_list.append(ce)
                for v in ce:
                    for nb_e in cadj.get(v, ()):
                        if nb_e not in seen_ce:
                            seen_ce.add(nb_e)
                            stack.append(nb_e)
            if len(comp_list) >= 3:
                curved_feature_clusters += 1
                c_vids: set[int] = set()
                m_pts: list[tuple[float, float, float]] = []
                ch_pts: list[tuple[float, float, float]] = []
                for u_e, v_e in comp_list:
                    c_vids.add(u_e)
                    c_vids.add(v_e)
                    pa, pb = nodes[u_e], nodes[v_e]
                    ch_pts.append(((pa[0] + pb[0]) * 0.5, (pa[1] + pb[1]) * 0.5, (pa[2] + pb[2]) * 0.5))
                    mid_id = edge_midnode.get((u_e, v_e))
                    if mid_id is not None and mid_id in nodes:
                        m_pts.append(nodes[mid_id])
                c_pts = [nodes[vid] for vid in c_vids]
                inv_c = 1.0 / len(c_pts)
                cent = [
                    round(sum(p[0] for p in c_pts) * inv_c, 4),
                    round(sum(p[1] for p in c_pts) * inv_c, 4),
                    round(sum(p[2] for p in c_pts) * inv_c, 4),
                ]
                cyl = _fit_cluster_cyl(c_pts, m_pts, ch_pts)
                curved_features.append({"edges": len(comp_list), "centroid": cent, **cyl})
        curved_features.sort(key=lambda d: tuple(d["centroid"]))  # type: ignore[arg-type]

    # Multi-volume 3D interface conformity check (14_assembly_partition/assembly-conformity-evidence)
    vol_iface_info: dict[str, int] | None = None
    if vol_elems_with_ent:
        distinct_vols = {v_ent for v_ent, _, _ in vol_elems_with_ent}
        if len(distinct_vols) >= 2:
            vface_vols: dict[tuple[int, ...], set[int]] = {}
            vface_vol_counts: dict[tuple[int, ...], dict[int, int]] = {}
            vface_ordered: dict[tuple[int, ...], tuple[int, ...]] = {}
            for v_ent, v_et, v_ns in vol_elems_with_ent:
                faces = _ELEM_FACES.get(v_et)
                if not faces:
                    continue
                for f in faces:
                    ord_f = tuple(v_ns[k] for k in f)
                    fkey = tuple(sorted(ord_f))
                    vface_vols.setdefault(fkey, set()).add(v_ent)
                    vc = vface_vol_counts.setdefault(fkey, {})
                    vc[v_ent] = vc.get(v_ent, 0) + 1
                    if fkey not in vface_ordered:
                        vface_ordered[fkey] = ord_f

            # 1. Check $Entities internal shared surfaces: every 2D element on a surface bounding
            #    >=2 active volumes must have exactly 1 incident 3D element in EACH expected volume
            #    using identical node IDs (rejects one-sided refinement / hanging nodes).
            surf_to_vols: dict[int, set[int]] = {}
            for v_tag, s_set in vol_to_surfs.items():
                if v_tag in distinct_vols:
                    for s_tag in s_set:
                        surf_to_vols.setdefault(s_tag, set()).add(v_tag)
            internal_surfs = {s_tag: vs for s_tag, vs in surf_to_vols.items() if len(vs) >= 2}
            unmatched_internal_faces = 0
            if internal_surfs and surf_elems_with_ent:
                for s_ent, s_et, s_ns in surf_elems_with_ent:
                    exp_vols = internal_surfs.get(s_ent)
                    if not exp_vols:
                        continue
                    nc = _SURF_CORNER_COUNT.get(s_et)
                    if nc is None or len(s_ns) < nc:
                        continue
                    fkey = tuple(sorted(s_ns[:nc]))
                    vc = vface_vol_counts.get(fkey, {})
                    if not all(vc.get(v, 0) == 1 for v in exp_vols):
                        unmatched_internal_faces += 1

            shared_faces = 0
            shared_pairs: set[tuple[int, int]] = set()
            single_bnd_by_vol: dict[int, list[tuple[tuple[int, ...], tuple[float, float, float]]]] = {}
            for fkey, vset in vface_vols.items():
                if len(vset) >= 2:
                    shared_faces += 1
                    vs = sorted(vset)
                    for i_v in range(len(vs)):
                        for j_v in range(i_v + 1, len(vs)):
                            shared_pairs.add((vs[i_v], vs[j_v]))
                else:
                    v_only = next(iter(vset))
                    if vface_vol_counts[fkey].get(v_only, 0) != 1:
                        continue
                    inv_f = 1.0 / len(fkey)
                    fc = (
                        sum(nodes[nid][0] for nid in fkey) * inv_f,
                        sum(nodes[nid][1] for nid in fkey) * inv_f,
                        sum(nodes[nid][2] for nid in fkey) * inv_f,
                    )
                    single_bnd_by_vol.setdefault(v_only, []).append((vface_ordered[fkey], fc))

            # 2. Detect nonconforming coincident or one-sided subdivided faces between distinct
            #    volumes: test every single-volume exposed face centroid against the triangle BVH
            #    of every OTHER volume's single-volume exposed faces (catches both duplicate-node
            #    interfaces and hanging-node / one-sided split faces even without 2D elements).
            coinc_tol = max(1e-6, 1e-4 * diag)
            vol_bnd_bvhs: dict[int, tuple | None] = {}
            for v_tag, f_list in single_bnd_by_vol.items():
                v_tris = []
                for ord_f, _fc in f_list:
                    p0 = nodes[ord_f[0]]
                    for t_i in range(1, len(ord_f) - 1):
                        p1, p2 = nodes[ord_f[t_i]], nodes[ord_f[t_i + 1]]
                        v_tris.append((
                            p0, p1, p2,
                            min(p0[0], p1[0], p2[0]), min(p0[1], p1[1], p2[1]), min(p0[2], p1[2], p2[2]),
                            max(p0[0], p1[0], p2[0]), max(p0[1], p1[1], p2[1]), max(p0[2], p1[2], p2[2]),
                        ))
                vol_bnd_bvhs[v_tag] = _build_tri_bvh(v_tris)

            nonconf_coinc = 0
            for v_only, f_list in single_bnd_by_vol.items():
                other_bvhs = [bvh for v2, bvh in vol_bnd_bvhs.items() if v2 != v_only and bvh is not None]
                if not other_bvhs:
                    continue
                for _ord_f, fc in f_list:
                    if any(_point_near_tri_bvh(bvh, fc, coinc_tol) for bvh in other_bvhs):
                        nonconf_coinc += 1

            if unmatched_internal_faces > 0:
                errors.append(
                    f"{unmatched_internal_faces} internal interface surface face(s) lack matching "
                    f"conforming 3D elements on both adjacent volumes"
                )
            if nonconf_coinc > 0:
                errors.append(
                    f"{nonconf_coinc} non-conforming cross-volume boundary face(s) (duplicate nodes "
                    f"or one-sided refinement/hanging nodes)"
                )
            vol_iface_info = {
                "volumes": len(distinct_vols),
                "shared_faces": shared_faces,
                "shared_vol_pairs": len(shared_pairs),
                "nonconforming_coincident_faces": nonconf_coinc,
                "unmatched_internal_faces": unmatched_internal_faces,
            }

    max_dim_all = max(elements_by_dim) if elements_by_dim else -1
    vol_measure = (
        sum(_elem_measure(et, ns, nodes) for et, ns in elements_by_dim[3])
        if elements_by_dim.get(3) else 0.0
    )

    summary: dict[str, object] = {
        "valid": not errors,
        "status": "VALID" if not errors else "INVALID",
        "errors": errors[:5],
        "nodes": len(nodes),
        "elements_by_type": dict(sorted(elem_counts.items())),
        "max_dim": max_dim_all,
        "physical_names": phys,
        "partitions": n_partitions,
        "bbox": [round(min(xs), 6), round(min(ys), 6), round(min(zs), 6),
                 round(max(xs), 6), round(max(ys), 6), round(max(zs), 6)],
        "curved_mid_edges": curved_cnt,
        "curved_nonplanar_edges": len(curved_nonplanar_edges),
        "curved_flat_face_edges": len(curved_flat_face_edges),
        "curved_feature_clusters": curved_feature_clusters,
        "checked_mid_edges": checked_cnt,
    }
    if elements_by_dim.get(3):
        summary["vol_measure"] = round(vol_measure, 8)
    if curved_features:
        summary["curved_features"] = curved_features
    if vol_iface_info is not None:
        summary["volume_interface_conformity"] = vol_iface_info
    if phys:
        pg_out: dict[str, dict[str, object]] = {}
        for pdim, ptag, pname in phys:
            cnt, meas, bb = phys_stats.get((pdim, ptag), [0, 0.0, None])
            pg_out[pname] = {
                "dim": pdim,
                "tag": ptag,
                "elements": cnt,
                "measure": round(meas, 8),
                "bbox": [round(v, 6) for v in bb] if bb is not None else None,
            }
        summary["physical_groups"] = pg_out
    if n_partitions > 0:
        summary["partition_dim"] = max_dim_all
        summary["partition_elem_counts"] = part_elem_counts
        summary["partition_balance_ratio"] = part_balance_ratio
        summary["partition_components"] = part_components
    return {"summary": summary, "nodes": nodes, "elements_by_dim": elements_by_dim}


def _msh41_summary(data: bytes) -> dict | None:
    """Extract and validate a compact structural/geometric summary from an ASCII MSH 4.1 file."""
    parsed = _parse_msh41_full(data)
    return None if parsed is None else parsed["summary"]


_INP_ARITY: dict[str, int] = {
    "T3D2": 2, "T2D2": 2, "B31": 2, "B21": 2, "T3D3": 3, "B32": 3,
    "S3": 3, "S3R": 3, "CPS3": 3, "CPE3": 3, "C2D3": 3, "M3D3": 3, "STRI3": 3, "DS3": 3,
    "S6": 6, "CPS6": 6, "CPE6": 6, "C2D6": 6, "M3D6": 6, "STRI65": 6,
    "S4": 4, "S4R": 4, "CPS4": 4, "CPS4R": 4, "CPE4": 4, "CPE4R": 4, "C2D4": 4, "M3D4": 4, "DS4": 4,
    "S8": 8, "S8R": 8, "CPS8": 8, "CPS8R": 8, "CPE8": 8, "CPE8R": 8, "C2D8": 8, "M3D8": 8, "M3D9": 9,
    "C3D4": 4, "DC3D4": 4, "C3D10": 10, "DC3D10": 10,
    "C3D5": 5, "C3D13": 13,
    "C3D6": 6, "DC3D6": 6, "C3D15": 15, "DC3D15": 15,
    "C3D8": 8, "C3D8R": 8, "DC3D8": 8, "C3D20": 20, "C3D20R": 20, "DC3D20": 20, "C3D27": 27,
}

_UNV_ARITY: dict[int, int] = {
    11: 2, 21: 2, 22: 3, 24: 3,
    41: 3, 91: 3, 42: 6, 92: 6,
    44: 4, 94: 4, 45: 8, 95: 8,
    111: 4, 118: 10, 112: 6, 113: 15, 115: 8, 116: 20,
}

# MSH 4.1 element types that Gmsh exports into Abaqus *ELEMENT (.inp) and UNV dataset 2412 (.unv).
# Dim-0 point elements (type 15) are never written to *ELEMENT or dataset 2412; pyramids, 9-node
# quads (type 10 -> M3D9), and 27-node hexes (type 12 -> C3D27) are supported in INP only.
_MSH_EXPORTABLE_INP: set[int] = {1, 8, 2, 9, 3, 10, 16, 4, 11, 5, 12, 17, 6, 18, 7, 19}
_MSH_EXPORTABLE_UNV: set[int] = {1, 8, 2, 9, 3, 16, 4, 11, 5, 17, 6, 18}

# Official Gmsh 4.15.2 M*.h::getStringForINP() Abaqus element codes (plus structural 1D/2D
# clean-room equivalents; rejects wrong-physics codes like heat-transfer DC3D4/DC3D10/DS3/DS4
# or reduced-integration C3D8R/C3D20R).
_MSH_TO_INP_TYPES: dict[int, frozenset[str]] = {
    1: frozenset({"T3D2", "B31"}),
    8: frozenset({"T3D3", "B32"}),
    2: frozenset({"CPS3", "S3"}),
    9: frozenset({"CPS6", "S6", "STRI65"}),
    3: frozenset({"CPS4", "S4"}),
    10: frozenset({"M3D9"}),
    16: frozenset({"CPS8", "S8"}),
    4: frozenset({"C3D4"}),
    11: frozenset({"C3D10"}),
    5: frozenset({"C3D8"}),
    12: frozenset({"C3D27"}),
    17: frozenset({"C3D20"}),
    6: frozenset({"C3D6"}),
    18: frozenset({"C3D15"}),
    7: frozenset({"C3D5"}),
    19: frozenset({"C3D13"}),
}

_MSH_TO_UNV_TYPES: dict[int, frozenset[int]] = {
    1: frozenset({11, 21}),
    8: frozenset({22, 24}),
    2: frozenset({41, 91}),
    9: frozenset({42, 92}),
    3: frozenset({44, 94}),
    16: frozenset({45, 95}),
    4: frozenset({111}),
    11: frozenset({118}),
    5: frozenset({115}),
    17: frozenset({116}),
    6: frozenset({112}),
    18: frozenset({113}),
}


def _parse_inp_full(path: Path) -> dict:
    """Parse and validate Abaqus .inp nodes (with coordinates) and elements."""
    nodes: dict[int, tuple[float, float, float]] = {}
    elements: list[tuple[str, list[int]]] = []
    seen_el_ids: set[int] = set()
    seen_conn: set[tuple[str, tuple[int, ...]]] = set()
    errors: list[str] = []
    section = ""
    el_type = ""
    pending_el_row = ""
    reported_bad_types: set[str] = set()

    def _consume_element_row(row_text: str) -> None:
        parts = [p.strip() for p in row_text.split(",") if p.strip()]
        if len(parts) < 3:
            errors.append(f"malformed/truncated *ELEMENT row: {row_text[:60]}")
            return
        el_id = int(parts[0])
        if el_id <= 0:
            errors.append(f"non-positive element label {el_id}")
        if el_id in seen_el_ids:
            errors.append(f"duplicate element label {el_id}")
        else:
            seen_el_ids.add(el_id)
        ns = [int(p) for p in parts[1:]]
        exp_arity = _INP_ARITY.get(el_type)
        if exp_arity is None:
            if el_type not in reported_bad_types:
                errors.append(f"unknown Abaqus element type {el_type!r}")
                reported_bad_types.add(el_type)
            return
        if len(ns) != exp_arity:
            errors.append(f"element {el_id} type {el_type} arity {len(ns)} != {exp_arity}")
        if len(set(ns)) != len(ns):
            errors.append(f"element {el_id} repeated nodes")
        bad = next((nid for nid in ns if nid not in nodes), None)
        if bad is not None:
            errors.append(f"element {el_id} missing node {bad}")
        else:
            ckey = (el_type, tuple(sorted(ns)))
            if ckey in seen_conn:
                errors.append(f"duplicate element connectivity for {el_id} type {el_type}")
            else:
                seen_conn.add(ckey)
            if el_type in ("C3D4", "DC3D4", "C3D10", "DC3D10") and len(ns) >= 4:
                p0, p1, p2, p3 = nodes[ns[0]], nodes[ns[1]], nodes[ns[2]], nodes[ns[3]]
                me = max(
                    math.dist(p0, p1), math.dist(p1, p2), math.dist(p2, p0),
                    math.dist(p0, p3), math.dist(p1, p3), math.dist(p2, p3),
                )
                svol = _tet_signed_vol(p0, p1, p2, p3)
                vol = abs(svol)
                if me <= 1e-15 or vol <= 1e-12 * (me * me * me):
                    errors.append(f"degenerate tetrahedron {el_id} (vol={vol:.3e})")
                elif svol < 0.0:
                    errors.append(f"inverted tetrahedron {el_id} (signed_vol={svol:.3e})")
            elif el_type in ("S3", "S3R", "CPS3", "CPE3", "C2D3", "M3D3", "STRI3", "DS3", "S6", "CPS6", "CPE6", "C2D6", "M3D6", "STRI65") and len(ns) >= 3:
                p0, p1, p2 = nodes[ns[0]], nodes[ns[1]], nodes[ns[2]]
                me = max(math.dist(p0, p1), math.dist(p1, p2), math.dist(p2, p0))
                area = _tri_area(p0, p1, p2)
                if me <= 1e-15 or area <= 1e-12 * (me * me):
                    errors.append(f"degenerate triangle {el_id} (area={area:.3e})")
            elements.append((el_type, ns))

    try:
        for raw in path.read_text("utf-8", "replace").splitlines():
            ln = raw.strip()
            if not ln or ln.startswith("**"):
                continue
            if ln.startswith("*"):
                if pending_el_row:
                    _consume_element_row(pending_el_row)
                    pending_el_row = ""
                section = ln.upper()
                if section.startswith("*ELEMENT"):
                    m = re.search(r"TYPE\s*=\s*([A-Z0-9_]+)", section)
                    el_type = m.group(1) if m else ""
                    if el_type not in _INP_ARITY and el_type not in reported_bad_types:
                        errors.append(f"unknown Abaqus element type {el_type!r}")
                        reported_bad_types.add(el_type)
                continue
            if section.startswith("*NODE"):
                parts = [p.strip() for p in ln.split(",") if p.strip()]
                if len(parts) < 4:
                    errors.append(f"malformed *NODE row: {ln[:60]}")
                    continue
                nid = int(parts[0])
                coords = (float(parts[1]), float(parts[2]), float(parts[3]))
                if nid <= 0:
                    errors.append(f"non-positive node label {nid}")
                elif not all(math.isfinite(c) for c in coords):
                    errors.append(f"invalid coordinates for node {nid}")
                elif nid in nodes:
                    errors.append(f"duplicate node label {nid}")
                else:
                    nodes[nid] = coords
            elif section.startswith("*ELEMENT"):
                combined = f"{pending_el_row} {ln}".strip() if pending_el_row else ln
                if ln.endswith(","):
                    pending_el_row = combined
                    continue
                pending_el_row = ""
                _consume_element_row(combined)
        if pending_el_row:
            _consume_element_row(pending_el_row)
    except ValueError as e:
        errors.append(f"parse error: {e}")
    if not nodes or not elements:
        errors.append("missing nodes or elements")
    bbox = None
    if nodes:
        xs = [p[0] for p in nodes.values()]
        ys = [p[1] for p in nodes.values()]
        zs = [p[2] for p in nodes.values()]
        bbox = [round(min(xs), 6), round(min(ys), 6), round(min(zs), 6),
                round(max(xs), 6), round(max(ys), 6), round(max(zs), 6)]
    summary: dict[str, object] = {
        "valid": not errors,
        "status": "VALID" if not errors else "INVALID",
        "nodes": len(nodes),
        "elements": len(elements),
        "bbox": bbox,
        "errors": errors[:5],
    }
    return {"summary": summary, "nodes": nodes, "elements": elements}


def _inp_summary(path: Path) -> dict[str, object]:
    """Validate Abaqus .inp node definitions and element node references."""
    return _parse_inp_full(path)["summary"]


def _parse_unv_full(path: Path) -> dict:
    """Parse and validate I-DEAS .unv dataset 2411 nodes (with coordinates) and 2412 elements."""
    nodes: dict[int, tuple[float, float, float]] = {}
    elements: list[tuple[int, list[int]]] = []
    seen_el_ids: set[int] = set()
    seen_conn: set[tuple[int, tuple[int, ...]]] = set()
    errors: list[str] = []
    lines = path.read_text("utf-8", "replace").splitlines()
    i, n = 0, len(lines)
    try:
        while i < n:
            if lines[i].strip() == "-1" and i + 1 < n:
                ds = lines[i + 1].strip()
                i += 2
                if ds == "2411":
                    while i < n and lines[i].strip() != "-1":
                        hdr = lines[i].split()
                        if hdr and i + 1 < n:
                            nid = int(hdr[0])
                            c_toks = lines[i + 1].replace("D", "e").replace("d", "e").split()
                            if len(c_toks) >= 3:
                                coords = (float(c_toks[0]), float(c_toks[1]), float(c_toks[2]))
                                if not all(math.isfinite(c) for c in coords):
                                    errors.append(f"invalid coordinates for node {nid}")
                                elif nid in nodes:
                                    errors.append(f"duplicate node label {nid}")
                                else:
                                    nodes[nid] = coords
                            else:
                                errors.append(f"truncated coordinates for node {nid}")
                        i += 2
                elif ds == "2412":
                    while i < n and lines[i].strip() != "-1":
                        hdr = lines[i].split()
                        if len(hdr) >= 6:
                            el_id, etype, nn = int(hdr[0]), int(hdr[1]), int(hdr[5])
                            if el_id in seen_el_ids:
                                errors.append(f"duplicate element label {el_id}")
                            else:
                                seen_el_ids.add(el_id)
                            i += 1
                            if etype in (11, 21, 22, 23, 24):  # beam elements have 1 extra property line
                                i += 1
                            ns: list[int] = []
                            while len(ns) < nn and i < n and lines[i].strip() != "-1":
                                ns.extend(int(v) for v in lines[i].split())
                                i += 1
                            if nn < 2:
                                errors.append(f"element {el_id} type {etype} invalid arity {nn}")
                            exp_arity = _UNV_ARITY.get(etype)
                            if exp_arity is not None and nn != exp_arity:
                                errors.append(f"element {el_id} type {etype} arity {nn} != {exp_arity}")
                            if len(ns) != nn:
                                errors.append(f"element {el_id} arity {len(ns)} != {nn}")
                            if len(set(ns)) != len(ns):
                                errors.append(f"element {el_id} repeated nodes")
                            bad = next((nid for nid in ns if nid not in nodes), None)
                            if bad is not None:
                                errors.append(f"element {el_id} missing node {bad}")
                            else:
                                ckey = (etype, tuple(sorted(ns)))
                                if ckey in seen_conn:
                                    errors.append(f"duplicate element connectivity for {el_id} type {etype}")
                                else:
                                    seen_conn.add(ckey)
                                if (etype == 111 and len(ns) >= 4) or (etype == 118 and len(ns) >= 10):
                                    c_idx = (0, 1, 2, 3) if etype == 111 else (0, 2, 4, 9)
                                    p0, p1, p2, p3 = (nodes[ns[k]] for k in c_idx)
                                    me = max(
                                        math.dist(p0, p1), math.dist(p1, p2), math.dist(p2, p0),
                                        math.dist(p0, p3), math.dist(p1, p3), math.dist(p2, p3),
                                    )
                                    svol = _tet_signed_vol(p0, p1, p2, p3)
                                    vol = abs(svol)
                                    if me <= 1e-15 or vol <= 1e-12 * (me * me * me):
                                        errors.append(f"degenerate tetrahedron {el_id} (vol={vol:.3e})")
                                    elif svol < 0.0:
                                        errors.append(f"inverted tetrahedron {el_id} (signed_vol={svol:.3e})")
                                elif (etype in (41, 91) and len(ns) >= 3) or (etype in (42, 92) and len(ns) >= 5):
                                    c_idx3 = (0, 1, 2) if etype in (41, 91) else (0, 2, 4)
                                    p0, p1, p2 = (nodes[ns[k]] for k in c_idx3)
                                    me = max(math.dist(p0, p1), math.dist(p1, p2), math.dist(p2, p0))
                                    area = _tri_area(p0, p1, p2)
                                    if me <= 1e-15 or area <= 1e-12 * (me * me):
                                        errors.append(f"degenerate triangle {el_id} (area={area:.3e})")
                                elements.append((etype, ns))
                        else:
                            errors.append(f"malformed 2412 header: {lines[i][:60]}")
                            i += 1
                else:
                    while i < n and lines[i].strip() != "-1":
                        i += 1
            i += 1
    except ValueError as e:
        errors.append(f"parse error: {e}")
    if not nodes or not elements:
        errors.append("missing nodes or elements")
    bbox = None
    if nodes:
        xs = [p[0] for p in nodes.values()]
        ys = [p[1] for p in nodes.values()]
        zs = [p[2] for p in nodes.values()]
        bbox = [round(min(xs), 6), round(min(ys), 6), round(min(zs), 6),
                round(max(xs), 6), round(max(ys), 6), round(max(zs), 6)]
    summary: dict[str, object] = {
        "valid": not errors,
        "status": "VALID" if not errors else "INVALID",
        "nodes": len(nodes),
        "elements": len(elements),
        "bbox": bbox,
        "errors": errors[:5],
    }
    return {"summary": summary, "nodes": nodes, "elements": elements}


def _unv_summary(path: Path) -> dict[str, object]:
    """Validate I-DEAS .unv dataset 2411 nodes and 2412 element node references."""
    return _parse_unv_full(path)["summary"]


def _inp_elem_dim(el_type: str, arity: int) -> int:
    t = el_type.upper()
    if t.startswith(("C3D", "DC3D")):
        return 3
    if t.startswith(("CPS", "CPE", "C2D", "M3D", "S3", "S4", "S6", "S8", "STRI", "DS3", "DS4")):
        return 2
    if t.startswith(("T3D", "T2D", "B3", "B2")):
        return 1
    if arity in (4, 5, 6, 8, 10, 13, 15, 20, 27):
        return 3
    return 2 if arity == 3 else 1


def _unv_elem_dim(etype: int) -> int:
    if etype in (111, 112, 113, 114, 115, 116, 117, 118):
        return 3
    if etype in (41, 42, 44, 45, 91, 92, 94, 95):
        return 2
    if etype in (11, 21, 22, 23, 24):
        return 1
    return 0


def xcheck_files(path_msh: Path, path_other: Path) -> tuple[int, str]:
    """Verify that an exported .inp or .unv file faithfully matches the candidate's own .msh mesh."""
    ext = path_other.suffix.lower()
    if ext not in (".inp", ".unv"):
        return 2, f"ERROR: xcheck supports .inp or .unv as second argument, got {path_other.name}\n"
    msh = _parse_msh41_full(path_msh.read_bytes())
    if msh is None or not msh["summary"]["valid"]:
        return 1, f"DIFF: xcheck failed — MSH file invalid: {None if msh is None else msh['summary']}\n"
    other = _parse_inp_full(path_other) if ext == ".inp" else _parse_unv_full(path_other)
    if not other["summary"]["valid"]:
        return 1, f"DIFF: xcheck failed — {ext} file invalid: {other['summary']}\n"

    msh_nodes: dict[int, tuple[float, float, float]] = msh["nodes"]
    other_nodes: dict[int, tuple[float, float, float]] = other["nodes"]
    msh_bb = msh["summary"]["bbox"]
    other_bb = other["summary"]["bbox"]
    diag = max(
        1e-9,
        math.dist((msh_bb[0], msh_bb[1], msh_bb[2]), (msh_bb[3], msh_bb[4], msh_bb[5])),
    )
    coord_tol = max(1e-7, 1e-5 * diag)
    if any(abs(a - b) > coord_tol for a, b in zip(msh_bb, other_bb)):
        return 1, (
            f"DIFF: xcheck bbox mismatch between {path_msh.name} and {path_other.name}\n"
            f"  msh bbox: {msh_bb}\n"
            f"  {ext} bbox: {other_bb}\n"
        )

    if len(other_nodes) != len(msh_nodes):
        return 1, (
            f"DIFF: xcheck node count mismatch between {path_msh.name} and {path_other.name} "
            f"({ext}_nodes={len(other_nodes)} != msh_nodes={len(msh_nodes)})\n"
        )

    # Bijectively map every node in other -> unique MSH node ID (fast direct tag check, fallback to spatial hash)
    cell = max(1e-6, coord_tol * 10.0)
    grid: dict[tuple[int, int, int], list[int]] | None = None
    node_map: dict[int, int] = {}
    used_mids: set[int] = set()
    unmatched_nodes = 0
    for oid, op in other_nodes.items():
        mp = msh_nodes.get(oid)
        if mp is not None and oid not in used_mids and math.dist(op, mp) <= coord_tol:
            node_map[oid] = oid
            used_mids.add(oid)
            continue
        if grid is None:
            grid = {}
            for mid, p in msh_nodes.items():
                key = (int(math.floor(p[0] / cell)), int(math.floor(p[1] / cell)), int(math.floor(p[2] / cell)))
                grid.setdefault(key, []).append(mid)
        gx, gy, gz = int(math.floor(op[0] / cell)), int(math.floor(op[1] / cell)), int(math.floor(op[2] / cell))
        found = None
        best_dist = coord_tol + 1.0
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for mid in grid.get((gx + dx, gy + dy, gz + dz), ()):
                        if mid in used_mids:
                            continue
                        d = math.dist(op, msh_nodes[mid])
                        if d <= coord_tol and d < best_dist:
                            found = mid
                            best_dist = d
        if found is None:
            unmatched_nodes += 1
        else:
            node_map[oid] = found
            used_mids.add(found)

    if unmatched_nodes or len(used_mids) != len(msh_nodes):
        return 1, (
            f"DIFF: xcheck failed — {unmatched_nodes} of {len(other_nodes)} {ext} nodes have no unique matching MSH node "
            f"(matched {len(used_mids)}/{len(msh_nodes)} within tol={coord_tol:.3e})\n"
        )

    # Check element connectivity 1-to-1 across every exportable dimension (1D, 2D, 3D) present in
    # the MSH (matching Gmsh's writeINP / writeUNV element coverage; 0D points are never written
    # to INP *ELEMENT or UNV dataset 2412).
    exportable_types = _MSH_EXPORTABLE_INP if ext == ".inp" else _MSH_EXPORTABLE_UNV
    msh_by_dim: dict[int, list[tuple[int, list[int]]]] = msh["elements_by_dim"]
    msh_req_by_dim: dict[int, Counter[tuple[int, ...]]] = {}
    msh_all_by_dim: dict[int, Counter[tuple[int, ...]]] = {}
    msh_type_by_key: dict[tuple[int, tuple[int, ...]], int] = {}
    msh_tet_corners: dict[tuple[int, ...], tuple[int, int, int, int]] = {}
    for d in (1, 2, 3):
        elist = msh_by_dim.get(d, [])
        if not elist:
            continue
        req_c: Counter[tuple[int, ...]] = Counter(
            tuple(sorted(ns)) for etype, ns in elist if etype in exportable_types
        )
        all_c: Counter[tuple[int, ...]] = Counter(tuple(sorted(ns)) for _, ns in elist)
        for etype, ns in elist:
            key = tuple(sorted(ns))
            msh_type_by_key[(d, key)] = etype
            if d == 3 and etype in (4, 11) and len(ns) >= 4:
                msh_tet_corners[key] = (ns[0], ns[1], ns[2], ns[3])
        if req_c:
            msh_req_by_dim[d] = req_c
        if all_c:
            msh_all_by_dim[d] = all_c

    def _tet_perm_parity(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> int | None:
        pos_map = {v: idx for idx, v in enumerate(a)}
        if len(pos_map) != 4:
            return None
        try:
            perm = [pos_map[v] for v in b]
        except KeyError:
            return None
        if len(set(perm)) != 4:
            return None
        inv = 0
        for ii in range(4):
            for jj in range(ii + 1, 4):
                if perm[ii] > perm[jj]:
                    inv += 1
        return inv % 2

    other_by_dim: dict[int, Counter[tuple[int, ...]]] = {d: Counter() for d in (1, 2, 3)}
    unmatched_elems = 0
    inverted_tets = 0
    bad_elem_types: Counter[tuple[str, int]] = Counter()
    for etype, ns in other["elements"]:
        mapped = tuple(sorted(node_map[nid] for nid in ns))
        edim = _inp_elem_dim(etype, len(ns)) if ext == ".inp" else _unv_elem_dim(etype)
        if edim not in msh_all_by_dim or mapped not in msh_all_by_dim[edim]:
            unmatched_elems += 1
        else:
            other_by_dim[edim][mapped] += 1
            msh_et = msh_type_by_key.get((edim, mapped))
            if msh_et is not None:
                if ext == ".inp":
                    et_up = etype.upper()
                    allowed_inp = _MSH_TO_INP_TYPES.get(msh_et)
                    if allowed_inp is not None and et_up not in allowed_inp:
                        bad_elem_types[(et_up, msh_et)] += 1
                else:
                    allowed_unv = _MSH_TO_UNV_TYPES.get(msh_et)
                    if allowed_unv is not None and etype not in allowed_unv:
                        bad_elem_types[(str(etype), msh_et)] += 1
                # Verify tetrahedron orientation (even corner permutation vs MSH; 03_export_clip/solver-orientation).
                # Gmsh MTetrahedron::getVertexUNV maps 10-node UNV 118 as {0,4,1,5,2,6,7,9,8,3} -> corners at (0,2,4,9).
                if edim == 3 and msh_et in (4, 11) and mapped in msh_tet_corners:
                    if ext == ".unv" and etype == 118 and len(ns) >= 10:
                        raw_c = (ns[0], ns[2], ns[4], ns[9])
                    elif len(ns) >= 4:
                        raw_c = (ns[0], ns[1], ns[2], ns[3])
                    else:
                        raw_c = None
                    if raw_c is not None:
                        c4 = (node_map[raw_c[0]], node_map[raw_c[1]], node_map[raw_c[2]], node_map[raw_c[3]])
                        if _tet_perm_parity(msh_tet_corners[mapped], c4) != 0:
                            inverted_tets += 1

    dim_failures: list[str] = []
    dim_ok_parts: list[str] = []
    for d in (1, 2, 3):
        req_c = msh_req_by_dim.get(d, Counter())
        all_c = msh_all_by_dim.get(d, Counter())
        oth_c = other_by_dim[d]
        if not req_c and not oth_c:
            continue
        expected_d = sum(req_c.values())
        matched_d = sum((req_c & oth_c).values())
        missing_d = sum((req_c - oth_c).values())
        extra_d = sum((oth_c - all_c).values())
        if missing_d or extra_d:
            dim_failures.append(
                f"  dim-{d} matched: {matched_d} vs expected {expected_d} "
                f"(missing={missing_d}, extra/dup={extra_d})"
            )
        else:
            dim_ok_parts.append(f"dim-{d}={sum(oth_c.values())}")

    if bad_elem_types:
        for (got_t, msh_et), cnt in sorted(bad_elem_types.items()):
            exp_set = (
                sorted(_MSH_TO_INP_TYPES.get(msh_et, ()))
                if ext == ".inp"
                else sorted(str(v) for v in _MSH_TO_UNV_TYPES.get(msh_et, ()))
            )
            dim_failures.append(
                f"  incompatible {ext} element type {got_t!r} for MSH type {msh_et} "
                f"({cnt} element(s); expected {'/'.join(exp_set)})"
            )

    if inverted_tets:
        dim_failures.append(
            f"  inverted/wrong-orientation tetrahedra in {ext}: {inverted_tets} "
            f"(odd corner permutation vs MSH)"
        )

    if unmatched_elems or dim_failures:
        details = "\n".join(dim_failures)
        if details:
            details += "\n"
        return 1, (
            f"DIFF: xcheck connectivity/type mismatch between {path_msh.name} and {path_other.name}\n"
            f"  unmatched_{ext}_elements: {unmatched_elems}\n"
            f"{details}"
            f"  msh_nodes={len(msh_nodes)}, {ext}_nodes={len(other_nodes)}\n"
        )

    return 0, (
        f"OK: xcheck passed ({path_other.name} matches {path_msh.name}: "
        f"{len(other_nodes)}/{len(msh_nodes)} nodes matched within {coord_tol:.2e}, "
        f"all {', '.join(dim_ok_parts)} elements ({len(other['elements'])} total) verified, "
        f"bbox={other_bb})\n"
    )


def _validate_png_chunks(data: bytes) -> bool:
    """Verify PNG signature, chunk bounds, CRC-32 checksums, IHDR first, IDAT present, and IEND termination."""
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return False
    pos = 8
    n = len(data)
    saw_ihdr = False
    saw_idat = False
    saw_iend = False
    first = True
    while pos < n:
        if pos + 12 > n:
            return False
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        end = pos + 12 + length
        if end > n:
            return False
        ctype = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + length]
        crc = struct.unpack(">I", data[pos + 8 + length:end])[0]
        if (zlib.crc32(ctype + chunk) & 0xFFFFFFFF) != crc:
            return False
        pos = end
        if first:
            if ctype != b"IHDR" or length != 13:
                return False
            saw_ihdr = True
            first = False
        elif ctype == b"IHDR":
            return False
        elif ctype == b"IDAT":
            saw_idat = True
        elif ctype == b"IEND":
            if length != 0 or pos != n:
                return False
            saw_iend = True
            break
    return saw_ihdr and saw_idat and saw_iend


def _decode_png_pure(
    data: bytes,
    bg: tuple[int, int, int] = (255, 255, 255),
) -> tuple[int, int, bytes] | None:
    """Decode non-interlaced 8-bit PNG (RGB/RGBA/L/LA/PLTE) to (width, height, rgb_bytes) using
    stdlib only, compositing any alpha channel over `bg` so transparent pixels appear as background."""
    if not _validate_png_chunks(data):
        return None
    pos = 8
    w = h = bit_depth = color_type = interlace = 0
    palette: bytes = b""
    trns: bytes = b""
    idat = bytearray()
    saw_iend = False
    while pos + 12 <= len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        ctype = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if ctype == b"IHDR" and len(chunk) == 13:
            w, h, bit_depth, color_type, comp, filt, interlace = struct.unpack(">IIBBBBB", chunk)
            if comp != 0 or filt != 0 or interlace != 0 or bit_depth != 8:
                return None
        elif ctype == b"PLTE":
            palette = chunk
        elif ctype == b"tRNS":
            trns = chunk
        elif ctype == b"IDAT":
            idat.extend(chunk)
        elif ctype == b"IEND":
            saw_iend = True
            break
    if not saw_iend or w <= 0 or h <= 0 or w * h > 16_000_000:
        return None
    bpp_map = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
    bpp = bpp_map.get(color_type)
    if bpp is None or (color_type == 3 and (not palette or len(palette) % 3 != 0)):
        return None
    try:
        raw = zlib.decompress(bytes(idat))
    except zlib.error:
        return None
    stride = w * bpp
    if len(raw) != h * (stride + 1):
        return None
    bg_r, bg_g, bg_b = bg
    trns_gray = struct.unpack(">H", trns)[0] if (color_type == 0 and len(trns) == 2) else None
    trns_rgb = struct.unpack(">HHH", trns) if (color_type == 2 and len(trns) == 6) else None
    prev = bytearray(stride)
    out = bytearray(w * h * 3)
    out_pos = 0
    raw_pos = 0
    for _ in range(h):
        ftype = raw[raw_pos]
        raw_pos += 1
        row = bytearray(raw[raw_pos:raw_pos + stride])
        raw_pos += stride
        if ftype == 1:  # Sub
            for j in range(bpp, stride):
                row[j] = (row[j] + row[j - bpp]) & 0xFF
        elif ftype == 2:  # Up
            for j in range(stride):
                row[j] = (row[j] + prev[j]) & 0xFF
        elif ftype == 3:  # Average
            for j in range(stride):
                left = row[j - bpp] if j >= bpp else 0
                row[j] = (row[j] + ((left + prev[j]) >> 1)) & 0xFF
        elif ftype == 4:  # Paeth
            for j in range(stride):
                a = row[j - bpp] if j >= bpp else 0
                b = prev[j]
                c = prev[j - bpp] if j >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                row[j] = (row[j] + pr) & 0xFF
        elif ftype != 0:
            return None
        prev = row
        if color_type == 2:  # RGB (with optional 6-byte tRNS key)
            if trns_rgb is not None:
                tr_r, tr_g, tr_b = trns_rgb
                for x in range(w):
                    k = x * 3
                    r, g, b = row[k], row[k + 1], row[k + 2]
                    if r == tr_r and g == tr_g and b == tr_b:
                        out[out_pos] = bg_r
                        out[out_pos + 1] = bg_g
                        out[out_pos + 2] = bg_b
                    else:
                        out[out_pos] = r
                        out[out_pos + 1] = g
                        out[out_pos + 2] = b
                    out_pos += 3
            else:
                out[out_pos:out_pos + stride] = row
                out_pos += stride
        elif color_type == 6:  # RGBA (composite over bg)
            for x in range(w):
                k = x * 4
                alpha = row[k + 3]
                if alpha == 255:
                    out[out_pos] = row[k]
                    out[out_pos + 1] = row[k + 1]
                    out[out_pos + 2] = row[k + 2]
                elif alpha == 0:
                    out[out_pos] = bg_r
                    out[out_pos + 1] = bg_g
                    out[out_pos + 2] = bg_b
                else:
                    inv = 255 - alpha
                    out[out_pos] = (row[k] * alpha + bg_r * inv + 127) // 255
                    out[out_pos + 1] = (row[k + 1] * alpha + bg_g * inv + 127) // 255
                    out[out_pos + 2] = (row[k + 2] * alpha + bg_b * inv + 127) // 255
                out_pos += 3
        elif color_type == 0:  # Grayscale (with optional 2-byte tRNS key)
            for x in range(w):
                v = row[x]
                if trns_gray is not None and v == trns_gray:
                    out[out_pos] = bg_r
                    out[out_pos + 1] = bg_g
                    out[out_pos + 2] = bg_b
                else:
                    out[out_pos] = v
                    out[out_pos + 1] = v
                    out[out_pos + 2] = v
                out_pos += 3
        elif color_type == 4:  # Grayscale + Alpha (composite over bg)
            for x in range(w):
                v, alpha = row[x * 2], row[x * 2 + 1]
                if alpha == 255:
                    out[out_pos] = v
                    out[out_pos + 1] = v
                    out[out_pos + 2] = v
                elif alpha == 0:
                    out[out_pos] = bg_r
                    out[out_pos + 1] = bg_g
                    out[out_pos + 2] = bg_b
                else:
                    inv = 255 - alpha
                    out[out_pos] = (v * alpha + bg_r * inv + 127) // 255
                    out[out_pos + 1] = (v * alpha + bg_g * inv + 127) // 255
                    out[out_pos + 2] = (v * alpha + bg_b * inv + 127) // 255
                out_pos += 3
        elif color_type == 3:  # Palette (with optional tRNS alpha)
            pal_len = len(palette)
            for x in range(w):
                pidx = row[x]
                idx = pidx * 3
                if idx + 2 >= pal_len:
                    return None
                r, g, b = palette[idx], palette[idx + 1], palette[idx + 2]
                alpha = trns[pidx] if pidx < len(trns) else 255
                if alpha == 255:
                    out[out_pos] = r
                    out[out_pos + 1] = g
                    out[out_pos + 2] = b
                elif alpha == 0:
                    out[out_pos] = bg_r
                    out[out_pos + 1] = bg_g
                    out[out_pos + 2] = bg_b
                else:
                    inv = 255 - alpha
                    out[out_pos] = (r * alpha + bg_r * inv + 127) // 255
                    out[out_pos + 1] = (g * alpha + bg_g * inv + 127) // 255
                    out[out_pos + 2] = (b * alpha + bg_b * inv + 127) // 255
                out_pos += 3
    return w, h, bytes(out)


def _decode_image_rgb(
    path: Path,
    bg: tuple[int, int, int] = (255, 255, 255),
    require_png: bool = False,
) -> tuple[int, int, bytes] | None:
    data = path.read_bytes()
    is_png = require_png or path.suffix.lower() == ".png"
    if is_png:
        if not data.startswith(b"\x89PNG\r\n\x1a\n") or not _validate_png_chunks(data):
            return None
    elif data.startswith(b"\x89PNG\r\n\x1a\n") and not _validate_png_chunks(data):
        return None
    res = _decode_png_pure(data, bg=bg)
    if res is not None:
        return res
    try:
        id_r = subprocess.run(["identify", "-format", "%m %w %h\n", str(path)], capture_output=True, text=True, timeout=30)
        if id_r.returncode != 0:
            return None
        parts = id_r.stdout.strip().splitlines()[0].split()
        if len(parts) != 3:
            return None
        fmt, w, h = parts[0].upper(), int(parts[1]), int(parts[2])
        if is_png and not fmt.startswith("PNG"):
            return None
        bg_s = f"rgb({bg[0]},{bg[1]},{bg[2]})"
        cv_r = subprocess.run(
            ["convert", str(path), "-background", bg_s, "-alpha", "remove", "-depth", "8", "rgb:-"],
            capture_output=True, timeout=30,
        )
        if cv_r.returncode != 0 or len(cv_r.stdout) != w * h * 3:
            return None
        return w, h, cv_r.stdout
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


def _dilate_mask_np(mask, radius: int):
    """Morphological binary dilation with a circular structuring element of `radius` px in pure numpy."""
    import numpy as np

    if radius <= 0 or not mask.any():
        return mask.copy()
    h, w = mask.shape
    padded = np.pad(mask, radius, mode="constant", constant_values=False)
    out = np.zeros_like(mask, dtype=bool)
    r2 = radius * radius
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            if dy * dy + dx * dx <= r2:
                out |= padded[radius + dy : radius + dy + h, radius + dx : radius + dx + w]
    return out


def _max_window_mean_np(mask, win: int) -> float:
    """Maximum fraction of True pixels inside any `win x win` axis-aligned window (O(H*W) via integral image)."""
    import numpy as np

    h, w = mask.shape
    win = min(win, h, w)
    if win <= 0 or not mask.any():
        return 0.0
    cs = np.zeros((h + 1, w + 1), dtype=np.int32)
    cs[1:, 1:] = np.cumsum(np.cumsum(mask.astype(np.int32), axis=0), axis=1)
    box_sums = cs[win:, win:] - cs[:-win, win:] - cs[win:, :-win] + cs[:-win, :-win]
    return float(box_sums.max()) / float(win * win)


def _dilate_bitrows(rows: list[int], w: int, radius: int) -> list[int]:
    """Pure-stdlib morphological binary dilation with a circular structuring element of `radius` px."""
    h = len(rows)
    if radius <= 0 or not any(rows):
        return list(rows)
    full_mask = (1 << w) - 1
    r2 = radius * radius
    dy_dx = [(dy, math.isqrt(r2 - dy * dy)) for dy in range(-radius, radius + 1)]
    needed_dx = sorted({dx for _, dx in dy_dx})
    h_dil: dict[int, list[int]] = {0: list(rows)}
    cur = list(rows)
    for k in range(1, max(needed_dx) + 1):
        cur = [v | ((v << 1) & full_mask) | (v >> 1) for v in cur]
        if k in needed_dx:
            h_dil[k] = cur
    out = [0] * h
    for dy, dx in dy_dx:
        src = h_dil[dx]
        y_start = max(0, -dy)
        y_end = min(h, h - dy)
        for y in range(y_start, y_end):
            out[y] |= src[y + dy]
    return out


def _max_window_mean_bitrows(xor_rows: list[int], w: int, win: int) -> float:
    """Pure-stdlib maximum fraction of True bits in any `win x win` axis-aligned window."""
    h = len(xor_rows)
    win = min(win, h, w)
    if win <= 0 or not any(xor_rows):
        return 0.0
    active_cols: list[list[int]] = []
    for v in xor_rows:
        pts: list[int] = []
        while v:
            lsb = v & -v
            pts.append(lsb.bit_length() - 1)
            v ^= lsb
        active_cols.append(pts)
    col_counts = [0] * w
    best = 0
    win2 = win * win
    for y in range(h):
        for x in active_cols[y]:
            col_counts[x] += 1
        if y >= win:
            for x in active_cols[y - win]:
                col_counts[x] -= 1
        if y >= win - 1:
            s = sum(col_counts[:win])
            if s > best:
                best = s
            for x in range(win, w):
                s += col_counts[x] - col_counts[x - win]
                if s > best:
                    best = s
            if best == win2:
                return 1.0
    return best / float(win2)


def imgcheck_files(path_sub: Path, path_ref: Path) -> tuple[int, str]:
    """Compare two exported PNGs by dimensions, non-blank dilated silhouette IoU, local feature parity,
    foreground density ratio, bbox shift, and coarse 16x16 color parity."""
    def bg_color(rgb: bytes, w: int, h: int) -> tuple[int, int, int]:
        corners = [
            rgb[0:3],
            rgb[(w - 1) * 3:w * 3],
            rgb[(h - 1) * w * 3:((h - 1) * w + 1) * 3],
            rgb[(w * h - 1) * 3:w * h * 3],
        ]
        return tuple(sorted(c[ch] for c in corners)[1] for ch in range(3))  # type: ignore[return-value]

    require_png = path_sub.suffix.lower() == ".png" or path_ref.suffix.lower() == ".png"
    dec_b = _decode_image_rgb(path_ref, require_png=require_png)
    if dec_b is None:
        return 1, "DIFF: imgcheck failed — unreadable image (sub=False, ref=False)\n"
    wb, hb, rgbb = dec_b
    bgb = bg_color(rgbb, wb, hb)
    dec_a = _decode_image_rgb(path_sub, bg=bgb, require_png=require_png)
    if dec_a is None:
        return 1, "DIFF: imgcheck failed — unreadable image (sub=False, ref=True)\n"
    wa, ha, rgba = dec_a
    if (wa, ha) != (wb, hb):
        return 1, f"DIFF: imgcheck dimension mismatch (sub={wa}x{ha} vs ref={wb}x{hb})\n"

    bga = bg_color(rgba, wa, ha)
    dil_r = max(1, min(6, round(min(wa, ha) / 100)))
    win = min(wa, ha, max(5, min(24, round(min(wa, ha) / 25))))
    grid_n = 16
    total = wa * ha

    try:
        import numpy as np
    except ImportError:
        np = None

    if np is not None:
        arr_a = np.frombuffer(rgba, dtype=np.uint8).reshape(ha, wa, 3)
        arr_b = np.frombuffer(rgbb, dtype=np.uint8).reshape(hb, wb, 3)
        bg_arr_a = np.array(bga, dtype=np.int16).reshape(1, 1, 3)
        bg_arr_b = np.array(bgb, dtype=np.int16).reshape(1, 1, 3)

        mask_a = np.any(np.abs(arr_a.astype(np.int16) - bg_arr_a) > 12, axis=2)
        mask_b = np.any(np.abs(arr_b.astype(np.int16) - bg_arr_b) > 12, axis=2)

        fg_a = int(mask_a.sum())
        fg_b = int(mask_b.sum())
        raw_union = int((mask_a | mask_b).sum())
        raw_iou = (int((mask_a & mask_b).sum()) / raw_union) if raw_union else 1.0

        dil_a = _dilate_mask_np(mask_a, dil_r)
        dil_b = _dilate_mask_np(mask_b, dil_r)
        dil_union = int((dil_a | dil_b).sum())
        dil_iou = (int((dil_a & dil_b).sum()) / dil_union) if dil_union else 1.0
        max_local_diff = _max_window_mean_np(dil_a ^ dil_b, win)

        if fg_a:
            ysa, xsa = np.nonzero(mask_a)
            bba = [int(xsa.min()), int(ysa.min()), int(xsa.max()), int(ysa.max())]
        else:
            bba = [wa, ha, -1, -1]
        if fg_b:
            ysb, xsb = np.nonzero(mask_b)
            bbb = [int(xsb.min()), int(ysb.min()), int(xsb.max()), int(ysb.max())]
        else:
            bbb = [wb, hb, -1, -1]

        gy = (np.arange(ha, dtype=np.int32) * grid_n) // ha
        gx = (np.arange(wa, dtype=np.int32) * grid_n) // wa
        cell_idx = (gy[:, None] * grid_n + gx[None, :]).ravel()
        counts = np.bincount(cell_idx, minlength=grid_n * grid_n)
        valid_cells = counts > 0
        flat_a = arr_a.reshape(-1, 3).astype(np.float64)
        flat_b = arr_b.reshape(-1, 3).astype(np.float64)
        mae_sum = 0.0
        mae_cnt = 0
        if valid_cells.any():
            c_valid = counts[valid_cells].astype(np.float64)
            for ch in range(3):
                mean_a = np.bincount(cell_idx, weights=flat_a[:, ch], minlength=grid_n * grid_n)[valid_cells] / c_valid
                mean_b = np.bincount(cell_idx, weights=flat_b[:, ch], minlength=grid_n * grid_n)[valid_cells] / c_valid
                mae_sum += float(np.abs(mean_a - mean_b).sum())
                mae_cnt += int(valid_cells.sum())
        coarse_mae = (mae_sum / mae_cnt) if mae_cnt else 0.0

        # Foreground-only 16x16 cell RGB MAE (weighted by min foreground pixel count per shared cell)
        fg_mask_flat_a = mask_a.ravel()
        fg_mask_flat_b = mask_b.ravel()
        fg_cnt_a = np.bincount(cell_idx[fg_mask_flat_a], minlength=grid_n * grid_n)
        fg_cnt_b = np.bincount(cell_idx[fg_mask_flat_b], minlength=grid_n * grid_n)
        shared_fg = (fg_cnt_a > 0) & (fg_cnt_b > 0)
        if shared_fg.any():
            w_fg = np.minimum(fg_cnt_a[shared_fg], fg_cnt_b[shared_fg]).astype(np.float64)
            ca_f = fg_cnt_a[shared_fg].astype(np.float64)
            cb_f = fg_cnt_b[shared_fg].astype(np.float64)
            fg_mae_num = 0.0
            for ch in range(3):
                ma_fg = np.bincount(
                    cell_idx[fg_mask_flat_a], weights=flat_a[fg_mask_flat_a, ch], minlength=grid_n * grid_n
                )[shared_fg] / ca_f
                mb_fg = np.bincount(
                    cell_idx[fg_mask_flat_b], weights=flat_b[fg_mask_flat_b, ch], minlength=grid_n * grid_n
                )[shared_fg] / cb_f
                fg_mae_num += float((w_fg * np.abs(ma_fg - mb_fg)).sum())
            fg_rgb_mae = fg_mae_num / (3.0 * float(w_fg.sum()))
        elif fg_a == 0 and fg_b == 0:
            fg_rgb_mae = 0.0
        elif fg_a == 0 or fg_b == 0:
            fg_rgb_mae = 255.0
        else:
            tot_a = flat_a[fg_mask_flat_a].mean(axis=0)
            tot_b = flat_b[fg_mask_flat_b].mean(axis=0)
            fg_rgb_mae = float(np.abs(tot_a - tot_b).mean())
    else:
        fg_a = fg_b = raw_inter = raw_union = 0
        bba = [wa, ha, -1, -1]
        bbb = [wb, hb, -1, -1]
        cell_a = [[0, 0, 0, 0] for _ in range(grid_n * grid_n)]
        cell_b = [[0, 0, 0, 0] for _ in range(grid_n * grid_n)]
        fg_cell_a = [[0, 0, 0, 0] for _ in range(grid_n * grid_n)]
        fg_cell_b = [[0, 0, 0, 0] for _ in range(grid_n * grid_n)]
        fg_tot_a = [0, 0, 0]
        fg_tot_b = [0, 0, 0]
        rows_a: list[int] = [0] * ha
        rows_b: list[int] = [0] * hb
        bga0, bga1, bga2 = bga
        bgb0, bgb1, bgb2 = bgb
        idx = 0
        for y in range(ha):
            gy_off = ((y * grid_n) // ha) * grid_n
            row_a_bits = 0
            row_b_bits = 0
            for x in range(wa):
                ra, ga, ba = rgba[idx], rgba[idx + 1], rgba[idx + 2]
                rb, gb, bb = rgbb[idx], rgbb[idx + 1], rgbb[idx + 2]
                idx += 3
                ci = gy_off + (x * grid_n) // wa
                is_a = abs(ra - bga0) > 12 or abs(ga - bga1) > 12 or abs(ba - bga2) > 12
                is_b = abs(rb - bgb0) > 12 or abs(gb - bgb1) > 12 or abs(bb - bgb2) > 12
                if is_a:
                    fg_a += 1
                    row_a_bits |= 1 << x
                    if x < bba[0]:
                        bba[0] = x
                    if y < bba[1]:
                        bba[1] = y
                    if x > bba[2]:
                        bba[2] = x
                    if y > bba[3]:
                        bba[3] = y
                    fca = fg_cell_a[ci]
                    fca[0] += ra
                    fca[1] += ga
                    fca[2] += ba
                    fca[3] += 1
                    fg_tot_a[0] += ra
                    fg_tot_a[1] += ga
                    fg_tot_a[2] += ba
                if is_b:
                    fg_b += 1
                    row_b_bits |= 1 << x
                    if x < bbb[0]:
                        bbb[0] = x
                    if y < bbb[1]:
                        bbb[1] = y
                    if x > bbb[2]:
                        bbb[2] = x
                    if y > bbb[3]:
                        bbb[3] = y
                    fcb = fg_cell_b[ci]
                    fcb[0] += rb
                    fcb[1] += gb
                    fcb[2] += bb
                    fcb[3] += 1
                    fg_tot_b[0] += rb
                    fg_tot_b[1] += gb
                    fg_tot_b[2] += bb
                if is_a and is_b:
                    raw_inter += 1
                if is_a or is_b:
                    raw_union += 1
                ca = cell_a[ci]
                ca[0] += ra
                ca[1] += ga
                ca[2] += ba
                ca[3] += 1
                cb = cell_b[ci]
                cb[0] += rb
                cb[1] += gb
                cb[2] += bb
                cb[3] += 1
            rows_a[y] = row_a_bits
            rows_b[y] = row_b_bits

        raw_iou = (raw_inter / raw_union) if raw_union else 1.0
        dil_rows_a = _dilate_bitrows(rows_a, wa, dil_r)
        dil_rows_b = _dilate_bitrows(rows_b, wb, dil_r)
        dil_inter = sum((a & b).bit_count() for a, b in zip(dil_rows_a, dil_rows_b))
        dil_union = sum((a | b).bit_count() for a, b in zip(dil_rows_a, dil_rows_b))
        dil_iou = (dil_inter / dil_union) if dil_union else 1.0
        max_local_diff = _max_window_mean_bitrows([a ^ b for a, b in zip(dil_rows_a, dil_rows_b)], wa, win)

        mae_sum = 0.0
        mae_cnt = 0
        for ca, cb in zip(cell_a, cell_b):
            if ca[3] and cb[3]:
                for ch in range(3):
                    mae_sum += abs(ca[ch] / ca[3] - cb[ch] / cb[3])
                mae_cnt += 3
        coarse_mae = (mae_sum / mae_cnt) if mae_cnt else 0.0

        fg_w_sum = sum(
            float(min(fca[3], fcb[3]))
            for fca, fcb in zip(fg_cell_a, fg_cell_b)
            if fca[3] and fcb[3]
        )
        if fg_w_sum > 0.0:
            fg_mae_num = 0.0
            for ch in range(3):
                fg_mae_num += sum(
                    float(min(fca[3], fcb[3])) * abs(fca[ch] / fca[3] - fcb[ch] / fcb[3])
                    for fca, fcb in zip(fg_cell_a, fg_cell_b)
                    if fca[3] and fcb[3]
                )
            fg_rgb_mae = fg_mae_num / (3.0 * fg_w_sum)
        elif fg_a == 0 and fg_b == 0:
            fg_rgb_mae = 0.0
        elif fg_a == 0 or fg_b == 0:
            fg_rgb_mae = 255.0
        else:
            fg_rgb_mae = sum(abs(fg_tot_a[ch] / fg_a - fg_tot_b[ch] / fg_b) for ch in range(3)) / 3.0

    fg_frac_a = fg_a / total
    fg_frac_b = fg_b / total
    if fg_a and fg_b:
        max_shift = max(
            abs(bba[0] - bbb[0]) / wa,
            abs(bba[2] - bbb[2]) / wa,
            abs(bba[1] - bbb[1]) / ha,
            abs(bba[3] - bbb[3]) / ha,
        )
    else:
        max_shift = 0.0 if (fg_a == 0 and fg_b == 0) else 1.0

    fg_ratio = (fg_frac_a / fg_frac_b) if fg_frac_b > 0 else (1.0 if fg_frac_a == 0 else math.inf)

    reasons = []
    if fg_frac_b >= 0.01 and fg_frac_a < 0.005:
        reasons.append(f"submission image appears blank (fg_frac={fg_frac_a:.4f})")
    elif fg_frac_b >= 0.01 and (fg_ratio < 0.4 or fg_ratio > 2.5):
        reasons.append(f"fg_frac_ratio={fg_ratio:.3f} outside [0.4, 2.5]")
    if dil_iou < 0.88:
        reasons.append(f"silhouette_iou={dil_iou:.4f} < 0.88")
    if max_local_diff > 0.50:
        reasons.append(f"max_local_diff={max_local_diff:.3f} > 0.50")
    if max_shift > 0.04:
        reasons.append(f"max_bbox_shift={max_shift:.4f} > 0.04")
    if coarse_mae > 18.0:
        reasons.append(f"coarse_rgb_mae={coarse_mae:.2f} > 18.0")
    if fg_rgb_mae > 28.0:
        reasons.append(f"fg_rgb_mae={fg_rgb_mae:.2f} > 28.0")

    metrics = (
        f"size={wa}x{ha}, fg_frac_sub={fg_frac_a:.4f}, fg_frac_ref={fg_frac_b:.4f}, "
        f"fg_ratio={fg_ratio:.3f}, bbox_sub={bba}, bbox_ref={bbb}, "
        f"silhouette_iou={dil_iou:.4f}, raw_iou={raw_iou:.4f}, "
        f"max_local_diff={max_local_diff:.3f}, max_bbox_shift={max_shift:.4f}, "
        f"coarse_rgb_mae={coarse_mae:.2f}, fg_rgb_mae={fg_rgb_mae:.2f}"
    )
    if reasons:
        return 1, f"DIFF: imgcheck failed ({'; '.join(reasons)}; {metrics})\n"
    return 0, f"OK: imgcheck passed ({metrics})\n"


def _line_template_and_nums(line: bytes, num_rx: re.Pattern[bytes]) -> tuple[list[bytes], list[bytes]]:
    """Split a line into literal chunks (keeping double-quoted strings intact) and unquoted numeric tokens."""
    chunks: list[bytes] = []
    nums: list[bytes] = []
    pos = 0
    for qm in QUOTE_RX.finditer(line):
        seg = line[pos:qm.start()]
        chunks.extend(num_rx.split(seg))
        nums.extend(num_rx.findall(seg))
        chunks.append(qm.group(0))
        pos = qm.end()
    tail = line[pos:]
    chunks.extend(num_rx.split(tail))
    nums.extend(num_rx.findall(tail))
    return chunks, nums


def _split_opt_line(line: bytes) -> list[bytes]:
    """Split a `.opt` line on `;` outside string literals and comments so volatile-key
    filtering strips only the volatile statement, never sibling statements on the same line."""
    stmts: list[bytes] = []
    start = 0
    in_quote: int | None = None
    escaped = False
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if in_quote is not None:
            if escaped:
                escaped = False
            elif ch == 92:  # '\\'
                escaped = True
            elif ch == in_quote:
                in_quote = None
        else:
            if ch in (34, 39):  # '"' or "'"
                in_quote = ch
            elif ch == 47 and i + 1 < n and line[i + 1] == 47:  # '//'
                break
            elif ch == 47 and i + 1 < n and line[i + 1] == 42:  # '/*'
                end_c = line.find(b"*/", i + 2)
                if end_c < 0:
                    break
                i = end_c + 2
                continue
            elif ch == 59:  # ';'
                seg = line[start:i + 1]
                stmts.append(seg.strip() if start > 0 else seg)
                start = i + 1
        i += 1
    tail = line[start:]
    if tail.strip() or not stmts:
        stmts.append(tail.strip() if start > 0 else tail)
    return stmts


def _exact_int_pair(ta: bytes, tb: bytes) -> bool:
    return bool(WHOLE_RX.fullmatch(ta) and WHOLE_RX.fullmatch(tb) and _norm_int_token(ta) == _norm_int_token(tb))


def _msh_ascii_integers_exact(a: bytes, b: bytes) -> bool:
    """Enforce exact integer syntax and equality on integer-bearing fields of ASCII MSH files."""
    msh_starts = (b"$MeshFormat\n", b"$MeshFormat\r\n", b"$NOD\n", b"$NOD\r\n")
    if not (a.startswith(msh_starts) or b.startswith(msh_starts)):
        return True
    la, lb = a.splitlines(), b.splitlines()
    if len(la) != len(lb):
        return False
    n = len(la)
    i = 0
    ver = 1.0 if a.startswith((b"$NOD\n", b"$NOD\r\n")) else 4.1
    try:
        while i < n:
            sa, sb = la[i].strip(), lb[i].strip()
            if sa != sb:
                if sa.startswith(b"$") or sb.startswith(b"$"):
                    return False
                i += 1
                continue
            if sa == b"$MeshFormat":
                i += 1
                if i < n:
                    ta, tb = la[i].split(), lb[i].split()
                    if len(ta) != len(tb) or len(ta) < 3:
                        return False
                    ver = float(ta[0])
                    if not (_exact_int_pair(ta[1], tb[1]) and _exact_int_pair(ta[2], tb[2])):
                        return False
                i += 1
                continue
            if sa == b"$PhysicalNames":
                i += 1
                if i >= n or not _exact_int_pair(la[i].strip(), lb[i].strip()):
                    return False
                cnt = int(la[i].strip())
                i += 1
                for _ in range(cnt):
                    if i >= n:
                        return False
                    ta, tb = la[i].split(None, 2), lb[i].split(None, 2)
                    if len(ta) < 2 or len(tb) < 2 or not (_exact_int_pair(ta[0], tb[0]) and _exact_int_pair(ta[1], tb[1])):
                        return False
                    i += 1
                continue
            if sa == b"$Entities":
                i += 1
                if i >= n:
                    return False
                ha, hb = la[i].split(), lb[i].split()
                if len(ha) != 4 or len(hb) != 4 or not all(_exact_int_pair(x, y) for x, y in zip(ha, hb)):
                    return False
                counts = [int(v) for v in ha]
                i += 1
                if ver < 4.0:
                    for _ in range(sum(counts)):
                        if i >= n:
                            return False
                        ta, tb = la[i].split(), lb[i].split()
                        if len(ta) != len(tb) or not ta or not all(_exact_int_pair(x, y) for x, y in zip(ta, tb)):
                            return False
                        i += 1
                else:
                    for dim, cnt in enumerate(counts):
                        ncoord = 3 if (dim == 0 and ver >= 4.1) else 6
                        for _ in range(cnt):
                            if i >= n:
                                return False
                            ta, tb = la[i].split(), lb[i].split()
                            if len(ta) != len(tb) or len(ta) < 1 + ncoord + 1:
                                return False
                            if not _exact_int_pair(ta[0], tb[0]):
                                return False
                            for x, y in zip(ta[1 + ncoord:], tb[1 + ncoord:]):
                                if not _exact_int_pair(x, y):
                                    return False
                            i += 1
                continue
            if sa == b"$PartitionedEntities":
                i += 1
                if i >= n or not _exact_int_pair(la[i].strip(), lb[i].strip()):
                    return False
                i += 1
                if i >= n or not _exact_int_pair(la[i].strip(), lb[i].strip()):
                    return False
                nghost = int(la[i].strip())
                i += 1
                for _ in range(max(0, nghost)):
                    if i >= n:
                        return False
                    ta, tb = la[i].split(), lb[i].split()
                    if len(ta) != len(tb) or not all(_exact_int_pair(x, y) for x, y in zip(ta, tb)):
                        return False
                    i += 1
                if i >= n:
                    return False
                ha, hb = la[i].split(), lb[i].split()
                if len(ha) != 4 or len(hb) != 4 or not all(_exact_int_pair(x, y) for x, y in zip(ha, hb)):
                    return False
                counts = [int(v) for v in ha]
                i += 1
                for dim, cnt in enumerate(counts):
                    ncoord = 3 if (dim == 0 and ver >= 4.1) else 6
                    for _ in range(cnt):
                        if i >= n:
                            return False
                        ta, tb = la[i].split(), lb[i].split()
                        if len(ta) != len(tb) or len(ta) < 4:
                            return False
                        if not all(_exact_int_pair(x, y) for x, y in zip(ta[:4], tb[:4])):
                            return False
                        npart = int(ta[3])
                        p_end = 4 + npart
                        if len(ta) < p_end or not all(_exact_int_pair(x, y) for x, y in zip(ta[4:p_end], tb[4:p_end])):
                            return False
                        if len(ta) > p_end + ncoord:
                            for x, y in zip(ta[p_end + ncoord:], tb[p_end + ncoord:]):
                                if not _exact_int_pair(x, y):
                                    return False
                        i += 1
                continue
            if sa in (b"$Nodes", b"$NOD", b"$ParametricNodes"):
                i += 1
                if i >= n:
                    return False
                ha, hb = la[i].split(), lb[i].split()
                if len(ha) != len(hb) or not ha or not all(_exact_int_pair(x, y) for x, y in zip(ha, hb)):
                    return False
                if sa == b"$Nodes" and ver >= 4.0:
                    nb_blocks = int(ha[0])
                    i += 1
                    for _ in range(nb_blocks):
                        if i >= n:
                            return False
                        ba, bb = la[i].split(), lb[i].split()
                        if len(ba) != len(bb) or len(ba) < 4 or not all(_exact_int_pair(x, y) for x, y in zip(ba, bb)):
                            return False
                        nn = int(ba[3])
                        i += 1
                        if ver >= 4.1:
                            for _ in range(nn):
                                if i >= n or not _exact_int_pair(la[i].strip(), lb[i].strip()):
                                    return False
                                i += 1
                            i += nn
                        else:
                            for _ in range(nn):
                                if i >= n:
                                    return False
                                ta, tb = la[i].split(), lb[i].split()
                                if not ta or not tb or not _exact_int_pair(ta[0], tb[0]):
                                    return False
                                i += 1
                else:
                    nn = int(ha[0])
                    i += 1
                    for _ in range(nn):
                        if i >= n:
                            return False
                        ta, tb = la[i].split(), lb[i].split()
                        if len(ta) != len(tb) or not ta or not _exact_int_pair(ta[0], tb[0]):
                            return False
                        if sa == b"$ParametricNodes" and len(ta) >= 6:
                            if not (_exact_int_pair(ta[4], tb[4]) and _exact_int_pair(ta[5], tb[5])):
                                return False
                        elif sa == b"$Nodes" and 3.0 <= ver < 4.0:
                            if len(ta) >= 5 and not _exact_int_pair(ta[4], tb[4]):
                                return False
                            if len(ta) >= 6 and not _exact_int_pair(ta[5], tb[5]):
                                return False
                        i += 1
                continue
            if sa in (b"$Elements", b"$GhostElements", b"$ELM"):
                end_tok = b"$ENDELM" if sa == b"$ELM" else (b"$End" + sa[1:])
                i += 1
                while i < n and la[i].strip() != end_tok:
                    ta, tb = la[i].split(), lb[i].split()
                    if len(ta) != len(tb) or not all(_exact_int_pair(x, y) for x, y in zip(ta, tb)):
                        return False
                    i += 1
                continue
            if sa == b"$Periodic":
                i += 1
                while i < n and la[i].strip() != b"$EndPeriodic":
                    ta, tb = la[i].split(), lb[i].split()
                    if ta and tb and ta[0] == b"Affine" and tb[0] == b"Affine":
                        i += 1
                        continue
                    if len(ta) == 17 and len(tb) == 17 and ta[0] == b"16" and tb[0] == b"16":
                        i += 1
                        continue
                    if len(ta) != len(tb) or not all(_exact_int_pair(x, y) for x, y in zip(ta, tb)):
                        return False
                    i += 1
                continue
            if sa in (b"$NodeData", b"$ElementData", b"$ElementNodeData"):
                end_tok = b"$End" + sa[1:]
                id_cols = 2 if sa == b"$ElementNodeData" else 1
                i += 1
                if i >= n or not _exact_int_pair(la[i].strip(), lb[i].strip()):
                    return False
                n_str = int(la[i].strip())
                i += 1 + max(0, n_str)
                if i >= n or not _exact_int_pair(la[i].strip(), lb[i].strip()):
                    return False
                n_real = int(la[i].strip())
                i += 1 + max(0, n_real)
                if i >= n or not _exact_int_pair(la[i].strip(), lb[i].strip()):
                    return False
                n_int = int(la[i].strip())
                i += 1
                for _ in range(max(0, n_int)):
                    if i >= n or not _exact_int_pair(la[i].strip(), lb[i].strip()):
                        return False
                    i += 1
                while i < n and la[i].strip() != end_tok:
                    ta, tb = la[i].split(), lb[i].split()
                    if len(ta) != len(tb) or len(ta) < id_cols:
                        return False
                    if not all(_exact_int_pair(ta[k], tb[k]) for k in range(id_cols)):
                        return False
                    i += 1
                continue
            i += 1
    except (ValueError, IndexError):
        return False
    return True


def _inp_integers_exact(a: bytes, b: bytes) -> bool:
    """Enforce exact integer syntax and equality on node IDs, elements, and *NSET/*ELSET IDs in .inp files."""
    la, lb = a.splitlines(), b.splitlines()
    if len(la) != len(lb):
        return False
    sec = b""
    for ra, rb in zip(la, lb):
        sa, sb = ra.strip(), rb.strip()
        if not sa or sa.startswith(b"**"):
            continue
        if sa.startswith(b"*"):
            sec = sa.upper()
            continue
        pa = [p.strip() for p in sa.split(b",") if p.strip()]
        pb = [p.strip() for p in sb.split(b",") if p.strip()]
        if len(pa) != len(pb):
            return False
        if sec.startswith(b"*NODE") and pa:
            if not _exact_int_pair(pa[0], pb[0]):
                return False
        elif sec.startswith(b"*ELEMENT"):
            if not all(_exact_int_pair(x, y) for x, y in zip(pa, pb)):
                return False
        elif sec.startswith((b"*NSET", b"*ELSET")):
            for x, y in zip(pa, pb):
                if NUM_RX_STD.fullmatch(x) or NUM_RX_STD.fullmatch(y):
                    if not _exact_int_pair(x, y):
                        return False
    return True


def _unv_integers_exact(a: bytes, b: bytes) -> bool:
    """Enforce exact integer syntax and equality on dataset 2411 headers and 2412 elements in .unv files."""
    la, lb = a.splitlines(), b.splitlines()
    if len(la) != len(lb):
        return False
    n = len(la)
    i = 0
    while i < n:
        if la[i].strip() == b"-1" and i + 1 < n:
            ds = la[i + 1].strip()
            i += 2
            if ds == b"2411":
                while i < n and la[i].strip() != b"-1":
                    ta, tb = la[i].split(), lb[i].split()
                    if len(ta) != len(tb) or not all(_exact_int_pair(x, y) for x, y in zip(ta, tb)):
                        return False
                    i += 2
            elif ds == b"2412":
                while i < n and la[i].strip() != b"-1":
                    ta, tb = la[i].split(), lb[i].split()
                    if len(ta) != len(tb) or not all(_exact_int_pair(x, y) for x, y in zip(ta, tb)):
                        return False
                    i += 1
            else:
                while i < n and la[i].strip() != b"-1":
                    i += 1
        i += 1
    return True


def _vtk_ascii_integers_exact(a: bytes, b: bytes) -> bool:
    """Enforce exact integer syntax and equality on ASCII VTK headers, connectivity, and cell-type sections."""
    if not (a.startswith(b"# vtk DataFile") and b.startswith(b"# vtk DataFile")):
        return True
    la, lb = a.splitlines(), b.splitlines()
    if len(la) != len(lb) or len(la) < 4:
        return False
    if la[2].strip().upper() != b"ASCII" or lb[2].strip().upper() != b"ASCII":
        return True
    n = len(la)
    i = 3
    try:
        while i < n:
            ta, tb = la[i].split(), lb[i].split()
            if not ta:
                i += 1
                continue
            kw = ta[0].upper()
            if kw in (b"POINTS", b"POINT_DATA", b"CELL_DATA") and len(ta) >= 2:
                if len(ta) != len(tb) or not _exact_int_pair(ta[1], tb[1]):
                    return False
                i += 1
                continue
            if kw == b"DIMENSIONS" and len(ta) >= 2:
                if len(ta) != len(tb) or not all(_exact_int_pair(x, y) for x, y in zip(ta[1:], tb[1:])):
                    return False
                i += 1
                continue
            if kw in (b"CELLS", b"VERTICES", b"LINES", b"POLYGONS", b"TRIANGLE_STRIPS") and len(ta) >= 3:
                if len(ta) != len(tb) or not (_exact_int_pair(ta[1], tb[1]) and _exact_int_pair(ta[2], tb[2])):
                    return False
                need = int(ta[2])
                i += 1
                seen = 0
                while i < n and seen < need:
                    ra, rb = la[i].split(), lb[i].split()
                    if len(ra) != len(rb):
                        return False
                    if not ra:
                        i += 1
                        continue
                    if not all(_exact_int_pair(x, y) for x, y in zip(ra, rb)):
                        return False
                    seen += len(ra)
                    i += 1
                continue
            if kw == b"CELL_TYPES" and len(ta) >= 2:
                if len(ta) != len(tb) or not _exact_int_pair(ta[1], tb[1]):
                    return False
                need = int(ta[1])
                i += 1
                seen = 0
                while i < n and seen < need:
                    ra, rb = la[i].split(), lb[i].split()
                    if len(ra) != len(rb):
                        return False
                    if not ra:
                        i += 1
                        continue
                    if not all(_exact_int_pair(x, y) for x, y in zip(ra, rb)):
                        return False
                    seen += len(ra)
                    i += 1
                continue
            i += 1
    except (ValueError, IndexError):
        return False
    return True


def _mesh_integer_fields_exact(path_sub: Path, path_ref: Path, a: bytes, b: bytes) -> bool:
    exts = {path_sub.suffix.lower(), path_ref.suffix.lower()}
    msh_starts = (b"$MeshFormat\n", b"$MeshFormat\r\n", b"$NOD\n", b"$NOD\r\n")
    if ".msh" in exts or a.startswith(msh_starts) or b.startswith(msh_starts):
        return _msh_ascii_integers_exact(a, b)
    if ".inp" in exts:
        return _inp_integers_exact(a, b)
    if ".unv" in exts:
        return _unv_integers_exact(a, b)
    if ".vtk" in exts or a.startswith(b"# vtk DataFile") or b.startswith(b"# vtk DataFile"):
        return _vtk_ascii_integers_exact(a, b)
    return True


def numdiff_files(path_sub: Path, path_ref: Path, opt_mode: bool = False) -> tuple[int, str]:
    """Full-file structural + exact-integer + tolerant-float comparator.
    Returns (exit_code, report_text)."""
    a = path_sub.read_bytes()
    b = path_ref.read_bytes()
    if len(a) > MAX_NUMDIFF_BYTES or len(b) > MAX_NUMDIFF_BYTES:
        return 2, f"ERROR: file exceeds {MAX_NUMDIFF_BYTES} bytes limit for numdiff"
    if a == b:
        nlines = a.count(b"\n")
        return 0, f"OK: exact match ({nlines} lines, {len(a)} bytes)\n"

    is_opt = opt_mode or path_sub.suffix.lower() == ".opt" or path_ref.suffix.lower() == ".opt"
    is_unv = path_sub.suffix.lower() == ".unv" or path_ref.suffix.lower() == ".unv"
    is_pos = path_sub.suffix.lower() == ".pos" or path_ref.suffix.lower() == ".pos"
    num_rx = NUM_RX_UNV if is_unv else NUM_RX_STD
    ma, mb = _mask_bytes(a), _mask_bytes(b)
    lines_a = ma.splitlines()
    lines_b = mb.splitlines()
    if is_opt:
        lines_a = [s for ln in lines_a for s in _split_opt_line(ln) if not _OPT_VOLATILE_LINE.match(s)]
        lines_b = [s for ln in lines_b for s in _split_opt_line(ln) if not _OPT_VOLATILE_LINE.match(s)]
        if lines_a == lines_b:
            return 0, f"OK: exact match after ignoring volatile .opt window/runtime keys ({len(lines_a)} lines compared)\n"

    n_a, n_b = len(lines_a), len(lines_b)
    tol_lines = 0
    tol_tokens = 0
    max_rel = 0.0
    max_abs = 0.0
    bad_lines = 0
    mesh_stat_bad = 0
    samples: list[str] = []

    for idx in range(min(n_a, n_b)):
        la, lb = lines_a[idx], lines_b[idx]
        if la == lb:
            continue
        tpl_a, nums_a = _line_template_and_nums(la, num_rx)
        tpl_b, nums_b = _line_template_and_nums(lb, num_rx)
        if tpl_a != tpl_b or len(nums_a) != len(nums_b):
            bad_lines += 1
            if len(samples) < 5:
                samples.append(
                    f"  line {idx + 1}: structure/text mismatch\n"
                    f"    sub: {la.decode('utf-8', 'replace')[:160]}\n"
                    f"    ref: {lb.decode('utf-8', 'replace')[:160]}"
                )
            continue
        line_ok = True
        line_tok_diffs = 0
        line_reason = ""
        for x, y in zip(nums_a, nums_b):
            if x == y:
                continue
            wx, wy = WHOLE_RX.fullmatch(x), WHOLE_RX.fullmatch(y)
            if wx and wy:
                if _norm_int_token(x) != _norm_int_token(y):
                    line_ok = False
                    line_reason = f"integer mismatch ({x[:40].decode()} vs {y[:40].decode()})"
                    break
                continue
            if len(x) > MAX_NUM_TOKEN_LEN or len(y) > MAX_NUM_TOKEN_LEN:
                line_ok = False
                line_reason = "numeric token exceeds length limit"
                break
            try:
                if is_unv:
                    fx = float(x.replace(b"D", b"e").replace(b"d", b"e"))
                    fy = float(y.replace(b"D", b"e").replace(b"d", b"e"))
                else:
                    fx = float(x)
                    fy = float(y)
            except ValueError:
                line_ok = False
                line_reason = f"unparseable float ({x[:40].decode()} vs {y[:40].decode()})"
                break
            if (wx or wy) and fx == fy and fx != 0.0 and not is_pos:
                line_ok = False
                line_reason = f"integer/float format mismatch ({x[:40].decode()} vs {y[:40].decode()})"
                break
            abs_err = abs(fx - fy)
            scale = max(abs(fx), abs(fy))
            rel_err = abs_err / scale if scale > 0 else abs_err
            if not (math.isfinite(fx) and math.isfinite(fy) and abs_err <= max(ABS_TOL, REL_TOL * scale)):
                line_ok = False
                line_reason = f"float out of tolerance ({x[:40].decode()} vs {y[:40].decode()}, abs={abs_err:.3e}, rel={rel_err:.3e})"
                break
            line_tok_diffs += 1
            max_abs = max(max_abs, abs_err)
            max_rel = max(max_rel, rel_err)
        if line_ok:
            if line_tok_diffs:
                tol_lines += 1
                tol_tokens += line_tok_diffs
        else:
            bad_lines += 1
            if is_opt and _is_same_mesh_stat_opt(la, lb):
                mesh_stat_bad += 1
            if len(samples) < 5:
                samples.append(
                    f"  line {idx + 1}: {line_reason}\n"
                    f"    sub: {la.decode('utf-8', 'replace')[:160]}\n"
                    f"    ref: {lb.decode('utf-8', 'replace')[:160]}"
                )

    if n_a != n_b:
        bad_lines += abs(n_a - n_b)
        extra_lines = lines_a[n_b:] if n_a > n_b else lines_b[n_a:]
        side_lbl = "sub-only" if n_a > n_b else "ref-only"
        for k, eln in enumerate(extra_lines[:3]):
            if len(samples) < 5:
                samples.append(f"  {side_lbl} line {min(n_a, n_b) + k + 1}: {eln.decode('utf-8', 'replace')[:160]}")

    if bad_lines == 0:
        if not _mesh_integer_fields_exact(path_sub, path_ref, ma, mb):
            return 1, (
                f"DIFF: float-for-integer or exact integer field mismatch ({n_a} lines)\n"
                f"  msh_summary sub: {_msh41_summary(a)}\n"
                f"  msh_summary ref: {_msh41_summary(b)}\n"
            )
        sa, sb = _msh41_summary(a), _msh41_summary(b)
        if (sa is not None and not sa["valid"]) or (sb is not None and sb["valid"] and sa is None):
            return 1, (
                f"DIFF: MSH 4.1 structural validation failed ({n_a} lines)\n"
                f"  msh_summary sub: {sa}\n"
                f"  msh_summary ref: {sb}\n"
            )
        if path_sub.suffix.lower() == ".inp" or path_ref.suffix.lower() == ".inp":
            ia, ib = _inp_summary(path_sub), _inp_summary(path_ref)
            if ib["valid"] and not ia["valid"]:
                return 1, (
                    f"DIFF: INP structural validation failed ({n_a} lines)\n"
                    f"  inp_summary sub: {ia}\n"
                    f"  inp_summary ref: {ib}\n"
                )
        elif path_sub.suffix.lower() == ".unv" or path_ref.suffix.lower() == ".unv":
            ua, ub = _unv_summary(path_sub), _unv_summary(path_ref)
            if ub["valid"] and not ua["valid"]:
                return 1, (
                    f"DIFF: UNV structural validation failed ({n_a} lines)\n"
                    f"  unv_summary sub: {ua}\n"
                    f"  unv_summary ref: {ub}\n"
                )
        return 0, (
            f"OK: within numeric tolerance ({n_a} lines; {tol_tokens} float tokens on {tol_lines} lines "
            f"within rel={REL_TOL:g}/abs={ABS_TOL:g}; max_rel_err={max_rel:.3e}, max_abs_err={max_abs:.3e}; "
            f"all structure and integers exact)\n"
        )

    if is_opt and n_a == n_b and bad_lines == mesh_stat_bad:
        out = [
            (
                f"DIFF (mesh-stats-only): {mesh_stat_bad} mesh-stat difference(s), 0 nonvolatile option mismatch(es) "
                f"(exempt only for independent clean-room meshers; {n_a} lines compared)"
            ),
        ]
        out.extend(samples)
        return 1, "\n".join(out) + "\n"

    out = [
        (
            f"DIFF: {bad_lines} mismatched line(s) (sub={n_a} lines, ref={n_b} lines; "
            f"{tol_tokens} float tokens within tolerance)"
        ),
    ]
    out.extend(samples)
    # Include compact structural summary when comparing MSH, INP, or UNV files
    sa, sb = _msh41_summary(a), _msh41_summary(b)
    if sa is not None or sb is not None:
        out.append(f"  msh_summary sub: {sa}")
        out.append(f"  msh_summary ref: {sb}")
        if sa is not None and sb is not None and sb.get("curved_features"):
            ref_feats = sb["curved_features"]
            sub_feats = sa.get("curved_features") or []
            rbb = sb.get("bbox") or [0.0] * 6
            rdiag = max(1e-9, math.dist(rbb[:3], rbb[3:]))
            ctol = max(1e-3, 0.06 * rdiag)
            used: set[int] = set()
            matched = 0
            max_cerr = 0.0
            max_rerr = 0.0
            for rf in ref_feats:
                rcent = rf["centroid"]
                rrad = float(rf["radius"])
                best_idx = -1
                best_d = math.inf
                for idx_s, sf in enumerate(sub_feats):
                    if idx_s in used:
                        continue
                    d_c = math.dist(rcent, sf["centroid"])
                    if d_c <= ctol and d_c < best_d:
                        r_sub = float(sf["radius"])
                        r_tol = max(1e-3, 0.08 * max(rrad, 1e-6))
                        m_err = float(sf["max_mid_radial_err"])
                        if (rrad <= 0.0 or abs(r_sub - rrad) <= r_tol) and m_err <= max(1e-3, 0.05 * max(rrad, 1e-6)):
                            best_d = d_c
                            best_idx = idx_s
                if best_idx >= 0:
                    used.add(best_idx)
                    matched += 1
                    max_cerr = max(max_cerr, best_d)
                    max_rerr = max(max_rerr, float(sub_feats[best_idx]["max_mid_radial_err"]))
            out.append(
                f"  curved_feature_match: matched={matched}/{len(ref_feats)} "
                f"(sub_clusters={len(sub_feats)}, ref_clusters={len(ref_feats)}, "
                f"max_centroid_err={max_cerr:.5f}, max_radial_err={max_rerr:.6f})"
            )
    elif path_sub.suffix.lower() == ".inp" or path_ref.suffix.lower() == ".inp":
        out.append(f"  inp_summary sub: {_inp_summary(path_sub)}")
        out.append(f"  inp_summary ref: {_inp_summary(path_ref)}")
    elif path_sub.suffix.lower() == ".unv" or path_ref.suffix.lower() == ".unv":
        out.append(f"  unv_summary sub: {_unv_summary(path_sub)}")
        out.append(f"  unv_summary ref: {_unv_summary(path_ref)}")
    return 1, "\n".join(out) + "\n"


def _run_builtin_as_unpriv(td: str, worker: str, staged_args: list[str], extra_flags: list[str] | None = None) -> tuple[int, bytes, bytes]:
    """Run a built-in comparator worker on staged files as INSPECT_UID (never parsing submission files as root)."""
    script = os.path.abspath(__file__)
    cmd = [sys.executable, "-I", script, worker, *(extra_flags or []), *staged_args]
    if os.geteuid() == 0:
        cmd = [
            "setpriv", f"--reuid={INSPECT_UID}", f"--regid={INSPECT_UID}", "--clear-groups",
            "env", "-i", "PATH=/usr/bin:/bin", "LC_ALL=C.UTF-8", *cmd,
        ]
    r = subprocess.run(cmd, check=False, cwd=td, capture_output=True, timeout=120)
    return r.returncode, r.stdout, r.stderr


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "__numdiff_worker__":
        opt_mode = "--opt" in argv[1:]
        files = [a for a in argv[1:] if a != "--opt"]
        if len(files) != 2:
            sys.stderr.write("usage: inspect numdiff [--opt] FILE1 FILE2\n")
            return 2
        rc, text = numdiff_files(Path(files[0]), Path(files[1]), opt_mode=opt_mode)
        sys.stdout.write(text)
        return rc
    if argv and argv[0] == "__xcheck_worker__":
        if len(argv) != 3:
            sys.stderr.write("usage: inspect xcheck MSH_FILE OTHER_FILE\n")
            return 2
        rc, text = xcheck_files(Path(argv[1]), Path(argv[2]))
        sys.stdout.write(text)
        return rc
    if argv and argv[0] == "__imgcheck_worker__":
        if len(argv) != 3:
            sys.stderr.write("usage: inspect imgcheck SUB_PNG REF_PNG\n")
            return 2
        rc, text = imgcheck_files(Path(argv[1]), Path(argv[2]))
        sys.stdout.write(text)
        return rc

    if len(argv) < 2 or argv[0] not in TOOLS:
        sys.stderr.write(f"usage: inspect {{{','.join(sorted(TOOLS))}}} [options] FILE...\n")
        return 2

    tool = argv[0]
    raw_args = argv[1:]
    cwd = os.getcwd()

    # Handle `ls` directly when targeting confined directories (/cua/ref, /cua/sub, /cua/models)
    if tool == "ls":
        opts = [a for a in raw_args if a.startswith("-")]
        paths = [a for a in raw_args if not a.startswith("-")]
        long_fmt = any("l" in o[1:] for o in opts)
        show_all = any("a" in o[1:] for o in opts)
        if paths:
            dir_handled = True
            rendered: list[str] = []
            try:
                for p in paths:
                    res = _resolve_confined(p, cwd)
                    if res is None:
                        dir_handled = False
                        break
                    side, parts = res
                    try:
                        entries = _format_ls_dir(side, parts, long_fmt, show_all)
                    except NotADirectoryError:
                        dir_handled = False
                        break
                    if len(paths) > 1:
                        rendered.append(f"{p}:")
                    rendered.extend(entries)
                if dir_handled:
                    if rendered:
                        sys.stdout.write("\n".join(rendered) + "\n")
                    return 0
            except (OSError, ValueError) as e:
                sys.stderr.write(f"{e}\n")
                return 2

    os.makedirs(INSPECT_DIR, exist_ok=True)
    td = tempfile.mkdtemp(prefix="i.", dir=INSPECT_DIR)
    try:
        staged_args: list[str] = []
        opt_mode = False
        for a in raw_args:
            if a.startswith("-"):
                if tool == "numdiff" and a == "--opt":
                    opt_mode = True
                else:
                    staged_args.append(a)
                continue
            try:
                res = _resolve_confined(a, cwd)
            except ValueError as e:
                sys.stderr.write(f"{e}\n")
                return 2
            if res is not None:
                side, parts = res
                try:
                    rel = _copy_file_confined(side, parts, td)
                except (OSError, ValueError) as e:
                    sys.stderr.write(f"inspect: {a}: {e}\n")
                    return 2
                staged_args.append(rel)
            else:
                staged_args.append(a)

        if os.geteuid() == 0:
            subprocess.run(["chown", "-R", f"{INSPECT_UID}:{INSPECT_UID}", td], check=True)

        if tool == "numdiff":
            if len(staged_args) != 2:
                sys.stderr.write("usage: inspect numdiff [--opt] FILE1 FILE2\n")
                return 2
            rc, out, err = _run_builtin_as_unpriv(td, "__numdiff_worker__", staged_args, ["--opt"] if opt_mode else None)
        elif tool == "xcheck":
            if len(staged_args) != 2:
                sys.stderr.write("usage: inspect xcheck MSH_FILE OTHER_FILE\n")
                return 2
            rc, out, err = _run_builtin_as_unpriv(td, "__xcheck_worker__", staged_args)
        elif tool == "imgcheck":
            if len(staged_args) != 2:
                sys.stderr.write("usage: inspect imgcheck SUB_PNG REF_PNG\n")
                return 2
            rc, out, err = _run_builtin_as_unpriv(td, "__imgcheck_worker__", staged_args)
        else:
            cmd = [tool, *staged_args]
            if os.geteuid() == 0:
                cmd = [
                    "setpriv", f"--reuid={INSPECT_UID}", f"--regid={INSPECT_UID}", "--clear-groups",
                    "env", "-i", "PATH=/usr/bin:/bin", "LC_ALL=C.UTF-8", *cmd,
                ]
            try:
                r = subprocess.run(cmd, check=False, cwd=td, capture_output=True, timeout=120)
                rc, out, err = r.returncode, r.stdout, r.stderr
            except subprocess.TimeoutExpired:
                sys.stderr.write("inspect: timed out\n")
                return 124

        if len(out) > MAX_STDOUT:
            half = MAX_STDOUT // 2
            omitted = len(out) - 2 * half
            sys.stdout.buffer.write(out[:half])
            sys.stdout.buffer.write(
                f"\n[inspect: {omitted} middle bytes omitted (cap {MAX_STDOUT} bytes); use tail or numdiff for full-file comparison]\n".encode()
            )
            sys.stdout.buffer.write(out[-half:])
        else:
            sys.stdout.buffer.write(out)
        if len(err) > MAX_STDERR:
            sys.stderr.buffer.write(err[:MAX_STDERR])
            sys.stderr.buffer.write(b"\n[inspect: stderr truncated]\n")
        else:
            sys.stderr.buffer.write(err)
        return rc
    finally:
        shutil.rmtree(td, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
