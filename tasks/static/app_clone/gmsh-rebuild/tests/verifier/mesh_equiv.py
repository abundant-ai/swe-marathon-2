"""Principled geometric, topological, physical, quality, periodic, and partition equivalence
for independently generated unstructured meshes and partitioned meshes (QA-01).

Called ONLY as a fallback after strict exact/numeric comparison (`compare.same_file`) fails
on eligible mesh-generation and partitioning cases (`algo`, `opt`, generated `fmt`, `suite`,
non-transfinite `f_mesh`, meshing `cli`). Fixed-input conversion/read-write cases, deterministic
geometry, structured transfinite grids, and non-mesh outputs always stay strict.
"""
from __future__ import annotations

import math
import re
import struct
from dataclasses import dataclass, field
from pathlib import Path

# Complete Gmsh 4.15.2 MSH fixed-arity element table (GmshDefines.h / MElement::getInfoMSH).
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

_MSH_LINE_TYPES = frozenset({1, 8, 26, 27, 28, 62, 63, 64, 65, 66, 67, 70, 134})
_MSH_TRI_TYPES = frozenset({
    2, 9, 20, 21, 22, 23, 24, 25, 42, 43, 44, 45, 46, 52, 53, 54, 55, 56, 68, 135,
})
_MSH_QUAD_TYPES = frozenset({
    3, 10, 16, 36, 37, 38, 39, 40, 41, 47, 48, 49, 50, 51, 57, 58, 59, 60, 61,
})
_MSH_TET_TYPES = frozenset({
    4, 11, 29, 30, 31, 32, 33, 71, 72, 73, 74, 75, 79, 80, 81, 82, 83, 136, 137,
})
_MSH_HEX_TYPES = frozenset({
    5, 12, 17, 92, 93, 94, 95, 96, 97, 98, 99, 100, 101, 102, 103, 104, 105,
})
_MSH_PRISM_TYPES = frozenset({
    6, 13, 18, 90, 91, 106, 107, 108, 109, 110, 111, 112, 113, 114, 115, 116, 117,
})
_MSH_PYR_TYPES = frozenset({
    7, 14, 19, 118, 119, 120, 121, 122, 123, 124, 125, 126, 127, 128, 129, 130, 131,
})

_MSH_DIM: dict[int, int] = {
    15: 0, 133: 0,
    84: 1, **{t: 1 for t in _MSH_LINE_TYPES},
    85: 2, 86: 2, **{t: 2 for t in _MSH_TRI_TYPES | _MSH_QUAD_TYPES},
    87: 3, 88: 3, 89: 3, 132: 3, 140: 3,
    **{t: 3 for t in _MSH_TET_TYPES | _MSH_HEX_TYPES | _MSH_PRISM_TYPES | _MSH_PYR_TYPES},
}

_MSH_FAMILY: dict[int, str] = {
    15: "point", 133: "point",
    84: "line", **{t: "line" for t in _MSH_LINE_TYPES},
    85: "tri", **{t: "tri" for t in _MSH_TRI_TYPES},
    86: "quad", **{t: "quad" for t in _MSH_QUAD_TYPES},
    87: "tet", **{t: "tet" for t in _MSH_TET_TYPES},
    88: "hex", **{t: "hex" for t in _MSH_HEX_TYPES},
    89: "prism", **{t: "prism" for t in _MSH_PRISM_TYPES},
    132: "pyr", **{t: "pyr" for t in _MSH_PYR_TYPES},
    140: "trihedron",
}

# Polynomial order and completeness (serendipity/incomplete flag) per MSH element type.
_MSH_ORDER: dict[int, int] = {
    15: 0, 133: 0, 84: 0, 85: 0, 86: 0, 87: 0, 88: 0, 89: 0, 132: 0,
    1: 1, 67: 1, 70: 1, 134: 1, 2: 1, 68: 1, 135: 1, 3: 1, 4: 1, 136: 1, 5: 1, 6: 1, 7: 1, 140: 1,
    8: 2, 9: 2, 10: 2, 16: 2, 11: 2, 12: 2, 17: 2, 13: 2, 18: 2, 14: 2, 19: 2, 137: 2,
    26: 3, 20: 3, 21: 3, 36: 3, 39: 3, 29: 3, 32: 3, 92: 3, 99: 3, 90: 3, 111: 3, 118: 3, 125: 3,
    27: 4, 22: 4, 23: 4, 37: 4, 40: 4, 30: 4, 33: 4, 93: 4, 100: 4, 91: 4, 112: 4, 119: 4, 126: 4,
    28: 5, 24: 5, 25: 5, 38: 5, 41: 5, 31: 5, 79: 5, 94: 5, 101: 5, 106: 5, 113: 5, 120: 5, 127: 5,
    62: 6, 42: 6, 52: 6, 47: 6, 57: 6, 71: 6, 80: 6, 95: 6, 102: 6, 107: 6, 114: 6, 121: 6, 128: 6,
    63: 7, 43: 7, 53: 7, 48: 7, 58: 7, 72: 7, 81: 7, 96: 7, 103: 7, 108: 7, 115: 7, 122: 7, 129: 7,
    64: 8, 44: 8, 54: 8, 49: 8, 59: 8, 73: 8, 82: 8, 97: 8, 104: 8, 109: 8, 116: 8, 123: 8, 130: 8,
    65: 9, 45: 9, 55: 9, 50: 9, 60: 9, 74: 9, 83: 9, 98: 9, 105: 9, 110: 9, 117: 9, 124: 9, 131: 9,
    66: 10, 46: 10, 56: 10, 51: 10, 61: 10, 75: 10,
}

_MSH_INCOMPLETE: frozenset[int] = frozenset({
    16, 17, 18, 19,
    20, 22, 24, 32, 33, 39, 40, 41,
    52, 53, 54, 55, 56, 57, 58, 59, 60, 61,
    79, 80, 81, 82, 83,
    99, 100, 101, 102, 103, 104, 105,
    111, 112, 113, 114, 115, 116, 117,
    125, 126, 127, 128, 129, 130, 131,
})

_SECOND_ORDER_EDGES: dict[int, tuple[tuple[int, int, int], ...]] = {
    8: ((0, 1, 2),),
    9: ((0, 1, 3), (1, 2, 4), (2, 0, 5)),
    10: ((0, 1, 4), (1, 2, 5), (2, 3, 6), (3, 0, 7)),
    16: ((0, 1, 4), (1, 2, 5), (2, 3, 6), (3, 0, 7)),
    11: ((0, 1, 4), (1, 2, 5), (2, 0, 6), (3, 0, 7), (2, 3, 8), (3, 1, 9)),
}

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

_SURF_CORNER_COUNT: dict[int, int] = {
    **{t: 3 for t in _MSH_TRI_TYPES},
    **{t: 4 for t in _MSH_QUAD_TYPES},
}

# Solver element-type mappings (Abaqus INP, I-DEAS UNV, Legacy VTK) -> equivalent MSH type
_INP_TO_MSH: dict[str, int] = {
    "T3D2": 1, "B31": 1, "T2D2": 1, "B21": 1,
    "T3D3": 8, "B32": 8,
    "CPS3": 2, "S3": 2, "S3R": 2, "CPE3": 2, "C2D3": 2, "M3D3": 2, "STRI3": 2,
    "CPS6": 9, "S6": 9, "CPE6": 9, "C2D6": 9, "M3D6": 9, "STRI65": 9,
    "CPS4": 3, "S4": 3, "S4R": 3, "CPE4": 3, "CPE4R": 3, "C2D4": 3, "M3D4": 3,
    "M3D9": 10,
    "CPS8": 16, "S8": 16, "S8R": 16, "CPE8": 16, "CPE8R": 16, "C2D8": 16, "M3D8": 16,
    "C3D4": 4, "C3D10": 11,
    "C3D5": 7, "C3D13": 19,
    "C3D6": 6, "C3D15": 18,
    "C3D8": 5, "C3D20": 17, "C3D27": 12,
}

_UNV_TO_MSH: dict[int, int] = {
    11: 1, 21: 1, 22: 8, 24: 8,
    41: 2, 91: 2, 42: 9, 92: 9,
    44: 3, 94: 3, 45: 16, 95: 16,
    111: 4, 118: 11, 112: 6, 113: 18, 115: 5, 116: 17,
}

_VTK_TO_MSH: dict[int, int] = {
    1: 15, 3: 1, 21: 8, 5: 2, 22: 9, 9: 3, 23: 16, 28: 10,
    10: 4, 24: 11, 12: 5, 25: 17, 29: 12, 13: 6, 26: 18, 14: 7, 27: 19,
}

MESH_EQUIV_EXTS = frozenset({".msh", ".inp", ".unv", ".vtk"})


def _tri_area(p0: tuple[float, float, float], p1: tuple[float, float, float], p2: tuple[float, float, float]) -> float:
    ax, ay, az = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
    bx, by, bz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
    cx, cy, cz = ay * bz - az * by, az * bx - ax * bz, ax * by - ay * bx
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
    return (ax * (by * cz - bz * cy) - ay * (bx * cz - bz * cx) + az * (bx * cy - by * cx)) / 6.0


def _tet_vol(
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
    p2: tuple[float, float, float],
    p3: tuple[float, float, float],
) -> float:
    return abs(_tet_signed_vol(p0, p1, p2, p3))


def _tri_quality(p0: tuple[float, float, float], p1: tuple[float, float, float], p2: tuple[float, float, float]) -> float:
    d01 = (p1[0] - p0[0]) ** 2 + (p1[1] - p0[1]) ** 2 + (p1[2] - p0[2]) ** 2
    d12 = (p2[0] - p1[0]) ** 2 + (p2[1] - p1[1]) ** 2 + (p2[2] - p1[2]) ** 2
    d20 = (p0[0] - p2[0]) ** 2 + (p0[1] - p2[1]) ** 2 + (p0[2] - p2[2]) ** 2
    denom = d01 + d12 + d20
    if denom <= 1e-30:
        return 0.0
    return min(1.0, (4.0 * math.sqrt(3.0) * _tri_area(p0, p1, p2)) / denom)


