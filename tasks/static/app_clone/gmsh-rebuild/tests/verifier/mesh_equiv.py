"""Principled geometric, topological, physical, quality, periodic, and partition equivalence
for independently generated unstructured meshes and partitioned meshes.

Called ONLY as a fallback after strict exact/numeric comparison (`compare.same_file`) fails
on eligible mesh-generation and partitioning cases (`algo`, `opt`, generated `fmt`, `suite`,
non-transfinite `f_mesh`, meshing `cli`). Fixed-input conversion/read-write cases, deterministic
geometry, structured transfinite grids, renumbering tests, and non-mesh outputs always stay strict.
"""
from __future__ import annotations

import atexit
import base64
import math
import os
import re
import shutil
import struct
import subprocess
import tempfile
import xml.etree.ElementTree as ET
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
    8: 2, 9: 2, 10: 2, 16: 2, 11: 2, 12: 2, 17: 2, 13: 2, 18: 2, 14: 2, 19: 2,
    26: 3, 20: 3, 21: 3, 36: 3, 39: 3, 29: 3, 32: 3, 137: 3, 92: 3, 99: 3, 90: 3, 111: 3, 118: 3, 125: 3,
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
    20, 22, 24, 32, 33, 39, 40, 41, 137,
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

# Orientation-aware ordered high-order edge interior node indices (from corner a -> corner b)
# verified directly against Gmsh 4.15.2 reference node tables across orders 2..4.
_HIGH_ORDER_EDGES: dict[int, tuple[tuple[int, int, tuple[int, ...]], ...]] = {
    # 1D lines
    8: ((0, 1, (2,)),),
    26: ((0, 1, (2, 3)),),
    27: ((0, 1, (2, 3, 4)),),
    28: ((0, 1, (2, 3, 4, 5)),),
    # 2D triangles (order 2, 3, 4 complete & incomplete)
    9: ((0, 1, (3,)), (1, 2, (4,)), (2, 0, (5,))),
    20: ((0, 1, (3, 4)), (1, 2, (5, 6)), (2, 0, (7, 8))),
    21: ((0, 1, (3, 4)), (1, 2, (5, 6)), (2, 0, (7, 8))),
    22: ((0, 1, (3, 4, 5)), (1, 2, (6, 7, 8)), (2, 0, (9, 10, 11))),
    23: ((0, 1, (3, 4, 5)), (1, 2, (6, 7, 8)), (2, 0, (9, 10, 11))),
    # 2D quadrangles (order 2, 3, 4 complete & incomplete)
    10: ((0, 1, (4,)), (1, 2, (5,)), (2, 3, (6,)), (3, 0, (7,))),
    16: ((0, 1, (4,)), (1, 2, (5,)), (2, 3, (6,)), (3, 0, (7,))),
    36: ((0, 1, (4, 5)), (1, 2, (6, 7)), (2, 3, (8, 9)), (3, 0, (10, 11))),
    39: ((0, 1, (4, 5)), (1, 2, (6, 7)), (2, 3, (8, 9)), (3, 0, (10, 11))),
    37: ((0, 1, (4, 5, 6)), (1, 2, (7, 8, 9)), (2, 3, (10, 11, 12)), (3, 0, (13, 14, 15))),
    40: ((0, 1, (4, 5, 6)), (1, 2, (7, 8, 9)), (2, 3, (10, 11, 12)), (3, 0, (13, 14, 15))),
    # 3D tetrahedra (order 2, 3, 4)
    11: ((0, 1, (4,)), (1, 2, (5,)), (2, 0, (6,)), (3, 0, (7,)), (2, 3, (8,)), (3, 1, (9,))),
    137: ((0, 1, (4, 5)), (1, 2, (6, 7)), (2, 0, (8, 9)), (3, 0, (10, 11)), (3, 2, (12, 13)), (3, 1, (14, 15))),
    29: ((0, 1, (4, 5)), (1, 2, (6, 7)), (2, 0, (8, 9)), (3, 0, (10, 11)), (3, 2, (12, 13)), (3, 1, (14, 15))),
    30: (
        (0, 1, (4, 5, 6)), (1, 2, (7, 8, 9)), (2, 0, (10, 11, 12)),
        (3, 0, (13, 14, 15)), (3, 2, (16, 17, 18)), (3, 1, (19, 20, 21)),
    ),
    # 3D hexahedra (order 2)
    17: (
        (0, 1, (8,)), (0, 3, (9,)), (0, 4, (10,)), (1, 2, (11,)),
        (1, 5, (12,)), (2, 3, (13,)), (2, 6, (14,)), (3, 7, (15,)),
        (4, 5, (16,)), (4, 7, (17,)), (5, 6, (18,)), (6, 7, (19,)),
    ),
    12: (
        (0, 1, (8,)), (0, 3, (9,)), (0, 4, (10,)), (1, 2, (11,)),
        (1, 5, (12,)), (2, 3, (13,)), (2, 6, (14,)), (3, 7, (15,)),
        (4, 5, (16,)), (4, 7, (17,)), (5, 6, (18,)), (6, 7, (19,)),
    ),
    # 3D prisms (order 2)
    18: (
        (0, 1, (6,)), (0, 2, (7,)), (0, 3, (8,)), (1, 2, (9,)),
        (1, 4, (10,)), (2, 5, (11,)), (3, 4, (12,)), (3, 5, (13,)), (4, 5, (14,)),
    ),
    13: (
        (0, 1, (6,)), (0, 2, (7,)), (0, 3, (8,)), (1, 2, (9,)),
        (1, 4, (10,)), (2, 5, (11,)), (3, 4, (12,)), (3, 5, (13,)), (4, 5, (14,)),
    ),
    # 3D pyramids (order 2)
    19: (
        (0, 1, (5,)), (0, 3, (6,)), (0, 4, (7,)), (1, 2, (8,)),
        (1, 4, (9,)), (2, 3, (10,)), (2, 4, (11,)), (3, 4, (12,)),
    ),
    14: (
        (0, 1, (5,)), (0, 3, (6,)), (0, 4, (7,)), (1, 2, (8,)),
        (1, 4, (9,)), (2, 3, (10,)), (2, 4, (11,)), (3, 4, (12,)),
    ),
}

# Shared 2D face interior nodes: (face_corner_indices, face_interior_indices)
_HIGH_ORDER_FACES: dict[int, tuple[tuple[tuple[int, ...], tuple[int, ...]], ...]] = {
    10: (((0, 1, 2, 3), (8,)),),
    21: (((0, 1, 2), (9,)),),
    23: (((0, 1, 2), (12, 13, 14)),),
    36: (((0, 1, 2, 3), (12, 13, 14, 15)),),
    37: (((0, 1, 2, 3), (16, 17, 18, 19, 20, 21, 22, 23, 24)),),
    29: (
        ((0, 1, 2), (16,)), ((0, 1, 3), (17,)), ((0, 2, 3), (18,)), ((1, 2, 3), (19,)),
    ),
    30: (
        ((0, 1, 2), (22, 23, 24)), ((0, 1, 3), (25, 26, 27)),
        ((0, 2, 3), (28, 29, 30)), ((1, 2, 3), (31, 32, 33)),
    ),
    12: (
        ((0, 1, 2, 3), (20,)), ((0, 1, 5, 4), (21,)), ((0, 3, 7, 4), (22,)),
        ((1, 2, 6, 5), (23,)), ((2, 3, 7, 6), (24,)), ((4, 5, 6, 7), (25,)),
    ),
    13: (
        ((0, 1, 4, 3), (15,)), ((0, 2, 5, 3), (16,)), ((1, 2, 5, 4), (17,)),
    ),
    14: (((0, 1, 2, 3), (13,)),),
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

_PRIMARY_CORNER_COUNT: dict[int, int] = {
    15: 1, 133: 1,
    **{t: 2 for t in _MSH_LINE_TYPES},
    **{t: 3 for t in _MSH_TRI_TYPES},
    **{t: 4 for t in _MSH_QUAD_TYPES},
    **{t: 4 for t in _MSH_TET_TYPES},
    **{t: 8 for t in _MSH_HEX_TYPES},
    **{t: 6 for t in _MSH_PRISM_TYPES},
    **{t: 5 for t in _MSH_PYR_TYPES},
    140: 4,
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

# Exact Gmsh 4.15.2 getVertex{INP,UNV,VTK} maps: solver_pos i -> canonical MSH vertex index map[i].
_SOLVER_NODE_MAP: dict[tuple[str, int], tuple[int, ...]] = {
    # INP
    ("inp", 8): (0, 2, 1),
    ("inp", 11): (0, 1, 2, 3, 4, 5, 6, 7, 9, 8),
    ("inp", 17): (0, 1, 2, 3, 4, 5, 6, 7, 8, 11, 13, 9, 16, 18, 19, 17, 10, 12, 14, 15),
    ("inp", 12): (0, 1, 2, 3, 4, 5, 6, 7, 8, 11, 13, 9, 16, 18, 19, 17, 10, 12, 14, 15, 26, 20, 25, 21, 23, 24, 22),
    ("inp", 18): (0, 1, 2, 3, 4, 5, 6, 9, 7, 12, 14, 13, 8, 10, 11),
    ("inp", 19): (0, 1, 2, 3, 4, 5, 8, 10, 6, 7, 9, 11, 12),
    # UNV
    ("unv", 8): (0, 2, 1),
    ("unv", 9): (0, 3, 1, 4, 2, 5),
    ("unv", 16): (0, 4, 1, 5, 2, 6, 3, 7),
    ("unv", 11): (0, 4, 1, 5, 2, 6, 7, 9, 8, 3),
    ("unv", 17): (0, 8, 1, 11, 2, 13, 3, 9, 10, 12, 14, 15, 4, 16, 5, 18, 6, 19, 7, 17),
    ("unv", 18): (0, 6, 1, 9, 2, 7, 8, 10, 11, 3, 12, 4, 14, 5, 13),
    # VTK
    ("vtk", 6): (0, 2, 1, 3, 5, 4),
    ("vtk", 11): (0, 1, 2, 3, 4, 5, 6, 7, 9, 8),
    ("vtk", 17): (0, 1, 2, 3, 4, 5, 6, 7, 8, 11, 13, 9, 16, 18, 19, 17, 10, 12, 14, 15),
    ("vtk", 12): (0, 1, 2, 3, 4, 5, 6, 7, 8, 11, 13, 9, 16, 18, 19, 17, 10, 12, 14, 15, 22, 23, 21, 24, 20, 25, 26),
    ("vtk", 18): (0, 1, 2, 3, 4, 5, 6, 9, 7, 12, 14, 13, 8, 10, 11),
    ("vtk", 13): (0, 1, 2, 3, 4, 5, 6, 9, 7, 12, 14, 13, 8, 10, 11, 15, 17, 16),
    # BDF (NASTRAN)
    ("bdf", 11): (0, 1, 2, 3, 4, 5, 6, 7, 9, 8),
    ("bdf", 17): (0, 1, 2, 3, 4, 5, 6, 7, 8, 11, 13, 9, 10, 12, 14, 15, 16, 18, 19, 17),
    ("bdf", 18): (0, 1, 2, 3, 4, 5, 6, 9, 7, 8, 10, 11, 12, 14, 13),
}

_BDF_TO_MSH: dict[tuple[str, int], int] = {
    ("CBAR", 2): 1, ("CROD", 2): 1, ("CBEAM", 2): 1,
    ("CBAR", 3): 8, ("CROD", 3): 8, ("CBEAM", 3): 8,
    ("CTRIA3", 3): 2, ("CTRIA6", 6): 9,
    ("CQUAD4", 4): 3, ("CQUAD8", 8): 16, ("CQUAD9", 9): 10,
    ("CTETRA", 4): 4, ("CTETRA", 10): 11,
    ("CHEXA", 8): 5, ("CHEXA", 20): 17,
    ("CPENTA", 6): 6, ("CPENTA", 15): 18,
    ("CPYRAM", 5): 7, ("CPYRAM", 13): 19,
}

MESH_EQUIV_EXTS = frozenset({
    ".msh", ".inp", ".unv", ".vtk", ".stl", ".bdf", ".off", ".su2", ".mesh", ".obj", ".ply2",
    ".wrl", ".x3d", ".key", ".vtu", ".pvtu",
    ".med", ".cgns", ".p3d", ".diff", ".ir3", ".mail", ".dat",
    ".neu", ".rad", ".tochnog", ".m", ".matlab", ".celum", ".celum_f", ".celum_s",
})

_INSPECT_UID = 10002
_GMSH_CONVERT_MAX_BYTES = 64 * 2**20
_GMSH_CONVERT_TIMEOUT = 60
_HDF5_MAGIC = b"\x89HDF\r\n\x1a\n"
_ADF_MAGIC = b"ADF "
_GMSH_CONVERT_EXTS = frozenset({".med", ".cgns", ".p3d", ".diff", ".ir3", ".mail", ".dat"})
_FORMAT_TO_EXT: dict[str, str] = {
    "auto": ".msh", "msh": ".msh", "msh1": ".msh", "msh2": ".msh", "msh22": ".msh",
    "msh3": ".msh", "msh4": ".msh", "msh40": ".msh", "msh41": ".msh",
    "unv": ".unv", "vtk": ".vtk", "wrl": ".wrl", "mail": ".mail", "stl": ".stl",
    "p3d": ".p3d", "mesh": ".mesh", "bdf": ".bdf", "cgns": ".cgns", "med": ".med",
    "diff": ".diff", "ir3": ".ir3", "inp": ".inp", "ply2": ".ply2", "celum": ".celum",
    "su2": ".su2", "x3d": ".x3d", "dat": ".dat", "neu": ".neu", "m": ".m",
    "key": ".key", "off": ".off", "rad": ".rad", "obj": ".obj", "tochnog": ".tochnog",
    "vtu": ".vtu", "pvtu": ".pvtu", "matlab": ".matlab",
}
_FMT_OUT_RX = re.compile(r"-format\s+([A-Za-z0-9_]+)\b.*?-o\s+([^\s;|&]+)")
_FLOAT_TOKEN_RX = re.compile(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?")
_INT_TOKEN_RX = re.compile(r"[-+]?\d+")


def _infer_mesh_ext(name: str, path: Path | None = None, cmd: str = "") -> str:
    """Resolve the effective mesh extension for `name`, supporting suffix-less `-format <fmt> -o <name>`
    outputs such as `cli_formats`'s `out_msh41`, `out_vtk`, etc."""
    ext = Path(name).suffix.lower()
    if ext:
        return ext
    base = Path(name).name
    if cmd:
        for m in _FMT_OUT_RX.finditer(cmd):
            fmt_tok, out_tok = m.group(1).lower(), Path(m.group(2).strip("'\"")).name
            if out_tok == base and fmt_tok in _FORMAT_TO_EXT:
                return _FORMAT_TO_EXT[fmt_tok]
    if base.startswith("out_"):
        fmt_tok = base[4:].lower()
        if fmt_tok in _FORMAT_TO_EXT:
            return _FORMAT_TO_EXT[fmt_tok]
    if path is not None and path.is_file():
        try:
            head = path.read_bytes()[:256]
        except OSError:
            return ""
        hs = head.lstrip()
        if hs.startswith((b"$MeshFormat", b"$NOD")):
            return ".msh"
        if hs.startswith(b"# vtk DataFile"):
            return ".vtk"
        if hs.startswith(b"NDIME="):
            return ".su2"
        if hs.startswith(b"OFF\n") or hs.startswith(b"OFF\r\n"):
            return ".off"
        if hs.startswith(b"MeshVersionFormatted"):
            return ".mesh"
        if hs.startswith(b"#VRML"):
            return ".wrl"
        if hs.startswith(b"<X3D") or b"<X3D" in hs[:128]:
            return ".x3d"
        if hs.startswith(b"*KEYWORD"):
            return ".key"
        if hs.startswith(b"#RADIOSS"):
            return ".rad"
        if hs.startswith(b"CONTROL_INFO"):
            return ".neu"
        if hs.startswith((b"*HEADING", b"*Heading", b"*NODE", b"*Node")):
            return ".inp"
        if hs.startswith((b"BEGIN BULK", b"GRID ", b"GRID*")):
            return ".bdf"
        if hs.startswith(b"solid ") or hs.startswith(b"solid\n"):
            return ".stl"
    return ""


def _solver_to_msh_nodes(fmt: str, mtype: int, ns: list[int]) -> list[int]:
    """Convert solver-native node ordering (UNV/INP/VTK) to canonical MSH vertex ordering."""
    perm = _SOLVER_NODE_MAP.get((fmt, mtype))
    if perm is None or len(perm) != len(ns):
        return ns
    out = [0] * len(ns)
    for i, msh_idx in enumerate(perm):
        out[msh_idx] = ns[i]
    return out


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
    return min(1.0, (12.0 * ((3.0 * vol) ** (2.0 / 3.0))) / sum_l2)


def _tri6_shape_grad(u: float, v: float) -> tuple[tuple[float, float], ...]:
    l0 = 1.0 - u - v
    d0 = 1.0 - 4.0 * l0
    return (
        (d0, d0),
        (4.0 * u - 1.0, 0.0),
        (0.0, 4.0 * v - 1.0),
        (4.0 * (l0 - u), -4.0 * u),
        (4.0 * v, 4.0 * u),
        (-4.0 * v, 4.0 * (l0 - v)),
    )


_TRI6_SAMPLE_PTS = (
    (0.0, 0.0), (1.0, 0.0), (0.0, 1.0),
    (0.5, 0.0), (0.5, 0.5), (0.0, 0.5),
    (1.0 / 3.0, 1.0 / 3.0),
    (1.0 / 6.0, 1.0 / 6.0), (2.0 / 3.0, 1.0 / 6.0), (1.0 / 6.0, 2.0 / 3.0),
)
_TRI6_GRAD_TABLES = tuple(
    tuple((k, du, dv) for k, (du, dv) in enumerate(_tri6_shape_grad(u, v)) if du or dv)
    for u, v in _TRI6_SAMPLE_PTS
)


def _tri6_min_jacobian(pts: list[tuple[float, float, float]]) -> float:
    """Minimum signed isoparametric surface Jacobian of a Gmsh type-9 6-node triangle."""
    p0, p1, p2 = pts[0], pts[1], pts[2]
    ax, ay, az = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
    bx, by, bz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
    rx, ry, rz = ay * bz - az * by, az * bx - ax * bz, ax * by - ay * bx
    rnorm = math.sqrt(rx * rx + ry * ry + rz * rz)
    if rnorm <= 1e-30:
        return 0.0
    inv_r = 1.0 / rnorm
    rx, ry, rz = rx * inv_r, ry * inv_r, rz * inv_r
    min_det = math.inf
    for row in _TRI6_GRAD_TABLES:
        ux = uy = uz = vx = vy = vz = 0.0
        for k, du, dv in row:
            px, py, pz = pts[k]
            if du:
                ux += du * px
                uy += du * py
                uz += du * pz
            if dv:
                vx += dv * px
                vy += dv * py
                vz += dv * pz
        nx = uy * vz - uz * vy
        ny = uz * vx - ux * vz
        nz = ux * vy - uy * vx
        det = nx * rx + ny * ry + nz * rz
        if det < min_det:
            min_det = det
    return min_det


def _hex8_min_jacobian(pts: list[tuple[float, float, float]]) -> float:
    """Minimum signed trilinear Jacobian determinant of a Gmsh type-5 8-node hexahedron
    on [0,1]^3 at all 8 corners, 6 face centers, and element center."""
    # Canonical Gmsh hex corners on [0,1]^3:
    # 0:(0,0,0), 1:(1,0,0), 2:(1,1,0), 3:(0,1,0), 4:(0,0,1), 5:(1,0,1), 6:(1,1,1), 7:(0,1,1)
    samples = (
        (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0),
        (0.0, 0.0, 1.0), (1.0, 0.0, 1.0), (1.0, 1.0, 1.0), (0.0, 1.0, 1.0),
        (0.5, 0.5, 0.0), (0.5, 0.5, 1.0), (0.5, 0.0, 0.5),
        (0.5, 1.0, 0.5), (0.0, 0.5, 0.5), (1.0, 0.5, 0.5),
        (0.5, 0.5, 0.5),
    )
    min_det = math.inf
    p0, p1, p2, p3, p4, p5, p6, p7 = pts[0], pts[1], pts[2], pts[3], pts[4], pts[5], pts[6], pts[7]
    for u, v, w in samples:
        u1, v1, w1 = 1.0 - u, 1.0 - v, 1.0 - w
        du0, du1, du2, du3 = -v1 * w1, v1 * w1, v * w1, -v * w1
        du4, du5, du6, du7 = -v1 * w, v1 * w, v * w, -v * w
        dv0, dv1, dv2, dv3 = -u1 * w1, -u * w1, u * w1, u1 * w1
        dv4, dv5, dv6, dv7 = -u1 * w, -u * w, u * w, u1 * w
        dw0, dw1, dw2, dw3 = -u1 * v1, -u * v1, -u * v, -u1 * v
        dw4, dw5, dw6, dw7 = u1 * v1, u * v1, u * v, u1 * v
        ux = du0 * p0[0] + du1 * p1[0] + du2 * p2[0] + du3 * p3[0] + du4 * p4[0] + du5 * p5[0] + du6 * p6[0] + du7 * p7[0]
        uy = du0 * p0[1] + du1 * p1[1] + du2 * p2[1] + du3 * p3[1] + du4 * p4[1] + du5 * p5[1] + du6 * p6[1] + du7 * p7[1]
        uz = du0 * p0[2] + du1 * p1[2] + du2 * p2[2] + du3 * p3[2] + du4 * p4[2] + du5 * p5[2] + du6 * p6[2] + du7 * p7[2]
        vx = dv0 * p0[0] + dv1 * p1[0] + dv2 * p2[0] + dv3 * p3[0] + dv4 * p4[0] + dv5 * p5[0] + dv6 * p6[0] + dv7 * p7[0]
        vy = dv0 * p0[1] + dv1 * p1[1] + dv2 * p2[1] + dv3 * p3[1] + dv4 * p4[1] + dv5 * p5[1] + dv6 * p6[1] + dv7 * p7[1]
        vz = dv0 * p0[2] + dv1 * p1[2] + dv2 * p2[2] + dv3 * p3[2] + dv4 * p4[2] + dv5 * p5[2] + dv6 * p6[2] + dv7 * p7[2]
        wx = dw0 * p0[0] + dw1 * p1[0] + dw2 * p2[0] + dw3 * p3[0] + dw4 * p4[0] + dw5 * p5[0] + dw6 * p6[0] + dw7 * p7[0]
        wy = dw0 * p0[1] + dw1 * p1[1] + dw2 * p2[1] + dw3 * p3[1] + dw4 * p4[1] + dw5 * p5[1] + dw6 * p6[1] + dw7 * p7[1]
        wz = dw0 * p0[2] + dw1 * p1[2] + dw2 * p2[2] + dw3 * p3[2] + dw4 * p4[2] + dw5 * p5[2] + dw6 * p6[2] + dw7 * p7[2]
        det = ux * (vy * wz - vz * wy) - uy * (vx * wz - vz * wx) + uz * (vx * wy - vy * wx)
        if det < min_det:
            min_det = det
    return min_det


def _prism6_min_jacobian(pts: list[tuple[float, float, float]]) -> float:
    """Minimum signed wedge Jacobian determinant of a Gmsh type-6 6-node prism."""
    samples = (
        (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0),
        (0.0, 0.0, 1.0), (1.0, 0.0, 1.0), (0.0, 1.0, 1.0),
        (1.0 / 3.0, 1.0 / 3.0, 0.0), (1.0 / 3.0, 1.0 / 3.0, 1.0),
        (0.5, 0.0, 0.5), (0.5, 0.5, 0.5), (0.0, 0.5, 0.5),
        (1.0 / 3.0, 1.0 / 3.0, 0.5),
    )
    min_det = math.inf
    p0, p1, p2, p3, p4, p5 = pts[0], pts[1], pts[2], pts[3], pts[4], pts[5]
    for u, v, w in samples:
        l0 = 1.0 - u - v
        w1 = 1.0 - w
        ux = -w1 * p0[0] + w1 * p1[0] - w * p3[0] + w * p4[0]
        uy = -w1 * p0[1] + w1 * p1[1] - w * p3[1] + w * p4[1]
        uz = -w1 * p0[2] + w1 * p1[2] - w * p3[2] + w * p4[2]
        vx = -w1 * p0[0] + w1 * p2[0] - w * p3[0] + w * p5[0]
        vy = -w1 * p0[1] + w1 * p2[1] - w * p3[1] + w * p5[1]
        vz = -w1 * p0[2] + w1 * p2[2] - w * p3[2] + w * p5[2]
        wx = -l0 * p0[0] - u * p1[0] - v * p2[0] + l0 * p3[0] + u * p4[0] + v * p5[0]
        wy = -l0 * p0[1] - u * p1[1] - v * p2[1] + l0 * p3[1] + u * p4[1] + v * p5[1]
        wz = -l0 * p0[2] - u * p1[2] - v * p2[2] + l0 * p3[2] + u * p4[2] + v * p5[2]
        det = ux * (vy * wz - vz * wy) - uy * (vx * wz - vz * wx) + uz * (vx * wy - vy * wx)
        if det < min_det:
            min_det = det
    return min_det


def _pyr5_min_jacobian(pts: list[tuple[float, float, float]]) -> float:
    """Minimum signed corner Jacobian of a Gmsh type-7 5-node pyramid (base 0-1-2-3 CCW, apex 4)."""
    p0, p1, p2, p3, p4 = pts[0], pts[1], pts[2], pts[3], pts[4]
    return 6.0 * min(
        _tet_signed_vol(p0, p1, p3, p4),
        _tet_signed_vol(p1, p2, p0, p4),
        _tet_signed_vol(p2, p3, p1, p4),
        _tet_signed_vol(p3, p0, p2, p4),
    )


def _invert_small_matrix(mat: list[list[float]]) -> list[list[float]]:
    n = len(mat)
    aug = [list(map(float, row)) + [1.0 if i == j else 0.0 for j in range(n)] for i, row in enumerate(mat)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(aug[r][col]))
        if abs(aug[piv][col]) < 1e-12:
            raise ValueError(f"singular Vandermonde at col {col}")
        aug[col], aug[piv] = aug[piv], aug[col]
        d = aug[col][col]
        aug[col] = [x / d for x in aug[col]]
        for r in range(n):
            if r != col and aug[r][col] != 0.0:
                f = aug[r][col]
                aug[r] = [aug[r][k] - f * aug[col][k] for k in range(2 * n)]
    return [row[n:] for row in aug]


_HO_GRAD_CACHE: dict[int, tuple[int, tuple]] = {}


def _ho_grad_table(etype: int) -> tuple[int, tuple] | None:
    """Lazily compute and cache exact Lagrange shape-function gradient tables for higher-order
    2D and 3D element types (orders 2..4, complete & incomplete)."""
    cached = _HO_GRAD_CACHE.get(etype)
    if cached is not None:
        return cached

    spec_2d: dict[int, tuple[list[tuple[float, float]], list[tuple[int, int]], list[tuple[float, float]]]] = {
        20: (
            [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (1 / 3, 0.0), (2 / 3, 0.0), (2 / 3, 1 / 3), (1 / 3, 2 / 3), (0.0, 2 / 3), (0.0, 1 / 3)],
            [(0, 0), (1, 0), (0, 1), (2, 0), (1, 1), (0, 2), (3, 0), (2, 1), (0, 3)],
            [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (1 / 3, 0.0), (2 / 3, 0.0), (2 / 3, 1 / 3), (1 / 3, 2 / 3), (0.0, 2 / 3), (0.0, 1 / 3), (1 / 3, 1 / 3), (0.5, 0.0), (0.5, 0.5), (0.0, 0.5)],
        ),
        21: (
            [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (1 / 3, 0.0), (2 / 3, 0.0), (2 / 3, 1 / 3), (1 / 3, 2 / 3), (0.0, 2 / 3), (0.0, 1 / 3), (1 / 3, 1 / 3)],
            [(i, j) for i in range(4) for j in range(4 - i)],
            [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (1 / 3, 0.0), (2 / 3, 0.0), (2 / 3, 1 / 3), (1 / 3, 2 / 3), (0.0, 2 / 3), (0.0, 1 / 3), (1 / 3, 1 / 3), (0.5, 0.0), (0.5, 0.5), (0.0, 0.5), (1 / 6, 1 / 6), (2 / 3, 1 / 6), (1 / 6, 2 / 3)],
        ),
        22: (
            [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (0.25, 0.0), (0.5, 0.0), (0.75, 0.0), (0.75, 0.25), (0.5, 0.5), (0.25, 0.75), (0.0, 0.75), (0.0, 0.5), (0.0, 0.25)],
            [(0, 0), (1, 0), (0, 1), (2, 0), (1, 1), (0, 2), (3, 0), (2, 1), (0, 3), (4, 0), (3, 1), (0, 4)],
            [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (0.25, 0.0), (0.5, 0.0), (0.75, 0.0), (0.75, 0.25), (0.5, 0.5), (0.25, 0.75), (0.0, 0.75), (0.0, 0.5), (0.0, 0.25), (0.25, 0.25), (0.5, 0.25), (0.25, 0.5), (1 / 3, 1 / 3)],
        ),
        23: (
            [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (0.25, 0.0), (0.5, 0.0), (0.75, 0.0), (0.75, 0.25), (0.5, 0.5), (0.25, 0.75), (0.0, 0.75), (0.0, 0.5), (0.0, 0.25), (0.25, 0.25), (0.5, 0.25), (0.25, 0.5)],
            [(i, j) for i in range(5) for j in range(5 - i)],
            [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (0.25, 0.0), (0.5, 0.0), (0.75, 0.0), (0.75, 0.25), (0.5, 0.5), (0.25, 0.75), (0.0, 0.75), (0.0, 0.5), (0.0, 0.25), (0.25, 0.25), (0.5, 0.25), (0.25, 0.5), (1 / 3, 1 / 3), (0.125, 0.125), (0.75, 0.125), (0.125, 0.75)],
        ),
        16: (
            [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (0.5, 0.0), (1.0, 0.5), (0.5, 1.0), (0.0, 0.5)],
            [(0, 0), (1, 0), (0, 1), (2, 0), (1, 1), (0, 2), (2, 1), (1, 2)],
            [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (0.5, 0.0), (1.0, 0.5), (0.5, 1.0), (0.0, 0.5), (0.5, 0.5), (0.25, 0.25), (0.75, 0.25), (0.75, 0.75), (0.25, 0.75)],
        ),
        10: (
            [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (0.5, 0.0), (1.0, 0.5), (0.5, 1.0), (0.0, 0.5), (0.5, 0.5)],
            [(i, j) for i in range(3) for j in range(3)],
            [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (0.5, 0.0), (1.0, 0.5), (0.5, 1.0), (0.0, 0.5), (0.5, 0.5), (0.25, 0.25), (0.75, 0.25), (0.75, 0.75), (0.25, 0.75)],
        ),
        39: (
            [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (1 / 3, 0.0), (2 / 3, 0.0), (1.0, 1 / 3), (1.0, 2 / 3), (2 / 3, 1.0), (1 / 3, 1.0), (0.0, 2 / 3), (0.0, 1 / 3)],
            [(0, 0), (1, 0), (0, 1), (2, 0), (1, 1), (0, 2), (3, 0), (2, 1), (1, 2), (0, 3), (3, 1), (1, 3)],
            [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (1 / 3, 0.0), (2 / 3, 0.0), (1.0, 1 / 3), (1.0, 2 / 3), (2 / 3, 1.0), (1 / 3, 1.0), (0.0, 2 / 3), (0.0, 1 / 3), (1 / 3, 1 / 3), (2 / 3, 1 / 3), (2 / 3, 2 / 3), (1 / 3, 2 / 3), (0.5, 0.5)],
        ),
        36: (
            [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (1 / 3, 0.0), (2 / 3, 0.0), (1.0, 1 / 3), (1.0, 2 / 3), (2 / 3, 1.0), (1 / 3, 1.0), (0.0, 2 / 3), (0.0, 1 / 3), (1 / 3, 1 / 3), (2 / 3, 1 / 3), (2 / 3, 2 / 3), (1 / 3, 2 / 3)],
            [(i, j) for i in range(4) for j in range(4)],
            [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (1 / 3, 0.0), (2 / 3, 0.0), (1.0, 1 / 3), (1.0, 2 / 3), (2 / 3, 1.0), (1 / 3, 1.0), (0.0, 2 / 3), (0.0, 1 / 3), (1 / 3, 1 / 3), (2 / 3, 1 / 3), (2 / 3, 2 / 3), (1 / 3, 2 / 3), (0.5, 0.5)],
        ),
        40: (
            [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (0.25, 0.0), (0.5, 0.0), (0.75, 0.0), (1.0, 0.25), (1.0, 0.5), (1.0, 0.75), (0.75, 1.0), (0.5, 1.0), (0.25, 1.0), (0.0, 0.75), (0.0, 0.5), (0.0, 0.25)],
            [(0, 0), (1, 0), (0, 1), (2, 0), (1, 1), (0, 2), (3, 0), (2, 1), (1, 2), (0, 3), (4, 0), (3, 1), (1, 3), (0, 4), (4, 1), (1, 4)],
            [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (0.25, 0.0), (0.5, 0.0), (0.75, 0.0), (1.0, 0.25), (1.0, 0.5), (1.0, 0.75), (0.75, 1.0), (0.5, 1.0), (0.25, 1.0), (0.0, 0.75), (0.0, 0.5), (0.0, 0.25), (0.25, 0.25), (0.75, 0.25), (0.75, 0.75), (0.25, 0.75), (0.5, 0.5)],
        ),
        37: (
            [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (0.25, 0.0), (0.5, 0.0), (0.75, 0.0), (1.0, 0.25), (1.0, 0.5), (1.0, 0.75), (0.75, 1.0), (0.5, 1.0), (0.25, 1.0), (0.0, 0.75), (0.0, 0.5), (0.0, 0.25), (0.25, 0.25), (0.75, 0.25), (0.75, 0.75), (0.25, 0.75), (0.5, 0.25), (0.75, 0.5), (0.5, 0.75), (0.25, 0.5), (0.5, 0.5)],
            [(i, j) for i in range(5) for j in range(5)],
            [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (0.25, 0.0), (0.5, 0.0), (0.75, 0.0), (1.0, 0.25), (1.0, 0.5), (1.0, 0.75), (0.75, 1.0), (0.5, 1.0), (0.25, 1.0), (0.0, 0.75), (0.0, 0.5), (0.0, 0.25), (0.25, 0.25), (0.75, 0.25), (0.75, 0.75), (0.25, 0.75), (0.5, 0.25), (0.75, 0.5), (0.5, 0.75), (0.25, 0.5), (0.5, 0.5)],
        ),
    }
    if etype in spec_2d:
        ref_pts, mons, samp_pts = spec_2d[etype]
        n = len(ref_pts)
        vmat = [[(u ** i) * (v ** j) for i, j in mons] for u, v in ref_pts]
        inv_v = _invert_small_matrix(vmat)
        rows = []
        for su, sv in samp_pts:
            dm_du = [i * (su ** (i - 1)) * (sv ** j) if i > 0 else 0.0 for i, j in mons]
            dm_dv = [j * (su ** i) * (sv ** (j - 1)) if j > 0 else 0.0 for i, j in mons]
            row = []
            for k in range(n):
                du = sum(dm_du[m] * inv_v[m][k] for m in range(n))
                dv = sum(dm_dv[m] * inv_v[m][k] for m in range(n))
                if abs(du) > 1e-15 or abs(dv) > 1e-15:
                    row.append((k, du, dv))
            rows.append(tuple(row))
        res = (2, tuple(rows))
        _HO_GRAD_CACHE[etype] = res
        return res

    tet16_pts = [
        (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0),
        (1 / 3, 0.0, 0.0), (2 / 3, 0.0, 0.0), (2 / 3, 1 / 3, 0.0), (1 / 3, 2 / 3, 0.0),
        (0.0, 2 / 3, 0.0), (0.0, 1 / 3, 0.0), (0.0, 0.0, 2 / 3), (0.0, 0.0, 1 / 3),
        (0.0, 1 / 3, 2 / 3), (0.0, 2 / 3, 1 / 3), (1 / 3, 0.0, 2 / 3), (2 / 3, 0.0, 1 / 3),
    ]
    tet20_pts = tet16_pts + [
        (1 / 3, 1 / 3, 0.0), (1 / 3, 0.0, 1 / 3), (0.0, 1 / 3, 1 / 3), (1 / 3, 1 / 3, 1 / 3),
    ]
    tet35_pts = [
        (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0),
        (0.25, 0.0, 0.0), (0.5, 0.0, 0.0), (0.75, 0.0, 0.0),
        (0.75, 0.25, 0.0), (0.5, 0.5, 0.0), (0.25, 0.75, 0.0),
        (0.0, 0.75, 0.0), (0.0, 0.5, 0.0), (0.0, 0.25, 0.0),
        (0.0, 0.0, 0.75), (0.0, 0.0, 0.5), (0.0, 0.0, 0.25),
        (0.0, 0.25, 0.75), (0.0, 0.5, 0.5), (0.0, 0.75, 0.25),
        (0.25, 0.0, 0.75), (0.5, 0.0, 0.5), (0.75, 0.0, 0.25),
        (0.25, 0.25, 0.0), (0.25, 0.5, 0.0), (0.5, 0.25, 0.0),
        (0.25, 0.0, 0.25), (0.5, 0.0, 0.25), (0.25, 0.0, 0.5),
        (0.0, 0.25, 0.25), (0.0, 0.25, 0.5), (0.0, 0.5, 0.25),
        (0.25, 0.25, 0.5), (0.5, 0.25, 0.25), (0.25, 0.5, 0.25),
        (0.25, 0.25, 0.25),
    ]
    hex20_pts = [
        (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0),
        (0.0, 0.0, 1.0), (1.0, 0.0, 1.0), (1.0, 1.0, 1.0), (0.0, 1.0, 1.0),
        (0.5, 0.0, 0.0), (0.0, 0.5, 0.0), (0.0, 0.0, 0.5), (1.0, 0.5, 0.0),
        (1.0, 0.0, 0.5), (0.5, 1.0, 0.0), (1.0, 1.0, 0.5), (0.0, 1.0, 0.5),
        (0.5, 0.0, 1.0), (0.0, 0.5, 1.0), (1.0, 0.5, 1.0), (0.5, 1.0, 1.0),
    ]
    hex27_pts = hex20_pts + [
        (0.5, 0.5, 0.0), (0.5, 0.0, 0.5), (0.0, 0.5, 0.5),
        (1.0, 0.5, 0.5), (0.5, 1.0, 0.5), (0.5, 0.5, 1.0), (0.5, 0.5, 0.5),
    ]
    pri15_pts = [
        (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0),
        (0.0, 0.0, 1.0), (1.0, 0.0, 1.0), (0.0, 1.0, 1.0),
        (0.5, 0.0, 0.0), (0.0, 0.5, 0.0), (0.0, 0.0, 0.5),
        (0.5, 0.5, 0.0), (1.0, 0.0, 0.5), (0.0, 1.0, 0.5),
        (0.5, 0.0, 1.0), (0.0, 0.5, 1.0), (0.5, 0.5, 1.0),
    ]
    pri18_pts = pri15_pts + [(0.5, 0.0, 0.5), (0.0, 0.5, 0.5), (0.5, 0.5, 0.5)]

    spec_3d: dict[int, tuple[list[tuple[float, float, float]], list[tuple[int, int, int]], list[tuple[float, float, float]]]] = {
        137: (
            tet16_pts,
            [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1), (2, 0, 0), (1, 1, 0), (0, 2, 0), (1, 0, 1), (0, 1, 1), (0, 0, 2), (3, 0, 0), (0, 3, 0), (0, 0, 3), (2, 1, 0), (2, 0, 1), (0, 2, 1)],
            tet20_pts + [(0.25, 0.25, 0.25)],
        ),
        29: (
            tet20_pts,
            [(i, j, k) for i in range(4) for j in range(4 - i) for k in range(4 - i - j)],
            tet20_pts + [(0.25, 0.25, 0.25)],
        ),
        30: (
            tet35_pts,
            [(i, j, k) for i in range(5) for j in range(5 - i) for k in range(5 - i - j)],
            tet35_pts,
        ),
        17: (
            hex20_pts,
            [(i, j, k) for i in range(3) for j in range(3) for k in range(3) if (i == 2) + (j == 2) + (k == 2) <= 1],
            hex27_pts,
        ),
        12: (
            hex27_pts,
            [(i, j, k) for i in range(3) for j in range(3) for k in range(3)],
            hex27_pts,
        ),
        18: (
            pri15_pts,
            [(i, j, k) for k in range(3) for i in range(3) for j in range(3 - i) if not (k == 2 and i + j == 2)],
            pri18_pts + [(1 / 3, 1 / 3, 0.0), (1 / 3, 1 / 3, 0.5), (1 / 3, 1 / 3, 1.0)],
        ),
        13: (
            pri18_pts,
            [(i, j, k) for k in range(3) for i in range(3) for j in range(3 - i)],
            pri18_pts + [(1 / 3, 1 / 3, 0.0), (1 / 3, 1 / 3, 0.5), (1 / 3, 1 / 3, 1.0)],
        ),
    }
    if etype in spec_3d:
        ref_pts3, mons3, samp_pts3 = spec_3d[etype]
        n = len(ref_pts3)
        vmat = [[(u ** i) * (v ** j) * (w ** k) for i, j, k in mons3] for u, v, w in ref_pts3]
        inv_v = _invert_small_matrix(vmat)
        rows = []
        for su, sv, sw in samp_pts3:
            dm_du = [i * (su ** (i - 1)) * (sv ** j) * (sw ** k) if i > 0 else 0.0 for i, j, k in mons3]
            dm_dv = [j * (su ** i) * (sv ** (j - 1)) * (sw ** k) if j > 0 else 0.0 for i, j, k in mons3]
            dm_dw = [k * (su ** i) * (sv ** j) * (sw ** (k - 1)) if k > 0 else 0.0 for i, j, k in mons3]
            row = []
            for idx in range(n):
                du = sum(dm_du[m] * inv_v[m][idx] for m in range(n))
                dv = sum(dm_dv[m] * inv_v[m][idx] for m in range(n))
                dw = sum(dm_dw[m] * inv_v[m][idx] for m in range(n))
                if abs(du) > 1e-15 or abs(dv) > 1e-15 or abs(dw) > 1e-15:
                    row.append((idx, du, dv, dw))
            rows.append(tuple(row))
        res = (3, tuple(rows))
        _HO_GRAD_CACHE[etype] = res
        return res
    return None


def _ho_min_jacobian(etype: int, pts: list[tuple[float, float, float]]) -> float | None:
    """Minimum signed isoparametric Jacobian for supported higher-order 2D/3D elements."""
    if etype == 9:
        return _tri6_min_jacobian(pts)
    if etype == 11:
        return _tet10_min_jacobian(pts)
    entry = _ho_grad_table(etype)
    if entry is None:
        return None
    dim, table = entry
    if dim == 2:
        if etype in _MSH_QUAD_TYPES:
            p0, p1, p2, p3 = pts[0], pts[1], pts[2], pts[3]
            ax, ay, az = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
            bx, by, bz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
            cx, cy, cz = p3[0] - p0[0], p3[1] - p0[1], p3[2] - p0[2]
            rx = (ay * bz - az * by) + (by * cz - bz * cy)
            ry = (az * bx - ax * bz) + (bz * cx - bx * cz)
            rz = (ax * by - ay * bx) + (bx * cy - by * cx)
        else:
            p0, p1, p2 = pts[0], pts[1], pts[2]
            ax, ay, az = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
            bx, by, bz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
            rx, ry, rz = ay * bz - az * by, az * bx - ax * bz, ax * by - ay * bx
        rnorm = math.sqrt(rx * rx + ry * ry + rz * rz)
        if rnorm <= 1e-30:
            return 0.0
        inv_r = 1.0 / rnorm
        rx, ry, rz = rx * inv_r, ry * inv_r, rz * inv_r
        min_det = math.inf
        for row in table:
            ux = uy = uz = vx = vy = vz = 0.0
            for k, du, dv in row:
                px, py, pz = pts[k]
                ux += du * px
                uy += du * py
                uz += du * pz
                vx += dv * px
                vy += dv * py
                vz += dv * pz
            nx = uy * vz - uz * vy
            ny = uz * vx - ux * vz
            nz = ux * vy - uy * vx
            det = nx * rx + ny * ry + nz * rz
            if det < min_det:
                min_det = det
        return min_det
    min_det = math.inf
    for row in table:
        ux = uy = uz = vx = vy = vz = wx = wy = wz = 0.0
        for k, du, dv, dw in row:
            px, py, pz = pts[k]
            ux += du * px
            uy += du * py
            uz += du * pz
            vx += dv * px
            vy += dv * py
            vz += dv * pz
            wx += dw * px
            wy += dw * py
            wz += dw * pz
        det = ux * (vy * wz - vz * wy) - uy * (vx * wz - vz * wx) + uz * (vx * wy - vy * wx)
        if det < min_det:
            min_det = det
    return min_det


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


def _hex8_min_jacobian(pts: list[tuple[float, float, float]]) -> float:
    """Minimum signed trilinear Jacobian determinant of a Gmsh type-5 8-node hexahedron
    on [0,1]^3 at all 8 corners, 6 face centers, and element center."""
    # Canonical Gmsh hex corners on [0,1]^3:
    # 0:(0,0,0), 1:(1,0,0), 2:(1,1,0), 3:(0,1,0), 4:(0,0,1), 5:(1,0,1), 6:(1,1,1), 7:(0,1,1)
    samples = (
        (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0),
        (0.0, 0.0, 1.0), (1.0, 0.0, 1.0), (1.0, 1.0, 1.0), (0.0, 1.0, 1.0),
        (0.5, 0.5, 0.0), (0.5, 0.5, 1.0), (0.5, 0.0, 0.5),
        (0.5, 1.0, 0.5), (0.0, 0.5, 0.5), (1.0, 0.5, 0.5),
        (0.5, 0.5, 0.5),
    )
    min_det = math.inf
    p0, p1, p2, p3, p4, p5, p6, p7 = pts[0], pts[1], pts[2], pts[3], pts[4], pts[5], pts[6], pts[7]
    for u, v, w in samples:
        u1, v1, w1 = 1.0 - u, 1.0 - v, 1.0 - w
        du0, du1, du2, du3 = -v1 * w1, v1 * w1, v * w1, -v * w1
        du4, du5, du6, du7 = -v1 * w, v1 * w, v * w, -v * w
        dv0, dv1, dv2, dv3 = -u1 * w1, -u * w1, u * w1, u1 * w1
        dv4, dv5, dv6, dv7 = -u1 * w, -u * w, u * w, u1 * w
        dw0, dw1, dw2, dw3 = -u1 * v1, -u * v1, -u * v, -u1 * v
        dw4, dw5, dw6, dw7 = u1 * v1, u * v1, u * v, u1 * v
        ux = du0 * p0[0] + du1 * p1[0] + du2 * p2[0] + du3 * p3[0] + du4 * p4[0] + du5 * p5[0] + du6 * p6[0] + du7 * p7[0]
        uy = du0 * p0[1] + du1 * p1[1] + du2 * p2[1] + du3 * p3[1] + du4 * p4[1] + du5 * p5[1] + du6 * p6[1] + du7 * p7[1]
        uz = du0 * p0[2] + du1 * p1[2] + du2 * p2[2] + du3 * p3[2] + du4 * p4[2] + du5 * p5[2] + du6 * p6[2] + du7 * p7[2]
        vx = dv0 * p0[0] + dv1 * p1[0] + dv2 * p2[0] + dv3 * p3[0] + dv4 * p4[0] + dv5 * p5[0] + dv6 * p6[0] + dv7 * p7[0]
        vy = dv0 * p0[1] + dv1 * p1[1] + dv2 * p2[1] + dv3 * p3[1] + dv4 * p4[1] + dv5 * p5[1] + dv6 * p6[1] + dv7 * p7[1]
        vz = dv0 * p0[2] + dv1 * p1[2] + dv2 * p2[2] + dv3 * p3[2] + dv4 * p4[2] + dv5 * p5[2] + dv6 * p6[2] + dv7 * p7[2]
        wx = dw0 * p0[0] + dw1 * p1[0] + dw2 * p2[0] + dw3 * p3[0] + dw4 * p4[0] + dw5 * p5[0] + dw6 * p6[0] + dw7 * p7[0]
        wy = dw0 * p0[1] + dw1 * p1[1] + dw2 * p2[1] + dw3 * p3[1] + dw4 * p4[1] + dw5 * p5[1] + dw6 * p6[1] + dw7 * p7[1]
        wz = dw0 * p0[2] + dw1 * p1[2] + dw2 * p2[2] + dw3 * p3[2] + dw4 * p4[2] + dw5 * p5[2] + dw6 * p6[2] + dw7 * p7[2]
        det = ux * (vy * wz - vz * wy) - uy * (vx * wz - vz * wx) + uz * (vx * wy - vy * wx)
        if det < min_det:
            min_det = det
    return min_det


def _prism6_min_jacobian(pts: list[tuple[float, float, float]]) -> float:
    """Minimum signed wedge Jacobian determinant of a Gmsh type-6 6-node prism."""
    samples = (
        (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0),
        (0.0, 0.0, 1.0), (1.0, 0.0, 1.0), (0.0, 1.0, 1.0),
        (1.0 / 3.0, 1.0 / 3.0, 0.0), (1.0 / 3.0, 1.0 / 3.0, 1.0),
        (0.5, 0.0, 0.5), (0.5, 0.5, 0.5), (0.0, 0.5, 0.5),
        (1.0 / 3.0, 1.0 / 3.0, 0.5),
    )
    min_det = math.inf
    p0, p1, p2, p3, p4, p5 = pts[0], pts[1], pts[2], pts[3], pts[4], pts[5]
    for u, v, w in samples:
        l0 = 1.0 - u - v
        w1 = 1.0 - w
        ux = -w1 * p0[0] + w1 * p1[0] - w * p3[0] + w * p4[0]
        uy = -w1 * p0[1] + w1 * p1[1] - w * p3[1] + w * p4[1]
        uz = -w1 * p0[2] + w1 * p1[2] - w * p3[2] + w * p4[2]
        vx = -w1 * p0[0] + w1 * p2[0] - w * p3[0] + w * p5[0]
        vy = -w1 * p0[1] + w1 * p2[1] - w * p3[1] + w * p5[1]
        vz = -w1 * p0[2] + w1 * p2[2] - w * p3[2] + w * p5[2]
        wx = -l0 * p0[0] - u * p1[0] - v * p2[0] + l0 * p3[0] + u * p4[0] + v * p5[0]
        wy = -l0 * p0[1] - u * p1[1] - v * p2[1] + l0 * p3[1] + u * p4[1] + v * p5[1]
        wz = -l0 * p0[2] - u * p1[2] - v * p2[2] + l0 * p3[2] + u * p4[2] + v * p5[2]
        det = ux * (vy * wz - vz * wy) - uy * (vx * wz - vz * wx) + uz * (vx * wy - vy * wx)
        if det < min_det:
            min_det = det
    return min_det


def _pyr5_min_jacobian(pts: list[tuple[float, float, float]]) -> float:
    """Minimum signed corner Jacobian of a Gmsh type-7 5-node pyramid (base 0-1-2-3 CCW, apex 4)."""
    p0, p1, p2, p3, p4 = pts[0], pts[1], pts[2], pts[3], pts[4]
    return 6.0 * min(
        _tet_signed_vol(p0, p1, p3, p4),
        _tet_signed_vol(p1, p2, p0, p4),
        _tet_signed_vol(p2, p3, p1, p4),
        _tet_signed_vol(p3, p0, p2, p4),
    )


def _invert_small_matrix(mat: list[list[float]]) -> list[list[float]]:
    n = len(mat)
    aug = [list(map(float, row)) + [1.0 if i == j else 0.0 for j in range(n)] for i, row in enumerate(mat)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(aug[r][col]))
        if abs(aug[piv][col]) < 1e-12:
            raise ValueError(f"singular Vandermonde at col {col}")
        aug[col], aug[piv] = aug[piv], aug[col]
        d = aug[col][col]
        aug[col] = [x / d for x in aug[col]]
        for r in range(n):
            if r != col and aug[r][col] != 0.0:
                f = aug[r][col]
                aug[r] = [aug[r][k] - f * aug[col][k] for k in range(2 * n)]
    return [row[n:] for row in aug]


_HO_GRAD_CACHE: dict[int, tuple[int, tuple]] = {}


def _ho_grad_table(etype: int) -> tuple[int, tuple] | None:
    """Lazily compute and cache exact Lagrange shape-function gradient tables for higher-order
    2D and 3D element types (orders 2..4, complete & incomplete)."""
    cached = _HO_GRAD_CACHE.get(etype)
    if cached is not None:
        return cached

    spec_2d: dict[int, tuple[list[tuple[float, float]], list[tuple[int, int]], list[tuple[float, float]]]] = {
        20: (
            [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (1 / 3, 0.0), (2 / 3, 0.0), (2 / 3, 1 / 3), (1 / 3, 2 / 3), (0.0, 2 / 3), (0.0, 1 / 3)],
            [(0, 0), (1, 0), (0, 1), (2, 0), (1, 1), (0, 2), (3, 0), (2, 1), (0, 3)],
            [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (1 / 3, 0.0), (2 / 3, 0.0), (2 / 3, 1 / 3), (1 / 3, 2 / 3), (0.0, 2 / 3), (0.0, 1 / 3), (1 / 3, 1 / 3), (0.5, 0.0), (0.5, 0.5), (0.0, 0.5)],
        ),
        21: (
            [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (1 / 3, 0.0), (2 / 3, 0.0), (2 / 3, 1 / 3), (1 / 3, 2 / 3), (0.0, 2 / 3), (0.0, 1 / 3), (1 / 3, 1 / 3)],
            [(i, j) for i in range(4) for j in range(4 - i)],
            [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (1 / 3, 0.0), (2 / 3, 0.0), (2 / 3, 1 / 3), (1 / 3, 2 / 3), (0.0, 2 / 3), (0.0, 1 / 3), (1 / 3, 1 / 3), (0.5, 0.0), (0.5, 0.5), (0.0, 0.5), (1 / 6, 1 / 6), (2 / 3, 1 / 6), (1 / 6, 2 / 3)],
        ),
        22: (
            [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (0.25, 0.0), (0.5, 0.0), (0.75, 0.0), (0.75, 0.25), (0.5, 0.5), (0.25, 0.75), (0.0, 0.75), (0.0, 0.5), (0.0, 0.25)],
            [(0, 0), (1, 0), (0, 1), (2, 0), (1, 1), (0, 2), (3, 0), (2, 1), (0, 3), (4, 0), (3, 1), (0, 4)],
            [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (0.25, 0.0), (0.5, 0.0), (0.75, 0.0), (0.75, 0.25), (0.5, 0.5), (0.25, 0.75), (0.0, 0.75), (0.0, 0.5), (0.0, 0.25), (0.25, 0.25), (0.5, 0.25), (0.25, 0.5), (1 / 3, 1 / 3)],
        ),
        23: (
            [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (0.25, 0.0), (0.5, 0.0), (0.75, 0.0), (0.75, 0.25), (0.5, 0.5), (0.25, 0.75), (0.0, 0.75), (0.0, 0.5), (0.0, 0.25), (0.25, 0.25), (0.5, 0.25), (0.25, 0.5)],
            [(i, j) for i in range(5) for j in range(5 - i)],
            [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (0.25, 0.0), (0.5, 0.0), (0.75, 0.0), (0.75, 0.25), (0.5, 0.5), (0.25, 0.75), (0.0, 0.75), (0.0, 0.5), (0.0, 0.25), (0.25, 0.25), (0.5, 0.25), (0.25, 0.5), (1 / 3, 1 / 3), (0.125, 0.125), (0.75, 0.125), (0.125, 0.75)],
        ),
        16: (
            [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (0.5, 0.0), (1.0, 0.5), (0.5, 1.0), (0.0, 0.5)],
            [(0, 0), (1, 0), (0, 1), (2, 0), (1, 1), (0, 2), (2, 1), (1, 2)],
            [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (0.5, 0.0), (1.0, 0.5), (0.5, 1.0), (0.0, 0.5), (0.5, 0.5), (0.25, 0.25), (0.75, 0.25), (0.75, 0.75), (0.25, 0.75)],
        ),
        10: (
            [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (0.5, 0.0), (1.0, 0.5), (0.5, 1.0), (0.0, 0.5), (0.5, 0.5)],
            [(i, j) for i in range(3) for j in range(3)],
            [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (0.5, 0.0), (1.0, 0.5), (0.5, 1.0), (0.0, 0.5), (0.5, 0.5), (0.25, 0.25), (0.75, 0.25), (0.75, 0.75), (0.25, 0.75)],
        ),
        39: (
            [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (1 / 3, 0.0), (2 / 3, 0.0), (1.0, 1 / 3), (1.0, 2 / 3), (2 / 3, 1.0), (1 / 3, 1.0), (0.0, 2 / 3), (0.0, 1 / 3)],
            [(0, 0), (1, 0), (0, 1), (2, 0), (1, 1), (0, 2), (3, 0), (2, 1), (1, 2), (0, 3), (3, 1), (1, 3)],
            [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (1 / 3, 0.0), (2 / 3, 0.0), (1.0, 1 / 3), (1.0, 2 / 3), (2 / 3, 1.0), (1 / 3, 1.0), (0.0, 2 / 3), (0.0, 1 / 3), (1 / 3, 1 / 3), (2 / 3, 1 / 3), (2 / 3, 2 / 3), (1 / 3, 2 / 3), (0.5, 0.5)],
        ),
        36: (
            [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (1 / 3, 0.0), (2 / 3, 0.0), (1.0, 1 / 3), (1.0, 2 / 3), (2 / 3, 1.0), (1 / 3, 1.0), (0.0, 2 / 3), (0.0, 1 / 3), (1 / 3, 1 / 3), (2 / 3, 1 / 3), (2 / 3, 2 / 3), (1 / 3, 2 / 3)],
            [(i, j) for i in range(4) for j in range(4)],
            [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (1 / 3, 0.0), (2 / 3, 0.0), (1.0, 1 / 3), (1.0, 2 / 3), (2 / 3, 1.0), (1 / 3, 1.0), (0.0, 2 / 3), (0.0, 1 / 3), (1 / 3, 1 / 3), (2 / 3, 1 / 3), (2 / 3, 2 / 3), (1 / 3, 2 / 3), (0.5, 0.5)],
        ),
        40: (
            [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (0.25, 0.0), (0.5, 0.0), (0.75, 0.0), (1.0, 0.25), (1.0, 0.5), (1.0, 0.75), (0.75, 1.0), (0.5, 1.0), (0.25, 1.0), (0.0, 0.75), (0.0, 0.5), (0.0, 0.25)],
            [(0, 0), (1, 0), (0, 1), (2, 0), (1, 1), (0, 2), (3, 0), (2, 1), (1, 2), (0, 3), (4, 0), (3, 1), (1, 3), (0, 4), (4, 1), (1, 4)],
            [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (0.25, 0.0), (0.5, 0.0), (0.75, 0.0), (1.0, 0.25), (1.0, 0.5), (1.0, 0.75), (0.75, 1.0), (0.5, 1.0), (0.25, 1.0), (0.0, 0.75), (0.0, 0.5), (0.0, 0.25), (0.25, 0.25), (0.75, 0.25), (0.75, 0.75), (0.25, 0.75), (0.5, 0.5)],
        ),
        37: (
            [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (0.25, 0.0), (0.5, 0.0), (0.75, 0.0), (1.0, 0.25), (1.0, 0.5), (1.0, 0.75), (0.75, 1.0), (0.5, 1.0), (0.25, 1.0), (0.0, 0.75), (0.0, 0.5), (0.0, 0.25), (0.25, 0.25), (0.75, 0.25), (0.75, 0.75), (0.25, 0.75), (0.5, 0.25), (0.75, 0.5), (0.5, 0.75), (0.25, 0.5), (0.5, 0.5)],
            [(i, j) for i in range(5) for j in range(5)],
            [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (0.25, 0.0), (0.5, 0.0), (0.75, 0.0), (1.0, 0.25), (1.0, 0.5), (1.0, 0.75), (0.75, 1.0), (0.5, 1.0), (0.25, 1.0), (0.0, 0.75), (0.0, 0.5), (0.0, 0.25), (0.25, 0.25), (0.75, 0.25), (0.75, 0.75), (0.25, 0.75), (0.5, 0.25), (0.75, 0.5), (0.5, 0.75), (0.25, 0.5), (0.5, 0.5)],
        ),
    }
    if etype in spec_2d:
        ref_pts, mons, samp_pts = spec_2d[etype]
        n = len(ref_pts)
        vmat = [[(u ** i) * (v ** j) for i, j in mons] for u, v in ref_pts]
        inv_v = _invert_small_matrix(vmat)
        rows = []
        for su, sv in samp_pts:
            dm_du = [i * (su ** (i - 1)) * (sv ** j) if i > 0 else 0.0 for i, j in mons]
            dm_dv = [j * (su ** i) * (sv ** (j - 1)) if j > 0 else 0.0 for i, j in mons]
            row = []
            for k in range(n):
                du = sum(dm_du[m] * inv_v[m][k] for m in range(n))
                dv = sum(dm_dv[m] * inv_v[m][k] for m in range(n))
                if abs(du) > 1e-15 or abs(dv) > 1e-15:
                    row.append((k, du, dv))
            rows.append(tuple(row))
        res = (2, tuple(rows))
        _HO_GRAD_CACHE[etype] = res
        return res

    tet16_pts = [
        (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0),
        (1 / 3, 0.0, 0.0), (2 / 3, 0.0, 0.0), (2 / 3, 1 / 3, 0.0), (1 / 3, 2 / 3, 0.0),
        (0.0, 2 / 3, 0.0), (0.0, 1 / 3, 0.0), (0.0, 0.0, 2 / 3), (0.0, 0.0, 1 / 3),
        (0.0, 1 / 3, 2 / 3), (0.0, 2 / 3, 1 / 3), (1 / 3, 0.0, 2 / 3), (2 / 3, 0.0, 1 / 3),
    ]
    tet20_pts = tet16_pts + [
        (1 / 3, 1 / 3, 0.0), (1 / 3, 0.0, 1 / 3), (0.0, 1 / 3, 1 / 3), (1 / 3, 1 / 3, 1 / 3),
    ]
    tet35_pts = [
        (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0),
        (0.25, 0.0, 0.0), (0.5, 0.0, 0.0), (0.75, 0.0, 0.0),
        (0.75, 0.25, 0.0), (0.5, 0.5, 0.0), (0.25, 0.75, 0.0),
        (0.0, 0.75, 0.0), (0.0, 0.5, 0.0), (0.0, 0.25, 0.0),
        (0.0, 0.0, 0.75), (0.0, 0.0, 0.5), (0.0, 0.0, 0.25),
        (0.0, 0.25, 0.75), (0.0, 0.5, 0.5), (0.0, 0.75, 0.25),
        (0.25, 0.0, 0.75), (0.5, 0.0, 0.5), (0.75, 0.0, 0.25),
        (0.25, 0.25, 0.0), (0.25, 0.5, 0.0), (0.5, 0.25, 0.0),
        (0.25, 0.0, 0.25), (0.5, 0.0, 0.25), (0.25, 0.0, 0.5),
        (0.0, 0.25, 0.25), (0.0, 0.25, 0.5), (0.0, 0.5, 0.25),
        (0.25, 0.25, 0.5), (0.5, 0.25, 0.25), (0.25, 0.5, 0.25),
        (0.25, 0.25, 0.25),
    ]
    hex20_pts = [
        (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0),
        (0.0, 0.0, 1.0), (1.0, 0.0, 1.0), (1.0, 1.0, 1.0), (0.0, 1.0, 1.0),
        (0.5, 0.0, 0.0), (0.0, 0.5, 0.0), (0.0, 0.0, 0.5), (1.0, 0.5, 0.0),
        (1.0, 0.0, 0.5), (0.5, 1.0, 0.0), (1.0, 1.0, 0.5), (0.0, 1.0, 0.5),
        (0.5, 0.0, 1.0), (0.0, 0.5, 1.0), (1.0, 0.5, 1.0), (0.5, 1.0, 1.0),
    ]
    hex27_pts = hex20_pts + [
        (0.5, 0.5, 0.0), (0.5, 0.0, 0.5), (0.0, 0.5, 0.5),
        (1.0, 0.5, 0.5), (0.5, 1.0, 0.5), (0.5, 0.5, 1.0), (0.5, 0.5, 0.5),
    ]
    pri15_pts = [
        (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0),
        (0.0, 0.0, 1.0), (1.0, 0.0, 1.0), (0.0, 1.0, 1.0),
        (0.5, 0.0, 0.0), (0.0, 0.5, 0.0), (0.0, 0.0, 0.5),
        (0.5, 0.5, 0.0), (1.0, 0.0, 0.5), (0.0, 1.0, 0.5),
        (0.5, 0.0, 1.0), (0.0, 0.5, 1.0), (0.5, 0.5, 1.0),
    ]
    pri18_pts = pri15_pts + [(0.5, 0.0, 0.5), (0.0, 0.5, 0.5), (0.5, 0.5, 0.5)]

    spec_3d: dict[int, tuple[list[tuple[float, float, float]], list[tuple[int, int, int]], list[tuple[float, float, float]]]] = {
        137: (
            tet16_pts,
            [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1), (2, 0, 0), (1, 1, 0), (0, 2, 0), (1, 0, 1), (0, 1, 1), (0, 0, 2), (3, 0, 0), (0, 3, 0), (0, 0, 3), (2, 1, 0), (2, 0, 1), (0, 2, 1)],
            tet20_pts + [(0.25, 0.25, 0.25)],
        ),
        29: (
            tet20_pts,
            [(i, j, k) for i in range(4) for j in range(4 - i) for k in range(4 - i - j)],
            tet20_pts + [(0.25, 0.25, 0.25)],
        ),
        30: (
            tet35_pts,
            [(i, j, k) for i in range(5) for j in range(5 - i) for k in range(5 - i - j)],
            tet35_pts,
        ),
        17: (
            hex20_pts,
            [(i, j, k) for i in range(3) for j in range(3) for k in range(3) if (i == 2) + (j == 2) + (k == 2) <= 1],
            hex27_pts,
        ),
        12: (
            hex27_pts,
            [(i, j, k) for i in range(3) for j in range(3) for k in range(3)],
            hex27_pts,
        ),
        18: (
            pri15_pts,
            [(i, j, k) for k in range(3) for i in range(3) for j in range(3 - i) if not (k == 2 and i + j == 2)],
            pri18_pts + [(1 / 3, 1 / 3, 0.0), (1 / 3, 1 / 3, 0.5), (1 / 3, 1 / 3, 1.0)],
        ),
        13: (
            pri18_pts,
            [(i, j, k) for k in range(3) for i in range(3) for j in range(3 - i)],
            pri18_pts + [(1 / 3, 1 / 3, 0.0), (1 / 3, 1 / 3, 0.5), (1 / 3, 1 / 3, 1.0)],
        ),
    }
    if etype in spec_3d:
        ref_pts3, mons3, samp_pts3 = spec_3d[etype]
        n = len(ref_pts3)
        vmat = [[(u ** i) * (v ** j) * (w ** k) for i, j, k in mons3] for u, v, w in ref_pts3]
        inv_v = _invert_small_matrix(vmat)
        rows = []
        for su, sv, sw in samp_pts3:
            dm_du = [i * (su ** (i - 1)) * (sv ** j) * (sw ** k) if i > 0 else 0.0 for i, j, k in mons3]
            dm_dv = [j * (su ** i) * (sv ** (j - 1)) * (sw ** k) if j > 0 else 0.0 for i, j, k in mons3]
            dm_dw = [k * (su ** i) * (sv ** j) * (sw ** (k - 1)) if k > 0 else 0.0 for i, j, k in mons3]
            row = []
            for idx in range(n):
                du = sum(dm_du[m] * inv_v[m][idx] for m in range(n))
                dv = sum(dm_dv[m] * inv_v[m][idx] for m in range(n))
                dw = sum(dm_dw[m] * inv_v[m][idx] for m in range(n))
                if abs(du) > 1e-15 or abs(dv) > 1e-15 or abs(dw) > 1e-15:
                    row.append((idx, du, dv, dw))
            rows.append(tuple(row))
        res = (3, tuple(rows))
        _HO_GRAD_CACHE[etype] = res
        return res
    return None


def _ho_min_jacobian(etype: int, pts: list[tuple[float, float, float]]) -> float | None:
    """Minimum signed isoparametric Jacobian for supported higher-order 2D/3D elements."""
    if etype == 9:
        return _tri6_min_jacobian(pts)
    if etype == 11:
        return _tet10_min_jacobian(pts)
    entry = _ho_grad_table(etype)
    if entry is None:
        return None
    dim, table = entry
    if dim == 2:
        if etype in _MSH_QUAD_TYPES:
            p0, p1, p2, p3 = pts[0], pts[1], pts[2], pts[3]
            ax, ay, az = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
            bx, by, bz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
            cx, cy, cz = p3[0] - p0[0], p3[1] - p0[1], p3[2] - p0[2]
            rx = (ay * bz - az * by) + (by * cz - bz * cy)
            ry = (az * bx - ax * bz) + (bz * cx - bx * cz)
            rz = (ax * by - ay * bx) + (bx * cy - by * cx)
        else:
            p0, p1, p2 = pts[0], pts[1], pts[2]
            ax, ay, az = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
            bx, by, bz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
            rx, ry, rz = ay * bz - az * by, az * bx - ax * bz, ax * by - ay * bx
        rnorm = math.sqrt(rx * rx + ry * ry + rz * rz)
        if rnorm <= 1e-30:
            return 0.0
        inv_r = 1.0 / rnorm
        rx, ry, rz = rx * inv_r, ry * inv_r, rz * inv_r
        min_det = math.inf
        for row in table:
            ux = uy = uz = vx = vy = vz = 0.0
            for k, du, dv in row:
                px, py, pz = pts[k]
                ux += du * px
                uy += du * py
                uz += du * pz
                vx += dv * px
                vy += dv * py
                vz += dv * pz
            nx = uy * vz - uz * vy
            ny = uz * vx - ux * vz
            nz = ux * vy - uy * vx
            det = nx * rx + ny * ry + nz * rz
            if det < min_det:
                min_det = det
        return min_det
    min_det = math.inf
    for row in table:
        ux = uy = uz = vx = vy = vz = wx = wy = wz = 0.0
        for k, du, dv, dw in row:
            px, py, pz = pts[k]
            ux += du * px
            uy += du * py
            uz += du * pz
            vx += dv * px
            vy += dv * py
            vz += dv * pz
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


def _analyze_2d_topology(
    elements_2d: list[tuple[int, list[int]]],
    nodes: dict[int, tuple[float, float, float]],
    diag: float,
    errors: list[str],
) -> tuple[bool, int, float, list[tuple[tuple[float, float, float], tuple[float, float, float]]]]:
    """Validate 2D manifold/non-overlap topology and compute (is_planar, n_bnd_loops, bnd_perimeter, bnd_segs)."""
    if not elements_2d:
        return False, 0, 0.0, []
    # Check whether all 2D mesh vertices lie in a single plane
    pts_2d: list[tuple[float, float, float]] = []
    seen_v: set[int] = set()
    for etype, ns in elements_2d:
        nc = _SURF_CORNER_COUNT.get(etype, 0)
        for nid in ns[:nc]:
            if nid not in seen_v:
                seen_v.add(nid)
                pts_2d.append(nodes[nid])

    is_planar = False
    plane_n = (0.0, 0.0, 1.0)
    plane_tol = max(1e-6, 1e-5 * diag)
    if len(pts_2d) >= 3:
        p0 = pts_2d[0]
        # Find a non-collinear triple to establish the plane normal
        for etype, ns in elements_2d:
            nc = _SURF_CORNER_COUNT.get(etype, 0)
            if nc >= 3:
                a, b, c = nodes[ns[0]], nodes[ns[1]], nodes[ns[2]]
                ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
                vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
                nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
                nn = math.sqrt(nx * nx + ny * ny + nz * nz)
                if nn > 1e-12:
                    plane_n = (nx / nn, ny / nn, nz / nn)
                    p0 = a
                    break
        is_planar = all(
            abs((p[0] - p0[0]) * plane_n[0] + (p[1] - p0[1]) * plane_n[1] + (p[2] - p0[2]) * plane_n[2]) <= plane_tol
            for p in pts_2d
        )

    edge_elems: dict[tuple[int, int], list[tuple[int, tuple[float, float, float]]]] = {}
    for idx, (etype, ns) in enumerate(elements_2d):
        nc = _SURF_CORNER_COUNT.get(etype)
        if not nc or len(ns) < nc:
            continue
        cx = sum(nodes[ns[k]][0] for k in range(nc)) / nc
        cy = sum(nodes[ns[k]][1] for k in range(nc)) / nc
        cz = sum(nodes[ns[k]][2] for k in range(nc)) / nc
        centroid = (cx, cy, cz)
        for k in range(nc):
            u, v = ns[k], ns[(k + 1) % nc]
            ekey = (u, v) if u < v else (v, u)
            edge_elems.setdefault(ekey, []).append((idx, centroid))

    bnd_edges: list[tuple[int, int]] = []
    over_shared = 0
    folded = 0
    for (u, v), inc in edge_elems.items():
        cnt = len(inc)
        if cnt == 1:
            bnd_edges.append((u, v))
        elif cnt == 2 and is_planar:
            # In a valid non-overlapping planar mesh, two elements sharing edge (u, v)
            # must have their centroids on OPPOSITE sides of the edge.
            pu, pv = nodes[u], nodes[v]
            ex, ey, ez = pv[0] - pu[0], pv[1] - pu[1], pv[2] - pu[2]
            c0, c1 = inc[0][1], inc[1][1]
            # (e x (c - pu)) . plane_n gives signed perpendicular offset from edge (u, v)
            s0 = (
                (ey * (c0[2] - pu[2]) - ez * (c0[1] - pu[1])) * plane_n[0]
                + (ez * (c0[0] - pu[0]) - ex * (c0[2] - pu[2])) * plane_n[1]
                + (ex * (c0[1] - pu[1]) - ey * (c0[0] - pu[0])) * plane_n[2]
            )
            s1 = (
                (ey * (c1[2] - pu[2]) - ez * (c1[1] - pu[1])) * plane_n[0]
                + (ez * (c1[0] - pu[0]) - ex * (c1[2] - pu[2])) * plane_n[1]
                + (ex * (c1[1] - pu[1]) - ey * (c1[0] - pu[0])) * plane_n[2]
            )
            if s0 * s1 >= 0.0:
                folded += 1
        elif cnt > 2 and is_planar:
            over_shared += 1

    if over_shared > 0:
        errors.append(f"planar 2D mesh has {over_shared} non-manifold/overlapping edge(s) shared by >2 elements")
    if folded > 0:
        errors.append(f"planar 2D mesh has {folded} folded/overlapping element pair(s) on the same side of a shared edge")

    bnd_perimeter = sum(math.dist(nodes[u], nodes[v]) for u, v in bnd_edges)
    bnd_segs = [(nodes[u], nodes[v]) for u, v in bnd_edges]
    if not bnd_edges:
        return is_planar, 0, 0.0, []

    # Count boundary connected components (loops); also check odd-degree open boundary vertices on planar meshes
    adj: dict[int, list[int]] = {}
    for u, v in bnd_edges:
        adj.setdefault(u, []).append(v)
        adj.setdefault(v, []).append(u)
    if is_planar and any(len(nbrs) % 2 != 0 for nbrs in adj.values()):
        errors.append("planar 2D mesh has open/unclosed boundary chain")

    visited: set[int] = set()
    n_loops = 0
    for start in adj:
        if start in visited:
            continue
        n_loops += 1
        stack = [start]
        visited.add(start)
        while stack:
            cur = stack.pop()
            for nb in adj[cur]:
                if nb not in visited:
                    visited.add(nb)
                    stack.append(nb)
    return is_planar, n_loops, bnd_perimeter, bnd_segs


def _sample_stride(seq: list, cap: int) -> list:
    if len(seq) <= cap:
        return seq
    step = len(seq) / cap
    return [seq[int(k * step)] for k in range(cap)]


def _point_seg_dist_sq(
    p: tuple[float, float, float],
    a: tuple[float, float, float],
    b: tuple[float, float, float],
) -> float:
    abx, aby, abz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
    apx, apy, apz = p[0] - a[0], p[1] - a[1], p[2] - a[2]
    denom = abx * abx + aby * aby + abz * abz
    if denom <= 1e-30:
        return apx * apx + apy * apy + apz * apz
    t = (apx * abx + apy * aby + apz * abz) / denom
    if t < 0.0:
        t = 0.0
    elif t > 1.0:
        t = 1.0
    dx = apx - t * abx
    dy = apy - t * aby
    dz = apz - t * abz
    return dx * dx + dy * dy + dz * dz


def _build_seg_bvh(
    segs: list[tuple[tuple[float, float, float], tuple[float, float, float]]],
) -> tuple | None:
    if not segs:
        return None
    items = [
        (a, b, min(a[0], b[0]), min(a[1], b[1]), min(a[2], b[2]),
         max(a[0], b[0]), max(a[1], b[1]), max(a[2], b[2]))
        for a, b in segs
    ]

    def _rec(sub: list[tuple]) -> tuple:
        xmin = min(t[2] for t in sub)
        ymin = min(t[3] for t in sub)
        zmin = min(t[4] for t in sub)
        xmax = max(t[5] for t in sub)
        ymax = max(t[6] for t in sub)
        zmax = max(t[7] for t in sub)
        if len(sub) <= 8:
            return (xmin, ymin, zmin, xmax, ymax, zmax, None, None, sub)
        dx, dy, dz = xmax - xmin, ymax - ymin, zmax - zmin
        if dx >= dy and dx >= dz:
            sub.sort(key=lambda t: t[2] + t[5])
        elif dy >= dz:
            sub.sort(key=lambda t: t[3] + t[6])
        else:
            sub.sort(key=lambda t: t[4] + t[7])
        mid = len(sub) // 2
        return (xmin, ymin, zmin, xmax, ymax, zmax, _rec(sub[:mid]), _rec(sub[mid:]), None)

    return _rec(items)


def _point_near_seg_bvh(bvh: tuple | None, p: tuple[float, float, float], tol: float) -> bool:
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
            for a, b, sx0, sy0, sz0, sx1, sy1, sz1 in leaf:
                if (
                    px < sx0 - tol or px > sx1 + tol
                    or py < sy0 - tol or py > sy1 + tol
                    or pz < sz0 - tol or pz > sz1 + tol
                ):
                    continue
                if _point_seg_dist_sq(p, a, b) <= tol_sq:
                    return True
        else:
            if left is not None:
                stack.append(left)
            if right is not None:
                stack.append(right)
    return False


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


def _nearest_tri_normal_in_bvh(
    bvh: tuple | None, p: tuple[float, float, float], tol: float,
) -> tuple[float, float, float] | None:
    """Return the unit geometric normal of the triangle in `bvh` closest to `p` within `tol`, or None."""
    if bvh is None:
        return None
    px, py, pz = p
    best_d2 = tol * tol
    best_n: tuple[float, float, float] | None = None
    stack = [bvh]
    while stack:
        xmin, ymin, zmin, xmax, ymax, zmax, left, right, leaf = stack.pop()
        rad = math.sqrt(best_d2)
        if (
            px < xmin - rad or px > xmax + rad
            or py < ymin - rad or py > ymax + rad
            or pz < zmin - rad or pz > zmax + rad
        ):
            continue
        if leaf is not None:
            for a, b, c, tx0, ty0, tz0, tx1, ty1, tz1 in leaf:
                if (
                    px < tx0 - rad or px > tx1 + rad
                    or py < ty0 - rad or py > ty1 + rad
                    or pz < tz0 - rad or pz > tz1 + rad
                ):
                    continue
                d2 = _point_tri_dist_sq(p, a, b, c)
                if d2 <= best_d2:
                    ax, ay, az = b[0] - a[0], b[1] - a[1], b[2] - a[2]
                    bx, by, bz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
                    nx, ny, nz = ay * bz - az * by, az * bx - ax * bz, ax * by - ay * bx
                    nn = math.sqrt(nx * nx + ny * ny + nz * nz)
                    if nn > 1e-18:
                        best_d2 = d2
                        best_n = (nx / nn, ny / nn, nz / nn)
        else:
            if left is not None:
                stack.append(left)
            if right is not None:
                stack.append(right)
    return best_n


def _build_2d_tri_bvh(
    elements_2d: list[tuple[int, list[int]]],
    nodes: dict[int, tuple[float, float, float]],
) -> tuple[tuple | None, list[tuple[float, float, float]]]:
    """Build a triangle BVH and representative sample points (centroids + corners) for 2D elements."""
    tris: list[tuple] = []
    samples: list[tuple[float, float, float]] = []
    for etype, ns in elements_2d:
        nc = _SURF_CORNER_COUNT.get(etype)
        if nc == 3:
            a, b, c = nodes[ns[0]], nodes[ns[1]], nodes[ns[2]]
            tris.append((a, b, c, min(a[0], b[0], c[0]), min(a[1], b[1], c[1]), min(a[2], b[2], c[2]),
                         max(a[0], b[0], c[0]), max(a[1], b[1], c[1]), max(a[2], b[2], c[2])))
            samples.append(((a[0] + b[0] + c[0]) / 3.0, (a[1] + b[1] + c[1]) / 3.0, (a[2] + b[2] + c[2]) / 3.0))
        elif nc == 4:
            p0, p1, p2, p3 = nodes[ns[0]], nodes[ns[1]], nodes[ns[2]], nodes[ns[3]]
            tris.append((p0, p1, p2, min(p0[0], p1[0], p2[0]), min(p0[1], p1[1], p2[1]), min(p0[2], p1[2], p2[2]),
                         max(p0[0], p1[0], p2[0]), max(p0[1], p1[1], p2[1]), max(p0[2], p1[2], p2[2])))
            tris.append((p0, p2, p3, min(p0[0], p2[0], p3[0]), min(p0[1], p2[1], p3[1]), min(p0[2], p2[2], p3[2]),
                         max(p0[0], p2[0], p3[0]), max(p0[1], p2[1], p3[1]), max(p0[2], p2[2], p3[2])))
            samples.append((
                (p0[0] + p1[0] + p2[0] + p3[0]) * 0.25,
                (p0[1] + p1[1] + p2[1] + p3[1]) * 0.25,
                (p0[2] + p1[2] + p2[2] + p3[2]) * 0.25,
            ))
    return _build_tri_bvh(tris), _sample_stride(samples, 2000)


def _build_vol_outer_tri_data(
    elements_3d: list[tuple[int, list[int]]],
    nodes: dict[int, tuple[float, float, float]],
) -> tuple[tuple | None, list[tuple[float, float, float]]]:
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
    bnd_faces = list(face_ordered.values() if face_ordered else all_ordered.values())
    tris: list[tuple] = []
    samples: list[tuple[float, float, float]] = []
    seen_v: set[int] = set()
    for ord_f in bnd_faces:
        for vid in ord_f:
            if vid not in seen_v:
                seen_v.add(vid)
                samples.append(nodes[vid])
        if len(ord_f) == 3:
            a, b, c = nodes[ord_f[0]], nodes[ord_f[1]], nodes[ord_f[2]]
            tris.append((a, b, c, min(a[0], b[0], c[0]), min(a[1], b[1], c[1]), min(a[2], b[2], c[2]),
                         max(a[0], b[0], c[0]), max(a[1], b[1], c[1]), max(a[2], b[2], c[2])))
            samples.append(((a[0] + b[0] + c[0]) / 3.0, (a[1] + b[1] + c[1]) / 3.0, (a[2] + b[2] + c[2]) / 3.0))
        elif len(ord_f) == 4:
            p0, p1, p2, p3 = nodes[ord_f[0]], nodes[ord_f[1]], nodes[ord_f[2]], nodes[ord_f[3]]
            tris.append((p0, p1, p2, min(p0[0], p1[0], p2[0]), min(p0[1], p1[1], p2[1]), min(p0[2], p1[2], p2[2]),
                         max(p0[0], p1[0], p2[0]), max(p0[1], p1[1], p2[1]), max(p0[2], p1[2], p2[2])))
            tris.append((p0, p2, p3, min(p0[0], p2[0], p3[0]), min(p0[1], p2[1], p3[1]), min(p0[2], p2[2], p3[2]),
                         max(p0[0], p2[0], p3[0]), max(p0[1], p2[1], p3[1]), max(p0[2], p2[2], p3[2])))
            samples.append((
                (p0[0] + p1[0] + p2[0] + p3[0]) * 0.25,
                (p0[1] + p1[1] + p2[1] + p3[1]) * 0.25,
                (p0[2] + p1[2] + p2[2] + p3[2]) * 0.25,
            ))
    return _build_tri_bvh(tris), _sample_stride(samples, 2000)


def _build_vol_outer_tri_bvh(
    elements_3d: list[tuple[int, list[int]]],
    nodes: dict[int, tuple[float, float, float]],
) -> tuple | None:
    bvh, _ = _build_vol_outer_tri_data(elements_3d, nodes)
    return bvh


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


_MSH_MESH_SECTIONS = frozenset({
    "MeshFormat", "PhysicalNames", "Entities", "PartitionedEntities",
    "Nodes", "ParametricNodes", "Elements", "Periodic", "GhostElements", "Comments",
})


@dataclass
class ParsedMesh:
    fmt_key: tuple[str, str, int, int]
    valid: bool = False
    min_node_tag: int | None = None
    min_elem_tag: int | None = None
    errors: list[str] = field(default_factory=list)
    unsupported_data_sections: set[str] = field(default_factory=set)
    has_parametric: bool = False
    parametric_entities: set[tuple[int, int]] = field(default_factory=set)
    parametric_dims: set[int] = field(default_factory=set)
    entity_node_blocks: set[tuple[int, int]] = field(default_factory=set)
    param_entity_stats: dict[
        tuple[int, int], tuple[int, tuple[float, ...], tuple[float, ...], int, int, float]
    ] = field(default_factory=dict)
    param_entity_samples: dict[
        tuple[int, int], list[tuple[tuple[float, float, float], tuple[float, ...]]]
    ] = field(default_factory=dict)
    has_entities: bool = False
    entity_counts: tuple[int, int, int, int] | None = None
    entity_points: dict[int, tuple[float, float, float]] = field(default_factory=dict)
    entity_bounds: dict[tuple[int, int], tuple[float, float, float, float, float, float]] = field(default_factory=dict)
    entity_bnd_tags: dict[tuple[int, int], frozenset[int]] = field(default_factory=dict)
    elem_ent_stats: dict[tuple[int, int], tuple[int, float, list[float], tuple[float, float, float]]] = field(
        default_factory=dict
    )
    surf_orient_inconsistent_edges: int = 0
    surf_ent_normals: dict[int, list[tuple[tuple[float, float, float], tuple[float, float, float]]]] = field(
        default_factory=dict
    )
    has_ghosts: bool = False
    ghost_elem_count: int = 0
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
    is_planar_2d: bool = False
    bnd_loops_2d: int = 0
    bnd_perimeter_2d: float = 0.0
    bnd_seg_bvh_2d: tuple | None = None
    bnd_seg_samples_2d: list[tuple[float, float, float]] = field(default_factory=list)
    line_bbox_1d: list[float] | None = None
    line_seg_bvh_1d: tuple | None = None
    line_seg_samples_1d: list[tuple[float, float, float]] = field(default_factory=list)
    line_ext_len_1d: float = 0.0
    line_int_len_1d: float = 0.0
    line_free_len_1d: float = 0.0
    top_centroids: list[tuple[float, float, float]] = field(default_factory=list)
    tri_bvh_2d: tuple | None = None
    sample_pts_2d: list[tuple[float, float, float]] = field(default_factory=list)
    outer_tri_bvh_3d: tuple | None = None
    outer_sample_pts_3d: list[tuple[float, float, float]] = field(default_factory=list)
    stl_signed_vol: float = 0.0
    stl_centroid_normals: list[tuple[tuple[float, float, float], tuple[float, float, float]]] = field(default_factory=list)
    bbox: list[float] = field(default_factory=lambda: [0.0] * 6)
    curved_mid_edges: int = 0
    physical_names: set[tuple[int, int, str]] = field(default_factory=set)
    physical_stats: dict[tuple[int, int], tuple[int, float, list[float] | None]] = field(default_factory=dict)
    phys_geom: dict[tuple[int, int], tuple[str, object, list[tuple[float, float, float]]]] = field(default_factory=dict)
    named_elsets: dict[str, tuple[int, float, list[float] | None]] = field(default_factory=dict)
    named_nsets: dict[str, tuple[int, list[float] | None]] = field(default_factory=dict)
    vtk_cell_scalars: set[str] = field(default_factory=set)
    periodic_links: dict[tuple[int, int, int], tuple[tuple[float, ...] | None, int, bool]] = field(default_factory=dict)
    n_partitions: int = 0
    part_elem_counts: dict[int, int] = field(default_factory=dict)
    part_balance_ratio: float | None = None
    part_components: dict[int, int] = field(default_factory=dict)
    quality_mean: float | None = None
    quality_min: float | None = None


def _update_bbox(bb: list[float] | None, pts: list[tuple[float, float, float]]) -> list[float] | None:
    for x, y, z in pts:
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
    return bb


def _finalize_mesh(
    fmt_key: tuple[str, str, int, int],
    nodes: dict[int, tuple[float, float, float]],
    raw_elems: list[tuple[int, int, int, list[int], tuple[int, ...], tuple[int, ...]]],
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
    entity_nodes: dict[tuple[int, int], set[int]] | None = None,
    named_elsets: dict[str, tuple[int, float, list[float] | None]] | None = None,
    named_nsets: dict[str, tuple[int, list[float] | None]] | None = None,
    vtk_cell_scalars: set[str] | None = None,
    unsupported_data_sections: set[str] | None = None,
    entity_points: dict[int, tuple[float, float, float]] | None = None,
    entity_bounds: dict[tuple[int, int], tuple[float, float, float, float, float, float]] | None = None,
    entity_bnd_tags: dict[tuple[int, int], frozenset[int]] | None = None,
    elem_by_tag: dict[int, tuple[int, int, list[int], tuple[int, ...]]] | None = None,
    ghost_records: list[tuple[int, int, tuple[int, ...]]] | None = None,
    ghost_elem_count_override: int | None = None,
    stl_signed_vol: float = 0.0,
    stl_centroid_normals: list[tuple[tuple[float, float, float], tuple[float, float, float]]] | None = None,
    parametric_entities: set[tuple[int, int]] | None = None,
    entity_node_blocks: set[tuple[int, int]] | None = None,
    parametric_samples: dict[tuple[int, int], list[tuple[tuple[float, float, float], tuple[float, ...]]]] | None = None,
    split_partition_pid: int | None = None,
) -> ParsedMesh:
    pm = ParsedMesh(
        fmt_key=fmt_key,
        unsupported_data_sections=set(unsupported_data_sections or ()),
        has_parametric=has_parametric,
        parametric_entities=set(parametric_entities or ()),
        parametric_dims={d for d, _ in (parametric_entities or ())},
        entity_node_blocks=set(entity_node_blocks or ()),
        has_entities=has_entities,
        entity_counts=entity_counts,
        entity_points=dict(entity_points or {}),
        entity_bounds=dict(entity_bounds or {}),
        entity_bnd_tags=dict(entity_bnd_tags or {}),
        has_ghosts=has_ghosts,
        stl_signed_vol=stl_signed_vol,
        stl_centroid_normals=list(stl_centroid_normals or ()),
        physical_names=physical_names,
        n_partitions=n_partitions,
        solver_codes=set(solver_codes or ()),
        named_elsets=dict(named_elsets or {}),
        named_nsets=dict(named_nsets or {}),
        vtk_cell_scalars=set(vtk_cell_scalars or ()),
    )
    if not nodes or not raw_elems:
        errors.append("empty nodes or elements")
        pm.errors = errors[:8]
        return pm
    pm.min_node_tag = min(nodes)
    pm.min_elem_tag = min(elem_by_tag) if elem_by_tag else None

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
    phys_elems: dict[tuple[int, int], list[tuple[int, list[int]]]] = {}
    edge_ho_nodes: dict[tuple[int, int], tuple[int, ...]] = {}
    face_ho_nodes: dict[tuple[int, ...], frozenset[int]] = {}
    boundary_edges: set[tuple[int, int]] = set()
    curved_boundary_edges: set[tuple[int, int]] = set()
    all_curved_edges: set[tuple[int, int]] = set()
    seen_conn_by_dim: dict[int, dict[tuple[int, tuple[int, ...]], list[tuple[int, tuple[int, int], tuple[int, ...]]]]] = {}
    primary_nodes: set[int] = set()
    elem_nodes_by_ent: dict[tuple[int, int], set[int]] = {}
    ent_elem_accum: dict[tuple[int, int], list] = {}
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
        elem_dim = _MSH_DIM.get(etype, edim)
        ckey = (etype, tuple(sorted(ns)))
        seen_conn_by_dim.setdefault(elem_dim, {}).setdefault(ckey, []).append(
            (etag_ent, part_parent.get((edim, etag_ent), (-1, -1)), owners)
        )
        n_prim = _PRIMARY_CORNER_COUNT.get(etype, len(ns))
        primary_nodes.update(ns[:n_prim])
        if etag_ent != 0:
            elem_nodes_by_ent.setdefault((elem_dim, etag_ent), set()).update(ns)
        pm.elem_counts[etype] = pm.elem_counts.get(etype, 0) + 1
        pm.present_dims.add(elem_dim)
        pm.dim_orders.setdefault(elem_dim, set()).add((_MSH_ORDER.get(etype, 1), etype in _MSH_INCOMPLETE))
        fam = _MSH_FAMILY.get(etype, "other")
        fmap = pm.dim_families.setdefault(elem_dim, {})
        fmap[fam] = fmap.get(fam, 0) + 1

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
                if _MSH_ORDER.get(etype, 1) >= 2:
                    min_jac = _ho_min_jacobian(etype, [nodes[nid] for nid in ns])
                    if min_jac is not None and min_jac <= 1e-12 * (me * me):
                        errors.append(f"inverted/degenerate high-order triangle type {etype} (min_jac={min_jac:.3e})")
                qualities_by_dim.setdefault(2, []).append(_tri_quality(p0, p1, p2))
        elif etype in _MSH_QUAD_TYPES:
            p0, p1, p2, p3 = nodes[ns[0]], nodes[ns[1]], nodes[ns[2]], nodes[ns[3]]
            me = max(math.dist(p0, p1), math.dist(p1, p2), math.dist(p2, p3), math.dist(p3, p0))
            a1, a2 = _tri_area(p0, p1, p2), _tri_area(p0, p2, p3)
            if me <= 1e-15 or min(a1, a2) <= 1e-12 * (me * me):
                errors.append("degenerate quadrangle element")
            else:
                if _MSH_ORDER.get(etype, 1) >= 2:
                    min_jac = _ho_min_jacobian(etype, [nodes[nid] for nid in ns])
                    if min_jac is not None and min_jac <= 1e-12 * (me * me):
                        errors.append(f"inverted/degenerate high-order quad type {etype} (min_jac={min_jac:.3e})")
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
                if _MSH_ORDER.get(etype, 1) >= 2:
                    min_jac = _ho_min_jacobian(etype, [nodes[nid] for nid in ns])
                    if min_jac is not None and min_jac <= 1e-12 * (me * me * me):
                        errors.append(f"inverted/degenerate high-order tetrahedron type {etype} (min_jac={min_jac:.3e})")
                qualities_by_dim.setdefault(3, []).append(_tet_quality(p0, p1, p2, p3))
        elif etype in _MSH_HEX_TYPES | _MSH_PRISM_TYPES | _MSH_PYR_TYPES:
            cpts = [nodes[nid] for nid in ns]
            nc = _PRIMARY_CORNER_COUNT[etype]
            me = 0.0
            for ci in range(nc):
                for cj in range(ci + 1, nc):
                    d_ij = math.dist(cpts[ci], cpts[cj])
                    if d_ij > me:
                        me = d_ij
            if etype in _MSH_HEX_TYPES:
                lin_jac = _hex8_min_jacobian(cpts[:8])
            elif etype in _MSH_PRISM_TYPES:
                lin_jac = _prism6_min_jacobian(cpts[:6])
            else:
                lin_jac = _pyr5_min_jacobian(cpts[:5])
            if me <= 1e-15 or lin_jac <= 1e-12 * (me * me * me):
                errors.append(f"inverted/degenerate 3D element type {etype} (min_jac={lin_jac:.3e})")
            elif _MSH_ORDER.get(etype, 1) >= 2:
                ho_jac = _ho_min_jacobian(etype, cpts)
                if ho_jac is not None and ho_jac <= 1e-12 * (me * me * me):
                    errors.append(f"inverted/degenerate high-order 3D element type {etype} (min_jac={ho_jac:.3e})")

        ho_edges = _HIGH_ORDER_EDGES.get(etype)
        if ho_edges:
            is_bnd_type = elem_dim in (1, 2)
            for a_i, b_i, mids_i in ho_edges:
                na, nb = ns[a_i], ns[b_i]
                if na < nb:
                    ekey = (na, nb)
                    ordered_mids = tuple(ns[mi] for mi in mids_i)
                else:
                    ekey = (nb, na)
                    ordered_mids = tuple(ns[mi] for mi in reversed(mids_i))
                prev_m = edge_ho_nodes.get(ekey)
                if prev_m is None:
                    edge_ho_nodes[ekey] = ordered_mids
                elif prev_m != ordered_mids:
                    errors.append(f"inconsistent high-order edge nodes for edge {ekey}")
                pa, pb = nodes[na], nodes[nb]
                dx, dy, dz = pb[0] - pa[0], pb[1] - pa[1], pb[2] - pa[2]
                elen2 = dx * dx + dy * dy + dz * dz
                elen = math.sqrt(elen2)
                if elen > 1e-12:
                    prev_t = 0.0
                    edge_curved = False
                    for mi in mids_i:
                        nm = ns[mi]
                        pm_pt = nodes[nm]
                        vx, vy, vz = pm_pt[0] - pa[0], pm_pt[1] - pa[1], pm_pt[2] - pa[2]
                        t = (vx * dx + vy * dy + vz * dz) / elen2
                        if (
                            t <= 0.02
                            or t >= 0.98
                            or t <= prev_t
                            or math.dist(pm_pt, pa) < 1e-6 * elen
                            or math.dist(pm_pt, pb) < 1e-6 * elen
                        ):
                            errors.append(f"collapsed/out-of-order high-order edge node {nm}")
                        prev_t = t
                        px, py, pz = pa[0] + t * dx, pa[1] + t * dy, pa[2] + t * dz
                        d_perp = math.sqrt((pm_pt[0] - px) ** 2 + (pm_pt[1] - py) ** 2 + (pm_pt[2] - pz) ** 2)
                        if (0.02 < t < 0.98) and (d_perp > 1e-4 * elen):
                            edge_curved = True
                    if edge_curved:
                        all_curved_edges.add(ekey)
                    if is_bnd_type:
                        boundary_edges.add(ekey)
                        if edge_curved:
                            curved_boundary_edges.add(ekey)

        ho_faces = _HIGH_ORDER_FACES.get(etype)
        if ho_faces:
            for c_idxs, f_idxs in ho_faces:
                fkey = tuple(sorted(ns[ci] for ci in c_idxs))
                fnodes = frozenset(ns[fi] for fi in f_idxs)
                prev_f = face_ho_nodes.get(fkey)
                if prev_f is None:
                    face_ho_nodes[fkey] = fnodes
                elif prev_f != fnodes:
                    errors.append(f"inconsistent high-order face nodes for face {fkey}")

        meas = _elem_measure(etype, ns, nodes)
        pm.dim_measures[elem_dim] = pm.dim_measures.get(elem_dim, 0.0) + meas
        elements_by_dim.setdefault(elem_dim, []).append((etype, ns))
        if elem_dim == 2:
            surf_elems_with_ent.append((etag_ent, etype, ns))
        if etag_ent != 0:
            e_pts = [nodes[nid] for nid in ns[:n_prim]]
            inv_p = 1.0 / len(e_pts)
            ecx = sum(p[0] for p in e_pts) * inv_p
            ecy = sum(p[1] for p in e_pts) * inv_p
            ecz = sum(p[2] for p in e_pts) * inv_p
            eacc = ent_elem_accum.get((elem_dim, etag_ent))
            if eacc is None:
                ent_elem_accum[(elem_dim, etag_ent)] = [1, meas, _update_bbox(None, e_pts), ecx, ecy, ecz]
            else:
                eacc[0] += 1
                eacc[1] += meas
                eacc[2] = _update_bbox(eacc[2], e_pts)
                eacc[3] += ecx
                eacc[4] += ecy
                eacc[5] += ecz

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
            acc[2] = _update_bbox(acc[2], [nodes[nid] for nid in ns])
            phys_elems.setdefault((elem_dim, pt), []).append((etype, ns))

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

    # Duplicate element connectivity check: strictly reject duplicates for top-dimensional
    # cells, unpartitioned meshes, repeated records on the same entity, or identical (parent, owners);
    # allow distinct lower-dimensional partitioned boundary/interface entities with different parents/owners.
    for edim_k, cmap in seen_conn_by_dim.items():
        for (etype_k, _sn), entries in cmap.items():
            if len(entries) <= 1:
                continue
            if edim_k == pm.max_dim or n_partitions == 0:
                errors.append(f"duplicate element connectivity for type {etype_k}")
            else:
                ents_seen: set[int] = set()
                meta_seen: set[tuple[tuple[int, int], tuple[int, ...]]] = set()
                for ent_k, par_k, own_k in entries:
                    if ent_k in ents_seen or (par_k, own_k) in meta_seen:
                        errors.append(f"duplicate element connectivity for type {etype_k}")
                        break
                    ents_seen.add(ent_k)
                    meta_seen.add((par_k, own_k))

    pm.curved_mid_edges = len(curved_boundary_edges) if boundary_edges else len(all_curved_edges)
    pm.physical_stats = {k: (v[0], v[1], v[2]) for k, v in phys_accum.items()}

    # Build per-physical-group spatial geometry for bidirectional support checks
    for (pdim, ptag), pelems in phys_elems.items():
        if pdim == 0:
            pts = _sample_stride([nodes[ns[0]] for _, ns in pelems], 500)
            pm.phys_geom[(pdim, ptag)] = ("pts", pts, pts)
        elif pdim == 1:
            segs = [(nodes[ns[0]], nodes[ns[1]]) for _, ns in pelems]
            spts: list[tuple[float, float, float]] = []
            for a, b in _sample_stride(segs, 500):
                spts.append(a)
                spts.append(b)
                spts.append(((a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5, (a[2] + b[2]) * 0.5))
            pm.phys_geom[(pdim, ptag)] = ("seg", _build_seg_bvh(segs), _sample_stride(spts, 600))
        elif pdim == 2:
            tbvh, tsamp = _build_2d_tri_bvh(pelems, nodes)
            pm.phys_geom[(pdim, ptag)] = ("tri", tbvh, _sample_stride(tsamp, 600))
        elif pdim == 3:
            obvh, osamp = _build_vol_outer_tri_data(pelems, nodes)
            pm.phys_geom[(pdim, ptag)] = ("tri", obvh, _sample_stride(osamp, 600))

    # Explicit 1D curve geometry & surface-edge incidence breakdown
    if elements_by_dim.get(1):
        segs_1d: list[tuple[tuple[float, float, float], tuple[float, float, float]]] = []
        bb1: list[float] | None = None
        surf_edge_inc: dict[tuple[int, int], int] = {}
        if elements_by_dim.get(2):
            for s_etype, s_ns in elements_by_dim[2]:
                nc_s = _SURF_CORNER_COUNT.get(s_etype, 0)
                for k_e in range(nc_s):
                    u_e, v_e = s_ns[k_e], s_ns[(k_e + 1) % nc_s]
                    ek = (u_e, v_e) if u_e < v_e else (v_e, u_e)
                    surf_edge_inc[ek] = surf_edge_inc.get(ek, 0) + 1
        ext_len = int_len = free_len = 0.0
        for _lt, lns in elements_by_dim[1]:
            pa, pb = nodes[lns[0]], nodes[lns[1]]
            segs_1d.append((pa, pb))
            bb1 = _update_bbox(bb1, [pa, pb])
            if surf_edge_inc:
                ek = (lns[0], lns[1]) if lns[0] < lns[1] else (lns[1], lns[0])
                inc = surf_edge_inc.get(ek, 0)
                seg_l = math.dist(pa, pb)
                if inc == 1:
                    ext_len += seg_l
                elif inc >= 2:
                    int_len += seg_l
                else:
                    free_len += seg_l
        pm.line_bbox_1d = bb1
        pm.line_seg_bvh_1d = _build_seg_bvh(segs_1d)
        lpts: list[tuple[float, float, float]] = []
        for pa, pb in _sample_stride(segs_1d, 1000):
            lpts.append(pa)
            lpts.append(pb)
            lpts.append(((pa[0] + pb[0]) * 0.5, (pa[1] + pb[1]) * 0.5, (pa[2] + pb[2]) * 0.5))
        pm.line_seg_samples_1d = _sample_stride(lpts, 2000)
        pm.line_ext_len_1d = ext_len
        pm.line_int_len_1d = int_len
        pm.line_free_len_1d = free_len

    # Strided top-dimensional element centroids for spatial size/density distribution comparison
    if pm.max_dim >= 1 and elements_by_dim.get(pm.max_dim):
        top_elems = _sample_stride(elements_by_dim[pm.max_dim], 16384)
        cents: list[tuple[float, float, float]] = []
        for t_et, t_ns in top_elems:
            nc_t = _PRIMARY_CORNER_COUNT.get(t_et, len(t_ns))
            inv_nc = 1.0 / nc_t
            cx = sum(nodes[t_ns[k]][0] for k in range(nc_t)) * inv_nc
            cy = sum(nodes[t_ns[k]][1] for k in range(nc_t)) * inv_nc
            cz = sum(nodes[t_ns[k]][2] for k in range(nc_t)) * inv_nc
            cents.append((cx, cy, cz))
        pm.top_centroids = cents

    # Elementary entity element geometry & classified-node bounds validation
    ent_tol = max(1e-4, 2.5e-2 * diag)
    for ekey, (ecnt, emeas, ebb, sx, sy, sz) in ent_elem_accum.items():
        if ebb is not None and ecnt > 0:
            pm.elem_ent_stats[ekey] = (ecnt, emeas, ebb, (sx / ecnt, sy / ecnt, sz / ecnt))
            if has_entities and n_partitions == 0 and ekey in pm.entity_bounds:
                gbb = pm.entity_bounds[ekey]
                if (
                    ebb[0] < gbb[0] - ent_tol or ebb[1] < gbb[1] - ent_tol or ebb[2] < gbb[2] - ent_tol
                    or ebb[3] > gbb[3] + ent_tol or ebb[4] > gbb[4] + ent_tol or ebb[5] > gbb[5] + ent_tol
                ):
                    errors.append(f"elements on entity {ekey} lie outside declared $Entities bounds")
    if has_entities and n_partitions == 0 and entity_nodes:
        for ekey, nids in entity_nodes.items():
            if not nids:
                continue
            if ekey[0] == 0 and ekey[1] in pm.entity_points:
                ep = pm.entity_points[ekey[1]]
                if any(nid in nodes and math.dist(nodes[nid], ep) > ent_tol for nid in nids):
                    errors.append(f"classified nodes on point {ekey[1]} disagree with $Entities point")
            elif ekey in pm.entity_bounds:
                gbb = pm.entity_bounds[ekey]
                if any(
                    nid in nodes and (
                        nodes[nid][0] < gbb[0] - ent_tol or nodes[nid][1] < gbb[1] - ent_tol or nodes[nid][2] < gbb[2] - ent_tol
                        or nodes[nid][0] > gbb[3] + ent_tol or nodes[nid][1] > gbb[4] + ent_tol or nodes[nid][2] > gbb[5] + ent_tol
                    )
                    for nid in nids
                ):
                    errors.append(f"classified nodes on entity {ekey} lie outside $Entities bounds")

    # Parametric coordinate mapping statistics per entity
    if parametric_samples:
        for pkey, recs in parametric_samples.items():
            if not recs:
                continue
            pdim = pkey[0]
            pmin = tuple(min(uv[j] for _, uv in recs) for j in range(pdim))
            pmax = tuple(max(uv[j] for _, uv in recs) for j in range(pdim))
            uniq_xyz = len({(round(x[0], 6), round(x[1], 6), round(x[2], 6)) for x, _ in recs})
            uniq_uv = len({tuple(round(v, 6) for v in uv) for _, uv in recs})
            det_uv = 0.0
            if pdim == 2 and len(recs) >= 3:
                mu = sum(uv[0] for _, uv in recs) / len(recs)
                mv = sum(uv[1] for _, uv in recs) / len(recs)
                cuu = sum((uv[0] - mu) ** 2 for _, uv in recs) / len(recs)
                cvv = sum((uv[1] - mv) ** 2 for _, uv in recs) / len(recs)
                cuv = sum((uv[0] - mu) * (uv[1] - mv) for _, uv in recs) / len(recs)
                det_uv = max(0.0, cuu * cvv - cuv * cuv)
            pm.param_entity_stats[pkey] = (len(recs), pmin, pmax, uniq_xyz, uniq_uv, det_uv)
            pm.param_entity_samples[pkey] = _sample_stride(recs, 2000)

    # Directed shared-edge orientation consistency within each 2D surface entity
    if surf_elems_with_ent:
        by_surf_ent: dict[int, list[tuple[int, list[int]]]] = {}
        for s_ent, s_et, s_ns in surf_elems_with_ent:
            by_surf_ent.setdefault(s_ent, []).append((s_et, s_ns))
        incons_orient = 0
        for s_ent, s_elems in by_surf_ent.items():
            dir_e: dict[tuple[int, int], int] = {}
            undir_e: dict[tuple[int, int], int] = {}
            nrm_list: list[tuple[tuple[float, float, float], tuple[float, float, float]]] = []
            for s_et, s_ns in s_elems:
                nc_s = _SURF_CORNER_COUNT.get(s_et, 0)
                if nc_s < 3:
                    continue
                for k_e in range(nc_s):
                    u_e, v_e = s_ns[k_e], s_ns[(k_e + 1) % nc_s]
                    dir_e[(u_e, v_e)] = dir_e.get((u_e, v_e), 0) + 1
                    uk = (u_e, v_e) if u_e < v_e else (v_e, u_e)
                    undir_e[uk] = undir_e.get(uk, 0) + 1
                p0, p1, p2 = nodes[s_ns[0]], nodes[s_ns[1]], nodes[s_ns[2]]
                ax, ay, az = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
                bx, by, bz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
                nx, ny, nz = ay * bz - az * by, az * bx - ax * bz, ax * by - ay * bx
                nn = math.sqrt(nx * nx + ny * ny + nz * nz)
                if nn > 1e-18:
                    inv_n = 1.0 / nn
                    inv_c = 1.0 / nc_s
                    cent = (
                        sum(nodes[s_ns[k]][0] for k in range(nc_s)) * inv_c,
                        sum(nodes[s_ns[k]][1] for k in range(nc_s)) * inv_c,
                        sum(nodes[s_ns[k]][2] for k in range(nc_s)) * inv_c,
                    )
                    nrm_list.append((cent, (nx * inv_n, ny * inv_n, nz * inv_n)))
            for (u_e, v_e), tot_c in undir_e.items():
                if tot_c == 2:
                    if dir_e.get((u_e, v_e), 0) == 2 or dir_e.get((v_e, u_e), 0) == 2:
                        incons_orient += 1
            if nrm_list:
                pm.surf_ent_normals[s_ent] = _sample_stride(nrm_list, 16)
        pm.surf_orient_inconsistent_edges = incons_orient

    # 2D topology validation (overlap/folding, boundary loops, perimeter, spatial BVHs)
    if pm.max_dim == 2 and elements_by_dim.get(2):
        pm.is_planar_2d, pm.bnd_loops_2d, pm.bnd_perimeter_2d, bnd_segs = _analyze_2d_topology(
            elements_by_dim[2], nodes, diag, errors,
        )
        if bnd_segs:
            pm.bnd_seg_bvh_2d = _build_seg_bvh(bnd_segs)
            bpts: list[tuple[float, float, float]] = []
            for a, b in _sample_stride(bnd_segs, 1000):
                bpts.append(a)
                bpts.append(b)
                bpts.append(((a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5, (a[2] + b[2]) * 0.5))
            pm.bnd_seg_samples_2d = _sample_stride(bpts, 2000)
        pm.tri_bvh_2d, pm.sample_pts_2d = _build_2d_tri_bvh(elements_by_dim[2], nodes)

    # 3D boundary conformity, cavity checks, and outer surface spatial BVH
    if elements_by_dim.get(3):
        _check_3d_conformity_and_cavities(
            elements_3d=elements_by_dim[3], surf_elems_with_ent=surf_elems_with_ent, nodes=nodes,
            vol_bound_surfs=vol_bound_surfs, part_vol_bound_surfs=part_vol_bound_surfs,
            part_parent=part_parent, errors=errors,
        )
        pm.outer_tri_bvh_3d, pm.outer_sample_pts_3d = _build_vol_outer_tri_data(elements_by_dim[3], nodes)

    # Periodic node-pair, slave-closure, unique-master, high-order policy, and affine validation
    per_tol = max(1e-5, 1e-3 * diag)
    for pdim, slave_ent, master_ent, affine, pairs in periodic_raw:
        if affine is not None:
            if len(affine) != 16 or not all(math.isfinite(v) for v in affine):
                errors.append(f"non-finite or malformed periodic affine matrix for ({pdim}, {slave_ent}, {master_ent})")
                continue
        seen_slaves: set[int] = set()
        seen_masters: set[int] = set()
        for sn, mn in pairs:
            if sn in seen_slaves:
                errors.append(f"duplicate slave node {sn} in periodic link ({pdim}, {slave_ent}, {master_ent})")
                break
            if mn in seen_masters:
                errors.append(f"duplicate master node {mn} in periodic link ({pdim}, {slave_ent}, {master_ent})")
                break
            seen_slaves.add(sn)
            seen_masters.add(mn)
            if sn not in nodes or mn not in nodes:
                errors.append(f"periodic pair ({sn}, {mn}) references missing node")
                break
            if affine is not None:
                mx, my, mz = nodes[mn]
                tx = affine[0] * mx + affine[1] * my + affine[2] * mz + affine[3]
                ty = affine[4] * mx + affine[5] * my + affine[6] * mz + affine[7]
                tz = affine[8] * mx + affine[9] * my + affine[10] * mz + affine[11]
                d_per = math.dist(nodes[sn], (tx, ty, tz))
                if not math.isfinite(d_per) or d_per > per_tol:
                    errors.append(f"periodic node pair ({sn}, {mn}) violates affine transform")
                    break
        ent_n = entity_nodes.get((pdim, slave_ent), set()) if entity_nodes is not None else set()
        closure_n = elem_nodes_by_ent.get((pdim, slave_ent), set())
        all_slave_n = ent_n | closure_n
        if all_slave_n:
            req_primary = (all_slave_n & primary_nodes) if primary_nodes else all_slave_n
            ho_slave = (all_slave_n - primary_nodes) if primary_nodes else set()
            missing_primary = req_primary - seen_slaves
            if missing_primary:
                errors.append(
                    f"periodic link ({pdim}, {slave_ent}, {master_ent}) omits {len(missing_primary)} "
                    f"required primary slave node(s)"
                )
            paired_ho = seen_slaves & ho_slave
            covers_ho = bool(ho_slave and ho_slave <= seen_slaves)
            if paired_ho and not covers_ho:
                errors.append(
                    f"periodic link ({pdim}, {slave_ent}, {master_ent}) omits {len(ho_slave - seen_slaves)} "
                    f"high-order slave node(s)"
                )
        else:
            covers_ho = False
        master_all_n = (
            (entity_nodes.get((pdim, master_ent), set()) if entity_nodes is not None else set())
            | elem_nodes_by_ent.get((pdim, master_ent), set())
        )
        if master_all_n and not (seen_masters <= master_all_n):
            # Only enforce when master entity's closure is present in this file
            extra_m = seen_masters - master_all_n
            if len(extra_m) > 0 and (pdim, master_ent) in elem_nodes_by_ent:
                errors.append(
                    f"periodic link ({pdim}, {slave_ent}, {master_ent}) maps {len(extra_m)} "
                    f"node(s) outside master entity"
                )
        pm.periodic_links[(pdim, slave_ent, master_ent)] = (affine, len(pairs), covers_ho)

    # Partition ownership, balance, and connectivity checks
    if n_partitions > 0 and elements_by_dim:
        md = pm.max_dim
        if dim_multi_owned.get(md, 0) > 0:
            errors.append(f"{dim_multi_owned[md]} dim-{md} element(s) multi-owned across partitions")
        if dim_unowned.get(md, 0) > 0:
            errors.append(f"{dim_unowned[md]} dim-{md} element(s) have no partition owner")
        empty_parts = []
        active_parts = []
        for pid in range(1, n_partitions + 1):
            pele = part_dim_elems.get((md, pid), [])
            pm.part_elem_counts[pid] = len(pele)
            if not pele:
                empty_parts.append(pid)
            else:
                active_parts.append(pid)
                pm.part_components[pid] = _count_face_components(pele) if md in (2, 3) else 1
        if sum(pm.part_elem_counts.values()) != len(elements_by_dim[md]):
            errors.append("partitioned top-dim element sum mismatch")
        if split_partition_pid is not None:
            if active_parts != [split_partition_pid]:
                errors.append(
                    f"split partition file expects sole active partition [{split_partition_pid}], got {active_parts}"
                )
            else:
                pm.part_balance_ratio = 1.0
        elif empty_parts:
            errors.append(f"empty partition(s): {empty_parts}")
        else:
            vals_c = list(pm.part_elem_counts.values())
            pm.part_balance_ratio = max(vals_c) / min(vals_c) if min(vals_c) > 0 else None

        # Validate MSH 4.x $GhostElements records (unique top-dim element tags, valid owner &
        # neighbor partitions, node adjacency, AND complete coverage of every face-adjacent interface)
        if ghost_records is not None:
            pm.ghost_elem_count = len(ghost_records)
            if ghost_records:
                part_nodes: dict[int, set[int]] = {}
                for pid in range(1, n_partitions + 1):
                    pnodes: set[int] = set()
                    for _et, pns in part_dim_elems.get((md, pid), ()):
                        pnodes.update(pns)
                    part_nodes[pid] = pnodes
                seen_ghost_etags: set[int] = set()
                ghost_map: dict[int, set[int]] = {}
                dup_ghosts = 0
                bad_ghosts = 0
                for getag, owner_p, gparts in ghost_records:
                    if getag in seen_ghost_etags:
                        dup_ghosts += 1
                        continue
                    seen_ghost_etags.add(getag)
                    if elem_by_tag is None or getag not in elem_by_tag:
                        bad_ghosts += 1
                        continue
                    gedim, _getype, gns, gowners = elem_by_tag[getag]
                    if gedim != md:
                        bad_ghosts += 1
                        continue
                    if not (1 <= owner_p <= n_partitions) or (gowners and owner_p not in gowners):
                        bad_ghosts += 1
                        continue
                    if not gparts or len(set(gparts)) != len(gparts):
                        bad_ghosts += 1
                        continue
                    gnode_set = set(gns)
                    if any(
                        not (1 <= gp <= n_partitions)
                        or gp == owner_p
                        or (split_partition_pid is None and not (gnode_set & part_nodes.get(gp, set())))
                        for gp in gparts
                    ):
                        bad_ghosts += 1
                        continue
                    ghost_map[getag] = set(gparts)
                if dup_ghosts > 0:
                    errors.append(f"{dup_ghosts} duplicate element tag(s) in $GhostElements")
                if bad_ghosts > 0:
                    errors.append(f"{bad_ghosts} invalid or non-adjacent $GhostElements record(s)")
                # Interface completeness: every top-dim element sharing a face across a partition boundary
                # MUST be listed as a ghost for the neighbor partition sharing that face.
                if elem_by_tag is not None and md in (2, 3):
                    face_to_elems: dict[tuple[int, ...], list[tuple[int, int]]] = {}
                    for etag_t, (ed_t, et_t, ns_t, own_t) in elem_by_tag.items():
                        if ed_t != md or len(own_t) != 1:
                            continue
                        faces_t = _ELEM_FACES.get(et_t)
                        if not faces_t:
                            continue
                        op = own_t[0]
                        for f in faces_t:
                            fkey = tuple(sorted(ns_t[k] for k in f))
                            face_to_elems.setdefault(fkey, []).append((etag_t, op))
                    missing_ifaces = 0
                    for inc in face_to_elems.values():
                        if len(inc) == 2 and inc[0][1] != inc[1][1]:
                            (e0, p0), (e1, p1) = inc[0], inc[1]
                            if p1 not in ghost_map.get(e0, ()):
                                missing_ifaces += 1
                            if p0 not in ghost_map.get(e1, ()):
                                missing_ifaces += 1
                    if missing_ifaces > 0:
                        errors.append(f"$GhostElements omits {missing_ifaces} required cross-partition interface ghost(s)")
        elif ghost_elem_count_override is not None:
            pm.ghost_elem_count = ghost_elem_count_override

    pm.errors = errors[:8]
    pm.valid = not errors
    return pm


def _expect_end(lines: list[str], idx: int, end_tag: str, errors: list[str]) -> int:
    """Verify lines[idx] is the exact closing `end_tag`; record an error if missing."""
    if idx >= len(lines) or lines[idx].strip() != end_tag:
        errors.append(f"missing {end_tag}")
        return idx - 1
    return idx


def _parse_msh41_ascii(
    data: bytes, ver_str: str, size_t: int, split_partition_pid: int | None = None,
) -> ParsedMesh | None:
    lines = data.decode("utf-8", "replace").splitlines()
    phys_names: set[tuple[int, int, str]] = set()
    entity_phys: dict[tuple[int, int], tuple[int, ...]] = {}
    entity_counts: tuple[int, int, int, int] | None = None
    entity_points: dict[int, tuple[float, float, float]] = {}
    entity_bounds: dict[tuple[int, int], tuple[float, float, float, float, float, float]] = {}
    entity_bnd_tags: dict[tuple[int, int], frozenset[int]] = {}
    entity_nodes: dict[tuple[int, int], set[int]] = {}
    unsupported_data_sections: set[str] = set()
    elem_by_tag: dict[int, tuple[int, int, list[int], tuple[int, ...]]] = {}
    ghost_records: list[tuple[int, int, tuple[int, ...]]] = []
    has_entities = False
    has_parametric = False
    parametric_entities: set[tuple[int, int]] = set()
    parametric_samples: dict[tuple[int, int], list[tuple[tuple[float, float, float], tuple[float, ...]]]] = {}
    entity_node_blocks: set[tuple[int, int]] = set()
    has_ghosts = False
    saw_format = False
    saw_nodes = False
    saw_elems = False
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
                saw_format = True
                i += 2
                i = _expect_end(lines, i, "$EndMeshFormat", errors)
            elif ln == "$PhysicalNames":
                i += 1
                cnt = int(lines[i].strip())
                i += 1
                for _ in range(cnt):
                    parts = lines[i].strip().split(None, 2)
                    phys_names.add((int(parts[0]), int(parts[1]), parts[2].strip('"')))
                    i += 1
                i = _expect_end(lines, i, "$EndPhysicalNames", errors)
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
                        coords = [float(v) for v in vals[1:1 + ncoord]]
                        if len(coords) != ncoord or not all(math.isfinite(c) for c in coords):
                            errors.append(f"non-finite $Entities coords for ({dim}, {etag_ent})")
                        elif dim == 0:
                            if ncoord == 3:
                                entity_points[etag_ent] = (coords[0], coords[1], coords[2])
                            else:
                                entity_points[etag_ent] = (
                                    0.5 * (coords[0] + coords[3]),
                                    0.5 * (coords[1] + coords[4]),
                                    0.5 * (coords[2] + coords[5]),
                                )
                        else:
                            entity_bounds[(dim, etag_ent)] = (
                                coords[0], coords[1], coords[2], coords[3], coords[4], coords[5],
                            )
                        pos = 1 + ncoord
                        n_phys = int(vals[pos])
                        pos += 1
                        ptags = tuple(int(vals[pos + k]) for k in range(n_phys))
                        pos += n_phys
                        entity_phys[(dim, etag_ent)] = ptags
                        if dim > 0:
                            n_bnd = int(vals[pos])
                            pos += 1
                            bset: set[int] = set()
                            for k in range(n_bnd):
                                bt = abs(int(vals[pos + k]))
                                bset.add(bt)
                                if dim == 3:
                                    vol_bound_surfs.add(bt)
                            entity_bnd_tags[(dim, etag_ent)] = frozenset(bset)
                            pos += n_bnd
                        i += 1
                i = _expect_end(lines, i, "$EndEntities", errors)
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
                i = _expect_end(lines, i, "$EndPartitionedEntities", errors)
            elif ln == "$GhostElements":
                has_ghosts = True
                i += 1
                n_ghost_el = int(lines[i].strip())
                if n_ghost_el < 0:
                    errors.append("negative $GhostElements count")
                    n_ghost_el = 0
                i += 1
                for _ in range(n_ghost_el):
                    vals = [int(v) for v in lines[i].split()]
                    if len(vals) < 3:
                        errors.append("truncated $GhostElements record")
                        i += 1
                        continue
                    getag, owner_p, n_gp = vals[0], vals[1], vals[2]
                    if len(vals) != 3 + n_gp:
                        errors.append("malformed $GhostElements partition list")
                    else:
                        ghost_records.append((getag, owner_p, tuple(vals[3:])))
                    i += 1
                i = _expect_end(lines, i, "$EndGhostElements", errors)
            elif ln == "$Nodes":
                saw_nodes = True
                i += 1
                hdr = [int(v) for v in lines[i].split()]
                if (ver >= 4.1 and len(hdr) != 4) or (ver < 4.1 and len(hdr) != 2):
                    errors.append("invalid $Nodes header")
                nb_blocks, total_nodes = hdr[0], hdr[1]
                min_ntag, max_ntag = (hdr[2], hdr[3]) if len(hdr) >= 4 else (1, 1 << 62)
                if nb_blocks < 0 or total_nodes < 0:
                    errors.append("negative $Nodes counts")
                i += 1
                parsed_nodes = 0
                for _ in range(max(0, nb_blocks)):
                    bp = [int(v) for v in lines[i].split()]
                    if ver >= 4.1:
                        edim, etag, param, n = bp[0], bp[1], bp[2], bp[3]
                    else:
                        etag, edim, param, n = bp[0], bp[1], bp[2], bp[3]
                    if edim not in (0, 1, 2, 3):
                        errors.append(f"invalid $Nodes block entityDim {edim}")
                    if param not in (0, 1):
                        errors.append(f"invalid $Nodes block parametric flag {param}")
                    if n < 0:
                        errors.append("negative $Nodes block count")
                        n = 0
                    ent_nset = entity_nodes.setdefault((edim, etag), set())
                    if n > 0:
                        entity_node_blocks.add((edim, etag))
                    if param == 1:
                        has_parametric = True
                        if n > 0 and edim in (1, 2, 3):
                            parametric_entities.add((edim, etag))
                    expected_coords = 3 + edim if (param == 1 and edim in (1, 2, 3)) else 3
                    i += 1
                    if ver >= 4.1:
                        tags = [int(lines[i + k]) for k in range(n)]
                        ent_nset.update(tags)
                        i += n
                        for k, tag in enumerate(tags):
                            if tag <= 0 or not (min_ntag <= tag <= max_ntag):
                                errors.append(f"node tag {tag} outside declared bounds [{min_ntag}, {max_ntag}]")
                            cs = [float(v) for v in lines[i + k].split()]
                            if len(cs) != expected_coords or not all(math.isfinite(c) for c in cs):
                                errors.append(
                                    f"invalid coords for node {tag} (expected {expected_coords} finite floats, got {len(cs)})"
                                )
                                continue
                            if tag in nodes:
                                errors.append(f"duplicate node tag {tag}")
                            nodes[tag] = (cs[0], cs[1], cs[2])
                            if param == 1 and edim in (1, 2, 3):
                                parametric_samples.setdefault((edim, etag), []).append(
                                    ((cs[0], cs[1], cs[2]), tuple(cs[3:3 + edim]))
                                )
                            parsed_nodes += 1
                        i += n
                    else:
                        for k in range(n):
                            parts = lines[i + k].split()
                            tag = int(parts[0])
                            ent_nset.add(tag)
                            cs = [float(v) for v in parts[1:]]
                            if len(cs) != expected_coords or not all(math.isfinite(c) for c in cs):
                                errors.append(
                                    f"invalid coords for node {tag} (expected {expected_coords} finite floats, got {len(cs)})"
                                )
                                continue
                            if tag in nodes:
                                errors.append(f"duplicate node tag {tag}")
                            nodes[tag] = (cs[0], cs[1], cs[2])
                            if param == 1 and edim in (1, 2, 3):
                                parametric_samples.setdefault((edim, etag), []).append(
                                    ((cs[0], cs[1], cs[2]), tuple(cs[3:3 + edim]))
                                )
                            parsed_nodes += 1
                        i += n
                if parsed_nodes != total_nodes or len(nodes) != total_nodes:
                    errors.append(f"$Nodes count mismatch: parsed {parsed_nodes}/{len(nodes)} vs header {total_nodes}")
                i = _expect_end(lines, i, "$EndNodes", errors)
            elif ln == "$Elements":
                saw_elems = True
                i += 1
                hdr = [int(v) for v in lines[i].split()]
                if (ver >= 4.1 and len(hdr) != 4) or (ver < 4.1 and len(hdr) != 2):
                    errors.append("invalid $Elements header")
                nb_blocks, total_elems = hdr[0], hdr[1]
                min_etag, max_etag = (hdr[2], hdr[3]) if len(hdr) >= 4 else (1, 1 << 62)
                if nb_blocks < 0 or total_elems < 0:
                    errors.append("negative $Elements counts")
                i += 1
                seen_etags: set[int] = set()
                parsed_elems = 0
                for _ in range(max(0, nb_blocks)):
                    bp = [int(v) for v in lines[i].split()]
                    if ver >= 4.1:
                        edim, etag_ent, etype, n = bp[0], bp[1], bp[2], bp[3]
                    else:
                        etag_ent, edim, etype, n = bp[0], bp[1], bp[2], bp[3]
                    if n < 0:
                        errors.append("negative $Elements block count")
                        n = 0
                    b_ptags = part_phys.get((edim, etag_ent))
                    if b_ptags is None:
                        b_ptags = entity_phys.get((edim, etag_ent), ())
                    b_owners = part_owners.get((edim, etag_ent), ())
                    i += 1
                    for k in range(n):
                        vals = [int(v) for v in lines[i + k].split()]
                        etag, ns = vals[0], vals[1:]
                        if etag <= 0 or etag in seen_etags or not (min_etag <= etag <= max_etag):
                            errors.append(f"invalid/duplicate/out-of-bounds element tag {etag}")
                        seen_etags.add(etag)
                        elem_by_tag[etag] = (edim, etype, ns, b_owners)
                        raw_elems.append((edim, etag_ent, etype, ns, b_ptags, b_owners))
                        parsed_elems += 1
                    i += n
                if parsed_elems != total_elems:
                    errors.append(f"$Elements count mismatch: parsed {parsed_elems} vs header {total_elems}")
                i = _expect_end(lines, i, "$EndElements", errors)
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
                i = _expect_end(lines, i, "$EndPeriodic", errors)
            elif ln.startswith("$"):
                if ln.startswith("$End"):
                    errors.append(f"unexpected closing tag {ln}")
                else:
                    sec_name = ln[1:]
                    if sec_name not in _MSH_MESH_SECTIONS:
                        unsupported_data_sections.add(sec_name)
                    end_tag = f"$End{sec_name}"
                    i += 1
                    closed = False
                    while i < len(lines):
                        cur = lines[i].strip()
                        if cur == end_tag:
                            closed = True
                            break
                        if cur.startswith("$"):
                            errors.append(f"missing {end_tag} before {cur}")
                            i -= 1
                            break
                        i += 1
                    if not closed and i >= len(lines):
                        errors.append(f"missing {end_tag}")
            i += 1
    except (ValueError, IndexError) as e:
        return ParsedMesh(fmt_key=("msh", ver_str, 0, size_t), valid=False, errors=[f"parse error: {e}"])

    if not (saw_format and saw_nodes and saw_elems):
        errors.append("missing required MSH section ($MeshFormat/$Nodes/$Elements)")

    return _finalize_mesh(
        fmt_key=("msh", ver_str, 0, size_t),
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
        entity_nodes=entity_nodes,
        unsupported_data_sections=unsupported_data_sections,
        entity_points=entity_points,
        entity_bounds=entity_bounds,
        entity_bnd_tags=entity_bnd_tags,
        elem_by_tag=elem_by_tag,
        ghost_records=ghost_records if has_ghosts else None,
        parametric_entities=parametric_entities,
        entity_node_blocks=entity_node_blocks,
        parametric_samples=parametric_samples,
        split_partition_pid=split_partition_pid,
    )


def _parse_msh41_binary(
    data: bytes, ver_str: str, size_t: int, split_partition_pid: int | None = None,
) -> ParsedMesh | None:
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
    entity_points: dict[int, tuple[float, float, float]] = {}
    entity_bounds: dict[tuple[int, int], tuple[float, float, float, float, float, float]] = {}
    entity_bnd_tags: dict[tuple[int, int], frozenset[int]] = {}
    entity_nodes: dict[tuple[int, int], set[int]] = {}
    unsupported_data_sections: set[str] = set()
    elem_by_tag: dict[int, tuple[int, int, list[int], tuple[int, ...]]] = {}
    ghost_records: list[tuple[int, int, tuple[int, ...]]] = []
    has_entities = False
    has_parametric = False
    parametric_entities: set[tuple[int, int]] = set()
    parametric_samples: dict[tuple[int, int], list[tuple[tuple[float, float, float], tuple[float, ...]]]] = {}
    entity_node_blocks: set[tuple[int, int]] = set()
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
                if rline() != b"$EndPhysicalNames":
                    errors.append("missing $EndPhysicalNames")
            elif ln == b"$Entities":
                has_entities = True
                counts = rfmt(f"4{zf}")
                entity_counts = (counts[0], counts[1], counts[2], counts[3])
                for dim, cnt in enumerate(counts):
                    ncoord = 3 if dim == 0 else 6
                    for _ in range(cnt):
                        (etag_ent,) = rfmt("i")
                        coords = rfmt(f"{ncoord}d")
                        if not all(math.isfinite(c) for c in coords):
                            errors.append(f"non-finite binary $Entities coords for ({dim}, {etag_ent})")
                        elif dim == 0:
                            entity_points[etag_ent] = (coords[0], coords[1], coords[2])
                        else:
                            entity_bounds[(dim, etag_ent)] = (
                                coords[0], coords[1], coords[2], coords[3], coords[4], coords[5],
                            )
                        (n_phys,) = rfmt(zf)
                        ptags = rfmt(f"{n_phys}i") if n_phys else ()
                        entity_phys[(dim, etag_ent)] = ptags
                        if dim > 0:
                            (n_bnd,) = rfmt(zf)
                            bnds = rfmt(f"{n_bnd}i") if n_bnd else ()
                            entity_bnd_tags[(dim, etag_ent)] = frozenset(abs(bt) for bt in bnds)
                            if dim == 3:
                                for bt in bnds:
                                    vol_bound_surfs.add(abs(bt))
                if data[pos:pos + 1] == b"\n":
                    pos += 1
                if rline() != b"$EndEntities":
                    errors.append("missing $EndEntities")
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
                if rline() != b"$EndPartitionedEntities":
                    errors.append("missing $EndPartitionedEntities")
            elif ln == b"$GhostElements":
                has_ghosts = True
                (n_ghost_el,) = rfmt(zf)
                for _ in range(n_ghost_el):
                    (getag,) = rfmt(zf)
                    (owner_p,) = rfmt("i")
                    (n_gp,) = rfmt(zf)
                    gparts = rfmt(f"{n_gp}i") if n_gp else ()
                    ghost_records.append((getag, owner_p, gparts))
                if data[pos:pos + 1] == b"\n":
                    pos += 1
                if rline() != b"$EndGhostElements":
                    errors.append("missing $EndGhostElements")
            elif ln == b"$Nodes":
                nb_blocks, total_nodes, mint, maxt = rfmt(f"4{zf}")
                parsed_nodes = 0
                for _ in range(nb_blocks):
                    edim, etag_ent, param = rfmt("3i")
                    (n,) = rfmt(zf)
                    if edim not in (0, 1, 2, 3):
                        errors.append(f"invalid binary $Nodes block entityDim {edim}")
                    if param not in (0, 1):
                        errors.append(f"invalid binary $Nodes block parametric flag {param}")
                    if n > 0:
                        entity_node_blocks.add((edim, etag_ent))
                    if param == 1:
                        has_parametric = True
                        if n > 0 and edim in (1, 2, 3):
                            parametric_entities.add((edim, etag_ent))
                    tags = rfmt(f"{n}{zf}") if n else ()
                    entity_nodes.setdefault((edim, etag_ent), set()).update(tags)
                    stride = 3 + (edim if (param == 1 and edim in (1, 2, 3)) else 0)
                    coords = struct.unpack(f"<{n * stride}d", take(n * stride * 8)) if n else ()
                    for k, tag in enumerate(tags):
                        if tag <= 0 or not (mint <= tag <= maxt):
                            errors.append(f"binary node tag {tag} out of bounds")
                        off = k * stride
                        if not all(math.isfinite(coords[off + j]) for j in range(stride)):
                            errors.append(f"non-finite binary coords for node {tag}")
                        nodes[tag] = (coords[off], coords[off + 1], coords[off + 2])
                        if param == 1 and edim in (1, 2, 3):
                            parametric_samples.setdefault((edim, etag_ent), []).append(
                                (
                                    (coords[off], coords[off + 1], coords[off + 2]),
                                    tuple(coords[off + 3 + j] for j in range(edim)),
                                )
                            )
                        parsed_nodes += 1
                if parsed_nodes != total_nodes or len(nodes) != total_nodes:
                    errors.append(f"binary $Nodes count mismatch: {parsed_nodes} vs {total_nodes}")
                if data[pos:pos + 1] == b"\n":
                    pos += 1
                if rline() != b"$EndNodes":
                    errors.append("missing $EndNodes")
            elif ln == b"$Elements":
                nb_blocks, total_elems, mint, maxt = rfmt(f"4{zf}")
                seen_etags: set[int] = set()
                parsed_elems = 0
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
                        if etag <= 0 or etag in seen_etags or not (mint <= etag <= maxt):
                            errors.append(f"invalid/duplicate binary element tag {etag}")
                        seen_etags.add(etag)
                        elem_by_tag[etag] = (edim, etype, ns, b_owners)
                        raw_elems.append((edim, etag_ent, etype, ns, b_ptags, b_owners))
                        parsed_elems += 1
                if parsed_elems != total_elems:
                    errors.append(f"binary $Elements count mismatch: {parsed_elems} vs {total_elems}")
                if data[pos:pos + 1] == b"\n":
                    pos += 1
                if rline() != b"$EndElements":
                    errors.append("missing $EndElements")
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
                if rline() != b"$EndPeriodic":
                    errors.append("missing $EndPeriodic")
            elif ln.startswith(b"$"):
                sec_name = ln[1:].decode("ascii", "replace")
                if sec_name not in _MSH_MESH_SECTIONS:
                    unsupported_data_sections.add(sec_name)
                end_tok = b"$End" + ln[1:] + b"\n"
                k = data.find(end_tok, pos)
                if k < 0:
                    raise ValueError(f"missing {end_tok!r}")
                pos = k + len(end_tok)
    except (ValueError, struct.error, IndexError) as e:
        return ParsedMesh(fmt_key=("msh", ver_str, 1, size_t), valid=False, errors=[f"binary parse error: {e}"])

    return _finalize_mesh(
        fmt_key=("msh", ver_str, 1, size_t),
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
        entity_nodes=entity_nodes,
        unsupported_data_sections=unsupported_data_sections,
        entity_points=entity_points,
        entity_bounds=entity_bounds,
        entity_bnd_tags=entity_bnd_tags,
        elem_by_tag=elem_by_tag,
        ghost_records=ghost_records if has_ghosts else None,
        parametric_entities=parametric_entities,
        entity_node_blocks=entity_node_blocks,
        parametric_samples=parametric_samples,
        split_partition_pid=split_partition_pid,
    )


def _parse_msh2_ascii(
    data: bytes, ver_str: str, size_t: int, split_partition_pid: int | None = None,
) -> ParsedMesh | None:
    lines = data.decode("utf-8", "replace").splitlines()
    phys_names: set[tuple[int, int, str]] = set()
    nodes: dict[int, tuple[float, float, float]] = {}
    raw_elems: list[tuple[int, int, int, list[int], tuple[int, ...], tuple[int, ...]]] = []
    periodic_raw: list[tuple[int, int, int, tuple[float, ...] | None, list[tuple[int, int]]]] = []
    unsupported_data_sections: set[str] = set()
    has_parametric = False
    parametric_entities: set[tuple[int, int]] = set()
    parametric_samples: dict[tuple[int, int], list[tuple[tuple[float, float, float], tuple[float, ...]]]] = {}
    has_ghosts = False
    ghost_count = 0
    saw_format = False
    saw_nodes = False
    saw_elems = False
    max_part = 0
    errors: list[str] = []
    i = 0
    try:
        while i < len(lines):
            ln = lines[i].strip()
            if ln == "$MeshFormat":
                saw_format = True
                i += 2
                i = _expect_end(lines, i, "$EndMeshFormat", errors)
            elif ln == "$PhysicalNames":
                i += 1
                cnt = int(lines[i].strip())
                i += 1
                for _ in range(cnt):
                    parts = lines[i].strip().split(None, 2)
                    phys_names.add((int(parts[0]), int(parts[1]), parts[2].strip('"')))
                    i += 1
                i = _expect_end(lines, i, "$EndPhysicalNames", errors)
            elif ln in ("$Nodes", "$ParametricNodes"):
                saw_nodes = True
                end_tag = "$EndParametricNodes" if ln == "$ParametricNodes" else "$EndNodes"
                if ln == "$ParametricNodes":
                    has_parametric = True
                i += 1
                nn = int(lines[i].strip())
                i += 1
                for _ in range(nn):
                    parts = lines[i].split()
                    tag = int(parts[0])
                    if tag in nodes:
                        errors.append(f"duplicate node tag {tag}")
                    xyz = (float(parts[1]), float(parts[2]), float(parts[3]))
                    nodes[tag] = xyz
                    if ln == "$ParametricNodes" and len(parts) >= 6:
                        pdim = int(parts[4])
                        ptag = int(parts[5])
                        if pdim in (1, 2) and len(parts) >= 6 + pdim:
                            uv = tuple(float(parts[6 + k]) for k in range(pdim))
                            if all(math.isfinite(v) for v in uv):
                                parametric_entities.add((pdim, ptag))
                                parametric_samples.setdefault((pdim, ptag), []).append((xyz, uv))
                            else:
                                errors.append(f"non-finite MSH2 parametric coords for node {tag}")
                    i += 1
                if len(nodes) != nn:
                    errors.append(f"msh2 $Nodes count mismatch: {len(nodes)} vs {nn}")
                i = _expect_end(lines, i, end_tag, errors)
            elif ln == "$Elements":
                saw_elems = True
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
                            ghost_count += 1
                        owners = pos_p
                        if pos_p:
                            max_part = max(max_part, max(pos_p))
                    edim = _MSH_DIM.get(etype, 0)
                    raw_elems.append((edim, ent_tag, etype, ns, ptags, owners))
                    i += 1
                i = _expect_end(lines, i, "$EndElements", errors)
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
                i = _expect_end(lines, i, "$EndPeriodic", errors)
            elif ln.startswith("$"):
                if ln.startswith("$End"):
                    errors.append(f"unexpected closing tag {ln}")
                else:
                    sec_name = ln[1:]
                    if sec_name not in _MSH_MESH_SECTIONS:
                        unsupported_data_sections.add(sec_name)
                    end_tag = f"$End{sec_name}"
                    i += 1
                    closed = False
                    while i < len(lines):
                        cur = lines[i].strip()
                        if cur == end_tag:
                            closed = True
                            break
                        if cur.startswith("$"):
                            errors.append(f"missing {end_tag} before {cur}")
                            i -= 1
                            break
                        i += 1
                    if not closed and i >= len(lines):
                        errors.append(f"missing {end_tag}")
            i += 1
    except (ValueError, IndexError) as e:
        return ParsedMesh(fmt_key=("msh", ver_str, 0, size_t), valid=False, errors=[f"msh2 parse error: {e}"])

    if not (saw_format and saw_nodes and saw_elems):
        errors.append("missing required MSH2 section")

    return _finalize_mesh(
        fmt_key=("msh", ver_str, 0, size_t),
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
        unsupported_data_sections=unsupported_data_sections,
        ghost_elem_count_override=ghost_count if has_ghosts else None,
        parametric_entities=parametric_entities,
        parametric_samples=parametric_samples,
        split_partition_pid=split_partition_pid,
    )


def _parse_msh2_binary(
    data: bytes, ver_str: str, size_t: int, split_partition_pid: int | None = None,
) -> ParsedMesh | None:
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
    periodic_raw: list[tuple[int, int, int, tuple[float, ...] | None, list[tuple[int, int]]]] = []
    unsupported_data_sections: set[str] = set()
    has_parametric = False
    has_ghosts = False
    ghost_count = 0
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
                if rline() != b"$EndMeshFormat":
                    errors.append("missing $EndMeshFormat")
            elif ln == b"$PhysicalNames":
                cnt = int(rline())
                for _ in range(cnt):
                    parts = rline().decode("utf-8", "replace").strip().split(None, 2)
                    phys_names.add((int(parts[0]), int(parts[1]), parts[2].strip('"')))
                if rline() != b"$EndPhysicalNames":
                    errors.append("missing $EndPhysicalNames")
            elif ln == b"$Nodes":
                nn = int(rline())
                for _ in range(nn):
                    tag, x, y, z = struct.unpack("<i3d", take(28))
                    nodes[tag] = (x, y, z)
                if data[pos:pos + 1] == b"\n":
                    pos += 1
                if rline() != b"$EndNodes":
                    errors.append("missing $EndNodes")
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
                                ghost_count += 1
                            owners = pos_p
                            if pos_p:
                                max_part = max(max_part, max(pos_p))
                        raw_elems.append((_MSH_DIM.get(etype, 0), ent_tag, etype, ns, ptags, owners))
                    parsed += ne_blk
                if parsed != ne_total:
                    errors.append(f"binary msh2 $Elements count mismatch: {parsed} vs {ne_total}")
                if data[pos:pos + 1] == b"\n":
                    pos += 1
                if rline() != b"$EndElements":
                    errors.append("missing $EndElements")
            elif ln == b"$Periodic":
                # In Gmsh MSH 2.2, $Periodic is always ASCII even in binary mesh files
                n_links = int(rline())
                for _ in range(n_links):
                    pdim, slave_ent, master_ent = [int(v) for v in rline().split()]
                    toks = rline().decode("ascii", "replace").split()
                    affine: tuple[float, ...] | None = None
                    if toks and toks[0] == "Affine" and len(toks) == 17:
                        affine = tuple(float(v) for v in toks[1:])
                        n_pairs = int(rline())
                    else:
                        n_pairs = int(toks[0])
                    pairs: list[tuple[int, int]] = []
                    for _ in range(n_pairs):
                        sn, mn = [int(v) for v in rline().split()]
                        pairs.append((sn, mn))
                    periodic_raw.append((pdim, slave_ent, master_ent, affine, pairs))
                if rline() != b"$EndPeriodic":
                    errors.append("missing $EndPeriodic")
            elif ln.startswith(b"$"):
                sec_name = ln[1:].decode("ascii", "replace")
                if sec_name not in _MSH_MESH_SECTIONS:
                    unsupported_data_sections.add(sec_name)
                if ln == b"$ParametricNodes":
                    has_parametric = True
                end_tok = b"$End" + ln[1:] + b"\n"
                k = data.find(end_tok, pos)
                if k < 0:
                    raise ValueError(f"missing {end_tok!r}")
                pos = k + len(end_tok)
    except (ValueError, struct.error, IndexError) as e:
        return ParsedMesh(fmt_key=("msh", ver_str, 1, size_t), valid=False, errors=[f"binary msh2 parse error: {e}"])

    return _finalize_mesh(
        fmt_key=("msh", ver_str, 1, size_t),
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
        unsupported_data_sections=unsupported_data_sections,
        ghost_elem_count_override=ghost_count if has_ghosts else None,
        split_partition_pid=split_partition_pid,
    )


def _parse_msh3_ascii(
    data: bytes, ver_str: str, size_t: int, split_partition_pid: int | None = None,
) -> ParsedMesh | None:
    lines = data.decode("utf-8", "replace").splitlines()
    phys_names: set[tuple[int, int, str]] = set()
    entity_phys: dict[tuple[int, int], tuple[int, ...]] = {}
    entity_bnd_tags: dict[tuple[int, int], frozenset[int]] = {}
    vol_to_bnds: dict[int, set[int]] = {}
    nodes: dict[int, tuple[float, float, float]] = {}
    raw_elems: list[tuple[int, int, int, list[int], tuple[int, ...], tuple[int, ...]]] = []
    elem_by_tag: dict[int, tuple[int, int, list[int], tuple[int, ...]]] = {}
    msh3_ghosts: list[tuple[int, int, int, tuple[int, ...]]] = []
    periodic_raw: list[tuple[int, int, int, tuple[float, ...] | None, list[tuple[int, int]]]] = []
    unsupported_data_sections: set[str] = set()
    has_entities = False
    entity_counts: tuple[int, int, int, int] | None = None
    has_ghosts = False
    max_part = 0
    saw_format = False
    saw_nodes = False
    saw_elems = False
    errors: list[str] = []
    i = 0
    try:
        while i < len(lines):
            ln = lines[i].strip()
            if ln == "$MeshFormat":
                saw_format = True
                i += 2
                i = _expect_end(lines, i, "$EndMeshFormat", errors)
            elif ln == "$PhysicalNames":
                i += 1
                cnt = int(lines[i].strip())
                i += 1
                for _ in range(cnt):
                    parts = lines[i].strip().split(None, 2)
                    phys_names.add((int(parts[0]), int(parts[1]), parts[2].strip('"')))
                    i += 1
                i = _expect_end(lines, i, "$EndPhysicalNames", errors)
            elif ln == "$Entities":
                has_entities = True
                i += 1
                counts = [int(v) for v in lines[i].split()]
                if len(counts) != 4:
                    errors.append("invalid msh3 $Entities header")
                    break
                entity_counts = (counts[0], counts[1], counts[2], counts[3])
                i += 1
                # GModelIO_MSH3.cpp writeMSHEntities layout:
                # dim==0: tag n_phys phys...
                # dim>0 : tag n_bnd bnd... n_phys phys...
                for dim, cnt in enumerate(counts):
                    for _ in range(cnt):
                        vals = [int(v) for v in lines[i].split()]
                        etag_ent = vals[0]
                        p = 1
                        if dim > 0:
                            n_bnd = vals[p] if p < len(vals) else 0
                            p += 1
                            bnds = vals[p:p + n_bnd]
                            p += n_bnd
                            abs_bnds = frozenset(abs(bt) for bt in bnds)
                            entity_bnd_tags[(dim, etag_ent)] = abs_bnds
                            if dim == 3:
                                vol_to_bnds[etag_ent] = set(abs_bnds)
                        n_phys = vals[p] if p < len(vals) else 0
                        p += 1
                        entity_phys[(dim, etag_ent)] = tuple(vals[p:p + n_phys])
                        i += 1
                i = _expect_end(lines, i, "$EndEntities", errors)
            elif ln == "$Nodes":
                saw_nodes = True
                i += 1
                nn = int(lines[i].strip())
                i += 1
                for _ in range(nn):
                    parts = lines[i].split()
                    tag = int(parts[0])
                    if tag in nodes:
                        errors.append(f"duplicate msh3 node tag {tag}")
                    nodes[tag] = (float(parts[1]), float(parts[2]), float(parts[3]))
                    i += 1
                if len(nodes) != nn:
                    errors.append(f"msh3 $Nodes count mismatch: {len(nodes)} vs {nn}")
                i = _expect_end(lines, i, "$EndNodes", errors)
            elif ln == "$Elements":
                saw_elems = True
                i += 1
                ne = int(lines[i].strip())
                i += 1
                seen_etags: set[int] = set()
                for _ in range(ne):
                    vals = [int(v) for v in lines[i].split()]
                    etag, etype, ent_tag, ndata = vals[0], vals[1], vals[2], vals[3]
                    if etag <= 0 or etag in seen_etags:
                        errors.append(f"invalid/duplicate msh3 element tag {etag}")
                    seen_etags.add(etag)
                    arity = _MSH_ARITY.get(etype)
                    if arity is None:
                        errors.append(f"unknown msh3 element type {etype}")
                        i += 1
                        continue
                    ns = vals[4:4 + arity]
                    extra = vals[4 + arity:4 + ndata]
                    # MElement::writeMSH3: [parent?] [1+n_ghosts, owner_part, ghost_p1, ...]
                    owners: tuple[int, ...] = ()
                    raw_p: list[int] = []
                    if extra:
                        if len(extra) >= 2 and extra[0] == len(extra) - 1:
                            raw_p = extra[1:]
                        elif len(extra) >= 3 and extra[1] == len(extra) - 2:
                            raw_p = extra[2:]
                        else:
                            np_here = extra[0]
                            raw_p = extra[1:1 + np_here]
                    edim = _MSH_DIM.get(etype, 0)
                    if raw_p:
                        owner_p = raw_p[0]
                        ghost_ps = tuple(abs(p) for p in raw_p[1:] if p != 0)
                        if owner_p > 0:
                            owners = (owner_p,)
                            max_part = max(max_part, owner_p, *ghost_ps) if ghost_ps else max(max_part, owner_p)
                        if ghost_ps:
                            has_ghosts = True
                            msh3_ghosts.append((edim, etag, owner_p, ghost_ps))
                    ptags = entity_phys.get((edim, ent_tag), ())
                    elem_by_tag[etag] = (edim, etype, ns, owners)
                    raw_elems.append((edim, ent_tag, etype, ns, ptags, owners))
                    i += 1
                i = _expect_end(lines, i, "$EndElements", errors)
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
                    pairs = [tuple(int(v) for v in lines[i + k].split()) for k in range(n_pairs)]
                    i += n_pairs
                    periodic_raw.append((pdim, slave_ent, master_ent, affine, pairs))  # type: ignore[arg-type]
                i = _expect_end(lines, i, "$EndPeriodic", errors)
            elif ln.startswith("$"):
                if ln.startswith("$End"):
                    errors.append(f"unexpected closing tag {ln}")
                else:
                    sec_name = ln[1:]
                    if sec_name not in _MSH_MESH_SECTIONS:
                        unsupported_data_sections.add(sec_name)
                    end_tag = f"$End{sec_name}"
                    i += 1
                    while i < len(lines) and lines[i].strip() != end_tag:
                        i += 1
                    if i >= len(lines):
                        errors.append(f"missing {end_tag}")
            i += 1
    except (ValueError, IndexError) as e:
        return ParsedMesh(fmt_key=("msh", ver_str, 0, size_t), valid=False, errors=[f"msh3 parse error: {e}"])

    if not (saw_format and saw_nodes and saw_elems):
        errors.append("missing required MSH3 section")

    exported_vols = {e[1] for e in raw_elems if e[0] == 3}
    vol_bound_surfs: set[int] = set()
    for vtag, sset in vol_to_bnds.items():
        if not exported_vols or vtag in exported_vols:
            vol_bound_surfs.update(sset)
    top_dim = max((e[0] for e in raw_elems), default=-1)
    ghost_records = [(etag, owner, gparts) for gd, etag, owner, gparts in msh3_ghosts if gd == top_dim]

    return _finalize_mesh(
        fmt_key=("msh", ver_str, 0, size_t),
        nodes=nodes,
        raw_elems=raw_elems,
        physical_names=phys_names,
        periodic_raw=periodic_raw,
        n_partitions=max_part,
        has_parametric=False,
        has_entities=has_entities,
        entity_counts=entity_counts,
        has_ghosts=bool(ghost_records) or has_ghosts,
        vol_bound_surfs=vol_bound_surfs,
        part_vol_bound_surfs=set(),
        part_parent={},
        errors=errors,
        unsupported_data_sections=unsupported_data_sections,
        entity_bnd_tags=entity_bnd_tags,
        elem_by_tag=elem_by_tag,
        ghost_records=ghost_records if has_ghosts else None,
        split_partition_pid=split_partition_pid,
    )


def _parse_msh3_binary(
    data: bytes, ver_str: str, size_t: int, split_partition_pid: int | None = None,
) -> ParsedMesh | None:
    """Parse binary MSH 3.x meshes."""
    pos = 0

    def rline() -> bytes:
        nonlocal pos
        k = data.find(b"\n", pos)
        if k < 0:
            raise ValueError("unexpected EOF")
        s = data[pos:k].rstrip(b"\r")
        pos = k + 1
        return s

    def take(n: int) -> bytes:
        nonlocal pos
        if n < 0 or pos + n > len(data):
            raise ValueError("truncated binary MSH 3 data")
        s = data[pos:pos + n]
        pos += n
        return s

    def rfmt(fmt: str) -> tuple:
        sz = struct.calcsize("<" + fmt)
        return struct.unpack("<" + fmt, take(sz))

    phys_names: set[tuple[int, int, str]] = set()
    entity_phys: dict[tuple[int, int], tuple[int, ...]] = {}
    entity_bnd_tags: dict[tuple[int, int], frozenset[int]] = {}
    vol_to_bnds: dict[int, set[int]] = {}
    nodes: dict[int, tuple[float, float, float]] = {}
    raw_elems: list[tuple[int, int, int, list[int], tuple[int, ...], tuple[int, ...]]] = []
    elem_by_tag: dict[int, tuple[int, int, list[int], tuple[int, ...]]] = {}
    msh3_ghosts: list[tuple[int, int, int, tuple[int, ...]]] = []
    periodic_raw: list[tuple[int, int, int, tuple[float, ...] | None, list[tuple[int, int]]]] = []
    unsupported_data_sections: set[str] = set()
    has_entities = False
    entity_counts: tuple[int, int, int, int] | None = None
    has_ghosts = False
    max_part = 0
    saw_nodes = False
    saw_elems = False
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
                    errors.append("non-little-endian binary msh3")
                if data[pos:pos + 1] == b"\n":
                    pos += 1
                if rline() != b"$EndMeshFormat":
                    errors.append("missing $EndMeshFormat")
            elif ln == b"$PhysicalNames":
                cnt = int(rline())
                for _ in range(cnt):
                    parts = rline().decode("utf-8", "replace").strip().split(None, 2)
                    phys_names.add((int(parts[0]), int(parts[1]), parts[2].strip('"')))
                if rline() != b"$EndPhysicalNames":
                    errors.append("missing $EndPhysicalNames")
            elif ln == b"$Entities":
                has_entities = True
                counts = [int(v) for v in rline().split()]
                if len(counts) != 4:
                    errors.append("invalid binary msh3 $Entities header")
                else:
                    entity_counts = (counts[0], counts[1], counts[2], counts[3])
                    # GModelIO_MSH3.cpp writeMSHEntities layout:
                    # dim==0: tag n_phys phys...
                    # dim>0 : tag n_bnd bnd... n_phys phys...
                    for dim, cnt in enumerate(counts):
                        for _ in range(cnt):
                            vals = [int(v) for v in rline().split()]
                            etag_ent = vals[0]
                            p = 1
                            if dim > 0:
                                n_bnd = vals[p] if p < len(vals) else 0
                                p += 1
                                bnds = vals[p:p + n_bnd]
                                p += n_bnd
                                abs_bnds = frozenset(abs(bt) for bt in bnds)
                                entity_bnd_tags[(dim, etag_ent)] = abs_bnds
                                if dim == 3:
                                    vol_to_bnds[etag_ent] = set(abs_bnds)
                            n_phys = vals[p] if p < len(vals) else 0
                            p += 1
                            entity_phys[(dim, etag_ent)] = tuple(vals[p:p + n_phys])
                if rline() != b"$EndEntities":
                    errors.append("missing $EndEntities")
            elif ln == b"$Nodes":
                saw_nodes = True
                nn = int(rline())
                for _ in range(nn):
                    nid = rfmt("i")[0]
                    x, y, z = rfmt("3d")
                    ent_tag = rfmt("i")[0]
                    if ent_tag:
                        edim = rfmt("i")[0]
                        if edim == 3:
                            rfmt("3i")
                        elif edim in (0, 1, 2):
                            if edim > 0:
                                rfmt(f"{edim}d")
                        else:
                            errors.append(f"invalid binary msh3 node entity dim {edim}")
                    if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
                        errors.append(f"non-finite binary msh3 node {nid}")
                    if nid in nodes:
                        errors.append(f"duplicate binary msh3 node {nid}")
                    nodes[nid] = (x, y, z)
                if data[pos:pos + 1] == b"\n":
                    pos += 1
                if rline() != b"$EndNodes":
                    errors.append("missing $EndNodes")
            elif ln == b"$Elements":
                saw_elems = True
                ne = int(rline())
                seen_etags: set[int] = set()
                for _ in range(ne):
                    etag, etype, ent_tag, ndata = rfmt("4i")
                    if ndata < 0:
                        raise ValueError(f"negative binary msh3 element ndata {ndata}")
                    vals = list(rfmt(f"{ndata}i")) if ndata else []
                    if etag <= 0 or etag in seen_etags:
                        errors.append(f"invalid/duplicate binary msh3 element tag {etag}")
                    seen_etags.add(etag)
                    arity = _MSH_ARITY.get(etype)
                    if arity is None or len(vals) < arity:
                        errors.append(f"unknown/truncated binary msh3 element type {etype}")
                        continue
                    ns = vals[:arity]
                    extra = vals[arity:]
                    # MElement::writeMSH3: [parent?] [1+n_ghosts, owner_part, ghost_p1, ...]
                    owners: tuple[int, ...] = ()
                    raw_p: list[int] = []
                    if extra:
                        if len(extra) >= 2 and extra[0] == len(extra) - 1:
                            raw_p = extra[1:]
                        elif len(extra) >= 3 and extra[1] == len(extra) - 2:
                            raw_p = extra[2:]
                        else:
                            np_here = extra[0]
                            raw_p = extra[1:1 + np_here]
                    edim = _MSH_DIM.get(etype, 0)
                    if raw_p:
                        owner_p = raw_p[0]
                        ghost_ps = tuple(abs(p) for p in raw_p[1:] if p != 0)
                        if owner_p > 0:
                            owners = (owner_p,)
                            max_part = max(max_part, owner_p, *ghost_ps) if ghost_ps else max(max_part, owner_p)
                        if ghost_ps:
                            has_ghosts = True
                            msh3_ghosts.append((edim, etag, owner_p, ghost_ps))
                    ptags = entity_phys.get((edim, ent_tag), ())
                    elem_by_tag[etag] = (edim, etype, ns, owners)
                    raw_elems.append((edim, ent_tag, etype, ns, ptags, owners))
                if data[pos:pos + 1] == b"\n":
                    pos += 1
                if rline() != b"$EndElements":
                    errors.append("missing $EndElements")
            elif ln == b"$Periodic":
                n_links = int(rline())
                for _ in range(n_links):
                    pdim, slave_ent, master_ent = [int(v) for v in rline().split()]
                    toks = rline().decode("ascii", "replace").split()
                    affine: tuple[float, ...] | None = None
                    if toks and toks[0] == "Affine" and len(toks) == 17:
                        affine = tuple(float(v) for v in toks[1:])
                        n_pairs = int(rline())
                    else:
                        n_pairs = int(toks[0])
                    pairs = [tuple(int(v) for v in rline().split()[:2]) for _ in range(n_pairs)]
                    periodic_raw.append((pdim, slave_ent, master_ent, affine, pairs))  # type: ignore[arg-type]
                if rline() != b"$EndPeriodic":
                    errors.append("missing $EndPeriodic")
            elif ln.startswith(b"$"):
                sec_name = ln[1:].decode("ascii", "replace")
                if sec_name not in _MSH_MESH_SECTIONS:
                    unsupported_data_sections.add(sec_name)
                end_tok = b"$End" + ln[1:] + b"\n"
                k = data.find(end_tok, pos)
                if k < 0:
                    raise ValueError(f"missing {end_tok!r}")
                pos = k + len(end_tok)
    except (ValueError, struct.error, IndexError) as e:
        return ParsedMesh(fmt_key=("msh", ver_str, 1, size_t), valid=False, errors=[f"binary msh3 parse error: {e}"])

    if not (saw_nodes and saw_elems):
        errors.append("missing $Nodes or $Elements in binary msh3")
    exported_vols = {e[1] for e in raw_elems if e[0] == 3}
    vol_bound_surfs: set[int] = set()
    for vtag, sset in vol_to_bnds.items():
        if not exported_vols or vtag in exported_vols:
            vol_bound_surfs.update(sset)
    top_dim = max((e[0] for e in raw_elems), default=-1)
    ghost_records = [(etag, owner, gparts) for gd, etag, owner, gparts in msh3_ghosts if gd == top_dim]

    return _finalize_mesh(
        fmt_key=("msh", ver_str, 1, size_t),
        nodes=nodes,
        raw_elems=raw_elems,
        physical_names=phys_names,
        periodic_raw=periodic_raw,
        n_partitions=max_part,
        has_parametric=False,
        has_entities=has_entities,
        entity_counts=entity_counts,
        has_ghosts=bool(ghost_records) or has_ghosts,
        vol_bound_surfs=vol_bound_surfs,
        part_vol_bound_surfs=set(),
        part_parent={},
        errors=errors,
        unsupported_data_sections=unsupported_data_sections,
        entity_bnd_tags=entity_bnd_tags,
        elem_by_tag=elem_by_tag,
        ghost_records=ghost_records if has_ghosts else None,
        split_partition_pid=split_partition_pid,
    )


def _parse_msh1_ascii(data: bytes) -> ParsedMesh | None:
    lines = data.decode("utf-8", "replace").splitlines()
    nodes: dict[int, tuple[float, float, float]] = {}
    raw_elems: list[tuple[int, int, int, list[int], tuple[int, ...], tuple[int, ...]]] = []
    errors: list[str] = []
    saw_nod = False
    saw_elm = False
    i = 0
    try:
        while i < len(lines):
            ln = lines[i].strip()
            if ln == "$NOD":
                saw_nod = True
                i += 1
                n = int(lines[i].strip())
                i += 1
                for k in range(n):
                    parts = lines[i + k].split()
                    if len(parts) != 4:
                        errors.append("invalid MSH1 $NOD row")
                        continue
                    nid = int(parts[0])
                    cs = (float(parts[1]), float(parts[2]), float(parts[3]))
                    if not all(math.isfinite(c) for c in cs):
                        errors.append(f"non-finite MSH1 node {nid}")
                        continue
                    if nid in nodes:
                        errors.append(f"duplicate MSH1 node {nid}")
                    nodes[nid] = cs
                i += n
                i = _expect_end(lines, i, "$ENDNOD", errors)
            elif ln == "$ELM":
                saw_elm = True
                i += 1
                n = int(lines[i].strip())
                i += 1
                seen_etags: set[int] = set()
                for k in range(n):
                    vals = [int(v) for v in lines[i + k].split()]
                    if len(vals) < 6:
                        errors.append("truncated MSH1 $ELM row")
                        continue
                    etag, etype, reg_phys, reg_elem, nb_nodes = vals[0], vals[1], vals[2], vals[3], vals[4]
                    ns = vals[5:]
                    if len(ns) != nb_nodes:
                        errors.append(f"MSH1 element {etag} node count {len(ns)} != {nb_nodes}")
                        continue
                    if etag <= 0 or etag in seen_etags:
                        errors.append(f"invalid/duplicate MSH1 element tag {etag}")
                    seen_etags.add(etag)
                    edim = _MSH_DIM.get(etype, 0)
                    ptags = (reg_phys,) if reg_phys != 0 else ()
                    raw_elems.append((edim, reg_elem, etype, ns, ptags, ()))
                i += n
                i = _expect_end(lines, i, "$ENDELM", errors)
            i += 1
    except (ValueError, IndexError) as e:
        return ParsedMesh(fmt_key=("msh", "1", 0, 0), valid=False, errors=[f"msh1 parse error: {e}"])
    if not (saw_nod and saw_elm):
        return None
    return _finalize_mesh(
        fmt_key=("msh", "1", 0, 0),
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
    )


def _parse_msh40_binary(
    data: bytes, ver_str: str, size_t: int, split_partition_pid: int | None = None,
) -> ParsedMesh | None:
    """Parse binary MSH 4.0 (`4.0 <= ver < 4.1`, `is_bin == 1`): 6-double bounding boxes on
    dim-0 entities, 2-size_t `$Nodes`/`$Elements` headers, `(entityTag, entityDim, ...)` block
    headers, interleaved `(int32 tag, coords)` nodes, and `(1 + arity) int32` elements."""
    zf = "Q" if size_t == 8 else "I"
    pos = 0

    def take(n: int) -> bytes:
        nonlocal pos
        if pos + n > len(data):
            raise ValueError("truncated binary msh4.0")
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
    entity_points: dict[int, tuple[float, float, float]] = {}
    entity_bounds: dict[tuple[int, int], tuple[float, float, float, float, float, float]] = {}
    entity_bnd_tags: dict[tuple[int, int], frozenset[int]] = {}
    entity_nodes: dict[tuple[int, int], set[int]] = {}
    unsupported_data_sections: set[str] = set()
    elem_by_tag: dict[int, tuple[int, int, list[int], tuple[int, ...]]] = {}
    ghost_records: list[tuple[int, int, tuple[int, ...]]] = []
    has_entities = False
    has_parametric = False
    parametric_entities: set[tuple[int, int]] = set()
    parametric_samples: dict[tuple[int, int], list[tuple[tuple[float, float, float], tuple[float, ...]]]] = {}
    entity_node_blocks: set[tuple[int, int]] = set()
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
                    errors.append("non-little-endian binary msh4.0")
                if data[pos:pos + 1] == b"\n":
                    pos += 1
                if rline() != b"$EndMeshFormat":
                    errors.append("missing $EndMeshFormat")
            elif ln == b"$PhysicalNames":
                cnt = int(rline())
                for _ in range(cnt):
                    parts = rline().decode("utf-8", "replace").strip().split(None, 2)
                    phys_names.add((int(parts[0]), int(parts[1]), parts[2].strip('"')))
                if rline() != b"$EndPhysicalNames":
                    errors.append("missing $EndPhysicalNames")
            elif ln == b"$Entities":
                has_entities = True
                counts = rfmt(f"4{zf}")
                entity_counts = (counts[0], counts[1], counts[2], counts[3])
                for dim, cnt in enumerate(counts):
                    for _ in range(cnt):
                        (etag_ent,) = rfmt("i")
                        coords = rfmt("6d")
                        if not all(math.isfinite(c) for c in coords):
                            errors.append(f"non-finite binary $Entities coords for ({dim}, {etag_ent})")
                        elif dim == 0:
                            entity_points[etag_ent] = (coords[0], coords[1], coords[2])
                        else:
                            entity_bounds[(dim, etag_ent)] = (
                                coords[0], coords[1], coords[2], coords[3], coords[4], coords[5],
                            )
                        (n_phys,) = rfmt(zf)
                        ptags = rfmt(f"{n_phys}i") if n_phys else ()
                        entity_phys[(dim, etag_ent)] = ptags
                        if dim > 0:
                            (n_bnd,) = rfmt(zf)
                            bnds = rfmt(f"{n_bnd}i") if n_bnd else ()
                            entity_bnd_tags[(dim, etag_ent)] = frozenset(abs(bt) for bt in bnds)
                            if dim == 3:
                                for bt in bnds:
                                    vol_bound_surfs.add(abs(bt))
                if data[pos:pos + 1] == b"\n":
                    pos += 1
                if rline() != b"$EndEntities":
                    errors.append("missing $EndEntities")
            elif ln == b"$PartitionedEntities":
                (n_partitions,) = rfmt(zf)
                (n_ghost,) = rfmt(zf)
                if n_ghost > 0:
                    has_ghosts = True
                    take(n_ghost * 8)
                counts = rfmt(f"4{zf}")
                for dim, cnt in enumerate(counts):
                    for _ in range(cnt):
                        etag_ent, pdim, ptag_parent = rfmt("3i")
                        (npart,) = rfmt(zf)
                        pids = rfmt(f"{npart}i") if npart else ()
                        part_owners[(dim, etag_ent)] = pids
                        part_parent[(dim, etag_ent)] = (pdim, ptag_parent)
                        take(6 * 8)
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
                if rline() != b"$EndPartitionedEntities":
                    errors.append("missing $EndPartitionedEntities")
            elif ln == b"$GhostElements":
                has_ghosts = True
                (n_ghost_el,) = rfmt(zf)
                for _ in range(n_ghost_el):
                    (getag,) = rfmt(zf)
                    (owner_p,) = rfmt("i")
                    (n_gp,) = rfmt(zf)
                    gparts = rfmt(f"{n_gp}i") if n_gp else ()
                    ghost_records.append((getag, owner_p, gparts))
                if data[pos:pos + 1] == b"\n":
                    pos += 1
                if rline() != b"$EndGhostElements":
                    errors.append("missing $EndGhostElements")
            elif ln == b"$Nodes":
                nb_blocks, total_nodes = rfmt(f"2{zf}")
                parsed_nodes = 0
                for _ in range(nb_blocks):
                    etag_ent, edim, param = rfmt("3i")
                    (n,) = rfmt(zf)
                    if edim not in (0, 1, 2, 3):
                        errors.append(f"invalid binary msh4.0 $Nodes block entityDim {edim}")
                    if param not in (0, 1):
                        errors.append(f"invalid binary msh4.0 $Nodes block parametric flag {param}")
                    if n > 0:
                        entity_node_blocks.add((edim, etag_ent))
                    if param == 1:
                        has_parametric = True
                        if n > 0 and edim in (1, 2, 3):
                            parametric_entities.add((edim, etag_ent))
                    stride = 3 + (edim if (param == 1 and edim in (1, 2, 3)) else 0)
                    rec_fmt = f"<i{stride}d"
                    rec_sz = struct.calcsize(rec_fmt)
                    blk = take(n * rec_sz) if n else b""
                    ent_set = entity_nodes.setdefault((edim, etag_ent), set())
                    for k in range(n):
                        vals = struct.unpack_from(rec_fmt, blk, k * rec_sz)
                        tag = vals[0]
                        coords = vals[1:]
                        if tag <= 0:
                            errors.append(f"invalid binary msh4.0 node tag {tag}")
                        if not all(math.isfinite(c) for c in coords):
                            errors.append(f"non-finite binary msh4.0 coords for node {tag}")
                        nodes[tag] = (coords[0], coords[1], coords[2])
                        ent_set.add(tag)
                        if param == 1 and edim in (1, 2, 3):
                            parametric_samples.setdefault((edim, etag_ent), []).append(
                                (
                                    (coords[0], coords[1], coords[2]),
                                    tuple(coords[3 + j] for j in range(edim)),
                                )
                            )
                        parsed_nodes += 1
                if parsed_nodes != total_nodes or len(nodes) != total_nodes:
                    errors.append(f"binary msh4.0 $Nodes count mismatch: {parsed_nodes} vs {total_nodes}")
                if data[pos:pos + 1] == b"\n":
                    pos += 1
                if rline() != b"$EndNodes":
                    errors.append("missing $EndNodes")
            elif ln == b"$Elements":
                nb_blocks, total_elems = rfmt(f"2{zf}")
                seen_etags: set[int] = set()
                parsed_elems = 0
                for _ in range(nb_blocks):
                    etag_ent, edim, etype = rfmt("3i")
                    (n,) = rfmt(zf)
                    arity = _MSH_ARITY.get(etype)
                    if arity is None:
                        raise ValueError(f"unknown binary msh4.0 element type {etype}")
                    b_ptags = part_phys.get((edim, etag_ent))
                    if b_ptags is None:
                        b_ptags = entity_phys.get((edim, etag_ent), ())
                    b_owners = part_owners.get((edim, etag_ent), ())
                    stride = 1 + arity
                    vals = struct.unpack(f"<{n * stride}i", take(n * stride * 4)) if n else ()
                    for k in range(n):
                        off = k * stride
                        etag = vals[off]
                        ns = list(vals[off + 1:off + stride])
                        if etag <= 0 or etag in seen_etags:
                            errors.append(f"invalid/duplicate binary msh4.0 element tag {etag}")
                        seen_etags.add(etag)
                        elem_by_tag[etag] = (edim, etype, ns, b_owners)
                        raw_elems.append((edim, etag_ent, etype, ns, b_ptags, b_owners))
                        parsed_elems += 1
                if parsed_elems != total_elems:
                    errors.append(f"binary msh4.0 $Elements count mismatch: {parsed_elems} vs {total_elems}")
                if data[pos:pos + 1] == b"\n":
                    pos += 1
                if rline() != b"$EndElements":
                    errors.append("missing $EndElements")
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
                if rline() != b"$EndPeriodic":
                    errors.append("missing $EndPeriodic")
            elif ln.startswith(b"$"):
                sec_name = ln[1:].decode("ascii", "replace")
                if sec_name not in _MSH_MESH_SECTIONS:
                    unsupported_data_sections.add(sec_name)
                end_tok = b"$End" + ln[1:] + b"\n"
                k = data.find(end_tok, pos)
                if k < 0:
                    raise ValueError(f"missing {end_tok!r}")
                pos = k + len(end_tok)
    except (ValueError, struct.error, IndexError) as e:
        return ParsedMesh(fmt_key=("msh", ver_str, 1, size_t), valid=False, errors=[f"binary msh4.0 parse error: {e}"])

    return _finalize_mesh(
        fmt_key=("msh", ver_str, 1, size_t),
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
        entity_nodes=entity_nodes,
        unsupported_data_sections=unsupported_data_sections,
        entity_points=entity_points,
        entity_bounds=entity_bounds,
        entity_bnd_tags=entity_bnd_tags,
        elem_by_tag=elem_by_tag,
        ghost_records=ghost_records if has_ghosts else None,
        parametric_entities=parametric_entities,
        entity_node_blocks=entity_node_blocks,
        parametric_samples=parametric_samples,
        split_partition_pid=split_partition_pid,
    )


def _parse_msh(data: bytes, split_partition_pid: int | None = None) -> ParsedMesh | None:
    if data.lstrip().startswith(b"$NOD"):
        return _parse_msh1_ascii(data)
    m = re.match(rb"\$MeshFormat\r?\n(\d+(?:\.\d+)?) (\d+) (\d+)\r?\n", data)
    if not m:
        return None
    ver_str = m.group(1).decode("ascii")
    is_bin = int(m.group(2))
    size_t = int(m.group(3))
    ver = float(ver_str)
    if is_bin not in (0, 1):
        return ParsedMesh(fmt_key=("msh", ver_str, is_bin, size_t), valid=False, errors=["invalid $MeshFormat binary flag"])
    if ver >= 4.1:
        if size_t not in (4, 8):
            return ParsedMesh(fmt_key=("msh", ver_str, is_bin, size_t), valid=False, errors=["invalid $MeshFormat data_size"])
        return (
            _parse_msh41_ascii(data, ver_str, size_t, split_partition_pid=split_partition_pid)
            if is_bin == 0
            else _parse_msh41_binary(data, ver_str, size_t, split_partition_pid=split_partition_pid)
        )
    if size_t != 8:
        return ParsedMesh(fmt_key=("msh", ver_str, is_bin, size_t), valid=False, errors=["invalid $MeshFormat data_size"])
    if 4.0 <= ver < 4.1:
        if is_bin == 0:
            return _parse_msh41_ascii(data, ver_str, size_t, split_partition_pid=split_partition_pid)
        pm40 = _parse_msh40_binary(data, ver_str, size_t, split_partition_pid=split_partition_pid)
        if pm40 is not None and pm40.valid:
            return pm40
        pm41 = _parse_msh41_binary(data, ver_str, size_t, split_partition_pid=split_partition_pid)
        if pm41 is not None and pm41.valid:
            return pm41
        return pm40
    if 3.0 <= ver < 4.0:
        return (
            _parse_msh3_ascii(data, ver_str, size_t, split_partition_pid=split_partition_pid)
            if is_bin == 0
            else _parse_msh3_binary(data, ver_str, size_t, split_partition_pid=split_partition_pid)
        )
    if 2.0 <= ver < 3.0:
        return (
            _parse_msh2_ascii(data, ver_str, size_t, split_partition_pid=split_partition_pid)
            if is_bin == 0
            else _parse_msh2_binary(data, ver_str, size_t, split_partition_pid=split_partition_pid)
        )
    return None


def _parse_inp(data: bytes) -> ParsedMesh | None:
    nodes: dict[int, tuple[float, float, float]] = {}
    elem_by_id: dict[int, tuple[int, list[int]]] = {}
    raw_elems: list[tuple[int, int, int, list[int], tuple[int, ...], tuple[int, ...]]] = []
    elset_members: dict[str, list[int | str]] = {}
    nset_members: dict[str, list[int | str]] = {}
    solver_codes: set[str] = set()
    errors: list[str] = []
    sec = ""
    el_type = ""
    cur_set = ""
    cur_inline_elset = ""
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
                    me = re.search(r"ELSET\s*=\s*([^,\s]+)", s, re.I)
                    cur_inline_elset = me.group(1) if me else ""
                    if cur_inline_elset:
                        elset_members.setdefault(cur_inline_elset, [])
                    if el_type not in _INP_TO_MSH:
                        errors.append(f"unsupported/wrong-physics INP element type {el_type}")
                    else:
                        solver_codes.add(el_type)
                elif up.startswith("*ELSET"):
                    sec = "ELSET"
                    me = re.search(r"ELSET\s*=\s*([^,\s]+)", s, re.I)
                    cur_set = me.group(1) if me else ""
                    if cur_set:
                        elset_members.setdefault(cur_set, [])
                elif up.startswith("*NSET"):
                    sec = "NSET"
                    mn = re.search(r"NSET\s*=\s*([^,\s]+)", s, re.I)
                    cur_set = mn.group(1) if mn else ""
                    if cur_set:
                        nset_members.setdefault(cur_set, [])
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
                eid = int(parts[0])
                ns = _solver_to_msh_nodes("inp", mtype, [int(v) for v in parts[1:]])
                elem_by_id[eid] = (mtype, ns)
                if cur_inline_elset:
                    elset_members[cur_inline_elset].append(eid)
                raw_elems.append((_MSH_DIM[mtype], 0, mtype, ns, (), ()))
            elif sec == "ELSET" and cur_set:
                for p in (x.strip() for x in s.split(",") if x.strip()):
                    try:
                        elset_members[cur_set].append(int(p))
                    except ValueError:
                        elset_members[cur_set].append(p)
            elif sec == "NSET" and cur_set:
                for p in (x.strip() for x in s.split(",") if x.strip()):
                    try:
                        nset_members[cur_set].append(int(p))
                    except ValueError:
                        nset_members[cur_set].append(p)
    except ValueError as e:
        return ParsedMesh(fmt_key=("inp", "1", 0, 0), valid=False, errors=[f"inp parse error: {e}"])

    # Resolve *ELSET and *NSET into (count, measure, bbox) summaries
    def _resolve_elset(name: str, seen: set[str]) -> list[int]:
        if name in seen:
            return []
        seen.add(name)
        out_ids: list[int] = []
        for item in elset_members.get(name, ()):
            if isinstance(item, int):
                out_ids.append(item)
            elif item in elset_members:
                out_ids.extend(_resolve_elset(item, seen))
        return out_ids

    named_elsets: dict[str, tuple[int, float, list[float] | None]] = {}
    for sname in elset_members:
        eids = _resolve_elset(sname, set())
        cnt = 0
        meas = 0.0
        bb: list[float] | None = None
        for eid in eids:
            info = elem_by_id.get(eid)
            if info is None:
                continue
            mtype, ns = info
            if all(nid in nodes for nid in ns):
                cnt += 1
                meas += _elem_measure(mtype, ns, nodes)
                bb = _update_bbox(bb, [nodes[nid] for nid in ns])
        named_elsets[sname] = (cnt, meas, bb)

    def _resolve_nset(name: str, seen: set[str]) -> list[int]:
        if name in seen:
            return []
        seen.add(name)
        out_ids: list[int] = []
        for item in nset_members.get(name, ()):
            if isinstance(item, int):
                out_ids.append(item)
            elif item in nset_members:
                out_ids.extend(_resolve_nset(item, seen))
        return out_ids

    named_nsets: dict[str, tuple[int, list[float] | None]] = {}
    for sname in nset_members:
        nids = [nid for nid in _resolve_nset(sname, set()) if nid in nodes]
        bb = _update_bbox(None, [nodes[nid] for nid in nids]) if nids else None
        named_nsets[sname] = (len(set(nids)), bb)

    return _finalize_mesh(
        fmt_key=("inp", "1", 0, 0),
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
        named_elsets=named_elsets,
        named_nsets=named_nsets,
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
                        conn = _solver_to_msh_nodes("unv", mtype, conn)
                        raw_elems.append((_MSH_DIM[mtype], 0, mtype, conn, (), ()))
                else:
                    while i < n and lines[i].strip() != "-1":
                        i += 1
            i += 1
    except (ValueError, IndexError) as e:
        return ParsedMesh(fmt_key=("unv", "1", 0, 0), valid=False, errors=[f"unv parse error: {e}"])
    return _finalize_mesh(
        fmt_key=("unv", "1", 0, 0),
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
    vtk_cell_scalars: set[str] = set()
    cell_entity_ids: list[int] | None = None
    errors: list[str] = []
    n = len(lines)
    i = 3
    in_cell_data = False
    cell_data_n = 0
    try:
        while i < n:
            toks = lines[i].split()
            if not toks:
                i += 1
                continue
            kw = toks[0].upper()
            if kw == "POINTS":
                in_cell_data = False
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
                in_cell_data = False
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
                in_cell_data = False
                ncells = int(toks[1])
                i += 1
                while i < n and len(cell_types) < ncells:
                    cell_types.extend(int(v) for v in lines[i].split())
                    i += 1
                continue
            if kw == "POINT_DATA":
                in_cell_data = False
                i += 1
                continue
            if kw == "CELL_DATA":
                in_cell_data = True
                cell_data_n = int(toks[1])
                i += 1
                continue
            if kw == "SCALARS" and in_cell_data and len(toks) >= 2:
                sname = toks[1]
                vtk_cell_scalars.add(sname)
                i += 1
                if i < n and lines[i].strip().upper().startswith("LOOKUP_TABLE"):
                    i += 1
                if sname == "CellEntityIds":
                    eids: list[int] = []
                    while i < n and len(eids) < cell_data_n:
                        eids.extend(int(v) for v in lines[i].split())
                        i += 1
                    cell_entity_ids = eids
                    continue
            i += 1
    except (ValueError, IndexError) as e:
        return ParsedMesh(fmt_key=("vtk", "ascii", 0, 0), valid=False, errors=[f"vtk parse error: {e}"])

    if len(cells) != len(cell_types) or not cells:
        return None
    if cell_entity_ids is not None and len(cell_entity_ids) != len(cells):
        errors.append("VTK CellEntityIds length mismatch")
    raw_elems: list[tuple[int, int, int, list[int], tuple[int, ...], tuple[int, ...]]] = []
    solver_codes: set[str] = set()
    for idx, (ns, ctype) in enumerate(zip(cells, cell_types)):
        mtype = _VTK_TO_MSH.get(ctype)
        if mtype is None:
            errors.append(f"unsupported VTK cell type {ctype}")
            continue
        solver_codes.add(str(ctype))
        canon_ns = _solver_to_msh_nodes("vtk", mtype, ns)
        ptags = (cell_entity_ids[idx],) if (cell_entity_ids is not None and idx < len(cell_entity_ids) and cell_entity_ids[idx] != 0) else ()
        raw_elems.append((_MSH_DIM[mtype], 0, mtype, canon_ns, ptags, ()))
    return _finalize_mesh(
        fmt_key=("vtk", "ascii", 0, 0),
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
        vtk_cell_scalars=vtk_cell_scalars,
    )


def _parse_vtk_binary(data: bytes) -> ParsedMesh | None:
    if not data.startswith(b"# vtk DataFile"):
        return None
    pos = 0

    def rline() -> bytes:
        nonlocal pos
        k = data.find(b"\n", pos)
        if k < 0:
            out = data[pos:]
            pos = len(data)
            return out.rstrip(b"\r")
        out = data[pos:k]
        pos = k + 1
        return out.rstrip(b"\r")

    def take(n: int) -> bytes:
        nonlocal pos
        if pos + n > len(data):
            raise ValueError("truncated binary vtk")
        out = data[pos:pos + n]
        pos += n
        return out

    nodes: dict[int, tuple[float, float, float]] = {}
    cells: list[list[int]] = []
    cell_types: list[int] = []
    vtk_cell_scalars: set[str] = set()
    cell_entity_ids: list[int] | None = None
    errors: list[str] = []
    in_cell_data = False
    cell_data_n = 0
    try:
        _l0, _l1, mode_ln = rline(), rline(), rline().strip().upper()
        if mode_ln != b"BINARY":
            return None
        while pos < len(data):
            ln = rline().strip()
            if not ln:
                continue
            toks = ln.split()
            kw = toks[0].upper()
            if kw == b"DATASET":
                if len(toks) < 2 or toks[1].upper() != b"UNSTRUCTURED_GRID":
                    return None
            elif kw == b"POINTS" and len(toks) >= 3:
                in_cell_data = False
                npts = int(toks[1])
                dtype = toks[2].lower()
                if dtype == b"double":
                    vals = struct.unpack(f">{3 * npts}d", take(3 * npts * 8))
                elif dtype == b"float":
                    vals = struct.unpack(f">{3 * npts}f", take(3 * npts * 4))
                else:
                    return None
                for k in range(npts):
                    nodes[k + 1] = (vals[3 * k], vals[3 * k + 1], vals[3 * k + 2])
            elif kw == b"CELLS" and len(toks) >= 3:
                in_cell_data = False
                ncells, nints = int(toks[1]), int(toks[2])
                ivals = struct.unpack(f">{nints}i", take(nints * 4))
                ip = 0
                for _ in range(ncells):
                    k = ivals[ip]
                    ip += 1
                    cells.append([v + 1 for v in ivals[ip:ip + k]])
                    ip += k
            elif kw == b"CELL_TYPES" and len(toks) >= 2:
                in_cell_data = False
                ncells = int(toks[1])
                cell_types = list(struct.unpack(f">{ncells}i", take(ncells * 4)))
            elif kw == b"POINT_DATA":
                in_cell_data = False
            elif kw == b"CELL_DATA" and len(toks) >= 2:
                in_cell_data = True
                cell_data_n = int(toks[1])
            elif kw == b"SCALARS" and in_cell_data and len(toks) >= 3:
                sname = toks[1].decode("utf-8", "replace")
                stype = toks[2].lower()
                vtk_cell_scalars.add(sname)
                saved = pos
                nxt = rline().strip()
                if not nxt.upper().startswith(b"LOOKUP_TABLE"):
                    pos = saved
                if stype == b"int":
                    svals = list(struct.unpack(f">{cell_data_n}i", take(cell_data_n * 4)))
                    if sname == "CellEntityIds":
                        cell_entity_ids = svals
                elif stype == b"float":
                    take(cell_data_n * 4)
                elif stype == b"double":
                    take(cell_data_n * 8)
    except (ValueError, struct.error, IndexError) as e:
        return ParsedMesh(fmt_key=("vtk", "bin", 1, 0), valid=False, errors=[f"binary vtk parse error: {e}"])

    if len(cells) != len(cell_types) or not cells:
        return None
    if cell_entity_ids is not None and len(cell_entity_ids) != len(cells):
        errors.append("binary VTK CellEntityIds length mismatch")
    raw_elems: list[tuple[int, int, int, list[int], tuple[int, ...], tuple[int, ...]]] = []
    solver_codes: set[str] = set()
    for idx, (ns, ctype) in enumerate(zip(cells, cell_types)):
        mtype = _VTK_TO_MSH.get(ctype)
        if mtype is None:
            errors.append(f"unsupported binary VTK cell type {ctype}")
            continue
        solver_codes.add(str(ctype))
        canon_ns = _solver_to_msh_nodes("vtk", mtype, ns)
        ptags = (cell_entity_ids[idx],) if (cell_entity_ids is not None and idx < len(cell_entity_ids) and cell_entity_ids[idx] != 0) else ()
        raw_elems.append((_MSH_DIM[mtype], 0, mtype, canon_ns, ptags, ()))
    return _finalize_mesh(
        fmt_key=("vtk", "bin", 1, 0),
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
        vtk_cell_scalars=vtk_cell_scalars,
    )


def _parse_vtk(data: bytes) -> ParsedMesh | None:
    if not data.startswith(b"# vtk DataFile"):
        return None
    nl1 = data.find(b"\n")
    nl2 = data.find(b"\n", nl1 + 1) if nl1 >= 0 else -1
    nl3 = data.find(b"\n", nl2 + 1) if nl2 >= 0 else -1
    if nl3 < 0:
        return None
    mode = data[nl2 + 1:nl3].strip().upper()
    if mode == b"ASCII":
        return _parse_vtk_ascii(data)
    if mode == b"BINARY":
        return _parse_vtk_binary(data)
    return None


def _stl_is_valid_binary(data: bytes) -> bool:
    if len(data) < 84:
        return False
    pos = 0
    solids = 0
    while pos < len(data):
        if pos + 84 > len(data):
            return False
        (ntris,) = struct.unpack("<I", data[pos + 80:pos + 84])
        pos += 84 + ntris * 50
        solids += 1
        if pos > len(data):
            return False
    return solids > 0 and pos == len(data)


def _parse_stl(data: bytes) -> ParsedMesh | None:
    if not data:
        return None
    stripped = data.lstrip()
    looks_ascii = stripped.startswith(b"solid") and (len(stripped) == 5 or stripped[5:6] in (b" ", b"\t", b"\r", b"\n"))
    is_bin = _stl_is_valid_binary(data) and not (looks_ascii and b"facet normal" in data[:4096])
    is_ascii = (not is_bin) and looks_ascii
    if not is_ascii and not is_bin:
        return ParsedMesh(fmt_key=("stl", "unknown", 0, 0), valid=False, errors=["malformed STL"])

    nodes: dict[int, tuple[float, float, float]] = {}
    coord_to_id: dict[tuple[int, int, int], int] = {}
    raw_elems: list[tuple[int, int, int, list[int], tuple[int, ...], tuple[int, ...]]] = []
    centroid_normals: list[tuple[tuple[float, float, float], tuple[float, float, float]]] = []
    signed_vol_6 = 0.0
    errors: list[str] = []

    def _weld(pt: tuple[float, float, float]) -> int:
        key = (round(pt[0] * 1e9), round(pt[1] * 1e9), round(pt[2] * 1e9))
        nid = coord_to_id.get(key)
        if nid is None:
            nid = len(nodes) + 1
            coord_to_id[key] = nid
            nodes[nid] = pt
        return nid

    def _add_facet(
        nrm: tuple[float, float, float],
        p0: tuple[float, float, float],
        p1: tuple[float, float, float],
        p2: tuple[float, float, float],
    ) -> None:
        nonlocal signed_vol_6
        if not all(math.isfinite(v) for p in (nrm, p0, p1, p2) for v in p):
            errors.append("non-finite STL facet coordinate or normal")
            return
        ax, ay, az = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
        bx, by, bz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
        gx, gy, gz = ay * bz - az * by, az * bx - ax * bz, ax * by - ay * bx
        gn = math.sqrt(gx * gx + gy * gy + gz * gz)
        nn = math.sqrt(nrm[0] * nrm[0] + nrm[1] * nrm[1] + nrm[2] * nrm[2])
        if gn <= 1e-18:
            errors.append("degenerate STL facet")
            return
        if nn > 1e-12:
            cos_ang = (nrm[0] * gx + nrm[1] * gy + nrm[2] * gz) / (nn * gn)
            if cos_ang <= 0.5:
                errors.append(f"inconsistent/flipped STL facet normal (cos={cos_ang:.3f})")
        signed_vol_6 += (
            p0[0] * (p1[1] * p2[2] - p1[2] * p2[1])
            - p0[1] * (p1[0] * p2[2] - p1[2] * p2[0])
            + p0[2] * (p1[0] * p2[1] - p1[1] * p2[0])
        )
        centroid = (
            (p0[0] + p1[0] + p2[0]) / 3.0,
            (p0[1] + p1[1] + p2[1]) / 3.0,
            (p0[2] + p1[2] + p2[2]) / 3.0,
        )
        centroid_normals.append((centroid, (gx / gn, gy / gn, gz / gn)))
        ids = [_weld(p0), _weld(p1), _weld(p2)]
        raw_elems.append((2, 0, 2, ids, (), ()))

    if is_ascii:
        fmt_key = ("stl", "ascii", 0, 0)
        lines = data.decode("utf-8", "replace").splitlines()
        state = "OUTSIDE"
        cur_nrm: tuple[float, float, float] | None = None
        cur_verts: list[tuple[float, float, float]] = []
        solid_count = 0
        solid_facets = 0
        try:
            for raw_ln in lines:
                s = raw_ln.strip()
                if not s:
                    continue
                toks = s.split()
                kw = toks[0].lower()
                if state == "OUTSIDE":
                    if kw == "solid":
                        state = "IN_SOLID"
                        solid_facets = 0
                    else:
                        errors.append(f"unexpected ASCII STL line outside solid: {s[:40]}")
                        break
                elif state == "IN_SOLID":
                    if kw == "facet" and len(toks) == 5 and toks[1].lower() == "normal":
                        cur_nrm = (float(toks[2]), float(toks[3]), float(toks[4]))
                        cur_verts = []
                        state = "IN_FACET"
                    elif kw == "endsolid":
                        if solid_facets == 0:
                            errors.append("empty solid block in ASCII STL")
                            break
                        solid_count += 1
                        state = "OUTSIDE"
                    else:
                        errors.append(f"unexpected ASCII STL line in solid: {s[:40]}")
                        break
                elif state == "IN_FACET":
                    if len(toks) == 2 and kw == "outer" and toks[1].lower() == "loop":
                        state = "IN_LOOP"
                    else:
                        errors.append(f"expected 'outer loop' in ASCII STL, got: {s[:40]}")
                        break
                elif state == "IN_LOOP":
                    if kw == "vertex" and len(toks) == 4:
                        cur_verts.append((float(toks[1]), float(toks[2]), float(toks[3])))
                        if len(cur_verts) > 3:
                            errors.append("more than 3 vertices in ASCII STL facet loop")
                            break
                    elif len(toks) == 1 and kw == "endloop":
                        if len(cur_verts) != 3:
                            errors.append(f"ASCII STL facet loop has {len(cur_verts)} vertices (expected 3)")
                            break
                        state = "AFTER_LOOP"
                    else:
                        errors.append(f"unexpected ASCII STL line in loop: {s[:40]}")
                        break
                elif state == "AFTER_LOOP":
                    if len(toks) == 1 and kw == "endfacet":
                        assert cur_nrm is not None
                        _add_facet(cur_nrm, cur_verts[0], cur_verts[1], cur_verts[2])
                        solid_facets += 1
                        cur_nrm = None
                        cur_verts = []
                        state = "IN_SOLID"
                    else:
                        errors.append(f"expected 'endfacet' in ASCII STL, got: {s[:40]}")
                        break
        except (ValueError, IndexError) as e:
            return ParsedMesh(fmt_key=fmt_key, valid=False, errors=[f"ascii stl parse error: {e}"])
        if state != "OUTSIDE" or solid_count == 0:
            errors.append("unclosed or missing solid block in ASCII STL")
    else:
        fmt_key = ("stl", "bin", 1, 0)
        pos = 0
        try:
            while pos < len(data):
                (ntris,) = struct.unpack("<I", data[pos + 80:pos + 84])
                pos += 84
                for _ in range(ntris):
                    vals = struct.unpack("<12fH", data[pos:pos + 50])
                    pos += 50
                    _add_facet(
                        (vals[0], vals[1], vals[2]),
                        (vals[3], vals[4], vals[5]),
                        (vals[6], vals[7], vals[8]),
                        (vals[9], vals[10], vals[11]),
                    )
        except (ValueError, struct.error) as e:
            return ParsedMesh(fmt_key=fmt_key, valid=False, errors=[f"binary stl parse error: {e}"])

    return _finalize_mesh(
        fmt_key=fmt_key,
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
        stl_signed_vol=signed_vol_6 / 6.0,
        stl_centroid_normals=_sample_stride(centroid_normals, 500),
    )


_BDF_EXP_RX = re.compile(r"^([+-]?(?:\d+\.?\d*|\.\d+))([+-]\d+)$")


def _bdf_float(tok: str) -> float:
    s = tok.strip().replace("D", "e").replace("d", "e")
    m = _BDF_EXP_RX.match(s)
    if m:
        s = f"{m.group(1)}e{m.group(2)}"
    return float(s)


def _bdf_split_fields(line: str, width: int) -> list[str]:
    if "," in line:
        return [p.strip() for p in line.split(",")]
    padded = line.rstrip("\r\n")
    out = [padded[0:8].strip()]
    pos = 8
    while pos < len(padded):
        out.append(padded[pos:pos + width].strip())
        pos += width
    return out


def _parse_bdf(data: bytes) -> ParsedMesh | None:
    lines = data.decode("utf-8", "replace").splitlines()
    # Combine continuation cards into logical records
    records: list[tuple[str, list[str]]] = []
    nodes: dict[int, tuple[float, float, float]] = {}
    raw_elems: list[tuple[int, int, int, list[int], tuple[int, ...], tuple[int, ...]]] = []
    solver_codes: set[str] = set()
    errors: list[str] = []
    try:
        for raw_ln in lines:
            if not raw_ln.strip() or raw_ln.lstrip().startswith("$"):
                continue
            head = raw_ln[:8].strip().upper()
            if head == "ENDDATA":
                break
            is_cont = raw_ln.startswith(("+", "*", " ")) or head.startswith(("+", "*"))
            if is_cont and records:
                card_name, cur_fields = records[-1]
                width = 16 if card_name.endswith("*") else 8
                flds = _bdf_split_fields(raw_ln, width)
                # Drop continuation marker (field 0) and trailing continuation marker (field 9 in small/free)
                if "," in raw_ln:
                    vals = [v for v in flds[1:] if v and not v.startswith(("+", "*"))]
                else:
                    vals = [v for v in flds[1:9] if v and not v.startswith(("+", "*"))]
                cur_fields.extend(vals)
                continue
            width = 16 if head.endswith("*") else 8
            flds = _bdf_split_fields(raw_ln, width)
            cname = flds[0].upper()
            if "," in raw_ln:
                vals = [v for v in flds[1:] if not v.startswith(("+", "*"))]
            else:
                # Keep positions for GRID (blank cp field 2) while stripping trailing continuation field 9
                vals = flds[1:9]
            records.append((cname, vals))

        for cname, vals in records:
            base = cname.rstrip("*")
            if base == "GRID":
                non_empty = [v for v in vals if v]
                # GRID, id, cp(optional/0), x, y, z
                if len(vals) >= 5 and vals[0] and vals[2] and vals[3] and vals[4]:
                    nid = int(vals[0])
                    nodes[nid] = (_bdf_float(vals[2]), _bdf_float(vals[3]), _bdf_float(vals[4]))
                elif len(non_empty) >= 4:
                    nid = int(non_empty[0])
                    nodes[nid] = (_bdf_float(non_empty[-3]), _bdf_float(non_empty[-2]), _bdf_float(non_empty[-1]))
            elif base in ("CBAR", "CROD", "CBEAM", "CTRIA3", "CTRIA6", "CQUAD4", "CQUAD8", "CQUAD9", "CTETRA", "CHEXA", "CPENTA", "CPYRAM"):
                toks = [v for v in vals if v]
                if len(toks) < 4:
                    errors.append(f"truncated BDF {base} card")
                    continue
                _eid, pid = int(toks[0]), int(toks[1])
                node_toks = toks[2:]
                if base in ("CBAR", "CBEAM") and len(node_toks) >= 5 and any("." in x or "e" in x.lower() for x in node_toks[-3:]):
                    node_toks = node_toks[:-3]
                ns = [int(v) for v in node_toks]
                mtype = _BDF_TO_MSH.get((base, len(ns)))
                if mtype is None:
                    errors.append(f"unsupported BDF {base} arity {len(ns)}")
                    continue
                solver_codes.add(f"{base}:{len(ns)}")
                canon_ns = _solver_to_msh_nodes("bdf", mtype, ns)
                ptags = (pid,) if pid > 0 else ()
                raw_elems.append((_MSH_DIM[mtype], 0, mtype, canon_ns, ptags, ()))
    except (ValueError, IndexError) as e:
        return ParsedMesh(fmt_key=("bdf", "1", 0, 0), valid=False, errors=[f"bdf parse error: {e}"])

    return _finalize_mesh(
        fmt_key=("bdf", "1", 0, 0),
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


def _parse_off(data: bytes) -> ParsedMesh | None:
    """Parse Geomview OFF surface meshes (both `OFF nv nf ne` and two-line `OFF\\nnv nf ne`)."""
    raw_lines = data.decode("utf-8", "replace").splitlines()
    lines = []
    for ln in raw_lines:
        clean = ln.split("#", 1)[0].strip()
        if clean:
            lines.append(clean)
    if not lines:
        return None
    toks0 = lines[0].split()
    hdr = toks0[0].upper()
    if hdr not in ("OFF", "COFF", "NOFF", "STOFF", "CNOFF", "4OFF"):
        return None
    idx = 1
    if len(toks0) >= 4:
        cnt_toks = toks0[1:4]
    elif len(toks0) == 1 and idx < len(lines):
        cnt_toks = lines[idx].split()
        idx += 1
    else:
        return ParsedMesh(fmt_key=("off", "1", 0, 0), valid=False, errors=["invalid OFF header"])
    errors: list[str] = []
    try:
        if len(cnt_toks) < 3:
            raise ValueError("missing OFF counts")
        nv, nf, _ne = int(cnt_toks[0]), int(cnt_toks[1]), int(cnt_toks[2])
        if nv <= 0 or nf <= 0 or idx + nv + nf > len(lines):
            raise ValueError(f"truncated OFF counts ({nv}, {nf})")
        nodes: dict[int, tuple[float, float, float]] = {}
        for k in range(nv):
            parts = lines[idx + k].split()
            if len(parts) < 3:
                raise ValueError(f"short OFF vertex row {k}")
            x, y, z = float(parts[0]), float(parts[1]), float(parts[2])
            if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
                errors.append(f"non-finite OFF vertex {k}")
                continue
            nodes[k + 1] = (x, y, z)
        idx += nv
        raw_elems: list[tuple[int, int, int, list[int], tuple[int, ...], tuple[int, ...]]] = []
        for k in range(nf):
            parts = lines[idx + k].split()
            if not parts:
                raise ValueError(f"empty OFF face row {k}")
            deg = int(parts[0])
            if deg < 3 or len(parts) < 1 + deg:
                raise ValueError(f"invalid OFF face degree {deg}")
            verts = [int(parts[1 + j]) for j in range(deg)]
            if any(v < 0 or v >= nv for v in verts) or len(set(verts)) != deg:
                errors.append(f"invalid OFF face vertex index in face {k}")
                continue
            ns = [v + 1 for v in verts]
            if deg == 3:
                raw_elems.append((2, 0, 2, ns, (), ()))
            elif deg == 4:
                raw_elems.append((2, 0, 3, ns, (), ()))
            else:
                # Fan-triangulate higher polygons while preserving exact surface coverage
                for j in range(1, deg - 1):
                    raw_elems.append((2, 0, 2, [ns[0], ns[j], ns[j + 1]], (), ()))
        idx += nf
        if idx != len(lines):
            errors.append(f"unexpected trailing OFF data ({len(lines) - idx} lines)")
    except (ValueError, IndexError) as e:
        return ParsedMesh(fmt_key=("off", "1", 0, 0), valid=False, errors=[f"off parse error: {e}"])
    return _finalize_mesh(
        fmt_key=("off", "1", 0, 0),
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
    )


def _parse_su2(data: bytes) -> ParsedMesh | None:
    """Parse SU2 ASCII mesh files (NDIME / NELEM / NPOIN / NMARK)."""
    raw_lines = data.decode("utf-8", "replace").splitlines()
    lines = []
    for ln in raw_lines:
        clean = ln.split("%", 1)[0].strip()
        if clean:
            lines.append(clean)
    if not lines or not lines[0].upper().startswith("NDIME="):
        return None
    nodes: dict[int, tuple[float, float, float]] = {}
    elems_raw: list[tuple[int, list[int]]] = []
    markers: dict[str, list[tuple[int, list[int]]]] = {}
    errors: list[str] = []
    ndime = 0
    saw_elem = False
    saw_poin = False
    i = 0
    try:
        while i < len(lines):
            ln = lines[i]
            up = ln.upper()
            if up.startswith("NDIME="):
                ndime = int(ln.split("=", 1)[1].strip())
                if ndime not in (2, 3):
                    errors.append(f"invalid SU2 NDIME {ndime}")
                i += 1
            elif up.startswith("NELEM="):
                saw_elem = True
                ne = int(ln.split("=", 1)[1].strip())
                i += 1
                for k in range(ne):
                    vals = [int(v) for v in lines[i + k].split()]
                    if len(vals) < 3:
                        errors.append(f"short SU2 element row {k}")
                        continue
                    vtype = vals[0]
                    mtype = _VTK_TO_MSH.get(vtype)
                    if mtype is None:
                        errors.append(f"unsupported SU2 VTK element type {vtype}")
                        continue
                    arity = _MSH_ARITY[mtype]
                    if len(vals) < 1 + arity:
                        errors.append(f"SU2 element row {k} arity mismatch")
                        continue
                    ns = _solver_to_msh_nodes("vtk", mtype, [v + 1 for v in vals[1:1 + arity]])
                    elems_raw.append((mtype, ns))
                i += ne
            elif up.startswith("NPOIN="):
                saw_poin = True
                toks = ln.split("=", 1)[1].split()
                np_cnt = int(toks[0])
                i += 1
                for k in range(np_cnt):
                    parts = lines[i + k].split()
                    if len(parts) < ndime:
                        errors.append(f"short SU2 point row {k}")
                        continue
                    x = float(parts[0])
                    y = float(parts[1])
                    z = float(parts[2]) if ndime == 3 else 0.0
                    if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
                        errors.append(f"non-finite SU2 node {k}")
                        continue
                    nodes[k + 1] = (x, y, z)
                i += np_cnt
            elif up.startswith("NMARK="):
                nmark = int(ln.split("=", 1)[1].strip())
                i += 1
                for _ in range(nmark):
                    if not lines[i].upper().startswith("MARKER_TAG="):
                        raise ValueError("expected MARKER_TAG=")
                    mtag = lines[i].split("=", 1)[1].strip()
                    i += 1
                    if not lines[i].upper().startswith("MARKER_ELEMS="):
                        raise ValueError("expected MARKER_ELEMS=")
                    me_cnt = int(lines[i].split("=", 1)[1].strip())
                    i += 1
                    mlist: list[tuple[int, list[int]]] = []
                    for k in range(me_cnt):
                        vals = [int(v) for v in lines[i + k].split()]
                        if len(vals) < 2:
                            errors.append(f"short SU2 marker row in {mtag}")
                            continue
                        mtype = _VTK_TO_MSH.get(vals[0])
                        if mtype is None:
                            errors.append(f"unsupported SU2 marker VTK type {vals[0]}")
                            continue
                        arity = _MSH_ARITY[mtype]
                        if len(vals) < 1 + arity:
                            errors.append(f"SU2 marker row arity mismatch in {mtag}")
                            continue
                        ns = _solver_to_msh_nodes("vtk", mtype, [v + 1 for v in vals[1:1 + arity]])
                        mlist.append((mtype, ns))
                    markers[mtag] = mlist
                    i += me_cnt
            else:
                i += 1
    except (ValueError, IndexError) as e:
        return ParsedMesh(fmt_key=("su2", str(ndime or 0), 0, 0), valid=False, errors=[f"su2 parse error: {e}"])
    if not (saw_elem and saw_poin):
        return None
    raw_elems: list[tuple[int, int, int, list[int], tuple[int, ...], tuple[int, ...]]] = []
    for mtype, ns in elems_raw:
        raw_elems.append((_MSH_DIM.get(mtype, ndime), 0, mtype, ns, (), ()))
    named_elsets: dict[str, tuple[int, float, list[float] | None]] = {}
    for mtag, mlist in markers.items():
        meas = 0.0
        bb: list[float] | None = None
        for mtype, ns in mlist:
            if all(nid in nodes for nid in ns):
                meas += _elem_measure(mtype, ns, nodes)
                bb = _update_bbox(bb, [nodes[nid] for nid in ns])
            else:
                errors.append(f"SU2 marker {mtag} references missing node")
        named_elsets[mtag] = (len(mlist), meas, bb)
    return _finalize_mesh(
        fmt_key=("su2", str(ndime), 0, 0),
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
        named_elsets=named_elsets,
    )


def _parse_medit(data: bytes) -> ParsedMesh | None:
    """Parse Medit ASCII `.mesh` files (`MeshVersionFormatted`, `Dimension`, `Vertices`, ...)."""
    raw_lines = data.decode("utf-8", "replace").splitlines()
    tokens: list[str] = []
    for ln in raw_lines:
        clean = ln.split("#", 1)[0].strip()
        if clean:
            tokens.extend(clean.split())
    if not tokens or tokens[0].lower() != "meshversionformatted":
        return None
    nodes: dict[int, tuple[float, float, float]] = {}
    raw_elems: list[tuple[int, int, int, list[int], tuple[int, ...], tuple[int, ...]]] = []
    errors: list[str] = []
    ver_str = "2"
    dim = 3
    saw_verts = False
    sec_map: dict[str, tuple[int, int]] = {
        "edges": (1, 1),
        "triangles": (2, 2),
        "quadrilaterals": (2, 3),
        "tetrahedra": (3, 4),
        "hexahedra": (3, 5),
        "prisms": (3, 6),
        "pyramids": (3, 7),
    }
    i = 0
    n_tok = len(tokens)
    try:
        while i < n_tok:
            kw = tokens[i].lower()
            i += 1
            if kw == "meshversionformatted":
                ver_str = tokens[i]
                i += 1
            elif kw == "dimension":
                dim = int(tokens[i])
                if dim not in (2, 3):
                    errors.append(f"invalid Medit Dimension {dim}")
                i += 1
            elif kw == "vertices":
                saw_verts = True
                nv = int(tokens[i])
                i += 1
                for k in range(nv):
                    x = float(tokens[i])
                    y = float(tokens[i + 1])
                    z = float(tokens[i + 2]) if dim == 3 else 0.0
                    # Medit vertex record ends with integer reference tag
                    _ref = int(tokens[i + dim])
                    i += dim + 1
                    if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
                        errors.append(f"non-finite Medit vertex {k + 1}")
                        continue
                    nodes[k + 1] = (x, y, z)
            elif kw in sec_map:
                edim, etype = sec_map[kw]
                arity = _MSH_ARITY[etype]
                ne = int(tokens[i])
                i += 1
                for _ in range(ne):
                    ns = [int(tokens[i + j]) for j in range(arity)]
                    ref = int(tokens[i + arity])
                    i += arity + 1
                    raw_elems.append((edim, ref, etype, ns, (), ()))
            elif kw == "corners":
                nc = int(tokens[i])
                i += 1 + nc
            elif kw == "normals":
                nn = int(tokens[i])
                i += 1 + nn * dim
            elif kw == "normalatvertices":
                nn = int(tokens[i])
                i += 1 + nn * 2
            elif kw == "ridges":
                nr = int(tokens[i])
                i += 1 + nr
            elif kw == "end":
                break
    except (ValueError, IndexError) as e:
        return ParsedMesh(fmt_key=("mesh", ver_str, 0, dim), valid=False, errors=[f"medit parse error: {e}"])
    if not saw_verts or not raw_elems:
        return None
    return _finalize_mesh(
        fmt_key=("mesh", ver_str, 0, dim),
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
    )


def _parse_obj(data: bytes) -> ParsedMesh | None:
    """Parse Wavefront OBJ surface/line meshes with optional `g`/`o` groups."""
    lines = data.decode("utf-8", "replace").splitlines()
    nodes: dict[int, tuple[float, float, float]] = {}
    raw_elems: list[tuple[int, int, int, list[int], tuple[int, ...], tuple[int, ...]]] = []
    group_accum: dict[str, list] = {}
    cur_group = ""
    errors: list[str] = []
    nv = 0
    try:
        for raw_ln in lines:
            s = raw_ln.split("#", 1)[0].strip()
            if not s:
                continue
            parts = s.split()
            kw = parts[0]
            if kw == "v":
                if len(parts) < 4:
                    errors.append("truncated OBJ vertex line")
                    continue
                x, y, z = float(parts[1]), float(parts[2]), float(parts[3])
                if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
                    errors.append(f"non-finite OBJ vertex {nv + 1}")
                    continue
                nv += 1
                nodes[nv] = (x, y, z)
            elif kw in ("g", "o"):
                cur_group = " ".join(parts[1:]).strip()
            elif kw == "f":
                if len(parts) < 4:
                    errors.append("degenerate OBJ face with <3 vertices")
                    continue
                verts: list[int] = []
                bad = False
                for tok in parts[1:]:
                    vstr = tok.split("/", 1)[0]
                    vi = int(vstr)
                    if vi < 0:
                        vi = nv + 1 + vi
                    if vi < 1 or vi > nv:
                        errors.append(f"out-of-range OBJ face vertex index {vstr}")
                        bad = True
                        break
                    verts.append(vi)
                if bad:
                    continue
                if len(set(verts)) != len(verts):
                    errors.append("duplicate vertex in OBJ face")
                    continue
                added: list[tuple[int, list[int]]] = []
                if len(verts) == 3:
                    added.append((2, verts))
                elif len(verts) == 4:
                    added.append((3, verts))
                else:
                    for j in range(1, len(verts) - 1):
                        added.append((2, [verts[0], verts[j], verts[j + 1]]))
                for et, ns in added:
                    raw_elems.append((2, 0, et, ns, (), ()))
                    if cur_group:
                        acc = group_accum.setdefault(cur_group, [0, 0.0, None])
                        acc[0] += 1
                        acc[1] += _elem_measure(et, ns, nodes)
                        acc[2] = _update_bbox(acc[2], [nodes[k] for k in ns])
            elif kw == "l":
                if len(parts) < 3:
                    continue
                lverts: list[int] = []
                bad = False
                for tok in parts[1:]:
                    vstr = tok.split("/", 1)[0]
                    vi = int(vstr)
                    if vi < 0:
                        vi = nv + 1 + vi
                    if vi < 1 or vi > nv:
                        errors.append(f"out-of-range OBJ line vertex index {vstr}")
                        bad = True
                        break
                    lverts.append(vi)
                if bad:
                    continue
                for j in range(len(lverts) - 1):
                    ns = [lverts[j], lverts[j + 1]]
                    if ns[0] != ns[1]:
                        raw_elems.append((1, 0, 1, ns, (), ()))
    except (ValueError, IndexError) as e:
        return ParsedMesh(fmt_key=("obj", "1", 0, 0), valid=False, errors=[f"obj parse error: {e}"])
    if not nodes or not raw_elems:
        return None
    named_elsets = {k: (v[0], v[1], v[2]) for k, v in group_accum.items()}
    return _finalize_mesh(
        fmt_key=("obj", "1", 0, 0),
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
        named_elsets=named_elsets,
    )


def _parse_ply2(data: bytes) -> ParsedMesh | None:
    """Parse PLY2 ASCII surface meshes (nv, nf, vertices, degree+0-based face indices)."""
    lines = [ln.strip() for ln in data.decode("utf-8", "replace").splitlines() if ln.strip()]
    if len(lines) < 3:
        return None
    errors: list[str] = []
    try:
        nv = int(lines[0])
        nf = int(lines[1])
        if nv <= 0 or nf <= 0 or len(lines) < 2 + nv + nf:
            return ParsedMesh(fmt_key=("ply2", "1", 0, 0), valid=False, errors=[f"invalid/truncated PLY2 counts ({nv}, {nf})"])
        nodes: dict[int, tuple[float, float, float]] = {}
        for k in range(nv):
            parts = lines[2 + k].split()
            if len(parts) < 3:
                raise ValueError(f"short PLY2 vertex line {k}")
            x, y, z = float(parts[0]), float(parts[1]), float(parts[2])
            if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
                errors.append(f"non-finite PLY2 vertex {k}")
                continue
            nodes[k + 1] = (x, y, z)
        raw_elems: list[tuple[int, int, int, list[int], tuple[int, ...], tuple[int, ...]]] = []
        base = 2 + nv
        for k in range(nf):
            parts = lines[base + k].split()
            if not parts:
                raise ValueError(f"empty PLY2 face line {k}")
            deg = int(parts[0])
            if deg < 3 or len(parts) != 1 + deg:
                raise ValueError(f"invalid PLY2 face degree {deg}")
            verts = [int(parts[1 + j]) for j in range(deg)]
            if any(v < 0 or v >= nv for v in verts) or len(set(verts)) != deg:
                errors.append(f"invalid PLY2 face vertex index in face {k}")
                continue
            ns = [v + 1 for v in verts]
            if deg == 3:
                raw_elems.append((2, 0, 2, ns, (), ()))
            elif deg == 4:
                raw_elems.append((2, 0, 3, ns, (), ()))
            else:
                for j in range(1, deg - 1):
                    raw_elems.append((2, 0, 2, [ns[0], ns[j], ns[j + 1]], (), ()))
    except (ValueError, IndexError) as e:
        return ParsedMesh(fmt_key=("ply2", "1", 0, 0), valid=False, errors=[f"ply2 parse error: {e}"])
    return _finalize_mesh(
        fmt_key=("ply2", "1", 0, 0),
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
    )


def _extract_brace_blocks(text: str, keyword: str) -> list[str]:
    """Extract brace-balanced `{ ... }` bodies immediately following `keyword`."""
    blocks: list[str] = []
    rx = re.compile(rf"\b{re.escape(keyword)}\s*\{{")
    pos = 0
    n = len(text)
    while True:
        m = rx.search(text, pos)
        if not m:
            break
        start = m.end()
        depth = 1
        i = start
        while i < n and depth > 0:
            ch = text[i]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
            i += 1
        if depth == 0:
            blocks.append(text[start : i - 1])
            pos = i
        else:
            break
    return blocks


def _extract_bracket_body(text: str, field_name: str) -> str | None:
    m = re.search(rf"\b{re.escape(field_name)}\s*\[([^\]]*)\]", text, re.S)
    return m.group(1) if m else None


def _parse_wrl(data: bytes) -> ParsedMesh | None:
    """Parse VRML97 (`#VRML V2.0`) `IndexedFaceSet` / `IndexedLineSet` surface/line meshes."""
    raw = data.decode("utf-8", "replace")
    # Strip VRML `#` comments while preserving line structure
    text = "\n".join(ln.split("#", 1)[0] for ln in raw.splitlines())
    face_blocks = _extract_brace_blocks(text, "IndexedFaceSet")
    line_blocks = _extract_brace_blocks(text, "IndexedLineSet")
    if not face_blocks and not line_blocks:
        return None
    nodes: dict[int, tuple[float, float, float]] = {}
    raw_elems: list[tuple[int, int, int, list[int], tuple[int, ...], tuple[int, ...]]] = []
    errors: list[str] = []
    next_nid = 1

    # Support `DEF <name> Coordinate { point [ ... ] }` referenced via `USE <name>`
    def_coords: dict[str, list[int]] = {}
    for m_def in re.finditer(r"\bDEF\s+([A-Za-z_][\w.-]*)\s+Coordinate\s*\{", text):
        cname = m_def.group(1)
        start = m_def.end()
        depth = 1
        i = start
        while i < len(text) and depth > 0:
            if text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
            i += 1
        if depth == 0:
            pbody = _extract_bracket_body(text[start : i - 1], "point")
            if pbody is not None:
                vals = [float(t) for t in _FLOAT_TOKEN_RX.findall(pbody)]
                if len(vals) % 3 != 0:
                    errors.append(f"VRML DEF Coordinate {cname} point count not divisible by 3")
                else:
                    local_ids: list[int] = []
                    for k in range(0, len(vals), 3):
                        x, y, z = vals[k], vals[k + 1], vals[k + 2]
                        if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
                            errors.append(f"non-finite VRML vertex in {cname}")
                            local_ids.append(-1)
                            continue
                        nodes[next_nid] = (x, y, z)
                        local_ids.append(next_nid)
                        next_nid += 1
                    def_coords[cname] = local_ids

    def _block_local_nodes(body: str) -> list[int] | None:
        nonlocal next_nid
        m_use = re.search(r"\bcoord\s+USE\s+([A-Za-z_][\w.-]*)\b", body)
        if m_use:
            return def_coords.get(m_use.group(1))
        m_def_in = re.search(r"\bcoord\s+DEF\s+([A-Za-z_][\w.-]*)\s+Coordinate\b", body)
        if m_def_in and m_def_in.group(1) in def_coords:
            return def_coords[m_def_in.group(1)]
        pbody = _extract_bracket_body(body, "point")
        if pbody is None:
            return None
        vals = [float(t) for t in _FLOAT_TOKEN_RX.findall(pbody)]
        if len(vals) % 3 != 0:
            errors.append("VRML point array length not divisible by 3")
            return None
        local_ids: list[int] = []
        for k in range(0, len(vals), 3):
            x, y, z = vals[k], vals[k + 1], vals[k + 2]
            if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
                errors.append("non-finite VRML vertex")
                local_ids.append(-1)
                continue
            nodes[next_nid] = (x, y, z)
            local_ids.append(next_nid)
            next_nid += 1
        return local_ids

    try:
        for body in face_blocks:
            local_ids = _block_local_nodes(body)
            cbody = _extract_bracket_body(body, "coordIndex")
            if local_ids is None or cbody is None:
                errors.append("VRML IndexedFaceSet missing point or coordIndex")
                continue
            idxs = [int(t) for t in _INT_TOKEN_RX.findall(cbody)]
            poly: list[int] = []
            for idx in [*idxs, -1]:
                if idx == -1:
                    if not poly:
                        continue
                    if len(poly) < 3:
                        errors.append(f"degenerate VRML face with {len(poly)} vertices")
                        poly = []
                        continue
                    if any(v < 0 or v >= len(local_ids) or local_ids[v] < 0 for v in poly):
                        errors.append("out-of-range VRML coordIndex")
                        poly = []
                        continue
                    gverts = [local_ids[v] for v in poly]
                    if len(set(gverts)) != len(gverts):
                        errors.append("duplicate vertex in VRML face")
                        poly = []
                        continue
                    if len(gverts) == 3:
                        raw_elems.append((2, 0, 2, gverts, (), ()))
                    elif len(gverts) == 4:
                        raw_elems.append((2, 0, 3, gverts, (), ()))
                    else:
                        for j in range(1, len(gverts) - 1):
                            raw_elems.append((2, 0, 2, [gverts[0], gverts[j], gverts[j + 1]], (), ()))
                    poly = []
                else:
                    poly.append(idx)

        for body in line_blocks:
            local_ids = _block_local_nodes(body)
            cbody = _extract_bracket_body(body, "coordIndex")
            if local_ids is None or cbody is None:
                continue
            idxs = [int(t) for t in _INT_TOKEN_RX.findall(cbody)]
            poly = []
            for idx in [*idxs, -1]:
                if idx == -1:
                    if len(poly) >= 2:
                        if any(v < 0 or v >= len(local_ids) or local_ids[v] < 0 for v in poly):
                            errors.append("out-of-range VRML line coordIndex")
                        else:
                            for j in range(len(poly) - 1):
                                a, b = local_ids[poly[j]], local_ids[poly[j + 1]]
                                if a != b:
                                    raw_elems.append((1, 0, 1, [a, b], (), ()))
                    poly = []
                else:
                    poly.append(idx)
    except (ValueError, IndexError) as e:
        return ParsedMesh(fmt_key=("wrl", "2", 0, 0), valid=False, errors=[f"wrl parse error: {e}"])

    if not nodes or not raw_elems:
        if errors:
            return ParsedMesh(fmt_key=("wrl", "2", 0, 0), valid=False, errors=errors)
        return None
    return _finalize_mesh(
        fmt_key=("wrl", "2", 0, 0),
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
    )


def _parse_x3d(data: bytes) -> ParsedMesh | None:
    """Parse X3D XML (`IndexedFaceSet`, `IndexedTriangleSet`, `IndexedLineSet` + `Coordinate`)."""
    if b"<!ENTITY" in data or b"<!DOCTYPE" in data:
        return ParsedMesh(fmt_key=("x3d", "1", 0, 0), valid=False, errors=["disallowed XML DOCTYPE/ENTITY"])
    try:
        root = ET.fromstring(data)
    except ET.ParseError as e:
        return ParsedMesh(fmt_key=("x3d", "1", 0, 0), valid=False, errors=[f"x3d XML parse error: {e}"])
    rtag = root.tag.rsplit("}", 1)[-1]
    if rtag not in ("X3D", "Scene"):
        return None

    nodes: dict[int, tuple[float, float, float]] = {}
    raw_elems: list[tuple[int, int, int, list[int], tuple[int, ...], tuple[int, ...]]] = []
    def_coords: dict[str, list[int]] = {}
    errors: list[str] = []
    next_nid = 1

    def _parse_coord_elem(ce: ET.Element) -> list[int] | None:
        nonlocal next_nid
        use_name = ce.attrib.get("USE")
        if use_name:
            return def_coords.get(use_name)
        pt_str = ce.attrib.get("point", "")
        vals = [float(t) for t in _FLOAT_TOKEN_RX.findall(pt_str)]
        if not vals or len(vals) % 3 != 0:
            errors.append("invalid X3D Coordinate point list")
            return None
        local_ids: list[int] = []
        for k in range(0, len(vals), 3):
            x, y, z = vals[k], vals[k + 1], vals[k + 2]
            if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
                errors.append("non-finite X3D Coordinate point")
                local_ids.append(-1)
                continue
            nodes[next_nid] = (x, y, z)
            local_ids.append(next_nid)
            next_nid += 1
        def_name = ce.attrib.get("DEF")
        if def_name:
            def_coords[def_name] = local_ids
        return local_ids

    try:
        for elem in root.iter():
            tag = elem.tag.rsplit("}", 1)[-1]
            if tag not in ("IndexedFaceSet", "IndexedTriangleSet", "IndexedLineSet"):
                continue
            coord_el = None
            for child in elem:
                if child.tag.rsplit("}", 1)[-1] == "Coordinate":
                    coord_el = child
                    break
            if coord_el is None:
                errors.append(f"X3D {tag} missing Coordinate child")
                continue
            local_ids = _parse_coord_elem(coord_el)
            if local_ids is None:
                continue
            if tag == "IndexedFaceSet":
                idxs = [int(t) for t in _INT_TOKEN_RX.findall(elem.attrib.get("coordIndex", ""))]
                poly: list[int] = []
                for idx in [*idxs, -1]:
                    if idx == -1:
                        if not poly:
                            continue
                        if len(poly) < 3:
                            errors.append(f"degenerate X3D face with {len(poly)} vertices")
                            poly = []
                            continue
                        if any(v < 0 or v >= len(local_ids) or local_ids[v] < 0 for v in poly):
                            errors.append("out-of-range X3D coordIndex")
                            poly = []
                            continue
                        gverts = [local_ids[v] for v in poly]
                        if len(set(gverts)) != len(gverts):
                            errors.append("duplicate vertex in X3D face")
                            poly = []
                            continue
                        if len(gverts) == 3:
                            raw_elems.append((2, 0, 2, gverts, (), ()))
                        elif len(gverts) == 4:
                            raw_elems.append((2, 0, 3, gverts, (), ()))
                        else:
                            for j in range(1, len(gverts) - 1):
                                raw_elems.append((2, 0, 2, [gverts[0], gverts[j], gverts[j + 1]], (), ()))
                        poly = []
                    else:
                        poly.append(idx)
            elif tag == "IndexedTriangleSet":
                idxs = [int(t) for t in _INT_TOKEN_RX.findall(elem.attrib.get("index", ""))]
                if len(idxs) % 3 != 0:
                    errors.append("X3D IndexedTriangleSet index count not divisible by 3")
                    continue
                for k in range(0, len(idxs), 3):
                    tri = idxs[k : k + 3]
                    if any(v < 0 or v >= len(local_ids) or local_ids[v] < 0 for v in tri):
                        errors.append("out-of-range X3D triangle index")
                        continue
                    gverts = [local_ids[v] for v in tri]
                    if len(set(gverts)) != 3:
                        errors.append("duplicate vertex in X3D triangle")
                        continue
                    raw_elems.append((2, 0, 2, gverts, (), ()))
            elif tag == "IndexedLineSet":
                idxs = [int(t) for t in _INT_TOKEN_RX.findall(elem.attrib.get("coordIndex", ""))]
                poly = []
                for idx in [*idxs, -1]:
                    if idx == -1:
                        if len(poly) >= 2:
                            if any(v < 0 or v >= len(local_ids) or local_ids[v] < 0 for v in poly):
                                errors.append("out-of-range X3D line coordIndex")
                            else:
                                for j in range(len(poly) - 1):
                                    a, b = local_ids[poly[j]], local_ids[poly[j + 1]]
                                    if a != b:
                                        raw_elems.append((1, 0, 1, [a, b], (), ()))
                        poly = []
                    else:
                        poly.append(idx)
    except (ValueError, IndexError) as e:
        return ParsedMesh(fmt_key=("x3d", "1", 0, 0), valid=False, errors=[f"x3d parse error: {e}"])

    if not nodes or not raw_elems:
        if errors:
            return ParsedMesh(fmt_key=("x3d", "1", 0, 0), valid=False, errors=errors)
        return None
    return _finalize_mesh(
        fmt_key=("x3d", "1", 0, 0),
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
    )


def _key_split_fields(line: str, widths: tuple[int, ...] | None = None) -> list[str]:
    if "," in line:
        return [p.strip() for p in line.split(",") if p.strip()]
    toks = line.split()
    if widths is None:
        return toks
    if len(toks) >= len(widths):
        return toks
    # Fixed-width fallback (e.g. negative exponents without separating spaces)
    out: list[str] = []
    pos = 0
    for w in widths:
        if pos >= len(line):
            break
        fld = line[pos : pos + w].strip()
        if fld:
            out.append(fld)
        pos += w
    return out


def _parse_key(data: bytes) -> ParsedMesh | None:
    """Parse LS-DYNA keyword (`.key`) meshes (`*NODE`, `*ELEMENT_BEAM`, `*ELEMENT_SHELL`, `*ELEMENT_SOLID`)."""
    lines = data.decode("utf-8", "replace").splitlines()
    nodes: dict[int, tuple[float, float, float]] = {}
    raw_elems: list[tuple[int, int, int, list[int], tuple[int, ...], tuple[int, ...]]] = []
    errors: list[str] = []
    sec = ""
    pending_solid_hdr: tuple[int, int] | None = None
    pending_solid_nodes: list[int] | None = None

    def _emit_solid(pid: int, ns: list[int]) -> None:
        ptags = (pid,) if pid > 0 else ()
        if len(ns) == 4:
            raw_elems.append((3, 0, 4, ns, ptags, ()))
        elif len(ns) == 10:
            raw_elems.append((3, 0, 11, ns, ptags, ()))
        elif len(ns) == 8:
            if ns[4] == ns[5] == ns[6] == ns[7] and ns[2] == ns[3]:
                raw_elems.append((3, 0, 4, [ns[0], ns[1], ns[2], ns[4]], ptags, ()))
            elif ns[4] == ns[5] == ns[6] == ns[7]:
                raw_elems.append((3, 0, 7, [ns[0], ns[1], ns[2], ns[3], ns[4]], ptags, ()))
            elif ns[2] == ns[3] and ns[6] == ns[7]:
                raw_elems.append((3, 0, 6, [ns[0], ns[1], ns[2], ns[4], ns[5], ns[6]], ptags, ()))
            else:
                raw_elems.append((3, 0, 5, ns, ptags, ()))
        else:
            errors.append(f"unsupported LS-DYNA solid arity {len(ns)}")

    def _flush_pending_solid() -> None:
        nonlocal pending_solid_hdr, pending_solid_nodes
        if pending_solid_hdr is not None:
            if pending_solid_nodes:
                _emit_solid(pending_solid_hdr[1], pending_solid_nodes)
            else:
                errors.append("truncated multi-line LS-DYNA *ELEMENT_SOLID record")
            pending_solid_hdr = None
            pending_solid_nodes = None

    try:
        for raw_ln in lines:
            s = raw_ln.strip()
            if not s or s.startswith("$"):
                continue
            if s.startswith("*"):
                _flush_pending_solid()
                sec = s.upper().split()[0]
                if sec == "*END":
                    break
                continue
            if sec == "*NODE":
                flds = _key_split_fields(raw_ln, (8, 16, 16, 16))
                if len(flds) < 4:
                    errors.append("truncated LS-DYNA *NODE line")
                    continue
                nid = int(flds[0])
                x, y, z = float(flds[1]), float(flds[2]), float(flds[3])
                if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
                    errors.append(f"non-finite LS-DYNA node {nid}")
                    continue
                nodes[nid] = (x, y, z)
            elif sec.startswith("*ELEMENT_BEAM"):
                flds = _key_split_fields(raw_ln, (8,) * 10)
                if len(flds) < 4:
                    continue
                _eid, pid = int(flds[0]), int(flds[1])
                n1, n2 = int(flds[2]), int(flds[3])
                ptags = (pid,) if pid > 0 else ()
                raw_elems.append((1, 0, 1, [n1, n2], ptags, ()))
            elif sec.startswith("*ELEMENT_SHELL"):
                flds = _key_split_fields(raw_ln, (8,) * 10)
                if len(flds) < 5:
                    errors.append("truncated LS-DYNA *ELEMENT_SHELL line")
                    continue
                _eid, pid = int(flds[0]), int(flds[1])
                ns = [int(v) for v in flds[2:]]
                ptags = (pid,) if pid > 0 else ()
                if len(ns) >= 8 and ns[4] != 0:
                    if ns[2] == ns[3] and ns[6] == ns[7]:
                        raw_elems.append((2, 0, 9, [ns[0], ns[1], ns[2], ns[4], ns[5], ns[6]], ptags, ()))
                    else:
                        raw_elems.append((2, 0, 16, ns[:8], ptags, ()))
                elif len(ns) == 6:
                    raw_elems.append((2, 0, 9, ns, ptags, ()))
                elif len(ns) >= 4:
                    if ns[2] == ns[3] or ns[3] == 0:
                        raw_elems.append((2, 0, 2, ns[:3], ptags, ()))
                    else:
                        raw_elems.append((2, 0, 3, ns[:4], ptags, ()))
                elif len(ns) == 3:
                    raw_elems.append((2, 0, 2, ns, ptags, ()))
            elif sec.startswith("*ELEMENT_SOLID"):
                flds = _key_split_fields(raw_ln, (8,) * 10)
                if not flds:
                    continue
                if pending_solid_hdr is not None:
                    vals = [int(v) for v in flds]
                    if pending_solid_nodes is None:
                        pending_solid_nodes = vals
                        if len(pending_solid_nodes) in (4, 8, 10):
                            # Could be complete 8-node or first 8 of 10-node; keep waiting only if 10-node expected
                            if len(pending_solid_nodes) == 10:
                                _flush_pending_solid()
                    else:
                        if len(pending_solid_nodes) == 8 and len(vals) == 2:
                            pending_solid_nodes.extend(vals)
                            _flush_pending_solid()
                        else:
                            _flush_pending_solid()
                            # Re-process current line as new record
                            if len(vals) == 2:
                                pending_solid_hdr = (vals[0], vals[1])
                            elif len(vals) >= 6:
                                _emit_solid(vals[1], vals[2:])
                    continue
                vals = [int(v) for v in flds]
                if len(vals) == 2:
                    pending_solid_hdr = (vals[0], vals[1])
                elif len(vals) >= 6:
                    _emit_solid(vals[1], vals[2:])
                else:
                    errors.append("truncated LS-DYNA *ELEMENT_SOLID line")
        _flush_pending_solid()
    except (ValueError, IndexError) as e:
        return ParsedMesh(fmt_key=("key", "1", 0, 0), valid=False, errors=[f"key parse error: {e}"])

    if not nodes or not raw_elems:
        if errors:
            return ParsedMesh(fmt_key=("key", "1", 0, 0), valid=False, errors=errors)
        return None
    return _finalize_mesh(
        fmt_key=("key", "1", 0, 0),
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
    )


_VTU_DTYPE_FMT: dict[str, tuple[str, bool]] = {
    "Float32": ("f", True),
    "Float64": ("d", True),
    "Int8": ("b", False),
    "UInt8": ("B", False),
    "Int16": ("h", False),
    "UInt16": ("H", False),
    "Int32": ("i", False),
    "UInt32": ("I", False),
    "Int64": ("q", False),
    "UInt64": ("Q", False),
}


def _vtu_decode_array(
    da: ET.Element, endian: str, hdr_fmt: str, compressor: str,
) -> list[float] | list[int] | None:
    fmt = da.attrib.get("format", "ascii").strip().lower()
    dtype = da.attrib.get("type", "").strip()
    spec = _VTU_DTYPE_FMT.get(dtype)
    if spec is None:
        return None
    sfmt, is_float = spec
    text = (da.text or "").strip()
    if fmt == "ascii":
        if not text:
            return []
        if is_float:
            return [float(t) for t in text.split()]
        return [int(t) for t in text.split()]
    if fmt == "binary":
        if compressor:
            return None
        b64 = "".join(text.split())
        if not b64:
            return []
        hdr_size = struct.calcsize(hdr_fmt)
        hdr_b64_len = 8 if hdr_size == 4 else 12
        try:
            if "=" in b64[:hdr_b64_len]:
                hdr_bytes = base64.b64decode(b64[:hdr_b64_len])
                payload = base64.b64decode(b64[hdr_b64_len:])
            else:
                raw = base64.b64decode(b64)
                hdr_bytes, payload = raw[:hdr_size], raw[hdr_size:]
        except (ValueError, base64.binascii.Error):
            return None
        if len(hdr_bytes) < hdr_size:
            return None
        nbytes = struct.unpack(f"{endian}{hdr_fmt}", hdr_bytes[:hdr_size])[0]
        if nbytes > len(payload) or nbytes > _GMSH_CONVERT_MAX_BYTES:
            return None
        item_sz = struct.calcsize(sfmt)
        if nbytes % item_sz != 0:
            return None
        count = nbytes // item_sz
        return list(struct.unpack(f"{endian}{count}{sfmt}", payload[:nbytes]))
    return None


def _parse_vtu_pieces(
    data: bytes,
    nodes: dict[int, tuple[float, float, float]],
    raw_elems: list[tuple[int, int, int, list[int], tuple[int, ...], tuple[int, ...]]],
    solver_codes: set[str],
    vtk_cell_scalars: set[str],
    errors: list[str],
    next_nid: int,
) -> tuple[bool, int]:
    """Parse one VTU XML document into accumulated `nodes` / `raw_elems`.
    Returns `(ok_recognized, updated_next_nid)`."""
    if b"<!ENTITY" in data or b"<!DOCTYPE" in data:
        errors.append("disallowed XML DOCTYPE/ENTITY in VTU")
        return False, next_nid
    try:
        root = ET.fromstring(data)
    except ET.ParseError as e:
        errors.append(f"vtu XML parse error: {e}")
        return False, next_nid
    if root.tag.rsplit("}", 1)[-1] != "VTKFile" or root.attrib.get("type") != "UnstructuredGrid":
        return False, next_nid
    endian = ">" if root.attrib.get("byte_order", "LittleEndian") == "BigEndian" else "<"
    hdr_fmt = "Q" if root.attrib.get("header_type", "UInt32") == "UInt64" else "I"
    compressor = root.attrib.get("compressor", "").strip()

    ug = None
    for child in root:
        if child.tag.rsplit("}", 1)[-1] == "UnstructuredGrid":
            ug = child
            break
    if ug is None:
        return False, next_nid

    found_piece = False
    for piece in ug:
        if piece.tag.rsplit("}", 1)[-1] != "Piece":
            continue
        found_piece = True
        try:
            npts = int(piece.attrib["NumberOfPoints"])
            ncells = int(piece.attrib["NumberOfCells"])
        except (KeyError, ValueError) as e:
            errors.append(f"invalid VTU Piece counts: {e}")
            continue
        pts_da = None
        cells_el = None
        celldata_el = None
        for ch in piece:
            ctag = ch.tag.rsplit("}", 1)[-1]
            if ctag == "Points":
                for sub in ch:
                    if sub.tag.rsplit("}", 1)[-1] == "DataArray":
                        pts_da = sub
                        break
            elif ctag == "Cells":
                cells_el = ch
            elif ctag == "CellData":
                celldata_el = ch
        if pts_da is None or cells_el is None:
            errors.append("VTU Piece missing Points or Cells")
            continue
        pts_vals = _vtu_decode_array(pts_da, endian, hdr_fmt, compressor)
        if pts_vals is None:
            return False, next_nid
        if len(pts_vals) != 3 * npts:
            errors.append(f"VTU Points length {len(pts_vals)} != 3*{npts}")
            continue
        base_nid = next_nid
        for k in range(npts):
            x, y, z = float(pts_vals[3 * k]), float(pts_vals[3 * k + 1]), float(pts_vals[3 * k + 2])
            if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
                errors.append(f"non-finite VTU point {k}")
                continue
            nodes[base_nid + k] = (x, y, z)
        next_nid += npts

        cell_das: dict[str, ET.Element] = {}
        for sub in cells_el:
            if sub.tag.rsplit("}", 1)[-1] == "DataArray":
                nm = sub.attrib.get("Name", "")
                if nm:
                    cell_das[nm] = sub
        if not {"connectivity", "offsets", "types"} <= set(cell_das):
            errors.append("VTU Cells missing connectivity/offsets/types")
            continue
        conn = _vtu_decode_array(cell_das["connectivity"], endian, hdr_fmt, compressor)
        offs = _vtu_decode_array(cell_das["offsets"], endian, hdr_fmt, compressor)
        types = _vtu_decode_array(cell_das["types"], endian, hdr_fmt, compressor)
        if conn is None or offs is None or types is None:
            return False, next_nid
        if len(offs) != ncells or len(types) != ncells:
            errors.append("VTU offsets/types length mismatch")
            continue

        cell_eids: list[int] | None = None
        if celldata_el is not None:
            for sub in celldata_el:
                if sub.tag.rsplit("}", 1)[-1] == "DataArray":
                    sname = sub.attrib.get("Name", "")
                    if sname:
                        vtk_cell_scalars.add(sname)
                    if sname == "CellEntityIds":
                        decoded = _vtu_decode_array(sub, endian, hdr_fmt, compressor)
                        if decoded is not None:
                            cell_eids = [int(v) for v in decoded]

        prev = 0
        for idx in range(ncells):
            end = int(offs[idx])
            if end < prev or end > len(conn):
                errors.append(f"invalid VTU cell offset {end} at cell {idx}")
                break
            local_ns = [int(v) for v in conn[prev:end]]
            prev = end
            if any(v < 0 or v >= npts for v in local_ns):
                errors.append(f"out-of-range VTU connectivity at cell {idx}")
                continue
            ns = [base_nid + v for v in local_ns]
            ctype = int(types[idx])
            mtype = _VTK_TO_MSH.get(ctype)
            if mtype is None:
                errors.append(f"unsupported VTU cell type {ctype}")
                continue
            solver_codes.add(str(ctype))
            canon_ns = _solver_to_msh_nodes("vtk", mtype, ns)
            ptags = (cell_eids[idx],) if (cell_eids is not None and idx < len(cell_eids) and cell_eids[idx] != 0) else ()
            raw_elems.append((_MSH_DIM[mtype], 0, mtype, canon_ns, ptags, ()))
    return found_piece, next_nid


def _parse_vtu(data: bytes) -> ParsedMesh | None:
    """Parse VTK XML UnstructuredGrid (`.vtu`) in ASCII or uncompressed binary base64 format."""
    nodes: dict[int, tuple[float, float, float]] = {}
    raw_elems: list[tuple[int, int, int, list[int], tuple[int, ...], tuple[int, ...]]] = []
    solver_codes: set[str] = set()
    vtk_cell_scalars: set[str] = set()
    errors: list[str] = []
    ok, _ = _parse_vtu_pieces(data, nodes, raw_elems, solver_codes, vtk_cell_scalars, errors, 1)
    if not ok:
        if errors:
            return ParsedMesh(fmt_key=("vtu", "1", 0, 0), valid=False, errors=errors)
        return None
    if not nodes or not raw_elems:
        if errors:
            return ParsedMesh(fmt_key=("vtu", "1", 0, 0), valid=False, errors=errors)
        return None
    return _finalize_mesh(
        fmt_key=("vtu", "1", 0, 0),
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
        vtk_cell_scalars=vtk_cell_scalars,
    )


def _parse_pvtu(path: Path, data: bytes) -> ParsedMesh | None:
    """Parse Parallel VTK XML (`.pvtu`) by combining all sibling `<Piece Source="..."/>` `.vtu` files."""
    if b"<!ENTITY" in data or b"<!DOCTYPE" in data:
        return ParsedMesh(fmt_key=("pvtu", "1", 0, 0), valid=False, errors=["disallowed XML DOCTYPE/ENTITY"])
    try:
        root = ET.fromstring(data)
    except ET.ParseError as e:
        return ParsedMesh(fmt_key=("pvtu", "1", 0, 0), valid=False, errors=[f"pvtu XML parse error: {e}"])
    if root.tag.rsplit("}", 1)[-1] != "VTKFile" or root.attrib.get("type") != "PUnstructuredGrid":
        return None
    pug = None
    for ch in root:
        if ch.tag.rsplit("}", 1)[-1] == "PUnstructuredGrid":
            pug = ch
            break
    if pug is None:
        return None
    sources = [
        ch.attrib["Source"].strip()
        for ch in pug
        if ch.tag.rsplit("}", 1)[-1] == "Piece" and ch.attrib.get("Source", "").strip()
    ]
    if not sources:
        return None
    base_dir = path.parent.resolve()
    nodes: dict[int, tuple[float, float, float]] = {}
    raw_elems: list[tuple[int, int, int, list[int], tuple[int, ...], tuple[int, ...]]] = []
    solver_codes: set[str] = set()
    vtk_cell_scalars: set[str] = set()
    errors: list[str] = []
    next_nid = 1
    for src in sources:
        if "/" in src or "\\" in src or src in (".", ".."):
            return ParsedMesh(fmt_key=("pvtu", "1", 0, 0), valid=False, errors=[f"unsafe PVTU piece path {src}"])
        piece_path = path.parent / src
        if piece_path.is_symlink() or not piece_path.is_file() or piece_path.resolve().parent != base_dir:
            return ParsedMesh(fmt_key=("pvtu", "1", 0, 0), valid=False, errors=[f"missing PVTU piece {src}"])
        ok, next_nid = _parse_vtu_pieces(
            piece_path.read_bytes(), nodes, raw_elems, solver_codes, vtk_cell_scalars, errors, next_nid,
        )
        if not ok:
            return None
    if not nodes or not raw_elems:
        return ParsedMesh(fmt_key=("pvtu", "1", 0, 0), valid=False, errors=errors or ["empty PVTU"])
    return _finalize_mesh(
        fmt_key=("pvtu", "1", 0, 0),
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
        vtk_cell_scalars=vtk_cell_scalars,
    )


_MATLAB_ELEM_MAP: dict[str, tuple[int, int]] = {
    "PNTS": (15, 1),
    "LINES": (1, 2),
    "LINES3": (8, 3),
    "TRIANGLES": (2, 3),
    "TRIANGLES6": (9, 6),
    "QUADS": (3, 4),
    "QUADRANGLES": (3, 4),
    "QUADS8": (16, 8),
    "QUADS9": (10, 9),
    "TETS": (4, 4),
    "TETS10": (11, 10),
    "HEXAS": (5, 8),
    "HEXAS20": (17, 20),
    "HEXAS27": (12, 27),
    "PRISMS": (6, 6),
    "PRISMS15": (18, 15),
    "PRISMS18": (13, 18),
    "PYRAMIDS": (7, 5),
    "PYRAMIDS13": (19, 13),
    "PYRAMIDS14": (14, 14),
}


def _parse_matlab(data: bytes) -> ParsedMesh | None:
    """Parse Gmsh MATLAB mesh export (`.m` / `.matlab`: `msh.POS`, `msh.TRIANGLES`, `msh.TETS`, ...)."""
    text = data.decode("utf-8", "replace")
    if "msh.POS" not in text:
        return None
    nodes: dict[int, tuple[float, float, float]] = {}
    raw_elems: list[tuple[int, int, int, list[int], tuple[int, ...], tuple[int, ...]]] = []
    errors: list[str] = []
    try:
        for m in re.finditer(r"\bmsh\.([A-Za-z0-9_]+)\s*=\s*\[(.*?)\]\s*;", text, re.S):
            field_name, body = m.group(1), m.group(2)
            rows = [ln.split("%", 1)[0].strip().rstrip(";") for ln in body.splitlines()]
            rows = [r for r in rows if r]
            if field_name == "POS":
                for idx, r in enumerate(rows, 1):
                    toks = r.split()
                    if len(toks) < 3:
                        errors.append(f"short MATLAB POS row {idx}")
                        continue
                    x, y, z = float(toks[0]), float(toks[1]), float(toks[2])
                    if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
                        errors.append(f"non-finite MATLAB node {idx}")
                        continue
                    nodes[idx] = (x, y, z)
            elif field_name in _MATLAB_ELEM_MAP:
                mtype, arity = _MATLAB_ELEM_MAP[field_name]
                edim = _MSH_DIM[mtype]
                for r in rows:
                    toks = [int(v) for v in r.split()]
                    if len(toks) < arity:
                        errors.append(f"short MATLAB {field_name} row")
                        continue
                    ns = toks[:arity]
                    tag = toks[arity] if len(toks) > arity else 0
                    ptags = (tag,) if tag > 0 else ()
                    raw_elems.append((edim, 0, mtype, ns, ptags, ()))
    except (ValueError, IndexError) as e:
        return ParsedMesh(fmt_key=("matlab", "1", 0, 0), valid=False, errors=[f"matlab parse error: {e}"])
    if not nodes or not raw_elems:
        return None
    return _finalize_mesh(
        fmt_key=("matlab", "1", 0, 0),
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
    )


_TOCHNOG_TO_MSH: dict[str, tuple[int, int]] = {
    "-bar2": (1, 2), "-bar3": (8, 3),
    "-tria3": (2, 3), "-tria6": (9, 6),
    "-quad4": (3, 4), "-quad9": (10, 9),
    "-tet4": (4, 4), "-tet10": (11, 10),
    "-hex8": (5, 8), "-hex27": (12, 27),
}


def _parse_tochnog(data: bytes) -> ParsedMesh | None:
    """Parse Tochnog mesh exports (`node <id> x y z`, `element <id> -<type> n1 ...`)."""
    lines = data.decode("utf-8", "replace").splitlines()
    nodes: dict[int, tuple[float, float, float]] = {}
    raw_elems: list[tuple[int, int, int, list[int], tuple[int, ...], tuple[int, ...]]] = []
    errors: list[str] = []
    try:
        for raw_ln in lines:
            s = raw_ln.strip()
            if not s or s.startswith("("):
                continue
            toks = s.split()
            if toks[0] == "node" and len(toks) >= 4:
                nid = int(toks[1])
                x, y = float(toks[2]), float(toks[3])
                z = float(toks[4]) if len(toks) >= 5 else 0.0
                if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
                    errors.append(f"non-finite tochnog node {nid}")
                    continue
                nodes[nid] = (x, y, z)
            elif toks[0] == "element" and len(toks) >= 5:
                spec = _TOCHNOG_TO_MSH.get(toks[2].lower())
                if spec is None:
                    errors.append(f"unsupported tochnog element {toks[2]}")
                    continue
                mtype, arity = spec
                ns = [int(v) for v in toks[3 : 3 + arity]]
                if len(ns) != arity:
                    errors.append(f"truncated tochnog element {toks[1]}")
                    continue
                raw_elems.append((_MSH_DIM[mtype], 0, mtype, ns, (), ()))
    except (ValueError, IndexError) as e:
        return ParsedMesh(fmt_key=("tochnog", "1", 0, 0), valid=False, errors=[f"tochnog parse error: {e}"])
    if not nodes or not raw_elems:
        return None
    return _finalize_mesh(
        fmt_key=("tochnog", "1", 0, 0),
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
    )


_RADIOSS_TO_MSH: dict[str, tuple[int, int]] = {
    "/TRUSS": (1, 2), "/BEAM": (1, 2),
    "/SH3N": (2, 3), "/SH3N6": (9, 6),
    "/SHELL": (3, 4), "/SH4N": (3, 4), "/QUAD": (3, 4),
    "/TETRA4": (4, 4), "/TETRA10": (11, 10),
    "/BRICK": (5, 8), "/BRIC20": (17, 20),
    "/PENTA6": (6, 6), "/PYRA5": (7, 5),
}


def _parse_radioss(data: bytes) -> ParsedMesh | None:
    """Parse Altair Radioss starter decks (`/NODE`, `/SH3N`, `/SHELL`, `/TETRA4`, `/BRICK`, ...)."""
    lines = data.decode("utf-8", "replace").splitlines()
    nodes: dict[int, tuple[float, float, float]] = {}
    raw_elems: list[tuple[int, int, int, list[int], tuple[int, ...], tuple[int, ...]]] = []
    errors: list[str] = []
    sec = ""
    sec_pid = 0
    pending: list[int] = []
    pending_need = 0
    pending_mtype = 0
    try:
        for raw_ln in lines:
            s = raw_ln.strip()
            if not s or s.startswith("#"):
                continue
            if s.startswith("/"):
                pending = []
                pending_need = 0
                parts = s.upper().split("/")
                sec = "/" + parts[1] if len(parts) > 1 else s.upper()
                sec_pid = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
                if sec == "/END":
                    break
                continue
            if sec == "/NODE":
                toks = s.split()
                if len(toks) < 4:
                    continue
                nid = int(toks[0])
                x, y, z = float(toks[1]), float(toks[2]), float(toks[3])
                if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
                    errors.append(f"non-finite Radioss node {nid}")
                    continue
                nodes[nid] = (x, y, z)
            elif sec in _RADIOSS_TO_MSH:
                mtype, arity = _RADIOSS_TO_MSH[sec]
                vals = [int(v) for v in s.split()]
                if pending_need > 0:
                    pending.extend(vals)
                    if len(pending) >= pending_need:
                        ptags = (sec_pid,) if sec_pid > 0 else ()
                        raw_elems.append((_MSH_DIM[pending_mtype], 0, pending_mtype, pending[:pending_need], ptags, ()))
                        pending = []
                        pending_need = 0
                else:
                    if len(vals) < 2:
                        continue
                    ns = vals[1:]
                    if len(ns) >= arity:
                        ptags = (sec_pid,) if sec_pid > 0 else ()
                        raw_elems.append((_MSH_DIM[mtype], 0, mtype, ns[:arity], ptags, ()))
                    else:
                        pending = ns
                        pending_need = arity
                        pending_mtype = mtype
    except (ValueError, IndexError) as e:
        return ParsedMesh(fmt_key=("rad", "1", 0, 0), valid=False, errors=[f"rad parse error: {e}"])
    if not nodes or not raw_elems:
        return None
    return _finalize_mesh(
        fmt_key=("rad", "1", 0, 0),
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
    )


_NEU_TO_MSH: dict[tuple[int, int], int] = {
    (1, 2): 1, (1, 3): 8,
    (2, 4): 3, (2, 8): 16, (2, 9): 10,
    (3, 3): 2, (3, 6): 9,
    (4, 8): 5, (4, 20): 17, (4, 27): 12,
    (5, 6): 6, (5, 15): 18,
    (6, 4): 4, (6, 10): 11,
    (7, 5): 7, (7, 13): 19,
}


def _parse_neu(data: bytes) -> ParsedMesh | None:
    """Parse Gambit Neutral (`.neu`) meshes (`NODAL COORDINATES` + `ELEMENTS/CELLS`)."""
    lines = data.decode("utf-8", "replace").splitlines()
    nodes: dict[int, tuple[float, float, float]] = {}
    raw_elems: list[tuple[int, int, int, list[int], tuple[int, ...], tuple[int, ...]]] = []
    errors: list[str] = []
    n = len(lines)
    i = 0
    try:
        while i < n:
            hdr = lines[i].strip().upper()
            if hdr.startswith("NODAL COORDINATES"):
                i += 1
                while i < n and not lines[i].strip().upper().startswith("ENDOFSECTION"):
                    toks = lines[i].split()
                    if len(toks) >= 3:
                        nid = int(toks[0])
                        x, y = float(toks[1]), float(toks[2])
                        z = float(toks[3]) if len(toks) >= 4 else 0.0
                        if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
                            errors.append(f"non-finite NEU node {nid}")
                        else:
                            nodes[nid] = (x, y, z)
                    i += 1
            elif hdr.startswith("ELEMENTS/CELLS"):
                i += 1
                while i < n and not lines[i].strip().upper().startswith("ENDOFSECTION"):
                    toks = lines[i].split()
                    if len(toks) < 4:
                        i += 1
                        continue
                    etype, ndp = int(toks[1]), int(toks[2])
                    ns = [int(v) for v in toks[3:]]
                    i += 1
                    while len(ns) < ndp and i < n and not lines[i].strip().upper().startswith("ENDOFSECTION"):
                        ns.extend(int(v) for v in lines[i].split())
                        i += 1
                    mtype = _NEU_TO_MSH.get((etype, ndp))
                    if mtype is None or len(ns) < ndp:
                        errors.append(f"unsupported/truncated NEU element ({etype}, {ndp})")
                        continue
                    raw_elems.append((_MSH_DIM[mtype], 0, mtype, ns[:ndp], (), ()))
            else:
                i += 1
    except (ValueError, IndexError) as e:
        return ParsedMesh(fmt_key=("neu", "1", 0, 0), valid=False, errors=[f"neu parse error: {e}"])
    if not nodes or not raw_elems:
        return None
    return _finalize_mesh(
        fmt_key=("neu", "1", 0, 0),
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
    )


def _parse_celum(path: Path) -> ParsedMesh | None:
    """Parse Gmsh paired CELUM files (`<base>_f` triangles + `<base>_s` vertices)."""
    nm = path.name
    if nm.endswith(".celum_f"):
        f_path, s_path = path, path.with_name(nm[:-2] + "_s")
    elif nm.endswith(".celum_s"):
        s_path, f_path = path, path.with_name(nm[:-2] + "_f")
    elif nm.endswith(".celum"):
        f_path, s_path = path.with_name(nm + "_f"), path.with_name(nm + "_s")
    else:
        return None
    if f_path.is_symlink() or s_path.is_symlink() or not (f_path.is_file() and s_path.is_file()):
        return None
    nodes: dict[int, tuple[float, float, float]] = {}
    raw_elems: list[tuple[int, int, int, list[int], tuple[int, ...], tuple[int, ...]]] = []
    errors: list[str] = []
    try:
        slines = [ln.strip() for ln in s_path.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
        flines = [ln.strip() for ln in f_path.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
        if not slines or not flines:
            return None
        nums = int(slines[0])
        numf = int(flines[0])
        if len(slines) < 1 + nums or len(flines) < 1 + numf:
            return ParsedMesh(fmt_key=("celum", "1", 0, 0), valid=False, errors=["truncated CELUM files"])
        for ln in slines[1 : 1 + nums]:
            toks = ln.split()
            if len(toks) < 4:
                errors.append("short CELUM vertex line")
                continue
            vid = int(toks[0])
            x, y, z = float(toks[1]), float(toks[2]), float(toks[3])
            if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
                errors.append(f"non-finite CELUM vertex {vid}")
                continue
            nodes[vid] = (x, y, z)
        for ln in flines[1 : 1 + numf]:
            toks = ln.split()
            if len(toks) < 5:
                errors.append("short CELUM face line")
                continue
            deg = int(toks[1])
            if deg != 3 or len(toks) < 2 + deg:
                errors.append(f"invalid CELUM face degree {deg}")
                continue
            ns = [int(toks[2]), int(toks[3]), int(toks[4])]
            raw_elems.append((2, 0, 2, ns, (), ()))
    except (ValueError, IndexError, OSError) as e:
        return ParsedMesh(fmt_key=("celum", "1", 0, 0), valid=False, errors=[f"celum parse error: {e}"])
    if not nodes or not raw_elems:
        return None
    return _finalize_mesh(
        fmt_key=("celum", "1", 0, 0),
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
    )


def _check_gmsh_convert_magic(ext: str, data: bytes) -> str | None:
    """Validate format container signature before invoking sandboxed gold Gmsh conversion
    so a candidate cannot smuggle raw MSH bytes under another format extension."""
    if not data:
        return None
    if ext == ".med":
        return "hdf5" if data.startswith(_HDF5_MAGIC) else None
    if ext == ".cgns":
        if data.startswith(_HDF5_MAGIC):
            return "hdf5"
        if data.startswith(_ADF_MAGIC):
            return "adf"
        return None
    head = data.lstrip()[:32]
    if head.startswith((b"$MeshFormat", b"$NOD")):
        return None
    return "gmsh"


_STAGED_GMSH_CACHE: dict[str, tuple[str, str]] = {}


def _staged_inspect_gmsh_bin(gmsh_bin: str) -> str | None:
    """When running as root, stage `gmsh_bin` into a private `0750 root:_INSPECT_UID` directory
    so `_INSPECT_UID` (10002) can execute it even when `/opt/gold` is `0700 root:root`, while
    keeping both `/opt/gold` and the staged copy completely inaccessible to uid 10001."""
    if os.geteuid() != 0:
        return gmsh_bin
    cached = _STAGED_GMSH_CACHE.get(gmsh_bin)
    if cached is not None and os.path.isfile(cached[1]):
        return cached[1]
    stage_dir = tempfile.mkdtemp(prefix="meq-gmsh-bin-")
    staged = os.path.join(stage_dir, "gmsh")
    try:
        shutil.copyfile(gmsh_bin, staged)
        os.lchown(stage_dir, 0, _INSPECT_UID)
        os.chmod(stage_dir, 0o750)
        os.lchown(staged, 0, _INSPECT_UID)
        os.chmod(staged, 0o550)
    except OSError:
        shutil.rmtree(stage_dir, ignore_errors=True)
        return None
    _STAGED_GMSH_CACHE[gmsh_bin] = (stage_dir, staged)
    atexit.register(shutil.rmtree, stage_dir, True)
    return staged


def _convert_via_gmsh(path: Path, ext: str, data: bytes) -> ParsedMesh | None:
    """Sandboxed conversion of Gmsh-readable formats (`.med`, `.cgns`, `.p3d`, `.diff`, `.ir3`,
    `.mail`, `.dat`, etc.) to MSH 4.1 via gold Gmsh, then parsed by `_parse_msh`."""
    magic_tag = _check_gmsh_convert_magic(ext, data)
    if magic_tag is None:
        return None
    gmsh_bin = os.environ.get("GMSH_GOLD_BIN") or "/opt/gold/bin/gmsh"
    if not (os.path.isfile(gmsh_bin) and os.access(gmsh_bin, os.X_OK)):
        return None
    exec_bin = _staged_inspect_gmsh_bin(gmsh_bin)
    if exec_bin is None:
        return None
    td = tempfile.mkdtemp(prefix="meq-gmsh-")
    try:
        is_root = os.geteuid() == 0
        in_name = f"in{ext}"
        in_dst = Path(td) / in_name
        shutil.copyfile(path, in_dst)
        if is_root:
            os.lchown(td, _INSPECT_UID, _INSPECT_UID)
            os.lchown(in_dst, _INSPECT_UID, _INSPECT_UID)
            os.chmod(td, 0o700)
        argv = [exec_bin, in_name, "-0", "-nopopup", "-string", "Mesh.SaveAll=1;", "-format", "msh41", "-o", "out.msh"]
        if os.path.isfile("/usr/bin/prlimit") and os.access("/usr/bin/prlimit", os.X_OK):
            argv = ["/usr/bin/prlimit", f"--fsize={_GMSH_CONVERT_MAX_BYTES}", "--core=0", "--", *argv]
        who = dict(user=_INSPECT_UID, group=_INSPECT_UID, extra_groups=[]) if is_root else {}
        path_env = "/usr/bin:/bin" if is_root else os.environ.get("PATH", "/usr/bin:/bin")
        env = {"PATH": path_env, "LC_ALL": "C", "HOME": td, "TMPDIR": td, "OMP_NUM_THREADS": "1"}
        r = subprocess.run(
            argv, cwd=td, capture_output=True, timeout=_GMSH_CONVERT_TIMEOUT, env=env, **who,
        )
        out_p = Path(td) / "out.msh"
        if r.returncode != 0 or out_p.is_symlink() or not out_p.is_file():
            return None
        if out_p.stat().st_size > _GMSH_CONVERT_MAX_BYTES:
            return None
        pm = _parse_msh(out_p.read_bytes())
        if pm is None:
            return None
        # Clear MSH-synthetic $Entities/parametric fields that .cgns/.med/etc. do not preserve
        # across ASLR-varying zone ordering during Gmsh conversion.
        pm.has_entities = False
        pm.entity_counts = None
        pm.entity_points = {}
        pm.entity_bounds = {}
        pm.entity_bnd_tags = {}
        pm.elem_ent_stats = {}
        pm.has_parametric = False
        pm.parametric_entities = set()
        pm.parametric_dims = set()
        pm.entity_node_blocks = set()
        pm.param_entity_stats = {}
        pm.param_entity_samples = {}
        pm.fmt_key = (ext.lstrip("."), magic_tag, 0, 0)
        return pm
    except (subprocess.SubprocessError, OSError, ValueError):
        return None
    finally:
        shutil.rmtree(td, ignore_errors=True)


def parse_mesh(name: str, path: Path, *, split_partition_pid: int | None = None) -> ParsedMesh | None:
    ext = _infer_mesh_ext(name, path=path)
    if ext not in MESH_EQUIV_EXTS:
        return None
    if ext in (".celum", ".celum_f", ".celum_s"):
        return _parse_celum(path)
    data = path.read_bytes()
    if ext == ".msh":
        pm = _parse_msh(data, split_partition_pid=split_partition_pid)
        if pm is not None:
            return pm
        return _convert_via_gmsh(path, ext, data)
    if ext == ".inp":
        return _parse_inp(data)
    if ext == ".unv":
        pm = _parse_unv(data)
        return pm if pm is not None else _convert_via_gmsh(path, ext, data)
    if ext == ".vtk":
        return _parse_vtk(data)
    if ext == ".stl":
        return _parse_stl(data)
    if ext == ".bdf":
        return _parse_bdf(data)
    if ext == ".off":
        return _parse_off(data)
    if ext == ".su2":
        pm = _parse_su2(data)
        return pm if pm is not None else _convert_via_gmsh(path, ext, data)
    if ext == ".mesh":
        return _parse_medit(data)
    if ext == ".obj":
        return _parse_obj(data)
    if ext == ".ply2":
        pm = _parse_ply2(data)
        return pm if pm is not None else _convert_via_gmsh(path, ext, data)
    if ext == ".wrl":
        pm = _parse_wrl(data)
        return pm if pm is not None else _convert_via_gmsh(path, ext, data)
    if ext == ".x3d":
        pm = _parse_x3d(data)
        return pm if pm is not None else _convert_via_gmsh(path, ext, data)
    if ext == ".key":
        return _parse_key(data)
    if ext == ".vtu":
        pm = _parse_vtu(data)
        return pm if pm is not None else _convert_via_gmsh(path, ext, data)
    if ext == ".pvtu":
        return _parse_pvtu(path, data)
    if ext in (".m", ".matlab"):
        return _parse_matlab(data)
    if ext == ".tochnog":
        return _parse_tochnog(data)
    if ext == ".rad":
        return _parse_radioss(data)
    if ext == ".neu":
        pm = _parse_neu(data)
        return pm if pm is not None else _convert_via_gmsh(path, ext, data)
    if ext in _GMSH_CONVERT_EXTS:
        return _convert_via_gmsh(path, ext, data)
    return None


def _bbox_close(ba: list[float], bb: list[float], tol: float) -> bool:
    return all(math.isfinite(x) and math.isfinite(y) and abs(x - y) <= tol for x, y in zip(ba, bb))


def _measure_close(ma: float, mb: float, rel: float = 0.02, abs_tol: float = 1e-9) -> bool:
    return math.isfinite(ma) and math.isfinite(mb) and abs(ma - mb) <= max(abs_tol, rel * max(abs(ma), abs(mb)))


def _count_close(na: int, nb: int) -> bool:
    if na <= 12:
        return max(1, na // 3) <= nb <= max(24, 3 * na)
    return 0.35 * na <= nb <= 3.0 * na


def _periodic_pair_count_close(pdim: int, ga: int, cb: int) -> bool:
    if ga == 0:
        return cb == 0
    if pdim == 0:
        return cb == ga
    if ga == 1:
        return cb == 1
    return max(2, math.ceil(0.35 * ga)) <= cb <= max(24, 3 * ga)


def _spatial_density_equivalent(
    bbox: list[float],
    diag: float,
    g_cents: list[tuple[float, float, float]],
    c_cents: list[tuple[float, float, float]],
) -> bool:
    """Compare spatial distribution of top-dimensional element centroids across the domain
    bounding box. Calibrated on independent Gmsh 4.15.2 algorithms (del2d/front2d/
    del3d/hxt) to pass genuine remeshes while decisively rejecting misplaced refinement zones."""
    axes = [d for d in range(3) if bbox[d + 3] - bbox[d] > 1e-6 * diag]
    if not axes:
        return True

    def _hist(cents: list[tuple[float, float, float]], k_bins: int) -> dict[tuple[int, ...], float]:
        counts: dict[tuple[int, ...], int] = {}
        inv_n = 1.0 / len(cents)
        spans = [bbox[d + 3] - bbox[d] for d in axes]
        mins = [bbox[d] for d in axes]
        for pt in cents:
            cell = tuple(
                min(k_bins - 1, max(0, int(((pt[d] - mins[i]) / spans[i]) * k_bins)))
                for i, d in enumerate(axes)
            )
            counts[cell] = counts.get(cell, 0) + 1
        return {cell: cnt * inv_n for cell, cnt in counts.items()}

    # 1. Global element-centroid center-of-mass shift (normalized by domain diagonal)
    ng, nc = len(g_cents), len(c_cents)
    g_mean = (
        sum(p[0] for p in g_cents) / ng,
        sum(p[1] for p in g_cents) / ng,
        sum(p[2] for p in g_cents) / ng,
    )
    c_mean = (
        sum(p[0] for p in c_cents) / nc,
        sum(p[1] for p in c_cents) / nc,
        sum(p[2] for p in c_cents) / nc,
    )
    if math.dist(g_mean, c_mean) > 0.12 * diag:
        return False

    # 2. Coarse 2x2(x2) quadrant/octant distribution (total variation & max regional shift)
    h2g, h2c = _hist(g_cents, 2), _hist(c_cents, 2)
    keys2 = set(h2g) | set(h2c)
    tv2 = 0.5 * sum(abs(h2g.get(k, 0.0) - h2c.get(k, 0.0)) for k in keys2)
    max2 = max(abs(h2g.get(k, 0.0) - h2c.get(k, 0.0)) for k in keys2)
    if tv2 > 0.22 or max2 > 0.20:
        return False

    # 3. Finer 4x4(x4) spatial grid total variation + bidirectional peak-cell 1-ring support
    h4g, h4c = _hist(g_cents, 4), _hist(c_cents, 4)
    keys4 = set(h4g) | set(h4c)
    tv4 = 0.5 * sum(abs(h4g.get(k, 0.0) - h4c.get(k, 0.0)) for k in keys4)
    if tv4 > 0.30:
        return False

    def _ring_mass(hist: dict[tuple[int, ...], float], cell: tuple[int, ...]) -> float:
        total = 0.0
        for other, val in hist.items():
            if all(abs(other[i] - cell[i]) <= 1 for i in range(len(cell))):
                total += val
        return total

    for cell, p_g in h4g.items():
        if p_g >= 0.10 and _ring_mass(h4c, cell) < 0.25 * p_g:
            return False
    for cell, p_c in h4c.items():
        if p_c >= 0.10 and _ring_mass(h4g, cell) < 0.25 * p_c:
            return False
    return True


def _points_near_geom(
    pts: list[tuple[float, float, float]],
    kind: str,
    geom: object,
    tol: float,
) -> bool:
    if not pts:
        return True
    if kind == "seg":
        return all(_point_near_seg_bvh(geom, p, tol) for p in pts)  # type: ignore[arg-type]
    if kind == "tri":
        return all(_point_near_tri_bvh(geom, p, tol) for p in pts)  # type: ignore[arg-type]
    if kind == "pts":
        ref_pts: list[tuple[float, float, float]] = geom  # type: ignore[assignment]
        if not ref_pts:
            return False
        return all(any(math.dist(p, rp) <= tol for rp in ref_pts) for p in pts)
    return True


def mesh_equivalent(
    name: str,
    gold_path: Path,
    cand_path: Path,
    *,
    gold_split_pid: int | None = None,
    cand_split_pid: int | None = None,
) -> bool:
    """Return True iff `cand_path` is a valid, geometrically, topologically, physically,
    periodically, and partition-wise equivalent mesh to `gold_path`."""
    g = parse_mesh(name, gold_path, split_partition_pid=gold_split_pid)
    c = parse_mesh(name, cand_path, split_partition_pid=cand_split_pid)
    if g is None or c is None or not g.valid or not c.valid:
        return False

    # 0. Disable fallback whenever non-mesh result/data sections are present (e.g. $NodeData, $InterpolationScheme)
    if g.unsupported_data_sections or c.unsupported_data_sections:
        return False

    # 1. Exact format, version, binary/ASCII, data_size, and per-entity parametric-coordinate parity
    if g.fmt_key != c.fmt_key or g.has_parametric != c.has_parametric:
        return False
    # Enforce explicit FirstNodeTag / FirstElementTag exact start values when configured by the test case
    if Path(name).name == "v_ren_first_tags.msh":
        if (
            g.min_node_tag is not None
            and (c.min_node_tag is None or c.min_node_tag != g.min_node_tag)
        ) or (
            g.min_elem_tag is not None
            and (c.min_elem_tag is None or c.min_elem_tag != g.min_elem_tag)
        ):
            return False
    if g.has_parametric:
        if g.parametric_dims != c.parametric_dims:
            return False
        if bool(g.parametric_entities) != bool(c.parametric_entities):
            return False
        if g.has_entities and g.n_partitions == 0:
            shared_blocks = g.entity_node_blocks & c.entity_node_blocks
            for blk in shared_blocks:
                if blk[0] in (1, 2, 3) and ((blk in g.parametric_entities) != (blk in c.parametric_entities)):
                    return False
        # Parametric value non-degeneracy, range, AND paired (XYZ, UV) consistency per entity
        if g.n_partitions == 0:
            p_diag = max(1e-9, math.dist((g.bbox[0], g.bbox[1], g.bbox[2]), (g.bbox[3], g.bbox[4], g.bbox[5])))
            xyz_coinc_tol = max(1e-5, 1e-4 * p_diag)
            for pkey in set(g.param_entity_stats) & set(c.param_entity_stats):
                pdim = pkey[0]
                _gn, gmin, gmax, _guxyz, guuv, gdet = g.param_entity_stats[pkey]
                cn, cmin, cmax, cuxyz, cuuv, cdet = c.param_entity_stats[pkey]
                if guuv >= 2 and cuxyz >= 2 and cuuv < max(2, int(0.3 * min(cuxyz, cn))):
                    return False
                spans: list[float] = []
                for j in range(pdim):
                    gs = gmax[j] - gmin[j]
                    cs = cmax[j] - cmin[j]
                    spans.append(max(1e-6, gs))
                    if gs > 1e-6:
                        if cs <= 1e-6 or cs < 0.1 * gs:
                            return False
                        pad = max(1e-3, 0.25 * max(gs, abs(gmin[j]), abs(gmax[j])))
                        if cmin[j] < gmin[j] - pad or cmax[j] > gmax[j] + pad:
                            return False
                if pdim == 2 and gdet > 1e-12 and cuxyz >= 3 and cdet <= 1e-12 * max(1.0, gdet):
                    return False
                # Paired (XYZ -> UV) correspondence check (rejects permuted/reversed UV assignments)
                g_recs = g.param_entity_samples.get(pkey)
                c_recs = c.param_entity_samples.get(pkey)
                if g_recs and c_recs and any((gmax[j] - gmin[j]) > 1e-6 for j in range(pdim)):
                    def _uv_norm_dist(u_a: tuple[float, ...], u_b: tuple[float, ...]) -> float:
                        worst = 0.0
                        for j in range(pdim):
                            sp = spans[j]
                            if (gmax[j] - gmin[j]) <= 1e-6:
                                continue
                            raw_d = abs(u_a[j] - u_b[j])
                            # Allow periodic seam wrap when both endpoints lie at opposite ends of [gmin, gmax]
                            seam_d = min(
                                abs(u_a[j] - gmin[j]) + abs(u_b[j] - gmax[j]),
                                abs(u_a[j] - gmax[j]) + abs(u_b[j] - gmin[j]),
                            )
                            d_j = min(raw_d, seam_d) / sp
                            if d_j > worst:
                                worst = d_j
                        return worst

                    cell_p = max(1e-5, xyz_coinc_tol * 4.0)
                    ggrid: dict[tuple[int, int, int], list[tuple[tuple[float, float, float], tuple[float, ...]]]] = {}
                    for gxyz, guv in g_recs:
                        gk = (
                            int(math.floor(gxyz[0] / cell_p)),
                            int(math.floor(gxyz[1] / cell_p)),
                            int(math.floor(gxyz[2] / cell_p)),
                        )
                        ggrid.setdefault(gk, []).append((gxyz, guv))

                    coinc_total = 0
                    coinc_match = 0
                    for cxyz, cuv in c_recs:
                        gx = int(math.floor(cxyz[0] / cell_p))
                        gy = int(math.floor(cxyz[1] / cell_p))
                        gz = int(math.floor(cxyz[2] / cell_p))
                        near_guvs: list[tuple[float, ...]] = []
                        for dx in (-1, 0, 1):
                            for dy in (-1, 0, 1):
                                for dz in (-1, 0, 1):
                                    for gxyz, guv in ggrid.get((gx + dx, gy + dy, gz + dz), ()):
                                        if math.dist(cxyz, gxyz) <= xyz_coinc_tol:
                                            near_guvs.append(guv)
                        if near_guvs:
                            coinc_total += 1
                            if min(_uv_norm_dist(cuv, guv) for guv in near_guvs) <= 0.05:
                                coinc_match += 1
                    if coinc_total >= 3 and (coinc_match / coinc_total) < 0.90:
                        return False
                    if coinc_total < 3 and len(g_recs) >= 3 and len(c_recs) >= 3:
                        # Independent node locations (e.g. del2d vs front2d): check local nearest-XYZ UV consistency
                        gxs = [pt[0] for pt, _ in g_recs]
                        gys = [pt[1] for pt, _ in g_recs]
                        gzs = [pt[2] for pt, _ in g_recs]
                        ent_diag = max(1e-9, math.dist((min(gxs), min(gys), min(gzs)), (max(gxs), max(gys), max(gzs))))
                        c_sub = _sample_stride(c_recs, 200)
                        g_sub = _sample_stride(g_recs, 400)
                        nn_errs: list[float] = []
                        for cxyz, cuv in c_sub:
                            best_d = math.inf
                            best_uv = g_sub[0][1]
                            for gxyz, guv in g_sub:
                                d = math.dist(cxyz, gxyz)
                                if d < best_d:
                                    best_d = d
                                    best_uv = guv
                            if best_d <= 0.25 * ent_diag:
                                nn_errs.append(_uv_norm_dist(cuv, best_uv))
                        if len(nn_errs) >= 3:
                            nn_errs.sort()
                            med_err = nn_errs[len(nn_errs) // 2]
                            p90_err = nn_errs[int(0.9 * (len(nn_errs) - 1))]
                            if med_err > 0.22 or p90_err > 0.45:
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

    # 4. Geometry: bounding box, total measure at max_dim, 2D topology/boundary loops, connected components
    diag = max(1e-9, math.dist((g.bbox[0], g.bbox[1], g.bbox[2]), (g.bbox[3], g.bbox[4], g.bbox[5])))
    if not _bbox_close(g.bbox, c.bbox, max(1e-4, 1e-3 * diag)):
        return False
    if not _measure_close(g.dim_measures.get(g.max_dim, 0.0), c.dim_measures.get(c.max_dim, 0.0), rel=0.02):
        return False
    if g.max_dim == 2:
        if g.is_planar_2d != c.is_planar_2d:
            return False
        if g.bnd_loops_2d != c.bnd_loops_2d:
            return False
        if g.bnd_perimeter_2d > 0.0 and not _measure_close(g.bnd_perimeter_2d, c.bnd_perimeter_2d, rel=0.02):
            return False
    if g.max_dim == 3 and 2 in g.dim_measures:
        if not _measure_close(g.dim_measures[2], c.dim_measures.get(2, 0.0), rel=0.03):
            return False
    if g.top_components != c.top_components:
        return False

    # 4.0 Consistent directed shared-edge surface orientation within each 2D surface entity
    if c.surf_orient_inconsistent_edges > g.surf_orient_inconsistent_edges:
        return False

    # 4a. Explicit 1D lower-dimensional curve geometry & surface-edge incidence parity
    if 1 in g.present_dims:
        g_len1 = g.dim_measures.get(1, 0.0)
        c_len1 = c.dim_measures.get(1, 0.0)
        if g_len1 > 0.0 and not _measure_close(g_len1, c_len1, rel=0.04):
            return False
        if g.line_bbox_1d is not None:
            if c.line_bbox_1d is None or not _bbox_close(g.line_bbox_1d, c.line_bbox_1d, max(1e-4, 1e-2 * diag)):
                return False
        curve_tol = max(1e-4, 0.04 * diag)
        if g.line_seg_bvh_1d is not None or c.line_seg_bvh_1d is not None:
            if g.line_seg_bvh_1d is None or c.line_seg_bvh_1d is None:
                return False
            if not _points_near_geom(g.line_seg_samples_1d, "seg", c.line_seg_bvh_1d, curve_tol):
                return False
            if not _points_near_geom(c.line_seg_samples_1d, "seg", g.line_seg_bvh_1d, curve_tol):
                return False
        if 2 in g.present_dims and g.n_partitions == 0:
            for g_cat, c_cat in (
                (g.line_ext_len_1d, c.line_ext_len_1d),
                (g.line_int_len_1d, c.line_int_len_1d),
                (g.line_free_len_1d, c.line_free_len_1d),
            ):
                if g_cat <= 1e-12 * diag:
                    if c_cat > 1e-4 * max(1.0, g_len1):
                        return False
                elif not _measure_close(g_cat, c_cat, rel=0.04):
                    return False

    # 4b. Bidirectional spatial domain & boundary checks (Hausdorff / point-to-boundary distance)
    spatial_tol = max(1e-4, (0.025 if g.is_planar_2d else 0.04) * diag)
    if g.max_dim == 2:
        if g.bnd_seg_bvh_2d is not None or c.bnd_seg_bvh_2d is not None:
            if g.bnd_seg_bvh_2d is None or c.bnd_seg_bvh_2d is None:
                return False
            if not _points_near_geom(g.bnd_seg_samples_2d, "seg", c.bnd_seg_bvh_2d, spatial_tol):
                return False
            if not _points_near_geom(c.bnd_seg_samples_2d, "seg", g.bnd_seg_bvh_2d, spatial_tol):
                return False
        if g.tri_bvh_2d is not None and c.tri_bvh_2d is not None:
            if not _points_near_geom(g.sample_pts_2d, "tri", c.tri_bvh_2d, spatial_tol):
                return False
            if not _points_near_geom(c.sample_pts_2d, "tri", g.tri_bvh_2d, spatial_tol):
                return False
            # STL surface orientation check against gold: signed volume sign for closed
            # shells plus bidirectional matched-centroid normal orientation (rejects all-flipped STLs).
            if g.fmt_key[0] == "stl":
                if g.bnd_loops_2d == 0 and abs(g.stl_signed_vol) > 1e-12 * (diag ** 3):
                    if g.stl_signed_vol * c.stl_signed_vol <= 0.0:
                        return False
                    if not _measure_close(abs(g.stl_signed_vol), abs(c.stl_signed_vol), rel=0.03):
                        return False
                for cpt, cnrm in c.stl_centroid_normals:
                    gnrm = _nearest_tri_normal_in_bvh(g.tri_bvh_2d, cpt, spatial_tol)
                    if gnrm is None or (cnrm[0] * gnrm[0] + cnrm[1] * gnrm[1] + cnrm[2] * gnrm[2]) <= 0.5:
                        return False
                for gpt, gnrm in g.stl_centroid_normals:
                    cnrm = _nearest_tri_normal_in_bvh(c.tri_bvh_2d, gpt, spatial_tol)
                    if cnrm is None or (gnrm[0] * cnrm[0] + gnrm[1] * cnrm[1] + gnrm[2] * cnrm[2]) <= 0.5:
                        return False
    elif g.max_dim == 3:
        if g.outer_tri_bvh_3d is not None and c.outer_tri_bvh_3d is not None:
            if not _points_near_geom(g.outer_sample_pts_3d, "tri", c.outer_tri_bvh_3d, spatial_tol):
                return False
            if not _points_near_geom(c.outer_sample_pts_3d, "tri", g.outer_tri_bvh_3d, spatial_tol):
                return False

    # 5. CAD topology & deterministic entity geometry ($Entities metadata + per-entity support)
    if g.has_entities and g.n_partitions == 0:
        if not c.has_entities or g.entity_counts != c.entity_counts:
            return False
        if set(g.entity_points) != set(c.entity_points):
            return False
        pt_tol = max(1e-4, 1e-3 * diag)
        for ptag, gpt in g.entity_points.items():
            if math.dist(gpt, c.entity_points[ptag]) > pt_tol:
                return False
        if set(g.entity_bounds) != set(c.entity_bounds):
            return False
        eb_tol = max(1e-4, 1e-2 * diag)
        for ekey, gbb in g.entity_bounds.items():
            if not _bbox_close(list(gbb), list(c.entity_bounds[ekey]), eb_tol):
                return False
        if g.entity_bnd_tags != c.entity_bnd_tags:
            return False

    # Per-elementary-entity actual element geometry comparison for non-partitioned MSH
    # (independent of whether a separate $Entities section exists — catches swapped curves in MSH 2.2)
    if g.fmt_key[0] == "msh" and g.n_partitions == 0 and (g.elem_ent_stats or c.elem_ent_stats):
        if set(g.elem_ent_stats) != set(c.elem_ent_stats):
            return False
        ent_bb_tol = max(1e-4, 2.5e-2 * diag)
        ent_cent_tol = max(1e-4, 8e-2 * diag)
        for ekey, (_gcnt, gmeas, gbb, gcent) in g.elem_ent_stats.items():
            _ccnt, cmeas, cbb, ccent = c.elem_ent_stats[ekey]
            if not _bbox_close(gbb, cbb, ent_bb_tol):
                return False
            if ekey[0] >= 1 and gmeas > 0.0 and not _measure_close(gmeas, cmeas, rel=0.04):
                return False
            if math.dist(gcent, ccent) > ent_cent_tol:
                return False

    # 6. Physical groups (MSH $PhysicalNames, VTK CellEntityIds, INP *ELSET / *NSET)
    if g.physical_names != c.physical_names:
        return False
    if g.vtk_cell_scalars != c.vtk_cell_scalars:
        return False
    g_active_phys = {k for k, v in g.physical_stats.items() if v[0] > 0}
    c_active_phys = {k for k, v in c.physical_stats.items() if v[0] > 0}
    if g_active_phys != c_active_phys:
        return False
    phys_tol = max(1e-4, 0.04 * diag)
    for pk in g_active_phys:
        _gcnt, gmeas, gbb = g.physical_stats[pk]
        _ccnt, cmeas, cbb = c.physical_stats[pk]
        if gbb is not None and (cbb is None or not _bbox_close(gbb, cbb, max(1e-4, 1e-2 * diag))):
            return False
        if pk[0] >= 1 and gmeas > 0.0 and not _measure_close(gmeas, cmeas, rel=0.03):
            return False
        gg = g.phys_geom.get(pk)
        cg = c.phys_geom.get(pk)
        if gg is not None and cg is not None and gg[0] == cg[0]:
            if not _points_near_geom(gg[2], cg[0], cg[1], phys_tol):
                return False
            if not _points_near_geom(cg[2], gg[0], gg[1], phys_tol):
                return False

    if set(g.named_elsets) != set(c.named_elsets):
        return False
    for sname, (gcnt, gmeas, gbb) in g.named_elsets.items():
        ccnt, cmeas, cbb = c.named_elsets[sname]
        if (gcnt > 0) != (ccnt > 0):
            return False
        if gbb is not None and (cbb is None or not _bbox_close(gbb, cbb, max(1e-4, 1e-2 * diag))):
            return False
        if gmeas > 0.0 and not _measure_close(gmeas, cmeas, rel=0.03):
            return False

    if set(g.named_nsets) != set(c.named_nsets):
        return False
    for sname, (gcnt, gbb) in g.named_nsets.items():
        ccnt, cbb = c.named_nsets[sname]
        if (gcnt > 0) != (ccnt > 0):
            return False
        if gbb is not None and (cbb is None or not _bbox_close(gbb, cbb, max(1e-4, 1e-2 * diag))):
            return False

    # 7. Periodic constraints: matching entity links, finite affine transforms, high-order policy, and pair counts
    if set(g.periodic_links) != set(c.periodic_links):
        return False
    for lkey, (g_aff, g_np, g_ho) in g.periodic_links.items():
        c_aff, c_np, c_ho = c.periodic_links[lkey]
        if g_ho != c_ho:
            return False
        if not _periodic_pair_count_close(lkey[0], g_np, c_np):
            return False
        if (g_aff is None) != (c_aff is None):
            return False
        if g_aff is not None and c_aff is not None:
            if (
                len(g_aff) != len(c_aff)
                or not all(math.isfinite(a) and math.isfinite(b) and abs(a - b) <= 1e-5 for a, b in zip(g_aff, c_aff))
            ):
                return False

    # 8. Mesh density, spatial size-field distribution, & quality within tolerance
    if not _count_close(g.top_elem_count, c.top_elem_count):
        return False
    if not _count_close(g.n_nodes, c.n_nodes):
        return False
    if len(g.top_centroids) >= 40 and len(c.top_centroids) >= 40:
        if not _spatial_density_equivalent(g.bbox, diag, g.top_centroids, c.top_centroids):
            return False
    if g.quality_mean is not None:
        if c.quality_mean is None or c.quality_mean < min(0.30, 0.65 * g.quality_mean):
            return False
    if g.quality_min is not None:
        if c.quality_min is None or c.quality_min <= 0.0 or c.quality_min < min(1e-4, 0.05 * g.quality_min):
            return False

    # 9. Partitioning invariants: exact count, ghost presence/counts, balance, and contiguity
    is_split = gold_split_pid is not None and cand_split_pid is not None
    if is_split:
        if g.n_partitions <= 0 or c.n_partitions <= 0:
            return False
        if g.fmt_key[0] == "msh" and g.fmt_key[1].startswith("4") and g.n_partitions != c.n_partitions:
            return False
    elif g.n_partitions != c.n_partitions:
        return False
    if g.has_ghosts != c.has_ghosts:
        return False
    if g.has_ghosts and g.ghost_elem_count > 0:
        if c.ghost_elem_count == 0 or not _count_close(g.ghost_elem_count, c.ghost_elem_count):
            return False
    if g.n_partitions > 0:
        max_bal = max(2.0, 1.5 * (g.part_balance_ratio or 1.0))
        if c.part_balance_ratio is None or c.part_balance_ratio > max_bal:
            return False
        g_max_comp = max(g.part_components.values())
        c_max_comp = max(c.part_components.values())
        g_sum_comp = sum(g.part_components.values())
        c_sum_comp = sum(c.part_components.values())
        if c_max_comp > g_max_comp or c_sum_comp > g_sum_comp:
            return False

    return True


_MESHING_CMD_RX = re.compile(r"(?:^|\s)(?:-[23]\b|-part\b|-refine\b|-barycentric_refine\b|-reclassify\b|-reparam\b)")
_CLI_VALUE_FLAGS = frozenset({
    "-clscale", "-clmin", "-clmax", "-clextend", "-clcurv", "-aniso_max",
    "-smooth", "-smooth_ratio", "-epslc1d", "-swapangle", "-rand", "-tol",
    "-order", "-v", "-nt", "-link", "-numsubedges", "-part", "-algo",
    "-format", "-o", "-log", "-option", "-string", "-setnumber", "-setstring",
    "-reclassify", "-reparam", "-optimize_threshold", "-ho_min", "-ho_max",
    "-ho_nlayers", "-statreport", "-append_statreport", "-edgelmin", "-meshscale",
    "-bgm", "-watch", "-windows", "-tiles", "-bg", "-fontsize", "-deltafontsize",
    "-theme", "-display", "-part_weight",
})
_NON_MESH_CLI_RX = re.compile(r"(?:^|\s)(?:-0\b|-parse_and_exit\b|-convert\b|-combine\b|-check\b|-version\b|-info\b|-help\b)")
_SCRIPT_MESH_GEN_RX = re.compile(
    r"(?:\bmesh\.generate\s*\(\s*[123]\s*\)|\bMesh\s+[123]\s*;|\bmesh\.partition\s*\(|\bmesh\.refine\s*\()",
    re.I,
)
_STEPS_MESH_KEY_RX = re.compile(r'"key"\s*:\s*"[123]"')


def _cmd_has_meshing_flag(cmd: str) -> bool:
    """True when `cmd` invokes 1D/2D/3D mesh generation or partitioning on the CLI.
    Distinguishes standalone `-1` (1D meshing) from negative numeric flag values like `-clmax -1`."""
    if not cmd:
        return False
    if _MESHING_CMD_RX.search(cmd):
        return True
    for step in _CMD_SPLIT_RX.split(cmd):
        toks = step.split()
        for idx, tok in enumerate(toks):
            if tok == "-1" and (idx == 0 or toks[idx - 1] not in _CLI_VALUE_FLAGS):
                return True
    return False
_STRICT_FMESH_PREFIXES = ("tf_", "ren_")
_STRICT_FMESH_EXACT = frozenset({"per3d_transfinite"})
_GEO_BLOCK_COMMENT_RX = re.compile(r"/\*.*?\*/", re.S)
_GEO_LINE_COMMENT_RX = re.compile(r"//[^\n]*")
_TRANSFINITE_STRUCT_RX = re.compile(r"\bTransfinite\s+(?:Surface|Volume)\b", re.I)
_TRANSFINITE_SURF_RX = re.compile(r"\bTransfinite\s+Surface\s*\{([^}]*)\}", re.I)
_TRANSFINITE_VOL_RX = re.compile(r"\bTransfinite\s+Volume\s*\{([^}]*)\}", re.I)
_SURF_DEF_RX = re.compile(
    r"\b(?:Plane\s+Surface|Ruled\s+Surface|Surface|Rectangle|Disk)\s*\([^)]*\)\s*=",
    re.I,
)
_VOL_DEF_RX = re.compile(
    r"\b(?:Volume|Box|Sphere|Cylinder|Cone|Torus|Wedge|Block)\s*\([^)]*\)\s*=",
    re.I,
)
_OCC_3D_SOLID_RX = re.compile(r"\b(?:Box|Sphere|Cylinder|Cone|Torus|Wedge|Block)\s*\([^)]*\)\s*=", re.I)
_EXTRUDE_SURF_RX = re.compile(r"\bExtrude\b[^{]*\{[^}]*\}\s*\{([^}]*Surface\s*\{[^}]*\}[^}]*)\}", re.I | re.S)
_T6_CASE_RX = re.compile(r"(?:^|[_/])t6(?:\.geo|_|$)", re.I)
_MESH_SURF_VOL_LOG_RX = re.compile(rb"Info\s*:\s*Meshing (?:surface|volume) \d+ \(([^)]+)\)")
_STRUCTURED_LOG_ALGOS = frozenset({b"transfinite", b"extruded"})
_RASTER_RENDER_EXTS = frozenset({".png", ".jpg", ".jpeg", ".gif", ".ppm", ".pnm", ".pgm", ".bmp", ".tga", ".yuv"})
_VECTOR_RENDER_EXTS = frozenset({".svg", ".svgz", ".pdf", ".eps", ".ps", ".epsz", ".pgf"})
_CMD_SPLIT_RX = re.compile(r"(?:&&|\|\||;|\n)")
_GEO_TOKEN_RX = re.compile(r"([A-Za-z0-9_./+-]+\.geo)\b")


def _output_step_geo_inputs(c: Path, cmd: str, comp_name: str) -> list[Path] | None:
    """Return the `.geo` input file(s) referenced in the specific command step that generates
    `comp_name`, or None if `comp_name` cannot be attributed to a single step."""
    if not cmd or not comp_name or not c.is_dir():
        return None
    base = Path(comp_name).name
    out_rx = re.compile(rf"(?:-o\s+|['\"\s]){re.escape(base)}(?:['\"\s;]|$)")
    for step in _CMD_SPLIT_RX.split(cmd):
        if out_rx.search(step):
            geos = [c / Path(m.group(1)).name for m in _GEO_TOKEN_RX.finditer(step)]
            existing = [p for p in geos if p.is_file()]
            if existing:
                return existing
            return None
    return None


def _output_step_generates_mesh(cmd: str, comp_name: str) -> bool:
    """True when the specific command step that writes `comp_name` invokes 2D/3D mesh generation
    or partitioning (keeps `out.brep`/`out.stl` written with `-0` strict while allowing
    `back.msh` written by a subsequent `-2`/`-3` remesh step)."""
    if not cmd:
        return False
    base = Path(comp_name).name
    out_rx = re.compile(rf"(?:-o\s+|['\"\s]){re.escape(base)}(?:['\"\s;]|$)")
    for step in _CMD_SPLIT_RX.split(cmd):
        if out_rx.search(step):
            return _cmd_has_meshing_flag(step)
    return False


def _is_partitioning_case(cname: str, cmd: str) -> bool:
    cl = cname.lower()
    return cl.startswith("part") or "_part" in cl or bool(re.search(r"(?:^|\s)-part\b|Partition", cmd))


def _count_transfinite_targets(matches: list[re.Match[str]]) -> tuple[bool, int]:
    """Return `(is_wildcard_or_dynamic, explicit_tag_count)` for a list of Transfinite directives."""
    if not matches:
        return False, 0
    tags: set[str] = set()
    for m in matches:
        body = m.group(1).strip()
        if not body or body in ("*", ":") or ":" in body or "*" in body or "[" in body:
            return True, 0
        for tok in body.split(","):
            t = tok.strip()
            if not t:
                continue
            if not re.fullmatch(r"[-+]?\d+", t):
                return True, 0
            tags.add(t.lstrip("+"))
    return False, len(tags)


_GEO_PHYSICAL_LEVELSET_RX = re.compile(
    r"\b(?:Physical\s+(?:Point|Curve|Line|Surface|Volume)|Levelset\s+\w+)\s*\([^)]*\)\s*=",
    re.I,
)


def _geo_is_strictly_transfinite(text: str) -> bool:
    """True when a `.geo` input specifies a pure structured Transfinite Surface/Volume grid.
    Distinguishes `Transfinite Curve` only (unstructured interior) and mixed cases where some
    surfaces or volumes are transfinite while others are meshed unstructured (e.g. hybrid
    box-pair `rc3d_hybrid_pyramids` / `ho3d_incomplete_mixed` / `hom_pyramid_hom`)."""
    clean = _GEO_LINE_COMMENT_RX.sub("", _GEO_BLOCK_COMMENT_RX.sub("", text))
    if not _TRANSFINITE_STRUCT_RX.search(clean):
        return False

    tf_surfs = list(_TRANSFINITE_SURF_RX.finditer(clean))
    tf_vols = list(_TRANSFINITE_VOL_RX.finditer(clean))
    surf_wild, n_tf_surfs = _count_transfinite_targets(tf_surfs)
    vol_wild, n_tf_vols = _count_transfinite_targets(tf_vols)

    # Strip `Physical Surface/Volume(...) =` and `Levelset Sphere/Cone(...) =` before counting
    # actual geometric surface/volume entity definitions.
    geom_clean = _GEO_PHYSICAL_LEVELSET_RX.sub("", clean)

    # Count non-layered 3D volumes (explicit Volume(...), OCC solids, and unlayered surface Extrudes)
    n_vol_defs = len(_VOL_DEF_RX.findall(geom_clean))
    n_occ_solids = len(_OCC_3D_SOLID_RX.findall(geom_clean))
    n_unlayered_ext_vols = 0
    for em in _EXTRUDE_SURF_RX.finditer(geom_clean):
        if not re.search(r"\bLayers\s*\{", em.group(1), re.I):
            n_unlayered_ext_vols += 1
    n_total_vols = n_vol_defs + n_unlayered_ext_vols

    # If the model defines 3D volumes (beyond structured `Extrude ... Layers{}`), every volume
    # must be covered by `Transfinite Volume` — otherwise at least one volume is unstructured.
    if n_total_vols > 0:
        if not tf_vols:
            return False
        if not vol_wild and n_tf_vols < n_total_vols:
            return False

    # Check 2D surface coverage when not using a wildcard/range `Transfinite Surface`
    if not surf_wild and tf_surfs:
        n_surf_defs = len(_SURF_DEF_RX.findall(geom_clean))
        # An OCC 3D solid (e.g. Box) contributes multiple surfaces; listing only 1 surface leaves
        # the remaining faces unstructured (e.g. `hom_pyramid_hom`).
        if n_occ_solids > 0 and not tf_vols:
            return False
        if n_surf_defs >= 2 and n_tf_surfs < n_surf_defs:
            return False

    return True


def _case_has_transfinite_input(
    c: Path,
    gold_log: Path | None,
    cmd: str = "",
    comp_name: str = "",
) -> bool:
    all_geos = list(c.glob("*.geo")) if c.is_dir() else []
    log_algos: list[bytes] = []
    if gold_log is not None and gold_log.is_file():
        try:
            data = gold_log.read_bytes()
        except OSError:
            data = b""
        log_algos = [m.group(1).strip().lower() for m in _MESH_SURF_VOL_LOG_RX.finditer(data)]

    # For single-.geo cases where gold_log reports surface/volume meshing algorithms, any
    # non-transfinite/non-extruded mesher in the log proves part of the mesh is unstructured.
    if log_algos and len(all_geos) <= 1:
        if not all(a in _STRUCTURED_LOG_ALGOS for a in log_algos):
            return False

    if c.is_dir():
        scoped = _output_step_geo_inputs(c, cmd, comp_name) if (cmd and comp_name) else None
        geo_files = scoped if scoped is not None else all_geos
        for gf in geo_files:
            try:
                if _geo_is_strictly_transfinite(gf.read_text(encoding="utf-8", errors="replace")):
                    return True
            except OSError:
                continue
        if scoped is not None:
            # Scoped input `.geo` for this specific output has no pure Transfinite Surface/Volume
            return False
    if log_algos and all(a == b"transfinite" for a in log_algos):
        return True
    return False


def _case_generates_mesh(c: Path, cmd: str, gold_log: Path | None) -> bool:
    """True when the case provenance (CLI flags, script/geo source, steps.json, or gold log)
    actually invokes 1D/2D/3D unstructured mesh generation or partitioning."""
    if cmd and _cmd_has_meshing_flag(cmd):
        return True
    if c.is_dir():
        steps_p = c / "steps.json"
        if steps_p.is_file():
            try:
                if _STEPS_MESH_KEY_RX.search(steps_p.read_text(encoding="utf-8", errors="replace")):
                    return True
            except OSError:
                pass
        for sf in (*c.glob("*.geo"), *c.glob("*.py")):
            if sf.name == "gui_session.py":
                continue
            try:
                if _SCRIPT_MESH_GEN_RX.search(sf.read_text(encoding="utf-8", errors="replace")):
                    return True
            except OSError:
                continue
    if gold_log is not None and gold_log.is_file():
        try:
            data = gold_log.read_bytes()
        except OSError:
            return False
        if re.search(rb"Info\s*:\s*(?:Meshing [123]D|Partitioning mesh)\b", data):
            return True
    return False


def allows_mesh_equivalence(c: Path, comp_name: str, gold_log: Path | None = None) -> bool:
    """True iff `(c, comp_name)` is an unstructured mesh-generation or partitioning output
    where an independent clean-room mesher/partitioner equivalence fallback is permitted.

    Fixed-input read/write conversions, deterministic geometry, structured transfinite grids,
    renumbering tests, and non-mesh artifacts always return False (strict comparison only).
    """
    fam = c.parent.name
    cname = c.name
    cl = cname.lower()
    cmd = ""
    cmd_p = c / "cmd"
    if cmd_p.is_file():
        try:
            cmd = cmd_p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            cmd = ""
    if _infer_mesh_ext(comp_name, cmd=cmd) not in MESH_EQUIV_EXTS:
        return False

    # Fresh unstructured meshing option tests (`f_mesh__ren_options`) allow independent meshing
    # while enforcing FirstNodeTag/FirstElementTag floors in mesh_equivalent.
    if fam == "f_mesh" and cname == "ren_options":
        return True

    # Renumbering cases explicitly test exact node/element tag ordering -> always strict
    if "renumber" in cl or re.search(r"\brenumber\b", cmd, re.I):  # anti-cheat-ok: case-name heuristic for renumbering tests
        return False

    # Fixed-input I/O conversions stay strict; f_io cases that freshly generate meshes (e.g.
    # med_highorder_readback) or reconstruct discrete partition topology (`Mesh.CreateTopologyMsh2 1`
    # on partitioned MSH 2.2) are eligible for semantic equivalence.
    if fam == "f_io":
        if _is_partitioning_case(cname, cmd) and re.search(r"Mesh\.CreateTopologyMsh2\s+1\b", cmd):
            return True
        return _case_generates_mesh(c, cmd, gold_log)

    is_part = _is_partitioning_case(cname, cmd)
    # Structured/transfinite grids stay strict unless partitioning or mixed structured/unstructured
    if not is_part:
        if ("transfinite" in cl and "mix" not in cl) or "structured" in cl or _T6_CASE_RX.search(cname):
            return False
        if _case_has_transfinite_input(c, gold_log, cmd=cmd, comp_name=comp_name):
            return False

    if fam in ("algo", "opt"):
        return True
    if fam == "fmt":
        if cname.endswith("_remesh"):
            return True
        if cname.startswith("geo_"):
            return _output_step_generates_mesh(cmd, comp_name)
        if cname.startswith(("read_", "unrolled_", "view_")):
            return False
        return True
    if fam == "suite":
        return True
    if fam == "f_mesh":
        if cname.startswith(_STRICT_FMESH_PREFIXES) or cname in _STRICT_FMESH_EXACT or cname.endswith("_errors"):
            return False
        return True
    if fam == "cli":
        if cname.startswith(("misc_", "0_", "parse_", "check_", "convert", "combine")):
            return False
        if cmd:
            if _NON_MESH_CLI_RX.search(cmd) and not _cmd_has_meshing_flag(cmd):
                return False
            return _cmd_has_meshing_flag(cmd)
        return False
    if fam in ("f_geo", "f_occ", "f_gui", "api", "mutate", "post", "f_post", "f_numeric"):
        if cname.endswith("_errors"):
            return False
        if fam == "f_numeric" and cname.startswith(("jac_", "basis_", "intpts_", "elemtypes_", "fuzz_", "amq_", "capi_", "api_mesh_edit")):
            return False
        return _case_generates_mesh(c, cmd, gold_log)
    return False


def allows_mesh_log_equivalence(c: Path, gold_log: Path | None = None) -> bool:
    """True iff `(c, gold_log)` is a log-only unstructured meshing case (e.g. `Mesh 2` without `-o`,
    including parser-error cases run after unstructured meshing) where `Info : N nodes M elements`
    counts may vary with density tolerance while all errors, warnings, stages, and non-Info lines
    remain strictly verified."""
    fam = c.parent.name
    cname = c.name
    cl = cname.lower()
    if fam == "f_numeric" and cname.startswith(("jac_", "basis_", "intpts_", "elemtypes_", "fuzz_", "amq_", "capi_", "api_mesh_edit")):
        return False
    cmd = ""
    cmd_p = c / "cmd"
    if cmd_p.is_file():
        try:
            cmd = cmd_p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            cmd = ""
    if "renumber" in cl or re.search(r"\brenumber\b", cmd, re.I):  # anti-cheat-ok: case-name heuristic for renumbering tests
        return False
    is_part = _is_partitioning_case(cname, cmd)
    if not is_part:
        if ("transfinite" in cl and "mix" not in cl) or "structured" in cl or _T6_CASE_RX.search(cname):
            return False
        if _case_has_transfinite_input(c, gold_log, cmd=cmd):
            return False
    if not _case_generates_mesh(c, cmd, gold_log):
        return False
    if gold_log is None or not gold_log.is_file():
        return False
    try:
        raw = gold_log.read_bytes()
    except OSError:
        return False
    return any(
        _GMSH_INFO_LINE.match(ln.strip()) and _LOG_COUNT_SUMMARY_PAT.match(_GMSH_INFO_LINE.match(ln.strip()).group(1).strip())  # type: ignore[union-attr]
        for ln in raw.splitlines()
        if ln.strip()
    )


def allows_mesh_render_equivalence(c: Path, comp_name: str, gold_log: Path | None = None) -> bool:
    """True iff `(c, comp_name)` is a raster or vector render/screenshot of a freshly generated
    unstructured mesh where interior triangulation edges may legitimately differ from gold while
    format, labels, silhouette, colors, and surrounding UI chrome remain strictly matched."""
    if Path(comp_name).suffix.lower() not in (_RASTER_RENDER_EXTS | _VECTOR_RENDER_EXTS):
        return False
    fam = c.parent.name
    cname = c.name
    if fam not in ("gui", "guix", "f_gui", "f_post", "api"):
        return False
    if fam == "gui":
        # Only mesh-generating scenes (`t5mesh`, `t16mesh`); pure geometry/post-processing/anim stay strict
        if not (cname.endswith(("_t5mesh", "_t16mesh")) or "_t5mesh_" in cname or "_t16mesh_" in cname):
            return False
        return True
    cmd = ""
    cmd_p = c / "cmd"
    if cmd_p.is_file():
        try:
            cmd = cmd_p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            cmd = ""
    if _case_has_transfinite_input(c, gold_log, cmd=cmd, comp_name=comp_name):
        return False
    return _case_generates_mesh(c, cmd, gold_log)


_GMSH_INFO_WARN_LINE = re.compile(rb"^(?:Info|Warning)\s*:")
_GMSH_INFO_LINE = re.compile(rb"^Info\s*:\s*(.*)$")
_GMSH_WARN_LINE = re.compile(rb"^Warning\s*:\s*(.*)$")
_GMSH_ERROR_LINE = re.compile(rb"^Error\s*:")
_GMSH_DEBUG_LINE = re.compile(rb"^Debug\s*:")
_LOG_FAILURE_KW = re.compile(
    rb"\b(?:fail(?:ed|ure|ing)?|fatal|error|abort(?:ed|ing)?|cannot|invalid|crash(?:ed)?|exception|unable|not\s+writing)\b",
    re.I,
)
_LOG_STAGE_PATS: tuple[tuple[re.Pattern[bytes], str], ...] = (
    (re.compile(rb"^Running\b"), "running"),
    (re.compile(rb"^Started on\b"), "started"),
    (re.compile(rb"^Stopped on\b"), "stopped"),
    (re.compile(rb"^Meshing 1D\b"), "meshing_1d"),
    (re.compile(rb"^Done meshing 1D\b"), "done_1d"),
    (re.compile(rb"^Meshing 2D\b"), "meshing_2d"),
    (re.compile(rb"^Done meshing 2D\b"), "done_2d"),
    (re.compile(rb"^Meshing 3D\b"), "meshing_3d"),
    (re.compile(rb"^Done meshing 3D\b"), "done_3d"),
    (re.compile(rb"^Meshing order (\d+)\b"), "meshing_order"),
    (re.compile(rb"^Done meshing order (\d+)\b"), "done_order"),
    (re.compile(rb"^Optimizing mesh\b"), "optimizing"),
    (re.compile(rb"^Done optimizing mesh\b"), "done_optimizing"),
    (re.compile(rb"^Partitioning mesh\b"), "partitioning"),
    (re.compile(rb"^Done partitioning mesh\b"), "done_partitioning"),
    (re.compile(rb"^Refining mesh\b"), "refining"),
    (re.compile(rb"^Done refining mesh\b"), "done_refining"),
)
_LOG_IO_PAT = re.compile(rb"^(Reading|Done reading|Writing|Done writing)\s+'([^']+)'")
_LOG_COUNT_SUMMARY_PAT = re.compile(rb"^(\d+)\s+nodes\s+(\d+)\s+elements\b")


def _extract_log_events(lines: list[bytes]) -> tuple[list[str], set[bytes], list[tuple[int, int]]]:
    """Extract ordered banner/stage/I/O/summary events, normalized Warning signatures
    (preserving entity tags/arguments), and reported node/element counts from masked Gmsh logs."""
    events: list[str] = []
    warnings: set[bytes] = set()
    counts: list[tuple[int, int]] = []
    for ln in lines:
        mi = _GMSH_INFO_LINE.match(ln)
        if mi:
            body = mi.group(1).strip()
            for rx, label in _LOG_STAGE_PATS:
                ms = rx.match(body)
                if ms:
                    events.append(f"{label}:{ms.group(1).decode('ascii')}" if ms.lastindex else label)
                    break
            mio = _LOG_IO_PAT.match(body)
            if mio:
                verb = mio.group(1).decode("ascii").lower().replace(" ", "_")
                fname = Path(mio.group(2).decode("utf-8", "replace")).name
                events.append(f"io:{verb}:{fname}")
            mc = _LOG_COUNT_SUMMARY_PAT.match(body)
            if mc:
                counts.append((int(mc.group(1)), int(mc.group(2))))
                events.append("count_summary")
            continue
        mw = _GMSH_WARN_LINE.match(ln)
        if mw:
            warnings.add(re.sub(rb"\s+", b" ", mw.group(1).strip()))
    return events, warnings, counts


def _is_ordered_subseq(need: list[str], have: list[str]) -> bool:
    it = iter(have)
    return all(ev in it for ev in need)


def mesh_gen_log_equivalent(
    gold_log: Path,
    cand_log: Path,
    mask_fn,
    cand_mesh_counts: tuple[int, int] | None = None,
    gold_mesh_counts: tuple[int, int] | None = None,
) -> bool:
    """Compare terminal/redirected logs for a case where an independent mesher produced an equivalent mesh:
    - Error presence must match;
    - Failure-keyword Info/Warning lines (including 'Not writing') may not be introduced;
    - Ordered banners (Running / Started on / Stopped on), meshing stage starts/completions,
      Reading/Done reading/Writing/Done writing I/O events, and count_summary markers present in
      gold must occur in the same order in candidate;
    - Warning messages (preserving stable entity tags/arguments) must match gold;
    - When gold emits `N nodes M elements` count summaries, candidate must also emit them, with
      plausible counts consistent with both gold's mesh scale and the candidate's own written mesh
      (rejecting dropped summaries and arbitrarily inflated counts);
    - All non-Info/Warning script output lines (e.g. `step1_rc=0`) must match verbatim."""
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
    g_has_dbg = any(_GMSH_DEBUG_LINE.match(ln) for ln in glines)
    c_has_dbg = any(_GMSH_DEBUG_LINE.match(ln) for ln in clines)
    if g_has_dbg != c_has_dbg:
        return False
    g_fail_iw = {ln for ln in glines if _GMSH_INFO_WARN_LINE.match(ln) and _LOG_FAILURE_KW.search(ln)}
    c_fail_iw = {ln for ln in clines if _GMSH_INFO_WARN_LINE.match(ln) and _LOG_FAILURE_KW.search(ln)}
    if not (c_fail_iw <= g_fail_iw):
        return False
    g_events, g_warns, g_counts = _extract_log_events(glines)
    c_events, c_warns, c_counts = _extract_log_events(clines)
    if not _is_ordered_subseq(g_events, c_events):
        return False
    if g_warns != c_warns:
        return False
    if g_counts:
        if len(c_counts) < len(g_counts):
            return False
        pairs = (
            list(zip(g_counts, c_counts))
            if len(g_counts) == len(c_counts)
            else [(g_counts[-1], c_counts[-1])]
        )
        for (gn, gm), (rn, rm) in pairs:
            if gn == 0:
                if rn != 0:
                    return False
            elif rn <= 0 or not _count_close(gn, rn):
                return False
            if gm == 0:
                if rm != 0:
                    return False
            elif rm <= 0 or not _count_close(gm, rm):
                return False
    if cand_mesh_counts is not None and c_counts:
        cm_n, cm_e = cand_mesh_counts
        rn, rm = c_counts[-1]
        if cm_n > 0 and (rn <= 0 or rn < int(0.5 * cm_n)):
            return False
        if cm_e > 0 and (rm <= 0 or rm < int(0.5 * cm_e)):
            return False
        if gold_mesh_counts is not None and g_counts:
            gm_n, gm_e = gold_mesh_counts
            gn, gm = g_counts[-1]
            if gm_n > 0 and cm_n > 0:
                max_n = max(24, int(max(3.0, 2.5 * (gn / gm_n)) * cm_n))
                if rn > max_n:
                    return False
            if gm_e > 0 and cm_e > 0:
                max_e = max(24, int(max(3.0, 2.5 * (gm / gm_e)) * cm_e))
                if rm > max_e:
                    return False
    g_non_info = [
        ln for ln in glines if not _GMSH_INFO_WARN_LINE.match(ln) and not _GMSH_DEBUG_LINE.match(ln)
    ]
    c_non_info = [
        ln for ln in clines if not _GMSH_INFO_WARN_LINE.match(ln) and not _GMSH_DEBUG_LINE.match(ln)
    ]
    return g_non_info == c_non_info


_STATREPORT_FLAG_RX = re.compile(r"(?:^|\s)-(?:append_)?statreport\s+([^\s;'\"|]+)")


def allows_statreport_equivalence(c: Path, comp_name: str) -> bool:
    """True when `comp_name` is explicitly written via `-statreport` / `-append_statreport`
    by the case's command."""
    cmd_p = c / "cmd"
    if not cmd_p.is_file():
        return False
    try:
        cmd = cmd_p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    base = Path(comp_name).name
    targets = {Path(m.group(1)).name for m in _STATREPORT_FLAG_RX.finditer(cmd)}
    return base in targets


def mesh_statreport_equivalent(gold_path: Path, cand_path: Path) -> bool:
    """Compare Gmsh `-statreport` / `-append_statreport` tables for an independent unstructured
    mesher: header, row count, model names, face/failure counts must match verbatim; triangle and
    edge counts must stay within mesh density tolerance; quality metrics and ratios must be valid."""
    try:
        glines = [ln for ln in gold_path.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
        clines = [ln for ln in cand_path.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
    except OSError:
        return False
    if not glines or len(glines) != len(clines):
        return False
    for gl, cl in zip(glines, clines):
        if gl.lstrip().startswith("2D stats"):
            if gl.split() != cl.split():
                return False
            continue
        gt, ct = gl.split(), cl.split()
        if len(gt) != 14 or len(ct) != 14:
            return False
        if gt[0] != ct[0]:
            return False
        try:
            g_faces, g_fail, g_t = int(gt[1]), int(gt[2]), int(gt[3])
            g_qavg = float(gt[4])
            g_e = int(gt[9])
            c_faces, c_fail, c_t = int(ct[1]), int(ct[2]), int(ct[3])
            c_qavg, c_qbest, c_qworst = float(ct[4]), float(ct[5]), float(ct[6])
            c_q90, c_q90r = int(ct[7]), float(ct[8])
            c_e, c_tau = int(ct[9]), float(ct[10])
            c_egood, c_egoodr, c_cpu = int(ct[11]), float(ct[12]), float(ct[13])
        except ValueError:
            return False
        if c_faces != g_faces or c_fail != g_fail:
            return False
        if g_t == 0:
            if c_t != 0:
                return False
        else:
            if c_t <= 0 or not _count_close(g_t, c_t):
                return False
            if not (math.isfinite(c_qavg) and math.isfinite(c_qbest) and math.isfinite(c_qworst)):
                return False
            if not (0.0 <= c_qworst <= c_qavg + 1e-6 and c_qavg <= c_qbest + 1e-6 and c_qbest <= 1.0 + 1e-6):
                return False
            if math.isfinite(g_qavg) and c_qavg < min(0.30, 0.65 * g_qavg):
                return False
            if not (0 <= c_q90 <= c_t and math.isfinite(c_q90r) and 0.0 <= c_q90r <= 1.0 + 1e-6):
                return False
        if g_e == 0:
            if c_e != 0:
                return False
        else:
            if c_e <= 0 or not _count_close(g_e, c_e):
                return False
            if not (math.isfinite(c_tau) and c_tau >= 0.0):
                return False
            if not (0 <= c_egood <= c_e and math.isfinite(c_egoodr) and 0.0 <= c_egoodr <= 1.0 + 1e-6):
                return False
        if not (math.isfinite(c_cpu) and c_cpu >= 0.0):
            return False
    return True