def _tet_quality(
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
    p2: tuple[float, float, float],
    p3: tuple[float, float, float],
) -> float:
    vol = _tet_vol(p0, p1, p2, p3)
    if vol <= 0.0:
        return 0.0
    pts = (p0, p1, p2, p3)
    sum_l2 = 0.0
    for i in range(4):
        for j in range(i + 1, 4):
            a, b = pts[i], pts[j]
            sum_l2 += (b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2 + (b[2] - a[2]) ** 2
    if sum_l2 <= 1e-30:
        return 0.0
    # Normalized mean-ratio shape quality in [0, 1], equals 1.0 for regular tetrahedron
    return min(1.0, (12.0 * ((3.0 * vol) ** (2.0 / 3.0))) / sum_l2)


def _tet10_shape_grad(u: float, v: float, w: float) -> tuple[tuple[float, float, float], ...]:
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
_TET10_SAMPLE_PTS = (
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
_TET10_GRAD_TABLES = tuple(
    tuple((k, du, dv, dw) for k, (du, dv, dw) in enumerate(_tet10_shape_grad(u, v, w)) if du or dv or dw)
    for u, v, w in _TET10_SAMPLE_PTS
)


def _tet10_min_jacobian(pts: list[tuple[float, float, float]]) -> float:
    min_det = math.inf
    for row in _TET10_GRAD_TABLES:
        ux = uy = uz = vx = vy = vz = wx = wy = wz = 0.0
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


def _count_face_components(elements: list[tuple[int, list[int]]]) -> int:
    n = len(elements)
    if n <= 1:
        return n
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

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
                ra, rb = find(prev), find(idx)
                if ra != rb:
                    parent[ra] = rb
    return len({find(i) for i in range(n)})


def _point_tri_dist_sq(
    p: tuple[float, float, float],
    a: tuple[float, float, float],
    b: tuple[float, float, float],
    c: tuple[float, float, float],
) -> float:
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
        dx, dy, dz = apx - v * abx, apy - v * aby, apz - v * abz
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
        dx, dy, dz = apx - w * acx, apy - w * acy, apz - w * acz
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
    inv_d = 1.0 / denom
    v, w = vb * inv_d, vc * inv_d
    dx, dy, dz = apx - v * abx - w * acx, apy - v * aby - w * acy, apz - v * abz - w * acz
    return dx * dx + dy * dy + dz * dz


def _build_tri_bvh(tris: list[tuple]) -> tuple | None:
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
    return (xmin, ymin, zmin, xmax, ymax, zmax, _build_tri_bvh(tris[:mid]), _build_tri_bvh(tris[mid:]), None)


def _point_near_tri_bvh(bvh: tuple | None, p: tuple[float, float, float], tol: float) -> bool:
    if bvh is None:
        return False
    px, py, pz = p
    tol_sq = tol * tol
    stack = [bvh]
    while stack:
        xmin, ymin, zmin, xmax, ymax, zmax, left, right, leaf = stack.pop()
        if (
            px < xmin - tol or px > xmax + tol
            or py < ymin - tol or py > ymax + tol
            or pz < zmin - tol or pz > zmax + tol
        ):
            continue
        if leaf is not None:
            for a, b, c, tx0, ty0, tz0, tx1, ty1, tz1 in leaf:
                if (
                    px < tx0 - tol or px > tx1 + tol
                    or py < ty0 - tol or py > ty1 + tol
                    or pz < tz0 - tol or pz > tz1 + tol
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
    face_counts: dict[tuple[int, ...], int] = {}
    face_ordered: dict[tuple[int, ...], tuple[int, ...]] = {}
    all_ordered: dict[tuple[int, ...], tuple[int, ...]] = {}
    for etype, ns in elements_3d:
        faces = _ELEM_FACES.get(etype)
        if not faces:
            continue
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
    tris: list[tuple] = []
    for ord_f in bnd_faces:
        if len(ord_f) == 3:
            a, b, c = nodes[ord_f[0]], nodes[ord_f[1]], nodes[ord_f[2]]
            tris.append((a, b, c, min(a[0], b[0], c[0]), min(a[1], b[1], c[1]), min(a[2], b[2], c[2]),
                         max(a[0], b[0], c[0]), max(a[1], b[1], c[1]), max(a[2], b[2], c[2])))
        elif len(ord_f) == 4:
            p0, p1, p2, p3 = nodes[ord_f[0]], nodes[ord_f[1]], nodes[ord_f[2]], nodes[ord_f[3]]
            tris.append((p0, p1, p2, min(p0[0], p1[0], p2[0]), min(p0[1], p1[1], p2[1]), min(p0[2], p1[2], p2[2]),
                         max(p0[0], p1[0], p2[0]), max(p0[1], p1[1], p2[1]), max(p0[2], p1[2], p2[2])))
            tris.append((p0, p2, p3, min(p0[0], p2[0], p3[0]), min(p0[1], p2[1], p3[1]), min(p0[2], p2[2], p3[2]),
                         max(p0[0], p2[0], p3[0]), max(p0[1], p2[1], p3[1]), max(p0[2], p2[2], p3[2])))
    return _build_tri_bvh(tris)


def _check_3d_conformity_and_cavities(
    elements_3d: list[tuple[int, list[int]]],
    surf_elems_with_ent: list[tuple[int, int, list[int]]],
    nodes: dict[int, tuple[float, float, float]],
    vol_bound_surfs: set[int],
    part_vol_bound_surfs: set[int],
    part_parent: dict[tuple[int, int], tuple[int, int]],
    errors: list[str],
) -> None:
    if not elements_3d:
        return
    # 1. Surface-to-volume conformity
    if surf_elems_with_ent:
        vol_faces: set[tuple[int, ...]] = set()
        vol_nodes: set[int] = set()
        for etype, ns in elements_3d:
            vol_nodes.update(ns)
            faces = _ELEM_FACES.get(etype)
            if faces:
                for f in faces:
                    vol_faces.add(tuple(sorted(ns[k] for k in f)))
        if vol_faces and vol_nodes:
            vxs = [nodes[vid][0] for vid in vol_nodes]
            vys = [nodes[vid][1] for vid in vol_nodes]
            vzs = [nodes[vid][2] for vid in vol_nodes]
            vdiag = max(1e-9, math.dist((min(vxs), min(vys), min(vzs)), (max(vxs), max(vys), max(vzs))))
            coinc_tol = max(1e-7, 1e-5 * vdiag)
            has_vol_bnd_topology = bool(vol_bound_surfs or part_vol_bound_surfs)
            nonconf_surf = 0
            extra_surf_nodes: set[int] = set()
            bnd_bvh: tuple | None = None
            bnd_bvh_built = False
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
                    bnd_bvh = _build_vol_outer_tri_bvh(elements_3d, nodes)
                cx = sum(nodes[ns[k]][0] for k in range(nc)) / nc
                cy = sum(nodes[ns[k]][1] for k in range(nc)) / nc
                cz = sum(nodes[ns[k]][2] for k in range(nc)) / nc
                if _point_near_tri_bvh(bnd_bvh, (cx, cy, cz), coinc_tol):
                    nonconf_surf += 1
                for nid in ns:
                    if nid not in vol_nodes:
                        extra_surf_nodes.add(nid)
            if nonconf_surf > 0:
                errors.append(f"{nonconf_surf} dim-2 surface element(s) non-conforming to 3D volume faces")
            if extra_surf_nodes:
                cell = max(1e-6, coinc_tol * 10.0)
                vgrid: dict[tuple[int, int, int], list[int]] = {}
                for vid in vol_nodes:
                    vx, vy, vz = nodes[vid]
                    vgrid.setdefault(
                        (int(math.floor(vx / cell)), int(math.floor(vy / cell)), int(math.floor(vz / cell))), []
                    ).append(vid)
                dup = 0
                for sid in extra_surf_nodes:
                    sp = nodes[sid]
                    gx, gy, gz = int(math.floor(sp[0] / cell)), int(math.floor(sp[1] / cell)), int(math.floor(sp[2] / cell))
                    if any(
                        math.dist(sp, nodes[vid]) <= coinc_tol
                        for dx in (-1, 0, 1) for dy in (-1, 0, 1) for dz in (-1, 0, 1)
                        for vid in vgrid.get((gx + dx, gy + dy, gz + dz), ())
                    ):
                        dup += 1
                if dup > 0:
                    errors.append(f"{dup} disconnected surface node(s) duplicate 3D volume coordinates")

    # 2. Volume face incidence, closed-shell coverage, and undeclared cavity detection
    n = len(elements_3d)
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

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
                p0, p1, p2 = nodes[ord_f[0]], nodes[ord_f[1]], nodes[ord_f[2]]
                ax, ay, az = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
                bx, by, bz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
                nx, ny, nz = ay * bz - az * by, az * bx - ax * bz, ax * by - ay * bx
                nf = len(ord_f)
                fcx = sum(nodes[nid][0] for nid in ord_f) / nf
                fcy = sum(nodes[nid][1] for nid in ord_f) / nf
                fcz = sum(nodes[nid][2] for nid in ord_f) / nf
                if nx * (fcx - cex) + ny * (fcy - cey) + nz * (fcz - cez) < 0.0:
                    ord_f = ord_f[::-1]
                face_orient[key_f] = ord_f
            else:
                ra, rb = find(prev), find(idx)
                if ra != rb:
                    parent[ra] = rb

    over_shared = sum(1 for c in vol_face_counts.values() if c > 2)
    if over_shared > 0:
        errors.append(f"3D volume mesh has {over_shared} non-manifold face(s) shared by >2 elements")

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

    def _tet_origin_vol(o, p0, p1, p2) -> float:
        ax, ay, az = p0[0] - o[0], p0[1] - o[1], p0[2] - o[2]
        bx, by, bz = p1[0] - o[0], p1[1] - o[1], p1[2] - o[2]
        cx, cy, cz = p2[0] - o[0], p2[1] - o[1], p2[2] - o[2]
        return (ax * (by * cz - bz * cy) - ay * (bx * cz - bz * cx) + az * (bx * cy - by * cx)) / 6.0

    for exp_keys in comp_exposed.values():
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
                    o0 = nodes[face_orient[exp_surf_keys[0]][0]]
                    surf_svol = 0.0
                    for k in exp_surf_keys:
                        ord_f = face_orient[k]
                        p0 = nodes[ord_f[0]]
                        for t in range(1, len(ord_f) - 1):
                            surf_svol += _tet_origin_vol(o0, p0, nodes[ord_f[t]], nodes[ord_f[t + 1]])
                    if surf_svol > 0.0:
                        errors.append(f"3D volume mesh has {uncovered} exposed face(s) missing from closed 2D boundary")
                        continue

        exp_edge_to_faces: dict[tuple[int, int], list[int]] = {}
        for fidx, k in enumerate(exp_keys):
            ord_f = face_orient[k]
            nf = len(ord_f)
            for j in range(nf):
                u, v = ord_f[j], ord_f[(j + 1) % nf]
                ekey = (u, v) if u < v else (v, u)
                exp_edge_to_faces.setdefault(ekey, []).append(fidx)
        nm_edges = sum(
            1 for fidxs in exp_edge_to_faces.values()
            if len(fidxs) > 2 and any(exp_keys[j] not in surf_faces_by_key for j in fidxs)
        )
        if nm_edges > 0:
            errors.append(f"3D volume mesh has {nm_edges} non-manifold exposed boundary edge(s)")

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
                    errors.append(f"3D volume mesh has undeclared internal cavity ({len(ec_keys)} faces)")


@dataclass
class ParsedMesh:
    fmt_key: tuple[str, str, int]
    valid: bool = False
    errors: list[str] = field(default_factory=list)
    has_parametric: bool = False
    has_entities: bool = False
    entity_counts: tuple[int, int, int, int] | None = None
    has_ghosts: bool = False
    n_nodes: int = 0
    elem_counts: dict[int, int] = field(default_factory=dict)
    solver_codes: set[str] = field(default_factory=set)
    present_dims: set[int] = field(default_factory=set)
    max_dim: int = -1
    dim_orders: dict[int, set[tuple[int, bool]]] = field(default_factory=dict)
    dim_families: dict[int, dict[str, int]] = field(default_factory=dict)
    dim_measures: dict[int, float] = field(default_factory=dict)
    top_elem_count: int = 0
    top_components: int = 0
    bbox: list[float] = field(default_factory=lambda: [0.0] * 6)
    curved_mid_edges: int = 0
    physical_names: set[tuple[int, int, str]] = field(default_factory=set)
    physical_stats: dict[tuple[int, int], tuple[int, float, list[float] | None]] = field(default_factory=dict)
    periodic_links: dict[tuple[int, int, int], tuple[tuple[float, ...] | None, int]] = field(default_factory=dict)
    n_partitions: int = 0
    part_elem_counts: dict[int, int] = field(default_factory=dict)
    part_balance_ratio: float | None = None
    part_components: dict[int, int] = field(default_factory=dict)
    quality_mean: float | None = None
    quality_min: float | None = None


def _finalize_mesh(
    fmt_key: tuple[str, str, int],
    nodes: dict[int, tuple[float, float, float]],
    raw_elems: list[tuple[int, int, int, list[int], tuple[int, ...], tuple[int, ...]]],
    # (edim, etag_ent, etype, ns, ptags, part_owners)
    physical_names: set[tuple[int, int, str]],
    periodic_raw: list[tuple[int, int, int, tuple[float, ...] | None, list[tuple[int, int]]]],
    n_partitions: int,
    has_parametric: bool,
    has_entities: bool,
    entity_counts: tuple[int, int, int, int] | None,
    has_ghosts: bool,
    vol_bound_surfs: set[int],
    part_vol_bound_surfs: set[int],
    part_parent: dict[tuple[int, int], tuple[int, int]],
    errors: list[str],
    solver_codes: set[str] | None = None,
) -> ParsedMesh:
    pm = ParsedMesh(
        fmt_key=fmt_key,
        has_parametric=has_parametric,
        has_entities=has_entities,
        entity_counts=entity_counts,
        has_ghosts=has_ghosts,
        physical_names=physical_names,
        n_partitions=n_partitions,
        solver_codes=set(solver_codes or ()),
    )
    if not nodes or not raw_elems:
        errors.append("empty nodes or elements")
        pm.errors = errors[:8]
        return pm

    pm.n_nodes = len(nodes)
    xs = [p[0] for p in nodes.values()]
    ys = [p[1] for p in nodes.values()]
    zs = [p[2] for p in nodes.values()]
    pm.bbox = [min(xs), min(ys), min(zs), max(xs), max(ys), max(zs)]
    diag = max(1e-9, math.dist((pm.bbox[0], pm.bbox[1], pm.bbox[2]), (pm.bbox[3], pm.bbox[4], pm.bbox[5])))

    elements_by_dim: dict[int, list[tuple[int, list[int]]]] = {}
    surf_elems_with_ent: list[tuple[int, int, list[int]]] = []
    part_dim_elems: dict[tuple[int, int], list[tuple[int, list[int]]]] = {}
    dim_multi_owned: dict[int, int] = {}
    dim_unowned: dict[int, int] = {}
    phys_accum: dict[tuple[int, int], list] = {
        (pdim, ptag): [0, 0.0, None] for pdim, ptag, _ in physical_names
    }
    edge_midnode: dict[tuple[int, int], int] = {}
    boundary_edges: set[tuple[int, int]] = set()
    curved_boundary_edges: set[tuple[int, int]] = set()
    all_curved_edges: set[tuple[int, int]] = set()
    seen_conn: set[tuple[int, tuple[int, ...]]] = set()
    qualities_by_dim: dict[int, list[float]] = {}

    for edim, etag_ent, etype, ns, ptags, owners in raw_elems:
        expected_arity = _MSH_ARITY.get(etype)
        if expected_arity is None:
            errors.append(f"unknown element type {etype}")
            continue
        if len(ns) != expected_arity:
            errors.append(f"element type {etype} arity {len(ns)} != {expected_arity}")
            continue
        if len(set(ns)) != len(ns):
            errors.append(f"element type {etype} has repeated node tags")
            continue
        if any(nid not in nodes for nid in ns):
            errors.append(f"element type {etype} references missing node")
            continue
        ckey = (etype, tuple(sorted(ns)))
        if ckey in seen_conn:
            errors.append(f"duplicate element connectivity for type {etype}")
            continue
        seen_conn.add(ckey)

        elem_dim = _MSH_DIM.get(etype, edim)
        pm.elem_counts[etype] = pm.elem_counts.get(etype, 0) + 1
        pm.present_dims.add(elem_dim)
        pm.dim_orders.setdefault(elem_dim, set()).add((_MSH_ORDER.get(etype, 1), etype in _MSH_INCOMPLETE))
        fam = _MSH_FAMILY.get(etype, "other")
        fmap = pm.dim_families.setdefault(elem_dim, {})
        fmap[fam] = fmap.get(fam, 0) + 1

        # Orientation / degeneracy / quality checks
        if etype in _MSH_LINE_TYPES:
            if math.dist(nodes[ns[0]], nodes[ns[1]]) <= 1e-15:
                errors.append("degenerate line element")
        elif etype in _MSH_TRI_TYPES:
            p0, p1, p2 = nodes[ns[0]], nodes[ns[1]], nodes[ns[2]]
            me = max(math.dist(p0, p1), math.dist(p1, p2), math.dist(p2, p0))
            area = _tri_area(p0, p1, p2)
            if me <= 1e-15 or area <= 1e-12 * (me * me):
                errors.append(f"degenerate triangle (area={area:.3e})")
            else:
                qualities_by_dim.setdefault(2, []).append(_tri_quality(p0, p1, p2))
        elif etype in _MSH_QUAD_TYPES:
            p0, p1, p2, p3 = nodes[ns[0]], nodes[ns[1]], nodes[ns[2]], nodes[ns[3]]
            me = max(math.dist(p0, p1), math.dist(p1, p2), math.dist(p2, p3), math.dist(p3, p0))
            a1, a2 = _tri_area(p0, p1, p2), _tri_area(p0, p2, p3)
            if me <= 1e-15 or min(a1, a2) <= 1e-12 * (me * me):
                errors.append("degenerate quadrangle element")
            else:
                qualities_by_dim.setdefault(2, []).append(min(_tri_quality(p0, p1, p2), _tri_quality(p0, p2, p3)))
        elif etype in _MSH_TET_TYPES:
            p0, p1, p2, p3 = nodes[ns[0]], nodes[ns[1]], nodes[ns[2]], nodes[ns[3]]
            me = max(
                math.dist(p0, p1), math.dist(p1, p2), math.dist(p2, p0),
                math.dist(p0, p3), math.dist(p1, p3), math.dist(p2, p3),
            )
            svol = _tet_signed_vol(p0, p1, p2, p3)
            vol = abs(svol)
            if me <= 1e-15 or vol <= 1e-12 * (me * me * me):
                errors.append(f"degenerate tetrahedron (vol={vol:.3e})")
            elif svol < 0.0:
                errors.append(f"inverted tetrahedron (signed_vol={svol:.3e})")
            else:
                if etype == 11:
                    min_jac = _tet10_min_jacobian([nodes[nid] for nid in ns])
                    if min_jac <= 1e-12 * (me * me * me):
                        errors.append(f"inverted/degenerate quadratic tetrahedron (min_jac={min_jac:.3e})")
                qualities_by_dim.setdefault(3, []).append(_tet_quality(p0, p1, p2, p3))
        elif etype in _MSH_HEX_TYPES | _MSH_PRISM_TYPES | _MSH_PYR_TYPES:
            vol = _elem_measure(etype, ns, nodes)
            if vol <= 1e-18:
                errors.append(f"degenerate 3D element type {etype}")

        # Second-order mid-edge checks
        so_edges = _SECOND_ORDER_EDGES.get(etype)
        if so_edges:
            for a_i, b_i, m_i in so_edges:
                na, nb, nm = ns[a_i], ns[b_i], ns[m_i]
                ekey = (na, nb) if na < nb else (nb, na)
                prev_m = edge_midnode.get(ekey)
                if prev_m is None:
                    edge_midnode[ekey] = nm
                elif prev_m != nm:
                    errors.append(f"inconsistent mid-edge node for edge {ekey}")
                pa, pb, pm_pt = nodes[na], nodes[nb], nodes[nm]
                dx, dy, dz = pb[0] - pa[0], pb[1] - pa[1], pb[2] - pa[2]
                elen2 = dx * dx + dy * dy + dz * dz
                elen = math.sqrt(elen2)
                if elen > 1e-12:
                    vx, vy, vz = pm_pt[0] - pa[0], pm_pt[1] - pa[1], pm_pt[2] - pa[2]
                    t = (vx * dx + vy * dy + vz * dz) / elen2
                    if t <= 0.05 or t >= 0.95 or math.dist(pm_pt, pa) < 1e-6 * elen or math.dist(pm_pt, pb) < 1e-6 * elen:
                        errors.append(f"collapsed mid-edge node {nm}")
                    px, py, pz = pa[0] + t * dx, pa[1] + t * dy, pa[2] + t * dz
                    d_perp = math.sqrt((pm_pt[0] - px) ** 2 + (pm_pt[1] - py) ** 2 + (pm_pt[2] - pz) ** 2)
                    is_curved = (0.05 < t < 0.95) and (d_perp > 1e-4 * elen)
                    if is_curved:
                        all_curved_edges.add(ekey)
                    if etype in (8, 9, 10, 16):
                        boundary_edges.add(ekey)
                        if is_curved:
                            curved_boundary_edges.add(ekey)

        meas = _elem_measure(etype, ns, nodes)
        pm.dim_measures[elem_dim] = pm.dim_measures.get(elem_dim, 0.0) + meas
        elements_by_dim.setdefault(elem_dim, []).append((etype, ns))
        if elem_dim == 2:
            surf_elems_with_ent.append((etag_ent, etype, ns))

        if n_partitions > 0:
            if not owners:
                dim_unowned[elem_dim] = dim_unowned.get(elem_dim, 0) + 1
            else:
                if len(owners) > 1:
                    dim_multi_owned[elem_dim] = dim_multi_owned.get(elem_dim, 0) + 1
                for pid in owners:
                    part_dim_elems.setdefault((elem_dim, pid), []).append((etype, ns))

        for pt in ptags:
            acc = phys_accum.setdefault((elem_dim, pt), [0, 0.0, None])
            acc[0] += 1
            acc[1] += meas
            bb = acc[2]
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
            acc[2] = bb

    if elements_by_dim:
        pm.max_dim = max(elements_by_dim)
        pm.top_elem_count = len(elements_by_dim[pm.max_dim])
        if pm.max_dim in (2, 3):
            pm.top_components = _count_face_components(elements_by_dim[pm.max_dim])
        else:
            pm.top_components = 1
        top_q = qualities_by_dim.get(pm.max_dim)
        if top_q:
            pm.quality_mean = sum(top_q) / len(top_q)
            pm.quality_min = min(top_q)

    pm.curved_mid_edges = len(curved_boundary_edges) if boundary_edges else len(all_curved_edges)
    pm.physical_stats = {k: (v[0], v[1], v[2]) for k, v in phys_accum.items()}

    # 3D boundary conformity & cavity checks
    if elements_by_dim.get(3):
        _check_3d_conformity_and_cavities(
            elements_by_dim[3], surf_elems_with_ent, nodes,
            vol_bound_surfs, part_vol_bound_surfs, part_parent, errors,
        )

    # Periodic node-pair geometric validation
    per_tol = max(1e-5, 1e-3 * diag)
    for pdim, slave_ent, master_ent, affine, pairs in periodic_raw:
        pm.periodic_links[(pdim, slave_ent, master_ent)] = (affine, len(pairs))
        for sn, mn in pairs:
            if sn not in nodes or mn not in nodes:
                errors.append(f"periodic pair ({sn}, {mn}) references missing node")
                break
            if affine is not None and len(affine) == 16:
                mx, my, mz = nodes[mn]
                tx = affine[0] * mx + affine[1] * my + affine[2] * mz + affine[3]
                ty = affine[4] * mx + affine[5] * my + affine[6] * mz + affine[7]
                tz = affine[8] * mx + affine[9] * my + affine[10] * mz + affine[11]
                if math.dist(nodes[sn], (tx, ty, tz)) > per_tol:
                    errors.append(f"periodic node pair ({sn}, {mn}) violates affine transform")
                    break

    # Partition ownership, balance, and connectivity checks
    if n_partitions > 0 and elements_by_dim:
        md = pm.max_dim
        if dim_multi_owned.get(md, 0) > 0:
            errors.append(f"{dim_multi_owned[md]} dim-{md} element(s) multi-owned across partitions")
        if dim_unowned.get(md, 0) > 0:
            errors.append(f"{dim_unowned[md]} dim-{md} element(s) have no partition owner")
        empty_parts = []
        for pid in range(1, n_partitions + 1):
            pele = part_dim_elems.get((md, pid), [])
            pm.part_elem_counts[pid] = len(pele)
            if not pele:
                empty_parts.append(pid)
            else:
                pm.part_components[pid] = _count_face_components(pele) if md in (2, 3) else 1
        if sum(pm.part_elem_counts.values()) != len(elements_by_dim[md]):
            errors.append("partitioned top-dim element sum mismatch")
        if empty_parts:
            errors.append(f"empty partition(s): {empty_parts}")
        else:
            vals_c = list(pm.part_elem_counts.values())
            pm.part_balance_ratio = max(vals_c) / min(vals_c) if min(vals_c) > 0 else None

    pm.errors = errors[:8]
    pm.valid = not errors
    return pm


def _parse_msh41_ascii(data: bytes, ver_str: str) -> ParsedMesh | None:
    lines = data.decode("utf-8", "replace").splitlines()
    phys_names: set[tuple[int, int, str]] = set()
    entity_phys: dict[tuple[int, int], tuple[int, ...]] = {}
    entity_counts: tuple[int, int, int, int] | None = None
    has_entities = False
    has_parametric = False
    has_ghosts = False
    vol_bound_surfs: set[int] = set()
    part_vol_bound_surfs: set[int] = set()
    part_parent: dict[tuple[int, int], tuple[int, int]] = {}
    part_owners: dict[tuple[int, int], tuple[int, ...]] = {}
    part_phys: dict[tuple[int, int], tuple[int, ...]] = {}
    nodes: dict[int, tuple[float, float, float]] = {}
    raw_elems: list[tuple[int, int, int, list[int], tuple[int, ...], tuple[int, ...]]] = []
    periodic_raw: list[tuple[int, int, int, tuple[float, ...] | None, list[tuple[int, int]]]] = []
    n_partitions = 0
    errors: list[str] = []
    ver = float(ver_str)
    i = 0
    try:
        while i < len(lines):
            ln = lines[i].strip()
            if ln == "$MeshFormat":
                i += 2
            elif ln == "$PhysicalNames":
                i += 1
                cnt = int(lines[i].strip())
                i += 1
                for _ in range(cnt):
                    parts = lines[i].strip().split(None, 2)
                    phys_names.add((int(parts[0]), int(parts[1]), parts[2].strip('"')))
                    i += 1
            elif ln == "$Entities":
                has_entities = True
                i += 1
                counts = [int(v) for v in lines[i].split()]
                if len(counts) != 4:
                    errors.append("invalid $Entities header")
                    break
                entity_counts = (counts[0], counts[1], counts[2], counts[3])
                i += 1
                for dim, cnt in enumerate(counts):
                    ncoord = 3 if (dim == 0 and ver >= 4.1) else 6
                    for _ in range(cnt):
                        vals = lines[i].split()
                        etag_ent = int(vals[0])
                        pos = 1 + ncoord
                        n_phys = int(vals[pos])
                        pos += 1
                        ptags = tuple(int(vals[pos + k]) for k in range(n_phys))
                        pos += n_phys
                        entity_phys[(dim, etag_ent)] = ptags
                        if dim > 0:
                            n_bnd = int(vals[pos])
                            pos += 1
                            for k in range(n_bnd):
                                if dim == 3:
                                    vol_bound_surfs.add(abs(int(vals[pos + k])))
                            pos += n_bnd
                        i += 1
            elif ln == "$PartitionedEntities":
                i += 1
                n_partitions = int(lines[i].strip())
                i += 1
                n_ghost = int(lines[i].strip())
                i += 1
                if n_ghost > 0:
                    has_ghosts = True
                i += max(0, n_ghost)
                counts = [int(v) for v in lines[i].split()]
                i += 1
                for dim, cnt in enumerate(counts):
                    ncoord = 3 if (dim == 0 and ver >= 4.1) else 6
                    for _ in range(cnt):
                        vals = lines[i].split()
                        etag_ent = int(vals[0])
                        pdim, ptag_parent = int(vals[1]), int(vals[2])
                        npart = int(vals[3])
                        pids = tuple(int(vals[4 + k]) for k in range(npart))
                        if any(not (1 <= p <= n_partitions) for p in pids) or len(set(pids)) != len(pids):
                            errors.append(f"invalid partition ids for ({dim}, {etag_ent})")
                        part_owners[(dim, etag_ent)] = pids
                        part_parent[(dim, etag_ent)] = (pdim, ptag_parent)
                        pos = 4 + npart + ncoord
                        n_phys = int(vals[pos])
                        pos += 1
                        ptags = tuple(int(vals[pos + k]) for k in range(n_phys))
                        pos += n_phys
                        if dim > 0:
                            n_bnd = int(vals[pos])
                            pos += 1
                            for k in range(n_bnd):
                                if dim == 3:
                                    part_vol_bound_surfs.add(abs(int(vals[pos + k])))
                            pos += n_bnd
                        if ptags:
                            part_phys[(dim, etag_ent)] = ptags
                        elif (pdim, ptag_parent) in entity_phys:
                            part_phys[(dim, etag_ent)] = entity_phys[(pdim, ptag_parent)]
                        i += 1
            elif ln == "$GhostElements":
                has_ghosts = True
                i += 1
                while i < len(lines) and lines[i].strip() != "$EndGhostElements":
                    i += 1
            elif ln == "$Nodes":
                i += 1
                hdr = [int(v) for v in lines[i].split()]
                nb_blocks = hdr[0]
                i += 1
                for _ in range(nb_blocks):
                    bp = [int(v) for v in lines[i].split()]
                    if ver >= 4.1:
                        _edim, _etag, param, n = bp[0], bp[1], bp[2], bp[3]
                    else:
                        _etag, _edim, param, n = bp[0], bp[1], bp[2], bp[3]
                    if param:
                        has_parametric = True
                    i += 1
                    if ver >= 4.1:
                        tags = [int(lines[i + k]) for k in range(n)]
                        i += n
                        for k, tag in enumerate(tags):
                            cs = [float(v) for v in lines[i + k].split()]
                            if len(cs) < 3 or not all(math.isfinite(c) for c in cs[:3]):
                                errors.append(f"invalid coords for node {tag}")
                                continue
                            if tag in nodes:
                                errors.append(f"duplicate node tag {tag}")
                            nodes[tag] = (cs[0], cs[1], cs[2])
                        i += n
                    else:
                        for k in range(n):
                            parts = lines[i + k].split()
                            tag = int(parts[0])
                            cs = [float(v) for v in parts[1:4]]
                            if tag in nodes:
                                errors.append(f"duplicate node tag {tag}")
                            nodes[tag] = (cs[0], cs[1], cs[2])
                        i += n
            elif ln == "$Elements":
                i += 1
                hdr = [int(v) for v in lines[i].split()]
                nb_blocks = hdr[0]
                i += 1
                seen_etags: set[int] = set()
                for _ in range(nb_blocks):
                    bp = [int(v) for v in lines[i].split()]
                    if ver >= 4.1:
                        edim, etag_ent, etype, n = bp[0], bp[1], bp[2], bp[3]
                    else:
                        etag_ent, edim, etype, n = bp[0], bp[1], bp[2], bp[3]
                    b_ptags = part_phys.get((edim, etag_ent))
                    if b_ptags is None:
                        b_ptags = entity_phys.get((edim, etag_ent), ())
                    b_owners = part_owners.get((edim, etag_ent), ())
                    i += 1
                    for k in range(n):
                        vals = [int(v) for v in lines[i + k].split()]
                        etag, ns = vals[0], vals[1:]
                        if etag <= 0 or etag in seen_etags:
                            errors.append(f"invalid/duplicate element tag {etag}")
                        seen_etags.add(etag)
                        raw_elems.append((edim, etag_ent, etype, ns, b_ptags, b_owners))
                    i += n
            elif ln == "$Periodic":
                i += 1
                n_links = int(lines[i].strip())
                i += 1
                for _ in range(n_links):
                    pdim, slave_ent, master_ent = [int(v) for v in lines[i].split()]
                    i += 1
                    toks = lines[i].split()
                    affine: tuple[float, ...] | None = None
                    if toks and toks[0] == "16" and len(toks) == 17:
                        affine = tuple(float(v) for v in toks[1:])
                        i += 1
                    elif toks and toks[0] == "0":
                        i += 1
                    elif toks and toks[0] == "Affine" and len(toks) == 17:
                        affine = tuple(float(v) for v in toks[1:])
                        i += 1
                    n_pairs = int(lines[i].strip())
                    i += 1
                    pairs: list[tuple[int, int]] = []
                    for _ in range(n_pairs):
                        sn, mn = [int(v) for v in lines[i].split()]
                        pairs.append((sn, mn))
                        i += 1
                    periodic_raw.append((pdim, slave_ent, master_ent, affine, pairs))
            i += 1
    except (ValueError, IndexError) as e:
        return ParsedMesh(fmt_key=("msh", ver_str, 0), valid=False, errors=[f"parse error: {e}"])

    return _finalize_mesh(
        fmt_key=("msh", ver_str, 0),
        nodes=nodes,
        raw_elems=raw_elems,
        physical_names=phys_names,
        periodic_raw=periodic_raw,
        n_partitions=n_partitions,
        has_parametric=has_parametric,
        has_entities=has_entities,
        entity_counts=entity_counts,
        has_ghosts=has_ghosts,
        vol_bound_surfs=vol_bound_surfs,
        part_vol_bound_surfs=part_vol_bound_surfs,
        part_parent=part_parent,
        errors=errors,
    )


def _parse_msh41_binary(data: bytes, ver_str: str, size_t: int) -> ParsedMesh | None:
    zf = "Q" if size_t == 8 else "I"
    zsz = size_t
    pos = 0

    def take(n: int) -> bytes:
        nonlocal pos
        if pos + n > len(data):
            raise ValueError("truncated binary msh")
        out = data[pos:pos + n]
        pos += n
        return out

    def rline() -> bytes:
        nonlocal pos
        k = data.find(b"\n", pos)
        if k < 0:
            raise ValueError("missing newline")
        out = data[pos:k]
        pos = k + 1
        return out.rstrip(b"\r")

    def rfmt(fmt: str) -> tuple:
        sz = struct.calcsize("<" + fmt)
        return struct.unpack("<" + fmt, take(sz))

    phys_names: set[tuple[int, int, str]] = set()
    entity_phys: dict[tuple[int, int], tuple[int, ...]] = {}
    entity_counts: tuple[int, int, int, int] | None = None
    has_entities = False
    has_parametric = False
    has_ghosts = False
    vol_bound_surfs: set[int] = set()
    part_vol_bound_surfs: set[int] = set()
    part_parent: dict[tuple[int, int], tuple[int, int]] = {}
    part_owners: dict[tuple[int, int], tuple[int, ...]] = {}
    part_phys: dict[tuple[int, int], tuple[int, ...]] = {}
    nodes: dict[int, tuple[float, float, float]] = {}
    raw_elems: list[tuple[int, int, int, list[int], tuple[int, ...], tuple[int, ...]]] = []
    periodic_raw: list[tuple[int, int, int, tuple[float, ...] | None, list[tuple[int, int]]]] = []
    n_partitions = 0
    errors: list[str] = []
    try:
        while pos < len(data):
            ln = rline()
            if not ln:
                continue
            if ln == b"$MeshFormat":
                _hdr = rline()
                (one,) = rfmt("i")
                if one != 1:
                    errors.append("non-little-endian binary msh")
                if data[pos:pos + 1] == b"\n":
                    pos += 1
                if rline() != b"$EndMeshFormat":
                    errors.append("missing $EndMeshFormat")
            elif ln == b"$PhysicalNames":
                cnt = int(rline())
                for _ in range(cnt):
                    parts = rline().decode("utf-8", "replace").strip().split(None, 2)
                    phys_names.add((int(parts[0]), int(parts[1]), parts[2].strip('"')))
                rline()
            elif ln == b"$Entities":
                has_entities = True
                counts = rfmt(f"4{zf}")
                entity_counts = (counts[0], counts[1], counts[2], counts[3])
                for dim, cnt in enumerate(counts):
                    ncoord = 3 if dim == 0 else 6
                    for _ in range(cnt):
                        (etag_ent,) = rfmt("i")
                        take(ncoord * 8)
                        (n_phys,) = rfmt(zf)
                        ptags = rfmt(f"{n_phys}i") if n_phys else ()
                        entity_phys[(dim, etag_ent)] = ptags
                        if dim > 0:
                            (n_bnd,) = rfmt(zf)
                            bnds = rfmt(f"{n_bnd}i") if n_bnd else ()
                            if dim == 3:
                                for bt in bnds:
                                    vol_bound_surfs.add(abs(bt))
                if data[pos:pos + 1] == b"\n":
                    pos += 1
                rline()
            elif ln == b"$PartitionedEntities":
                (n_partitions,) = rfmt(zf)
                (n_ghost,) = rfmt(zf)
                if n_ghost > 0:
                    has_ghosts = True
                    take(n_ghost * 8)
                counts = rfmt(f"4{zf}")
                for dim, cnt in enumerate(counts):
                    ncoord = 3 if dim == 0 else 6
                    for _ in range(cnt):
                        etag_ent, pdim, ptag_parent = rfmt("3i")
                        (npart,) = rfmt(zf)
                        pids = rfmt(f"{npart}i") if npart else ()
                        part_owners[(dim, etag_ent)] = pids
                        part_parent[(dim, etag_ent)] = (pdim, ptag_parent)
                        take(ncoord * 8)
                        (n_phys,) = rfmt(zf)
                        ptags = rfmt(f"{n_phys}i") if n_phys else ()
                        if dim > 0:
                            (n_bnd,) = rfmt(zf)
                            bnds = rfmt(f"{n_bnd}i") if n_bnd else ()
                            if dim == 3:
                                for bt in bnds:
                                    part_vol_bound_surfs.add(abs(bt))
                        if ptags:
                            part_phys[(dim, etag_ent)] = ptags
                        elif (pdim, ptag_parent) in entity_phys:
                            part_phys[(dim, etag_ent)] = entity_phys[(pdim, ptag_parent)]
                if data[pos:pos + 1] == b"\n":
                    pos += 1
                rline()
            elif ln == b"$Nodes":
                nb_blocks, _total, _mint, _maxt = rfmt(f"4{zf}")
                for _ in range(nb_blocks):
                    edim, _etag, param = rfmt("3i")
                    (n,) = rfmt(zf)
                    if param:
                        has_parametric = True
                    tags = rfmt(f"{n}{zf}") if n else ()
                    stride = 3 + (edim if param else 0)
                    coords = struct.unpack(f"<{n * stride}d", take(n * stride * 8)) if n else ()
                    for k, tag in enumerate(tags):
                        off = k * stride
                        nodes[tag] = (coords[off], coords[off + 1], coords[off + 2])
                if data[pos:pos + 1] == b"\n":
                    pos += 1
                rline()
            elif ln == b"$Elements":
                nb_blocks, _total, _mint, _maxt = rfmt(f"4{zf}")
                seen_etags: set[int] = set()
                for _ in range(nb_blocks):
                    edim, etag_ent, etype = rfmt("3i")
                    (n,) = rfmt(zf)
                    arity = _MSH_ARITY.get(etype)
                    if arity is None:
                        raise ValueError(f"unknown binary element type {etype}")
                    b_ptags = part_phys.get((edim, etag_ent))
                    if b_ptags is None:
                        b_ptags = entity_phys.get((edim, etag_ent), ())
                    b_owners = part_owners.get((edim, etag_ent), ())
                    stride = 1 + arity
                    vals = struct.unpack(f"<{n * stride}{zf}", take(n * stride * zsz)) if n else ()
                    for k in range(n):
                        off = k * stride
                        etag = vals[off]
                        ns = list(vals[off + 1:off + stride])
                        if etag <= 0 or etag in seen_etags:
                            errors.append(f"invalid/duplicate element tag {etag}")
                        seen_etags.add(etag)
                        raw_elems.append((edim, etag_ent, etype, ns, b_ptags, b_owners))
                if data[pos:pos + 1] == b"\n":
                    pos += 1
                rline()
            elif ln == b"$Periodic":
                (n_links,) = rfmt(zf)
                for _ in range(n_links):
                    pdim, slave_ent, master_ent = rfmt("3i")
                    (n_aff,) = rfmt(zf)
                    affine = rfmt(f"{n_aff}d") if n_aff else None
                    (n_pairs,) = rfmt(zf)
                    pvals = rfmt(f"{2 * n_pairs}{zf}") if n_pairs else ()
                    pairs = [(pvals[2 * k], pvals[2 * k + 1]) for k in range(n_pairs)]
                    periodic_raw.append((pdim, slave_ent, master_ent, affine, pairs))
                if data[pos:pos + 1] == b"\n":
                    pos += 1
                rline()
            elif ln.startswith(b"$"):
                if ln == b"$GhostElements":
                    has_ghosts = True
                end_tok = b"$End" + ln[1:] + b"\n"
                k = data.find(end_tok, pos)
                if k < 0:
                    raise ValueError(f"missing {end_tok!r}")
                pos = k + len(end_tok)
    except (ValueError, struct.error, IndexError) as e:
        return ParsedMesh(fmt_key=("msh", ver_str, 1), valid=False, errors=[f"binary parse error: {e}"])

    return _finalize_mesh(
        fmt_key=("msh", ver_str, 1),
        nodes=nodes,
        raw_elems=raw_elems,
        physical_names=phys_names,
        periodic_raw=periodic_raw,
        n_partitions=n_partitions,
        has_parametric=has_parametric,
        has_entities=has_entities,
        entity_counts=entity_counts,
        has_ghosts=has_ghosts,
        vol_bound_surfs=vol_bound_surfs,
        part_vol_bound_surfs=part_vol_bound_surfs,
        part_parent=part_parent,
        errors=errors,
    )


def _parse_msh2_ascii(data: bytes, ver_str: str) -> ParsedMesh | None:
    lines = data.decode("utf-8", "replace").splitlines()
    phys_names: set[tuple[int, int, str]] = set()
    nodes: dict[int, tuple[float, float, float]] = {}
    raw_elems: list[tuple[int, int, int, list[int], tuple[int, ...], tuple[int, ...]]] = []
    periodic_raw: list[tuple[int, int, int, tuple[float, ...] | None, list[tuple[int, int]]]] = []
    has_parametric = False
    has_ghosts = False
    max_part = 0
    errors: list[str] = []
    i = 0
    try:
        while i < len(lines):
            ln = lines[i].strip()
            if ln == "$PhysicalNames":
                i += 1
                cnt = int(lines[i].strip())
                i += 1
                for _ in range(cnt):
                    parts = lines[i].strip().split(None, 2)
                    phys_names.add((int(parts[0]), int(parts[1]), parts[2].strip('"')))
                    i += 1
            elif ln in ("$Nodes", "$ParametricNodes"):
                if ln == "$ParametricNodes":
                    has_parametric = True
                i += 1
                nn = int(lines[i].strip())
                i += 1
                for _ in range(nn):
                    parts = lines[i].split()
                    tag = int(parts[0])
                    nodes[tag] = (float(parts[1]), float(parts[2]), float(parts[3]))
                    i += 1
            elif ln == "$Elements":
                i += 1
                ne = int(lines[i].strip())
                i += 1
                seen_etags: set[int] = set()
                for _ in range(ne):
                    vals = [int(v) for v in lines[i].split()]
                    etag, etype, ntags = vals[0], vals[1], vals[2]
                    if etag <= 0 or etag in seen_etags:
                        errors.append(f"invalid/duplicate element tag {etag}")
                    seen_etags.add(etag)
                    tags = vals[3:3 + ntags]
                    ns = vals[3 + ntags:]
                    ptags = (tags[0],) if ntags >= 1 and tags[0] > 0 else ()
                    ent_tag = tags[1] if ntags >= 2 else 0
                    owners: tuple[int, ...] = ()
                    if ntags >= 4:
                        np_here = tags[2]
                        raw_p = tags[3:3 + np_here]
                        pos_p = tuple(p for p in raw_p if p > 0)
                        if any(p < 0 for p in raw_p):
                            has_ghosts = True
                        owners = pos_p
                        if pos_p:
                            max_part = max(max_part, max(pos_p))
                    edim = _MSH_DIM.get(etype, 0)
                    raw_elems.append((edim, ent_tag, etype, ns, ptags, owners))
                    i += 1
            elif ln == "$Periodic":
                i += 1
                n_links = int(lines[i].strip())
                i += 1
                for _ in range(n_links):
                    pdim, slave_ent, master_ent = [int(v) for v in lines[i].split()]
                    i += 1
                    toks = lines[i].split()
                    affine: tuple[float, ...] | None = None
                    if toks and toks[0] == "Affine" and len(toks) == 17:
                        affine = tuple(float(v) for v in toks[1:])
                        i += 1
                    n_pairs = int(lines[i].strip())
                    i += 1
                    pairs: list[tuple[int, int]] = []
                    for _ in range(n_pairs):
                        sn, mn = [int(v) for v in lines[i].split()]
                        pairs.append((sn, mn))
                        i += 1
                    periodic_raw.append((pdim, slave_ent, master_ent, affine, pairs))
            i += 1
    except (ValueError, IndexError) as e:
        return ParsedMesh(fmt_key=("msh", ver_str, 0), valid=False, errors=[f"msh2 parse error: {e}"])

    return _finalize_mesh(
        fmt_key=("msh", ver_str, 0),
        nodes=nodes,
        raw_elems=raw_elems,
        physical_names=phys_names,
        periodic_raw=periodic_raw,
        n_partitions=max_part,
        has_parametric=has_parametric,
        has_entities=False,
        entity_counts=None,
        has_ghosts=has_ghosts,
        vol_bound_surfs=set(),
        part_vol_bound_surfs=set(),
        part_parent={},
        errors=errors,
    )


def _parse_msh2_binary(data: bytes, ver_str: str) -> ParsedMesh | None:
    pos = 0

    def take(n: int) -> bytes:
        nonlocal pos
        if pos + n > len(data):
            raise ValueError("truncated binary msh2")
        out = data[pos:pos + n]
        pos += n
        return out

    def rline() -> bytes:
        nonlocal pos
        k = data.find(b"\n", pos)
        if k < 0:
            raise ValueError("missing newline")
        out = data[pos:k]
        pos = k + 1
        return out.rstrip(b"\r")

    phys_names: set[tuple[int, int, str]] = set()
    nodes: dict[int, tuple[float, float, float]] = {}
    raw_elems: list[tuple[int, int, int, list[int], tuple[int, ...], tuple[int, ...]]] = []
    has_parametric = False
    has_ghosts = False
    max_part = 0
    errors: list[str] = []
    try:
        while pos < len(data):
            ln = rline()
            if not ln:
                continue
            if ln == b"$MeshFormat":
                _hdr = rline()
                (one,) = struct.unpack("<i", take(4))
                if one != 1:
                    errors.append("non-little-endian binary msh2")
                if data[pos:pos + 1] == b"\n":
                    pos += 1
                rline()
            elif ln == b"$PhysicalNames":
                cnt = int(rline())
                for _ in range(cnt):
                    parts = rline().decode("utf-8", "replace").strip().split(None, 2)
                    phys_names.add((int(parts[0]), int(parts[1]), parts[2].strip('"')))
                rline()
            elif ln == b"$Nodes":
                nn = int(rline())
                for _ in range(nn):
                    tag, x, y, z = struct.unpack("<i3d", take(28))
                    nodes[tag] = (x, y, z)
                if data[pos:pos + 1] == b"\n":
                    pos += 1
                rline()
            elif ln == b"$Elements":
                ne_total = int(rline())
                seen_etags: set[int] = set()
                parsed = 0
                while parsed < ne_total:
                    etype, ne_blk, ntags = struct.unpack("<3i", take(12))
                    arity = _MSH_ARITY.get(etype)
                    if arity is None:
                        raise ValueError(f"unknown binary msh2 element type {etype}")
                    stride = 1 + ntags + arity
                    vals = struct.unpack(f"<{ne_blk * stride}i", take(ne_blk * stride * 4))
                    for k in range(ne_blk):
                        off = k * stride
                        etag = vals[off]
                        tags = vals[off + 1:off + 1 + ntags]
                        ns = list(vals[off + 1 + ntags:off + stride])
                        if etag <= 0 or etag in seen_etags:
                            errors.append(f"invalid/duplicate element tag {etag}")
                        seen_etags.add(etag)
                        ptags = (tags[0],) if ntags >= 1 and tags[0] > 0 else ()
                        ent_tag = tags[1] if ntags >= 2 else 0
                        owners: tuple[int, ...] = ()
                        if ntags >= 4:
                            np_here = tags[2]
                            raw_p = tags[3:3 + np_here]
                            pos_p = tuple(p for p in raw_p if p > 0)
                            if any(p < 0 for p in raw_p):
                                has_ghosts = True
                            owners = pos_p
                            if pos_p:
                                max_part = max(max_part, max(pos_p))
                        raw_elems.append((_MSH_DIM.get(etype, 0), ent_tag, etype, ns, ptags, owners))
                    parsed += ne_blk
                if data[pos:pos + 1] == b"\n":
                    pos += 1
                rline()
            elif ln.startswith(b"$"):
                if ln == b"$ParametricNodes":
                    has_parametric = True
                end_tok = b"$End" + ln[1:] + b"\n"
                k = data.find(end_tok, pos)
                if k < 0:
                    raise ValueError(f"missing {end_tok!r}")
                pos = k + len(end_tok)
    except (ValueError, struct.error, IndexError) as e:
        return ParsedMesh(fmt_key=("msh", ver_str, 1), valid=False, errors=[f"binary msh2 parse error: {e}"])

    return _finalize_mesh(
        fmt_key=("msh", ver_str, 1),
        nodes=nodes,
        raw_elems=raw_elems,
        physical_names=phys_names,
        periodic_raw=[],
        n_partitions=max_part,
        has_parametric=has_parametric,
        has_entities=False,
        entity_counts=None,
        has_ghosts=has_ghosts,
        vol_bound_surfs=set(),
        part_vol_bound_surfs=set(),
        part_parent={},
        errors=errors,
    )


def _parse_msh(data: bytes) -> ParsedMesh | None:
    m = re.match(rb"\$MeshFormat\r?\n(\d+(?:\.\d+)?) (\d+) (\d+)\r?\n", data)
    if not m:
        return None
    ver_str = m.group(1).decode("ascii")
    is_bin = int(m.group(2))
    size_t = int(m.group(3))
    ver = float(ver_str)
    if ver >= 4.0:
        if is_bin == 0:
            return _parse_msh41_ascii(data, ver_str)
        if is_bin == 1 and ver >= 4.1 and size_t in (4, 8):
            return _parse_msh41_binary(data, ver_str, size_t)
        return None
    if 2.0 <= ver < 3.0:
        if is_bin == 0:
            return _parse_msh2_ascii(data, ver_str)
        if is_bin == 1:
            return _parse_msh2_binary(data, ver_str)
    return None


def _parse_inp(data: bytes) -> ParsedMesh | None:
    nodes: dict[int, tuple[float, float, float]] = {}
    raw_elems: list[tuple[int, int, int, list[int], tuple[int, ...], tuple[int, ...]]] = []
    solver_codes: set[str] = set()
    errors: list[str] = []
    sec = ""
    el_type = ""
    pending = ""
    try:
        for raw_ln in data.decode("utf-8", "replace").splitlines():
            s = raw_ln.strip()
            if not s or s.startswith("**"):
                continue
            if s.startswith("*"):
                if pending:
                    errors.append("unterminated continuation row in *ELEMENT")
                    pending = ""
                up = s.upper()
                if up.startswith("*NODE"):
                    sec = "NODE"
                elif up.startswith("*ELEMENT"):
                    sec = "ELEMENT"
                    m = re.search(r"TYPE\s*=\s*([A-Z0-9_]+)", up)
                    el_type = m.group(1) if m else ""
                    if el_type not in _INP_TO_MSH:
                        errors.append(f"unsupported/wrong-physics INP element type {el_type}")
                    else:
                        solver_codes.add(el_type)
                else:
                    sec = "OTHER"
                continue
            if sec == "NODE":
                parts = [p.strip() for p in s.split(",") if p.strip()]
                if len(parts) < 4:
                    errors.append("truncated *NODE row")
                    continue
                nid = int(parts[0])
                nodes[nid] = (float(parts[1]), float(parts[2]), float(parts[3]))
            elif sec == "ELEMENT" and el_type in _INP_TO_MSH:
                mtype = _INP_TO_MSH[el_type]
                arity = _MSH_ARITY[mtype]
                if pending:
                    s = pending + " " + s
                    pending = ""
                parts = [p.strip() for p in s.split(",") if p.strip()]
                if len(parts) < 1 + arity and raw_ln.rstrip().endswith(","):
                    pending = s
                    continue
                if len(parts) != 1 + arity:
                    errors.append(f"INP {el_type} arity mismatch")
                    continue
                ns = [int(v) for v in parts[1:]]
                raw_elems.append((_MSH_DIM[mtype], 0, mtype, ns, (), ()))
    except ValueError as e:
        return ParsedMesh(fmt_key=("inp", "1", 0), valid=False, errors=[f"inp parse error: {e}"])
    return _finalize_mesh(
        fmt_key=("inp", "1", 0),
        nodes=nodes,
        raw_elems=raw_elems,
        physical_names=set(),
        periodic_raw=[],
        n_partitions=0,
        has_parametric=False,
        has_entities=False,
        entity_counts=None,
        has_ghosts=False,
        vol_bound_surfs=set(),
        part_vol_bound_surfs=set(),
        part_parent={},
        errors=errors,
        solver_codes=solver_codes,
    )


def _parse_unv(data: bytes) -> ParsedMesh | None:
    lines = data.decode("utf-8", "replace").splitlines()
    nodes: dict[int, tuple[float, float, float]] = {}
    raw_elems: list[tuple[int, int, int, list[int], tuple[int, ...], tuple[int, ...]]] = []
    solver_codes: set[str] = set()
    errors: list[str] = []
    n = len(lines)
    i = 0
    try:
        while i < n:
            if lines[i].strip() == "-1" and i + 1 < n:
                ds = lines[i + 1].strip()
                i += 2
                if ds == "2411":
                    while i < n and lines[i].strip() != "-1":
                        hdr = lines[i].split()
                        if i + 1 >= n:
                            errors.append("truncated UNV 2411 node")
                            break
                        cs = [float(v.replace("D", "e").replace("d", "e")) for v in lines[i + 1].split()]
                        nodes[int(hdr[0])] = (cs[0], cs[1], cs[2])
                        i += 2
                elif ds == "2412":
                    while i < n and lines[i].strip() != "-1":
                        hdr = [int(v) for v in lines[i].split()]
                        fe_id, n_nodes = hdr[1], hdr[5]
                        i += 1
                        if fe_id in (11, 21, 22, 24):
                            i += 1  # beam property line
                        conn: list[int] = []
                        while i < n and len(conn) < n_nodes and lines[i].strip() != "-1":
                            conn.extend(int(v) for v in lines[i].split())
                            i += 1
                        if fe_id not in _UNV_TO_MSH:
                            errors.append(f"unsupported UNV FE type {fe_id}")
                            continue
                        solver_codes.add(str(fe_id))
                        mtype = _UNV_TO_MSH[fe_id]
                        raw_elems.append((_MSH_DIM[mtype], 0, mtype, conn, (), ()))
                else:
                    while i < n and lines[i].strip() != "-1":
                        i += 1
            i += 1
    except (ValueError, IndexError) as e:
        return ParsedMesh(fmt_key=("unv", "1", 0), valid=False, errors=[f"unv parse error: {e}"])
    return _finalize_mesh(
        fmt_key=("unv", "1", 0),
        nodes=nodes,
        raw_elems=raw_elems,
        physical_names=set(),
        periodic_raw=[],
        n_partitions=0,
        has_parametric=False,
        has_entities=False,
        entity_counts=None,
        has_ghosts=False,
        vol_bound_surfs=set(),
        part_vol_bound_surfs=set(),
        part_parent={},
        errors=errors,
        solver_codes=solver_codes,
    )


def _parse_vtk_ascii(data: bytes) -> ParsedMesh | None:
    if not data.startswith(b"# vtk DataFile"):
        return None
    lines = data.decode("utf-8", "replace").splitlines()
    if len(lines) < 4 or lines[2].strip().upper() != "ASCII":
        return None
    nodes: dict[int, tuple[float, float, float]] = {}
    cells: list[list[int]] = []
    cell_types: list[int] = []
    errors: list[str] = []
    n = len(lines)
    i = 3
    try:
        while i < n:
            toks = lines[i].split()
            if not toks:
                i += 1
                continue
            kw = toks[0].upper()
            if kw == "POINTS":
                npts = int(toks[1])
                i += 1
                vals: list[float] = []
                while i < n and len(vals) < 3 * npts:
                    vals.extend(float(v) for v in lines[i].split())
                    i += 1
                for k in range(npts):
                    nodes[k + 1] = (vals[3 * k], vals[3 * k + 1], vals[3 * k + 2])
                continue
            if kw == "CELLS":
                ncells, nints = int(toks[1]), int(toks[2])
                i += 1
                ivals: list[int] = []
                while i < n and len(ivals) < nints:
                    ivals.extend(int(v) for v in lines[i].split())
                    i += 1
                pos = 0
                for _ in range(ncells):
                    k = ivals[pos]
                    pos += 1
                    cells.append([v + 1 for v in ivals[pos:pos + k]])
                    pos += k
                continue
            if kw == "CELL_TYPES":
                ncells = int(toks[1])
                i += 1
                while i < n and len(cell_types) < ncells:
                    cell_types.extend(int(v) for v in lines[i].split())
                    i += 1
                continue
            i += 1
    except (ValueError, IndexError) as e:
        return ParsedMesh(fmt_key=("vtk", "ascii", 0), valid=False, errors=[f"vtk parse error: {e}"])

    if len(cells) != len(cell_types) or not cells:
        return None
    raw_elems: list[tuple[int, int, int, list[int], tuple[int, ...], tuple[int, ...]]] = []
    solver_codes: set[str] = set()
    for ns, ctype in zip(cells, cell_types):
        mtype = _VTK_TO_MSH.get(ctype)
        if mtype is None:
            errors.append(f"unsupported VTK cell type {ctype}")
            continue
        solver_codes.add(str(ctype))
        raw_elems.append((_MSH_DIM[mtype], 0, mtype, ns, (), ()))
    return _finalize_mesh(
        fmt_key=("vtk", "ascii", 0),
        nodes=nodes,
        raw_elems=raw_elems,
        physical_names=set(),
        periodic_raw=[],
        n_partitions=0,
        has_parametric=False,
        has_entities=False,
        entity_counts=None,
        has_ghosts=False,
        vol_bound_surfs=set(),
        part_vol_bound_surfs=set(),
        part_parent={},
        errors=errors,
        solver_codes=solver_codes,
    )


def parse_mesh(name: str, path: Path) -> ParsedMesh | None:
    ext = Path(name).suffix.lower()
    if ext not in MESH_EQUIV_EXTS:
        return None
    data = path.read_bytes()
    if ext == ".msh":
        return _parse_msh(data)
    if ext == ".inp":
        return _parse_inp(data)
    if ext == ".unv":
        return _parse_unv(data)
    if ext == ".vtk":
        return _parse_vtk_ascii(data)
    return None


def _bbox_close(ba: list[float], bb: list[float], tol: float) -> bool:
    return all(abs(x - y) <= tol for x, y in zip(ba, bb))


def _measure_close(ma: float, mb: float, rel: float = 0.02, abs_tol: float = 1e-9) -> bool:
    return abs(ma - mb) <= max(abs_tol, rel * max(abs(ma), abs(mb)))


def _count_close(na: int, nb: int) -> bool:
    if na <= 12:
        return max(1, na // 3) <= nb <= max(24, 3 * na)
    return 0.35 * na <= nb <= 3.0 * na


def mesh_equivalent(name: str, gold_path: Path, cand_path: Path) -> bool:
    """Return True iff `cand_path` is a valid, geometrically, topologically, physically,
    periodically, and partition-wise equivalent mesh to `gold_path`."""
    g = parse_mesh(name, gold_path)
    c = parse_mesh(name, cand_path)
    if g is None or c is None or not g.valid or not c.valid:
        return False

    # 1. Exact format, version, binary/ASCII, and parametric-coordinate parity
    if g.fmt_key != c.fmt_key or g.has_parametric != c.has_parametric:
        return False

    # 2. Exact highest dimension and positive-dimension presence parity
    if g.max_dim != c.max_dim or g.max_dim < 1:
        return False
    if {d for d in g.present_dims if d >= 1} != {d for d in c.present_dims if d >= 1}:
        return False

    # 3. Element polynomial order, completeness, solver code, and family parity per dimension
    if g.solver_codes and g.solver_codes != c.solver_codes:
        return False
    for d in sorted(d for d in g.present_dims if d >= 1):
        if g.dim_orders.get(d) != c.dim_orders.get(d):
            return False
        gf = g.dim_families.get(d, {})
        cf = c.dim_families.get(d, {})
        if d == 2:
            gtot = sum(gf.values())
            ctot = sum(cf.values())
            if gtot == 0 or ctot == 0:
                return False
            gq = gf.get("quad", 0) / gtot
            cq = cf.get("quad", 0) / ctot
            if gq == 0.0 and cq > 0.0:
                return False
            if gq >= 0.99 and cq < 0.85:
                return False
            if 0.0 < gq < 0.99 and cq < max(0.05, 0.5 * gq):
                return False
        elif d == 3:
            gtot = sum(gf.values())
            ctot = sum(cf.values())
            if gtot == 0 or ctot == 0:
                return False
            if set(gf) == {"tet"} and set(cf) != {"tet"}:
                return False
            if set(gf) == {"hex"} and set(cf) != {"hex"}:
                return False
            if any(k in gf for k in ("hex", "prism", "pyr")) and not any(k in cf for k in ("hex", "prism", "pyr")):
                return False

    # Curved high-order boundary fidelity
    if g.curved_mid_edges > 0 and c.curved_mid_edges == 0:
        return False

    # 4. Geometry: bounding box, total measure at max_dim, 2D surface area, connected components
    diag = max(1e-9, math.dist((g.bbox[0], g.bbox[1], g.bbox[2]), (g.bbox[3], g.bbox[4], g.bbox[5])))
    if not _bbox_close(g.bbox, c.bbox, max(1e-4, 1e-3 * diag)):
        return False
    if not _measure_close(g.dim_measures.get(g.max_dim, 0.0), c.dim_measures.get(c.max_dim, 0.0), rel=0.02):
        return False
    if g.max_dim == 3 and 2 in g.dim_measures:
        if not _measure_close(g.dim_measures[2], c.dim_measures.get(2, 0.0), rel=0.03):
            return False
    if g.top_components != c.top_components:
        return False

    # 5. CAD topology ($Entities counts for non-partitioned MSH 4.x)
    if g.has_entities and g.n_partitions == 0:
        if not c.has_entities or g.entity_counts != c.entity_counts:
            return False

    # 6. Physical groups: exact names/tags + per-group measure and bounding box
    if g.physical_names != c.physical_names:
        return False
    g_active_phys = {k for k, v in g.physical_stats.items() if v[0] > 0}
    c_active_phys = {k for k, v in c.physical_stats.items() if v[0] > 0}
    if g_active_phys != c_active_phys:
        return False
    for pk in g_active_phys:
        _gcnt, gmeas, gbb = g.physical_stats[pk]
        _ccnt, cmeas, cbb = c.physical_stats[pk]
        if gbb is not None and (cbb is None or not _bbox_close(gbb, cbb, max(1e-4, 1e-2 * diag))):
            return False
        if pk[0] >= 1 and gmeas > 0.0 and not _measure_close(gmeas, cmeas, rel=0.03):
            return False

    # 7. Periodic constraints: matching entity links and affine transforms (node pairs verified in parse)
    if set(g.periodic_links) != set(c.periodic_links):
        return False
    for lkey, (g_aff, g_np) in g.periodic_links.items():
        c_aff, c_np = c.periodic_links[lkey]
        if (g_np > 0) != (c_np > 0):
            return False
        if (g_aff is None) != (c_aff is None):
            return False
        if g_aff is not None and c_aff is not None:
            if len(g_aff) != len(c_aff) or any(abs(a - b) > 1e-5 for a, b in zip(g_aff, c_aff)):
                return False

    # 8. Mesh density & quality within tolerance
    if not _count_close(g.top_elem_count, c.top_elem_count):
        return False
    if not _count_close(g.n_nodes, c.n_nodes):
        return False
    if g.quality_mean is not None:
        if c.quality_mean is None or c.quality_mean < min(0.30, 0.65 * g.quality_mean):
            return False
    if g.quality_min is not None:
        if c.quality_min is None or c.quality_min <= 0.0 or c.quality_min < min(1e-4, 0.05 * g.quality_min):
            return False

    # 9. Partitioning invariants: partition count, ghost presence, balance, and contiguity
    if g.n_partitions != c.n_partitions or g.has_ghosts != c.has_ghosts:
        return False
    if g.n_partitions > 0:
        max_bal = max(2.0, 1.5 * (g.part_balance_ratio or 1.0))
        if c.part_balance_ratio is None or c.part_balance_ratio > max_bal:
            return False
        g_max_comp = max(g.part_components.values())
        c_max_comp = max(c.part_components.values())
        g_sum_comp = sum(g.part_components.values())
        c_sum_comp = sum(c.part_components.values())
        if c_max_comp > max(2, g_max_comp):
            return False
        if c_sum_comp > max(g.n_partitions + 1, g_sum_comp + max(1, g.n_partitions // 2)):
            return False

    return True


_MESHING_CMD_RX = re.compile(r"(?:^|\s)(?:-[23]|-part\b|-refine\b|-barycentric_refine\b|-reclassify\b|-reparam\b)")
_NON_MESH_CLI_RX = re.compile(r"(?:^|\s)(?:-0\b|-parse_and_exit\b|-convert\b|-combine\b|-check\b|-version\b|-info\b|-help\b)")
_STRICT_FMESH_PREFIXES = ("tf_", "ren_", "vis_only_empty")
_STRICT_FMESH_EXACT = frozenset({"per3d_transfinite", "per_api_getperiodic", "emb_api_getembedded"})


def allows_mesh_equivalence(c: Path, comp_name: str) -> bool:
    """True iff `(c, comp_name)` is an unstructured mesh-generation or partitioning output
    where an independent clean-room mesher/partitioner equivalence fallback is permitted.

    Fixed-input read/write conversions, deterministic geometry, structured transfinite grids,
    and non-mesh artifacts always return False (strict comparison only).
    """
    if Path(comp_name).suffix.lower() not in MESH_EQUIV_EXTS:
        return False
    fam = c.parent.name
    cname = c.name
    if fam in ("algo", "opt"):
        return True
    if fam == "fmt":
        if cname.endswith("_remesh"):
            return True
        if cname.startswith(("read_", "geo_", "unrolled_", "view_")):
            return False
        return True
    if fam == "suite":
        if "transfinite" in cname.lower() and "part" not in cname.lower():
            return False
        return True
    if fam == "f_mesh":
        if cname.startswith(_STRICT_FMESH_PREFIXES) or cname in _STRICT_FMESH_EXACT or cname.endswith("_errors"):
            return False
        return True
    if fam == "cli":
        if cname.startswith(("misc_", "0_", "parse_", "check_", "convert", "combine")):
            return False
        cmd_p = c / "cmd"
        if cmd_p.is_file():
            try:
                cmd = cmd_p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                return False
            if _NON_MESH_CLI_RX.search(cmd) and not _MESHING_CMD_RX.search(cmd):
                return False
            return bool(_MESHING_CMD_RX.search(cmd))
        return False
    return False


_GMSH_INFO_WARN_LINE = re.compile(rb"^(?:Info|Warning)\s*:")
_GMSH_ERROR_LINE = re.compile(rb"^Error\s*:")


def mesh_gen_log_equivalent(gold_log: Path, cand_log: Path, mask_fn) -> bool:
    """Compare terminal logs for a case where an independent mesher produced an equivalent mesh:
    Error presence and all non-Info/Warning script output lines (e.g. `step1_rc=0`) must match,
    and candidate output must be non-empty when gold output is non-empty."""
    try:
        ga = mask_fn(gold_log.read_bytes())
        ca = mask_fn(cand_log.read_bytes())
    except OSError:
        return False
    glines = [ln.strip() for ln in ga.splitlines() if ln.strip()]
    clines = [ln.strip() for ln in ca.splitlines() if ln.strip()]
    if bool(glines) != bool(clines):
        return False
    g_has_err = any(_GMSH_ERROR_LINE.match(ln) for ln in glines)
    c_has_err = any(_GMSH_ERROR_LINE.match(ln) for ln in clines)
    if g_has_err != c_has_err:
        return False
    g_non_info = [ln for ln in glines if not _GMSH_INFO_WARN_LINE.match(ln)]
    c_non_info = [ln for ln in clines if not _GMSH_INFO_WARN_LINE.match(ln)]
    return g_non_info == c_non_info
