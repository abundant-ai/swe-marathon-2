"""Build the area-10 (periodic systems with translation vectors) references with the original MOPAC. Run inside the
mopac-linref image:

  docker run --rm -m 4g -v <task>/scripts:/scripts:ro -v <out>:/out mopac-linref python3 /scripts/make_step10.py /out [names]

Systems: polymers (one `Tv` line), layers (two) and molecular or covalent crystals (three), neutral and closed shell, with the
elements H, C, N, O, F, P, S, Cl, Br; a few dozen atoms per cell. Job: `PM7 1SCF GRAD` single point (the original's
cluster treatment of the unit cell: one-electron and Coulomb integrals summed over the images of every atom within the
lattice box that covers CUTOFP = 30 A, exchange integrals from the nearest image only, point charges beyond 17 A; the
PM7 dispersion and hydrogen-bond corrections with the images of the neighbouring cells; the gradient of every atom).
The translation vectors are not optimization variables of the jobs (flags 0), so the original prints the gradients of the
atoms only. Its gradient of a translation vector is not used: it contains the dispersion gradient filed under the wrong
image cell (the dispersion routine indexes the gradient array as for a molecule), so it depends on the size of the lattice
sum and changes when another, equivalent choice of the atoms of the cell is made (measured on methane in a 7.4 A cell: the
gradient of the atoms agrees to 1e-5, that of the second and third translation vector moves by up to 1.3 kcal/mol/A).

For every candidate: the geometry from an internal builder is relaxed once by the original (loose EF, translation vectors
fixed) and perturbed with seeded noise (atoms 0.03 A, translation-vector components 0.02 A); then the original is run on
  ref     the perturbed input (the reference),
  rot1/2  two rotated and translated copies (atoms and translation vectors rotated),
  trans   a translated copy (no rotation: the gradients are directly comparable),
  shift1/2  two copies with another origin of the cell: every atom is moved by whole translation vectors so that its
          fractional coordinates lie in [s, s + 1) for a shifted s (another choice of the atoms of the unit cell; the
          reference itself lists the atoms in [-0.05, 0.95)),
  one     the reference input with one OpenMP thread,
  again   the reference input once more.
A candidate is dropped (reason logged to /out/generation_log*.json, names and spreads only) when the original fails,
prints an error, has to switch on its fallback convergers or does not finish within its time limit, when two bonded carbon
atoms are closer than 1.34 A (the original's C-C triple-bond term then uses the coordinates without images, so it depends
on the choice of the cell), or when any quantity
moves between the runs by more than half of its limit (LIMITS; the gradients are compared between ref, trans, shift1/2, one
and again only: the original's forward difference of the pair energies depends on the frame by about 1e-2
kcal/mol/A, so a rotated copy is compared through the gradient norm only and its spread is logged).
Output layout: /out/pool/<case>/<case>.{mop,json,aux,out} for every candidate that passes; selection into hidden and
visible is done afterwards by `select` (second argument `select`, run outside the image too): /out/{hidden,visible}/<case>/.
"""

import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

import numpy as np

OUT = sys.argv[1] if len(sys.argv) > 1 else "/out"
MOPAC = "/build/mopac"
WORKERS = int(os.environ.get("WORKERS", "6"))
TIME_LIMIT = int(os.environ.get("TLIM", "600"))

# Limits of the area (tests/verify_core.py: PBC). A candidate must move by less than half of each.
LIMITS = {
    "heat_of_formation": 1e-3,
    "gradients": 5e-3,
    "atom_charges": 5e-4,
    "ionization_potential": 5e-4,
}


# ------------------------------------------------------------------ geometry builders
def unit(v):
    v = np.asarray(v, float)
    return v / np.linalg.norm(v)


class Cell:
    def __init__(self):
        self.el, self.xyz, self.tv = [], [], []

    def add(self, el, pos):
        self.el.append(el)
        self.xyz.append(np.array(pos, float))
        return len(self.el) - 1

    def extend(self, other, shift=(0, 0, 0)):
        for e, p in zip(other.el, other.xyz):
            self.add(e, np.array(p) + np.array(shift, float))
        return self

    def repeat(self, n, axis=0):
        """n copies along translation vector `axis` (the vector is multiplied by n)."""
        base = Cell().extend(self)
        t = np.array(self.tv[axis])
        out = Cell()
        for k in range(n):
            out.extend(base, k * t)
        out.tv = [np.array(v) * (n if a == axis else 1) for a, v in enumerate(self.tv)]
        return out


def tetra_pair(c, d1, d2, r, el):
    """Two substituents of an sp3 atom at c whose backbone bonds point along d1 and d2 (unit vectors from c)."""
    bis = -unit(unit(d1) + unit(d2))
    n = unit(np.cross(d1, d2))
    ang = math.radians(54.75)
    return [
        (el, c + r * (math.cos(ang) * bis + math.sin(ang) * n)),
        (el, c + r * (math.cos(ang) * bis - math.sin(ang) * n)),
    ]


def zigzag(backbone, bond, angle, subst):
    """Planar zigzag chain along x. backbone: list of elements of one repeat; bond: list of bond lengths (to the next atom);
    angle: backbone angle (degrees); subst: per backbone atom a list of (element, distance, kind) with kind 'pair' (two
    sp3 substituents), 'one+' / 'one-' (one substituent in the plane, outward), 'up' / 'down' (one sp3 substituent above /
    below the plane)."""
    half = math.radians(angle) / 2
    c = Cell()
    pos = []
    x = 0.0
    for i, _ in enumerate(backbone):
        y = 0.0 if i % 2 == 0 else math.cos(half) * bond[i - 1]
        pos.append(np.array([x, y, 0.0]))
        x += math.sin(half) * bond[i]
    length = x
    n = len(backbone)
    if n % 2:
        raise ValueError("zigzag repeat needs an even number of backbone atoms")
    for i, e in enumerate(backbone):
        c.add(e, pos[i])
    for i, e in enumerate(backbone):
        prev = pos[i - 1] - (np.array([length, 0, 0]) if i == 0 else 0)
        nxt = pos[(i + 1) % n] + (np.array([length, 0, 0]) if i == n - 1 else 0)
        d1, d2 = prev - pos[i], nxt - pos[i]
        for el, r, kind in subst[i]:
            if kind == "pair":
                for ee, p in tetra_pair(pos[i], d1, d2, r, el):
                    c.add(ee, p)
            elif kind in ("one+", "one-"):
                c.add(el, pos[i] - r * unit(unit(d1) + unit(d2)))
            else:
                bis = -unit(unit(d1) + unit(d2))
                nrm = unit(np.cross(d1, d2)) * (1 if kind == "up" else -1)
                ang = math.radians(54.75)
                c.add(el, pos[i] + r * (math.cos(ang) * bis + math.sin(ang) * nrm))
    c.tv = [np.array([length, 0.0, 0.0])]
    return c


def ch2(r=1.09, el="H"):
    return [(el, r, "pair")]


def polyethylene(n):
    return zigzag(["C", "C"], [1.53, 1.53], 112, [ch2(), ch2()]).repeat(n)


def ptfe(n):
    return zigzag(
        ["C", "C"], [1.56, 1.56], 116, [ch2(1.35, "F"), ch2(1.35, "F")]
    ).repeat(n)


def pvdf(n):
    return zigzag(["C", "C"], [1.54, 1.54], 114, [ch2(), ch2(1.35, "F")]).repeat(n)


def pvc(n):
    # syndiotactic: Cl alternately above and below
    return zigzag(
        ["C", "C", "C", "C"],
        [1.54] * 4,
        112,
        [
            ch2(),
            [("H", 1.09, "down"), ("Cl", 1.79, "up")],
            ch2(),
            [("H", 1.09, "up"), ("Cl", 1.79, "down")],
        ],
    ).repeat(n)


def pvbr(n):
    return zigzag(
        ["C", "C", "C", "C"],
        [1.54] * 4,
        112,
        [
            ch2(),
            [("H", 1.09, "down"), ("Br", 1.95, "up")],
            ch2(),
            [("H", 1.09, "up"), ("Br", 1.95, "down")],
        ],
    ).repeat(n)


def pvoh(n):
    c = zigzag(
        ["C", "C", "C", "C"],
        [1.54] * 4,
        112,
        [
            ch2(),
            [("H", 1.09, "down"), ("O", 1.42, "up")],
            ch2(),
            [("H", 1.09, "up"), ("O", 1.42, "down")],
        ],
    )
    for k, e in list(enumerate(c.el)):
        if e == "O":
            c.add("H", c.xyz[k] + np.array([0.55, 0.3, 0.7 * np.sign(c.xyz[k][2])]))
    return c.repeat(n)


def pom(n):
    return zigzag(["C", "O"], [1.42, 1.42], 112, [ch2(), []]).repeat(n)


def peo(n):
    return zigzag(
        ["C", "C", "O", "C", "C", "O"],
        [1.53, 1.42, 1.42, 1.53, 1.42, 1.42],
        111,
        [ch2(), ch2(), [], ch2(), ch2(), []],
    ).repeat(n)


def pmi(n):
    """polymethyleneimine (CH2-NH)n"""
    return (
        zigzag(["C", "N"], [1.47, 1.47], 112, [ch2(), [("H", 1.01, "up")]]).repeat(n)
        if False
        else zigzag(
            ["C", "N", "C", "N"],
            [1.47] * 4,
            112,
            [ch2(), [("H", 1.01, "up")], ch2(), [("H", 1.01, "down")]],
        ).repeat(n)
    )


def polyketone(n):
    return zigzag(
        ["C", "C", "C", "C", "C", "C"],
        [1.52] * 6,
        113,
        [ch2(), ch2(), [("O", 1.22, "one+")], ch2(), ch2(), [("O", 1.22, "one-")]],
    ).repeat(n)


def polyacetylene(n):
    """trans-polyacetylene: alternating 1.36 / 1.44 A bonds."""
    c = Cell()
    ang = math.radians(124)
    half = ang / 2
    b1, b2 = 1.36, 1.44
    x = 0.0
    pos = []
    for i in range(2):
        y = 0.0 if i == 0 else math.cos(half) * b1
        pos.append(np.array([x, y, 0.0]))
        x += math.sin(half) * (b1 if i == 0 else b2)
    for p in pos:
        c.add("C", p)
    c.add("H", pos[0] + np.array([0, -1.09, 0]))
    c.add("H", pos[1] + np.array([0, 1.09, 0]))
    c.tv = [np.array([x, 0.0, 0.0])]
    return c.repeat(n)


def hf_chain(n):
    """zigzag (HF)n hydrogen-bonded chain, F...F 2.50 A, angle 120 degrees."""
    c = Cell()
    half = math.radians(120) / 2
    d = 2.50
    f0 = np.array([0.0, 0.0, 0.0])
    f1 = np.array([math.sin(half) * d, math.cos(half) * d, 0.0])
    f2 = f0 + np.array([2 * math.sin(half) * d, 0, 0])
    c.add("F", f0)
    c.add("H", f0 + 0.93 * unit(f1 - f0))
    c.add("F", f1)
    c.add("H", f1 + 0.93 * unit(f2 - f1))
    c.tv = [np.array([2 * math.sin(half) * d, 0.0, 0.0])]
    return c.repeat(n)


def water_chain(n):
    """chain of water molecules, each donating one hydrogen bond to the next (O...O 2.80 A)."""
    c = Cell()
    d = 2.80
    for k in range(2):
        o = np.array([k * d, 0.35 * (-1) ** k, 0.0])
        nxt = np.array([(k + 1) * d, 0.35 * (-1) ** (k + 1), 0.0])
        c.add("O", o)
        c.add("H", o + 0.96 * unit(nxt - o))
        c.add("H", o + 0.96 * unit(np.array([-0.3, 0.2 * (-1) ** k, 0.93])))
    c.tv = [np.array([2 * d, 0.0, 0.0])]
    return c.repeat(n)


def methanol_chain(n):
    c = Cell()
    d = 2.75
    for k in range(2):
        s = (-1) ** k
        o = np.array([k * d, 0.4 * s, 0.0])
        nxt = np.array([(k + 1) * d, -0.4 * s, 0.0])
        c.add("O", o)
        c.add("H", o + 0.96 * unit(nxt - o))
        cc = o + 1.42 * unit(np.array([-0.35, 0.94 * s, 0.0]))
        c.add("C", cc)
        for e, p in _methyl(cc, unit(cc - o), 1.09):
            c.add(e, p)
    c.tv = [np.array([2 * d, 0.0, 0.0])]
    return c.repeat(n)


def _methyl(c, axis, r, phase=0.0, el="H"):
    axis = unit(axis)
    a = np.array([0.3, 0.5, 0.8]) if abs(axis[0]) < 0.9 else np.array([0.0, 1.0, 0.1])
    p1 = unit(np.cross(axis, a))
    p2 = np.cross(axis, p1)
    out = []
    for k in range(3):
        t = math.radians(phase + 120 * k)
        d = axis * math.cos(math.radians(70.5)) + math.sin(math.radians(70.5)) * (
            math.cos(t) * p1 + math.sin(t) * p2
        )
        out.append((el, c + r * d))
    return out


def polyphosphazene(n, x="Cl", r=2.00):
    c = zigzag(
        ["N", "P", "N", "P"],
        [1.58] * 4,
        128,
        [[], [(x, r, "pair")], [], [(x, r, "pair")]],
    )
    return c.repeat(n)


def polythiophene(n):
    """planar, anti-coupled thiophene rings along x (2 rings per repeat)."""
    ring = [
        ("S", 0.0, 0.0),
        ("C", 1.23, 1.17),
        ("C", -1.23, 1.17),
        ("C", 0.71, 2.46),
        ("C", -0.71, 2.46),
    ]
    c = Cell()
    a = 3.90
    for k, s in enumerate((1, -1)):
        x0 = k * a
        for e, dx, dy in ring:
            c.add(e, [x0 + dx, s * (dy - 1.2), 0.0])
        c.add("H", [x0 + 1.22, s * (3.40 - 1.2), 0.0])
        c.add("H", [x0 - 1.22, s * (3.40 - 1.2), 0.0])
    c.tv = [np.array([2 * a, 0.0, 0.0])]
    return c.repeat(n)


def ppp(n):
    """poly(p-phenylene), planar."""
    c = Cell()
    r = 1.40
    for k in range(6):
        t = math.radians(60 * k)
        c.add("C", [r * math.cos(t), r * math.sin(t), 0.0])
    for k in (1, 2, 4, 5):
        t = math.radians(60 * k)
        c.add("H", [(r + 1.09) * math.cos(t), (r + 1.09) * math.sin(t), 0.0])
    c.tv = [np.array([2 * r + 1.49, 0.0, 0.0])]
    return c.repeat(n)


def sulfur_chain(n):
    return zigzag(["S", "S"], [2.06, 2.06], 106, [[], []]).repeat(n)


def polyacrylonitrile(n):
    c = zigzag(
        ["C", "C", "C", "C"],
        [1.54] * 4,
        112,
        [
            ch2(),
            [("H", 1.09, "down"), ("C", 1.47, "up")],
            ch2(),
            [("H", 1.09, "up"), ("C", 1.47, "down")],
        ],
    )
    for k, e in list(enumerate(c.el)):
        if e == "C" and abs(c.xyz[k][2]) > 0.5:
            back = c.xyz[[i for i in range(4)][1 if c.xyz[k][2] > 0 else 3]]
            c.add("N", c.xyz[k] + 1.16 * unit(c.xyz[k] - back))
    return c.repeat(n)


# --- layers (two translation vectors: x and y; the layer is in the xy plane)
def graphene(nx, ny):
    """rectangular graphene cell (4 C, 2.46 x 4.26 A) repeated nx x ny."""
    a, cc = 2.46, 1.42
    c = Cell()
    for p in ([0, 0], [a / 2, cc / 2], [a / 2, cc / 2 + cc], [0, 2 * cc]):
        c.add("C", [p[0], p[1], 0.0])
    c.tv = [np.array([a, 0, 0.0]), np.array([0, 3 * cc, 0.0])]
    return c.repeat(nx, 0).repeat(ny, 1)


def graphane(nx, ny, x="H", r=1.10):
    """chair graphane (CH) / fluorographene (CF) in a rectangular cell."""
    a, cc = 2.54, 1.53
    proj = cc * math.sqrt(1 - (0.5 / 1.53) ** 2) if False else 1.46
    c = Cell()
    pts = (
        [0, 0, 0.23],
        [a / 2, proj / 2, -0.23],
        [a / 2, proj / 2 + proj, 0.23],
        [0, 2 * proj, -0.23],
    )
    for p in pts:
        c.add("C", p)
        c.add(x, [p[0], p[1], p[2] + math.copysign(r, p[2])])
    c.tv = [np.array([a, 0, 0.0]), np.array([0, 3 * proj, 0.0])]
    return c.repeat(nx, 0).repeat(ny, 1)


def phosphorene(nx, ny):
    a, b = 3.31, 4.58
    c = Cell()
    for p in (
        [0, 0.08, 0.0],
        [a / 2, 0.08 + 1.42, 0.0],
        [a / 2, b / 2 + 0.08, 2.10],
        [0, b / 2 + 1.42 + 0.08, 2.10],
    ):
        c.add("P", p)
    c.tv = [np.array([a, 0, 0.0]), np.array([0, b, 0.0])]
    return c.repeat(nx, 0).repeat(ny, 1)


def pe_layer(n, gap=4.6):
    """a layer of parallel polyethylene chains: chain along x, neighbours along y."""
    c = polyethylene(n)
    c.tv = [c.tv[0], np.array([0.0, gap, 1.2])]
    return c


def hf_layer(n, gap=3.6):
    c = hf_chain(n)
    c.tv = [c.tv[0], np.array([0.0, gap, 0.8])]
    return c


def water_bilayer_like(nx):
    """a sheet of hydrogen-bonded water chains."""
    c = water_chain(nx)
    c.tv = [c.tv[0], np.array([0.0, 3.0, 1.6])]
    return c


# --- crystals (three translation vectors)
def molecular_crystal(mol, cell, positions):
    """molecule `mol` (list of (el, xyz) centred at its origin) placed at fractional positions with rotation matrices."""
    c = Cell()
    cell = np.array(cell, float)
    for frac, rot in positions:
        origin = np.array(frac) @ cell
        for e, p in mol:
            c.add(e, origin + rot @ np.array(p, float))
    c.tv = [cell[0], cell[1], cell[2]]
    return c


def rotz(t):
    t = math.radians(t)
    return np.array(
        [[math.cos(t), -math.sin(t), 0], [math.sin(t), math.cos(t), 0], [0, 0, 1]]
    )


def rotx(t):
    t = math.radians(t)
    return np.array(
        [[1, 0, 0], [0, math.cos(t), -math.sin(t)], [0, math.sin(t), math.cos(t)]]
    )


WATER = [("O", [0, 0, 0]), ("H", [0.757, 0.586, 0]), ("H", [-0.757, 0.586, 0])]
HF = [("F", [0, 0, 0]), ("H", [0.92, 0, 0])]
METHANE = [("C", [0, 0, 0])] + [
    ("H", 0.63 * np.array(v))
    for v in ([1, 1, 1], [1, -1, -1], [-1, 1, -1], [-1, -1, 1])
]
CO2 = [("C", [0, 0, 0]), ("O", [1.16, 0, 0]), ("O", [-1.16, 0, 0])]
N2 = [("N", [0.55, 0, 0]), ("N", [-0.55, 0, 0])]
CL2 = [("Cl", [1.0, 0, 0]), ("Cl", [-1.0, 0, 0])]
NH3 = [("N", [0, 0, 0])] + [
    (
        "H",
        [
            0.94 * math.cos(math.radians(120 * k)),
            0.94 * math.sin(math.radians(120 * k)),
            -0.36,
        ],
    )
    for k in range(3)
]
H2S = [("S", [0, 0, 0]), ("H", [0.96, 0.93, 0]), ("H", [-0.96, 0.93, 0])]
CH2O = [
    ("C", [0, 0, 0]),
    ("O", [0, 1.21, 0]),
    ("H", [0.94, -0.54, 0]),
    ("H", [-0.94, -0.54, 0]),
]
HCL = [("Cl", [0, 0, 0]), ("H", [1.28, 0, 0])]
HBR = [("Br", [0, 0, 0]), ("H", [1.42, 0, 0])]
F2 = [("F", [0.71, 0, 0]), ("F", [-0.71, 0, 0])]
CS2 = [("C", [0, 0, 0]), ("S", [1.56, 0, 0]), ("S", [-1.56, 0, 0])]
OCS = [("C", [0, 0, 0]), ("O", [1.16, 0, 0]), ("S", [-1.56, 0, 0])]
ETHANE = [("C", [0, 0, 0.765]), ("C", [0, 0, -0.765])] + [
    (
        "H",
        [
            1.02 * math.cos(math.radians(120 * k + 60 * s)),
            1.02 * math.sin(math.radians(120 * k + 60 * s)),
            (1 if s == 0 else -1) * 1.16,
        ],
    )
    for s in (0, 1)
    for k in range(3)
]
CH3CL = [("C", [0, 0, 0]), ("Cl", [0, 0, 1.78])] + [
    (
        "H",
        [
            1.03 * math.cos(math.radians(120 * k)),
            1.03 * math.sin(math.radians(120 * k)),
            -0.36,
        ],
    )
    for k in range(3)
]
BENZENE = [
    (
        "C",
        [
            1.40 * math.cos(math.radians(60 * k)),
            1.40 * math.sin(math.radians(60 * k)),
            0,
        ],
    )
    for k in range(6)
] + [
    (
        "H",
        [
            2.49 * math.cos(math.radians(60 * k)),
            2.49 * math.sin(math.radians(60 * k)),
            0,
        ],
    )
    for k in range(6)
]
PH3 = [("P", [0, 0, 0])] + [
    (
        "H",
        [
            1.18 * math.cos(math.radians(120 * k)),
            1.18 * math.sin(math.radians(120 * k)),
            -0.76,
        ],
    )
    for k in range(3)
]
CH3F = [("C", [0, 0, 0]), ("F", [0, 0, 1.38])] + [
    (
        "H",
        [
            1.03 * math.cos(math.radians(120 * k)),
            1.03 * math.sin(math.radians(120 * k)),
            -0.36,
        ],
    )
    for k in range(3)
]


# hydrogen-bonded molecules (added 2026-12-08, v25 probe): amide, acid, urea and alcohol crystals
FORMAMIDE = [
    ("C", [0, 0, 0]),
    ("O", [0, 1.22, 0]),
    ("N", [1.14, -0.66, 0]),
    ("H", [-0.94, -0.55, 0]),
    ("H", [2.06, -0.20, 0]),
    ("H", [1.12, -1.67, 0]),
]
FORMIC_ACID = [
    ("C", [0, 0, 0]),
    ("O", [0, 1.21, 0]),
    ("O", [1.16, -0.67, 0]),
    ("H", [1.95, -0.10, 0]),
    ("H", [-0.94, -0.55, 0]),
]
UREA = [
    ("C", [0, 0, 0]),
    ("O", [0, 1.22, 0]),
    ("N", [1.16, -0.70, 0]),
    ("N", [-1.16, -0.70, 0]),
    ("H", [2.05, -0.25, 0]),
    ("H", [1.13, -1.70, 0]),
    ("H", [-2.05, -0.25, 0]),
    ("H", [-1.13, -1.70, 0]),
]
METHANOL = [
    ("C", [0, 0, 0]),
    ("O", [1.42, 0, 0]),
    ("H", [1.75, 0.90, 0]),
    ("H", [-0.36, -1.03, 0]),
    ("H", [-0.36, 0.51, 0.89]),
    ("H", [-0.36, 0.51, -0.89]),
]


def eight_sites(a, mol, tilt=35):
    """eight molecules on the sites of a cubic cell of edge a (rock-salt-like arrangement), alternating orientations."""
    pos = []
    for i in range(2):
        for j in range(2):
            for k in range(2):
                r = rotz(90 * ((i + j + k) % 2) + 17 * i) @ rotx(
                    tilt * ((i + 2 * j + k) % 3)
                )
                pos.append(([0.25 + 0.5 * i, 0.25 + 0.5 * j, 0.25 + 0.5 * k], r))
    return molecular_crystal(mol, np.eye(3) * a, pos)


def four_sites(cell, mol):
    pos = []
    for n, f in enumerate(
        ([0.25, 0.25, 0.25], [0.75, 0.75, 0.25], [0.75, 0.25, 0.75], [0.25, 0.75, 0.75])
    ):
        pos.append((f, rotz(90 * n) @ rotx(40 * (n % 3))))
    return molecular_crystal(mol, cell, pos)


def ice_ic():
    """cubic ice Ic, 8 molecules, a = 6.35 A (O on diamond sites, one proton-ordered arrangement)."""
    a = 6.35
    o = (
        np.array(
            [
                [0, 0, 0],
                [0, 0.5, 0.5],
                [0.5, 0, 0.5],
                [0.5, 0.5, 0],
                [0.25, 0.25, 0.25],
                [0.25, 0.75, 0.75],
                [0.75, 0.25, 0.75],
                [0.75, 0.75, 0.25],
            ]
        )
        * a
    )
    c = Cell()
    cell = np.eye(3) * a
    for k, p in enumerate(o):
        c.add("O", p)
    # each O of the first sublattice has 4 neighbours on the second; give every O two H towards two neighbours (ice rules)
    nb = {}
    for i in range(8):
        for j in range(8):
            if i == j:
                continue
            for s in (
                np.array(np.meshgrid([-1, 0, 1], [-1, 0, 1], [-1, 0, 1]))
                .reshape(3, -1)
                .T
            ):
                d = o[j] + s @ cell - o[i]
                if abs(np.linalg.norm(d) - a * math.sqrt(3) / 4) < 0.05:
                    nb.setdefault(i, []).append((j, d))
    used = set()
    for i in range(8):
        cnt = 0
        for j, d in nb[i]:
            key = tuple(sorted((i, j))) + tuple(np.round(np.abs(d), 2))
            if cnt < 2 and key not in used:
                used.add(key)
                c.add("H", o[i] + 0.98 * unit(d))
                cnt += 1
    c.tv = [cell[0], cell[1], cell[2]]
    return c


def diamond(n=2):
    a = 3.567
    c = Cell()
    for f in (
        [0, 0, 0],
        [0, 0.5, 0.5],
        [0.5, 0, 0.5],
        [0.5, 0.5, 0],
        [0.25, 0.25, 0.25],
        [0.25, 0.75, 0.75],
        [0.75, 0.25, 0.75],
        [0.75, 0.75, 0.25],
    ):
        c.add("C", np.array(f) * a)
    c.tv = [np.array([a, 0, 0.0]), np.array([0, a, 0.0]), np.array([0, 0, a])]
    out = c
    for ax in range(3):
        out = out.repeat(n, ax)
    return out


def pe_crystal():
    """orthorhombic polyethylene, two chains, c = 2 x 2.54 A."""
    c = Cell()
    chain = polyethylene(2)
    a, b = 7.42, 4.95
    for (fx, fy), ang in (((0, 0), 42), ((0.5, 0.5), -42)):
        r = np.array(
            [
                [1, 0, 0],
                [0, math.cos(math.radians(ang)), -math.sin(math.radians(ang))],
                [0, math.sin(math.radians(ang)), math.cos(math.radians(ang))],
            ]
        )
        for e, p in zip(chain.el, chain.xyz):
            q = r @ (np.array(p) - np.array([0, 0.4, 0]))
            c.add(e, [q[0], fx * a + q[1], fy * b + q[2]])
    c.tv = [
        np.array([chain.tv[0][0], 0, 0]),
        np.array([0, a, 0.0]),
        np.array([0, 0, b]),
    ]
    return c


def pvf(n):
    return zigzag(
        ["C", "C", "C", "C"],
        [1.54] * 4,
        112,
        [
            ch2(),
            [("H", 1.09, "down"), ("F", 1.39, "up")],
            ch2(),
            [("H", 1.09, "up"), ("F", 1.39, "down")],
        ],
    ).repeat(n)


def pvdc(n):
    return zigzag(["C", "C"], [1.54, 1.54], 116, [ch2(), ch2(1.78, "Cl")]).repeat(n)


def polythioformaldehyde(n):
    return zigzag(["C", "S"], [1.81, 1.81], 106, [ch2(), []]).repeat(n)


def polyethylene_sulfide(n):
    return zigzag(
        ["C", "C", "S", "C", "C", "S"],
        [1.53, 1.81, 1.81, 1.53, 1.81, 1.81],
        108,
        [ch2(), ch2(), [], ch2(), ch2(), []],
    ).repeat(n)


def polypropylene(n):
    """syndiotactic polypropylene, planar zigzag backbone, methyl groups alternately above and below."""
    c = zigzag(
        ["C", "C", "C", "C"],
        [1.54] * 4,
        112,
        [
            ch2(),
            [("H", 1.09, "down"), ("C", 1.53, "up")],
            ch2(),
            [("H", 1.09, "up"), ("C", 1.53, "down")],
        ],
    )
    for k in [i for i, e in enumerate(c.el) if e == "C" and i >= 4]:
        back = c.xyz[1] if c.xyz[k][2] > 0 else c.xyz[3]
        for e, p in _methyl(c.xyz[k], c.xyz[k] - back, 1.09, phase=20):
            c.add(e, p)
    return c.repeat(n)


def polyacetylene_alt(n):
    """trans-polyacetylene with a stronger bond alternation (1.38 / 1.46 A)."""
    c = Cell()
    half = math.radians(124) / 2
    b1, b2 = 1.38, 1.46
    p0 = np.array([0.0, 0.0, 0.0])
    p1 = np.array([math.sin(half) * b1, math.cos(half) * b1, 0.0])
    c.add("C", p0)
    c.add("C", p1)
    c.add("H", p0 + np.array([0, -1.09, 0]))
    c.add("H", p1 + np.array([0, 1.09, 0]))
    c.tv = [np.array([math.sin(half) * (b1 + b2), 0.0, 0.0])]
    return c.repeat(n)


def chains_layer(cell1, gap, nchain=2, tilt=0.9):
    """a layer of parallel chains (chain along x): `nchain` chains per cell along y, spacing `gap` A, every second chain
    shifted by half a repeat along x and by `tilt` A along z."""
    c = Cell()
    for k in range(nchain):
        c.extend(cell1, [0.5 * cell1.tv[0][0] * (k % 2), k * gap, tilt * (k % 2)])
    c.tv = [cell1.tv[0], np.array([0.0, nchain * gap, 0.0])]
    return c


def hex_graphane(n, x="H", r=1.10):
    """chair graphane (CH) / fluorographene (CF) in its hexagonal cell (translation vectors at 60 degrees), n x n."""
    a = 2.54
    t1, t2 = np.array([a, 0, 0.0]), np.array([a / 2, a * math.sqrt(3) / 2, 0.0])
    c = Cell()
    for f, z in (((1 / 3, 1 / 3), 0.23), ((2 / 3, 2 / 3), -0.23)):
        p = f[0] * t1 + f[1] * t2 + np.array([0, 0, z])
        c.add("C", p)
        c.add(x, p + np.array([0, 0, math.copysign(r, z)]))
    c.tv = [t1, t2]
    return c.repeat(n, 0).repeat(n, 1)


def oblique_chains(cell1, gap, slip):
    """two parallel chains per cell (chain along x, as chains_layer) with a second translation vector (slip, 2 gap, 0.4)
    that is not perpendicular to the chain: the next pair of chains is shifted by `slip` A along the chain."""
    c = chains_layer(cell1, gap)
    c.tv = [cell1.tv[0], np.array([slip, 2 * gap, 0.4])]
    return c


def diamond_primitive(n=3):
    """diamond in its primitive (face-centred) cell: translation vectors at 60 degrees, n x n x n."""
    a = 3.567
    t = [np.array(v) * a / 2 for v in ([0, 1, 1], [1, 0, 1], [1, 1, 0])]
    c = Cell()
    c.add("C", [0, 0, 0])
    c.add("C", [a / 4] * 3)
    c.tv = t
    return c.repeat(n, 0).repeat(n, 1).repeat(n, 2)


def monoclinic(a, b, c, beta):
    """cell rows for a monoclinic cell (angle beta between the first and the third vector)."""
    t = math.radians(beta)
    return np.array([[a, 0, 0], [0, b, 0], [c * math.cos(t), 0, c * math.sin(t)]])


def triclinic(a, b, c, alpha, beta, gamma):
    """cell rows for a triclinic cell (alpha between b and c, beta between a and c, gamma between a and b)."""
    al, be, ga = (math.radians(v) for v in (alpha, beta, gamma))
    bx, by = b * math.cos(ga), b * math.sin(ga)
    cx = c * math.cos(be)
    cy = c * (math.cos(al) - math.cos(be) * math.cos(ga)) / math.sin(ga)
    cz = math.sqrt(c * c - cx * cx - cy * cy)
    return np.array([[a, 0, 0], [bx, by, 0], [cx, cy, cz]])


def eight_sites_cell(cell, mol, tilt=35):
    """as eight_sites, in an arbitrary cell (rows are the translation vectors)."""
    pos = []
    for i in range(2):
        for j in range(2):
            for k in range(2):
                r = rotz(90 * ((i + j + k) % 2) + 17 * i) @ rotx(
                    tilt * ((i + 2 * j + k) % 3)
                )
                pos.append(([0.25 + 0.5 * i, 0.25 + 0.5 * j, 0.25 + 0.5 * k], r))
    return molecular_crystal(mol, cell, pos)


CASES = {
    # polymers (one translation vector, at least 7 A long)
    "polyethylene": lambda: polyethylene(3),
    "polyethylene_4": lambda: polyethylene(4),
    "ptfe": lambda: ptfe(3),
    "pvdf": lambda: pvdf(3),
    "pvc": lambda: pvc(2),
    "pvbr": lambda: pvbr(2),
    "pvoh": lambda: pvoh(2),
    "pom": lambda: pom(3),
    "peo": lambda: peo(1),
    "pmi": lambda: pmi(2),
    "polyketone": lambda: polyketone(1),
    "polyacetylene_3": lambda: polyacetylene(3),
    "polyacetylene_4": lambda: polyacetylene(4),
    "hf_chain": lambda: hf_chain(2),
    "water_chain": lambda: water_chain(2),
    "methanol_chain": lambda: methanol_chain(2),
    "polyphosphazene_cl": lambda: polyphosphazene(2),
    "polyphosphazene_f": lambda: polyphosphazene(2, "F", 1.55),
    "polythiophene": lambda: polythiophene(1),
    "ppp": lambda: ppp(2),
    "sulfur_chain": lambda: sulfur_chain(3),
    "polyacrylonitrile": lambda: polyacrylonitrile(2),
    # layers (two translation vectors)
    "graphene_3x2": lambda: graphene(3, 2),
    "graphene_4x2": lambda: graphene(4, 2),
    "graphane_3x2": lambda: graphane(3, 2),
    "fluorographene_3x2": lambda: graphane(3, 2, "F", 1.38),
    "phosphorene_3x2": lambda: phosphorene(3, 2),
    "pe_layer": lambda: chains_layer(polyethylene(3), 4.6),
    "ptfe_layer": lambda: chains_layer(ptfe(3), 5.2),
    "hf_layer": lambda: chains_layer(hf_chain(2), 3.7),
    "water_sheet": lambda: chains_layer(water_chain(2), 3.6),
    "pom_layer": lambda: chains_layer(pom(3), 4.4),
    # crystals (three translation vectors)
    "diamond_2": lambda: diamond(2),
    "methane_crystal": lambda: eight_sites(7.4, METHANE),
    "co2_crystal": lambda: eight_sites(7.2, CO2),
    "n2_crystal": lambda: eight_sites(7.0, N2),
    "chlorine_crystal": lambda: eight_sites(7.6, CL2),
    "hcl_crystal": lambda: eight_sites(7.0, HCL),
    "ammonia_crystal": lambda: eight_sites(7.0, NH3),
    "h2s_crystal": lambda: eight_sites(7.6, H2S),
    "formaldehyde_crystal": lambda: eight_sites(7.4, CH2O),
    "phosphine_crystal": lambda: eight_sites(7.8, PH3),
    "methyl_fluoride_crystal": lambda: eight_sites(7.6, CH3F),
    "hf_crystal": lambda: eight_sites(6.8, HF),
    "water_crystal": lambda: eight_sites(6.8, WATER),
    "pe_crystal": lambda: pe_crystal(),
    # added after the first screen
    "pvf": lambda: pvf(2),
    "pvdc": lambda: pvdc(3),
    "polythioformaldehyde": lambda: polythioformaldehyde(3),
    "polyethylene_sulfide": lambda: polyethylene_sulfide(1),
    "polypropylene": lambda: polypropylene(2),
    "polyacetylene_alt": lambda: polyacetylene_alt(4),
    "polyethylene_5": lambda: polyethylene(5),
    "ptfe_4": lambda: ptfe(4),
    "pvdf_layer": lambda: chains_layer(pvdf(3), 4.9),
    "sulfur_layer": lambda: chains_layer(sulfur_chain(3), 3.8),
    "f2_crystal": lambda: eight_sites(6.8, F2),
    "hbr_crystal": lambda: eight_sites(7.3, HBR),
    "cs2_crystal": lambda: eight_sites(7.8, CS2),
    "ocs_crystal": lambda: eight_sites(7.6, OCS),
    "ethane_crystal": lambda: four_sites(np.diag([7.2, 7.4, 7.6]), ETHANE),
    "methyl_chloride_crystal": lambda: four_sites(np.diag([7.0, 7.2, 7.4]), CH3CL),
    "benzene_crystal": lambda: molecular_crystal(
        BENZENE,
        np.diag([7.4, 7.2, 7.0]),
        [([0.25, 0.25, 0.3], rotx(50)), ([0.75, 0.75, 0.7], rotx(-50) @ rotz(30))],
    ),
    # added 2026-12-08: layers and crystals whose translation vectors are far from perpendicular
    # added 2026-12-08 (v25): hydrogen-bonded molecular crystals (amide, carboxylic acid, urea, alcohol)
    "formamide_crystal": lambda: eight_sites(7.2, FORMAMIDE),
    "formic_acid_crystal": lambda: eight_sites(7.0, FORMIC_ACID),
    "urea_crystal": lambda: four_sites(np.diag([7.0, 7.2, 7.4]), UREA),
    "methanol_crystal": lambda: eight_sites(7.4, METHANOL),
    "formamide_crystal_tric": lambda: eight_sites_cell(triclinic(7.1, 7.2, 7.3, 78, 102, 84), FORMAMIDE),
    "formic_acid_crystal_mono": lambda: eight_sites_cell(monoclinic(7.0, 7.1, 7.2, 110), FORMIC_ACID),
    "urea_crystal_8": lambda: eight_sites(7.6, UREA),
    "graphane_hex_3x3": lambda: hex_graphane(3),
    "fluorographene_hex_3x3": lambda: hex_graphane(3, "F", 1.38),
    "pe_layer_oblique": lambda: oblique_chains(polyethylene(3), 4.6, 4.0),
    "pvdf_layer_oblique": lambda: oblique_chains(pvdf(3), 4.9, -4.4),
    "diamond_primitive_3": lambda: diamond_primitive(3),
    "methane_crystal_mono": lambda: eight_sites_cell(
        monoclinic(7.4, 7.4, 7.6, 108), METHANE
    ),
    "co2_crystal_mono": lambda: eight_sites_cell(monoclinic(7.2, 7.3, 7.4, 115), CO2),
    "water_crystal_tric": lambda: eight_sites_cell(
        triclinic(6.9, 7.0, 7.1, 80, 100, 75), WATER
    ),
    "hcl_crystal_tric": lambda: eight_sites_cell(
        triclinic(7.0, 7.2, 7.1, 70, 105, 110), HCL
    ),
    "ammonia_crystal_rhomb": lambda: eight_sites_cell(
        triclinic(7.2, 7.2, 7.2, 72, 72, 72), NH3
    ),
}


# ------------------------------------------------------------------ running the original program
def fl(block):
    return [float(x.replace("D", "E")) for x in block.split()]


def blk(t, tag):
    m = re.search(
        tag + r"(?:\[\d+\])?=\s*\n(.*?)(?=\n [A-Z_.:/()\-]+[\[=]|\Z)", t, re.S
    )
    return fl(m.group(1)) if m else None


def scal(t, tag):
    m = re.search(tag + r"=\s*(\S+)", t)
    return float(m.group(1).replace("D", "E")) if m else None


def mop_text(kw, title, el, xyz, tv):
    body = "".join(
        f" {e:2s} {v[0]:14.8f} 1 {v[1]:14.8f} 1 {v[2]:14.8f} 1\n"
        for e, v in zip(el, xyz)
    )
    body += "".join(f" Tv {v[0]:14.8f} 0 {v[1]:14.8f} 0 {v[2]:14.8f} 0\n" for v in tv)
    return f"{kw}\n{title}\n\n{body}"


def run_mopac(kw, el, xyz, tv, threads=None, keep=None, timeout=None):
    d = tempfile.mkdtemp()
    open(f"{d}/j.mop", "w").write(mop_text(kw, "x", el, xyz, tv))
    env = ["env", "-i", "PATH=/usr/bin:/bin"] + (
        [f"OMP_NUM_THREADS={threads}"] if threads else []
    )
    try:
        try:
            subprocess.run(
                env + [MOPAC, "j.mop"],
                cwd=d,
                capture_output=True,
                timeout=timeout or TIME_LIMIT,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return {"error": "timeout"}
        out = open(f"{d}/j.out").read() if os.path.exists(f"{d}/j.out") else ""
        if not os.path.exists(f"{d}/j.aux"):
            m = re.search(r"\*\*\s*(.*?)\s*\*\*", out[-3000:]) if out else None
            return {"error": "no aux" + (": " + m.group(1) if m else "")}
        t = open(f"{d}/j.aux").read()
        r = {
            "heat_of_formation": scal(t, "HEAT_OF_FORMATION:KCAL/MOL"),
            "ionization_potential": scal(t, "IONIZATION_POTENTIAL:EV"),
            "atom_charges": blk(t, "ATOM_CHARGES"),
            "gradients": blk(t, "GRADIENTS:KCAL/MOL/ANGSTROM"),
            "x_opt": blk(t, "ATOM_X_OPT:ANGSTROMS"),
            "tv_opt": blk(t, "TRANS_VECTS:ANGSTROMS"),
            "dipole": scal(t, "DIPOLE:DEBYE"),
        }
        if r["heat_of_formation"] is None or r["atom_charges"] is None:
            return {"error": "incomplete aux"}
        bad = [
            w
            for w in (
                "CONVERGERS ARE NOW FORCED ON",
                "UNABLE",
                "FAILED",
                "NOT ACHIEVED",
                "ERROR",
            )
            if w in out
        ]
        if bad:
            r["error"] = "output flags: " + ",".join(bad)
        if keep:
            shutil.copy(f"{d}/j.aux", keep)
            shutil.copy(f"{d}/j.out", keep[:-4] + ".out")
        return r
    finally:
        shutil.rmtree(d, ignore_errors=True)


def rot(seed):
    q = np.random.RandomState(seed).randn(4)
    q /= np.linalg.norm(q)
    a, b, c, d = q
    return np.array(
        [
            [a * a + b * b - c * c - d * d, 2 * (b * c - a * d), 2 * (b * d + a * c)],
            [2 * (b * c + a * d), a * a - b * b + c * c - d * d, 2 * (c * d - a * b)],
            [2 * (b * d - a * c), 2 * (c * d + a * b), a * a - b * b - c * c + d * d],
        ]
    )


def keywords(kind, ntv):
    parts = ["PM7", "1SCF", "GRAD", "AUX(PRECISION=9)", "NOINTER"]
    if ntv == 3:
        parts.append("GEO-OK")
    return " ".join(parts)


def lattice_basis(tv):
    """3 x 3 basis whose first rows are the translation vectors; missing directions are orthogonal to them."""
    t = [np.array(v, float) for v in tv]
    if len(t) == 1:
        a = (
            np.array([0.0, 0.0, 1.0])
            if abs(unit(t[0])[2]) < 0.9
            else np.array([0.0, 1.0, 0.0])
        )
        t.append(unit(np.cross(t[0], a)) * 10.0)
    if len(t) == 2:
        t.append(unit(np.cross(t[0], t[1])) * 10.0)
    return np.array(t)


def wrap_into(x, tv, origin):
    """move every atom by whole translation vectors so that its fractional coordinates along the translation vectors lie
    in [origin, origin + 1); returns the new coordinates and the lattice indices m (x_new = x + m @ tv)."""
    ntv = len(tv)
    basis = lattice_basis(tv)
    f = x @ np.linalg.inv(basis)
    m = -np.floor(f[:, :ntv] - np.asarray(origin)[None, :ntv]).astype(int)
    return x + m @ np.array(tv), m


def shortest_cc(el, x, tv):
    """shortest C-C distance over the images of the neighbouring cells (inf without a C-C pair below 1.7 A)."""
    tv = np.array(tv)
    best = float("inf")
    cells = np.array(np.meshgrid(*[[-1, 0, 1]] * len(tv))).reshape(len(tv), -1).T
    c = [i for i, e in enumerate(el) if e == "C"]
    for a in c:
        for b in c:
            for n in cells:
                if a == b and not n.any():
                    continue
                d = float(np.linalg.norm(x[b] + n @ tv - x[a]))
                if d < 1.7:
                    best = min(best, d)
    return best


def spread(a, b, grads=True):
    s = {}
    for k in LIMITS:
        if k == "gradients" and not grads:
            continue
        if a.get(k) is None or b.get(k) is None:
            s[k] = float("inf")
            continue
        s[k] = float(np.max(np.abs(np.array(a[k], float) - np.array(b[k], float))))
    return s


def process(name, pre_kw="PM7 EF GNORM=2 LET CYCLES=60 AUX(PRECISION=9) NOINTER"):
    cell = CASES[name]()
    el = list(cell.el)
    x0 = np.array(cell.xyz)
    tv0 = np.array(cell.tv)
    ntv = len(tv0)
    n = len(el)
    log = {"name": name, "atoms": n, "ntv": ntv}
    rng = random.Random(10000 + sum(map(ord, name)))
    kw_pre = pre_kw + (" GEO-OK" if ntv == 3 else "")
    # pre-relaxation with the translation vectors fixed
    d = tempfile.mkdtemp()
    body = "".join(
        f" {e:2s} {v[0]:14.8f} 1 {v[1]:14.8f} 1 {v[2]:14.8f} 1\n"
        for e, v in zip(el, x0)
    )
    body += "".join(f" Tv {v[0]:14.8f} 0 {v[1]:14.8f} 0 {v[2]:14.8f} 0\n" for v in tv0)
    open(f"{d}/p.mop", "w").write(f"{kw_pre}\npre\n\n{body}")
    try:
        subprocess.run(
            ["env", "-i", "PATH=/usr/bin:/bin", MOPAC, "p.mop"],
            cwd=d,
            capture_output=True,
            timeout=TIME_LIMIT,
            check=False,
        )
        t = open(f"{d}/p.aux").read() if os.path.exists(f"{d}/p.aux") else ""
    except subprocess.TimeoutExpired:
        t = ""
    shutil.rmtree(d, ignore_errors=True)
    xr = blk(t, "ATOM_X_OPT:ANGSTROMS") if t else None
    if xr is None and t:
        # the cycle limit was reached: the last geometry of the optimization
        blocks = re.findall(
            r"ATOM_X_UPDATED:ANGSTROMS\[\d+\]=\s*\n(.*?)(?=\n [A-Z_.:/()\-]+[\[=]|\Z)",
            t,
            re.S,
        )
        xr = fl(blocks[-1]) if blocks else None
    if xr is None or len(xr) != 3 * n:
        log["dropped"] = "pre-relaxation failed"
        return log, None
    xr = np.array(xr).reshape(-1, 3)
    x = xr + np.array([[rng.gauss(0, 0.03) for _ in range(3)] for _ in xr])
    tv = tv0 + np.array([[rng.gauss(0, 0.02) for _ in range(3)] for _ in tv0])
    # the reference input lists every atom inside one cell (fractional coordinates in [-0.05, 0.95))
    x, _ = wrap_into(x, tv, np.full(3, -0.05))
    basis = lattice_basis(tv)
    vol = abs(np.linalg.det(basis))
    log["face_distances"] = [
        float(vol / np.linalg.norm(np.cross(basis[(k + 1) % 3], basis[(k + 2) % 3])))
        for k in range(ntv)
    ]
    short = shortest_cc(el, x, tv)
    log["shortest_cc"] = short
    if short < 1.34:
        # the original's C-C triple-bond term (bonded C-C closer than 1.33 A) uses the coordinates without images
        log["dropped"] = f"bonded C-C distance {short:.3f} A (triple-bond term active)"
        return log, None
    kw = keywords("sp", ntv)
    keep = f"/tmp/keep_{name}.aux"
    ref = run_mopac(kw, el, x, tv, keep=keep)
    if "error" in ref:
        log["dropped"] = "reference run: " + ref["error"]
        return log, None
    variants = {}
    for s in (1, 2):
        r = rot(s)
        shift = np.array([0.7, -1.3, 0.4]) * s
        variants[f"rot{s}"] = (x @ r.T + shift, tv @ r.T, None)
    variants["trans"] = (x + np.array([1.37, -0.61, 2.03]), tv, None)
    for k, org in enumerate(
        (np.array([0.37, 0.61, 0.23]), np.array([0.71, 0.29, 0.83]))
    ):
        xs, m = wrap_into(x, tv, org - 0.05)
        variants[f"shift{k + 1}"] = (xs, tv, m)
    runs = {}
    for v, (xv, tvv, _) in variants.items():
        runs[v] = run_mopac(kw, el, xv, tvv)
    runs["one"] = run_mopac(kw, el, x, tv, threads=1)
    runs["again"] = run_mopac(kw, el, x, tv)
    for v, r in runs.items():
        if "error" in r:
            log["dropped"] = f"{v} run: " + r["error"]
            return log, None
    worst = {}
    per = {}
    for v, r in runs.items():
        s = spread(ref, r, grads=not v.startswith("rot"))
        per[v] = s
        for k, val in s.items():
            worst[k] = max(worst.get(k, 0.0), val)
    # rotated copies: gradient norm (frame independent up to the forward-difference error)
    gn = [float(np.linalg.norm(runs[v]["gradients"])) for v in ("rot1", "rot2")]
    log["rot_gnorm_spread"] = max(
        abs(a - float(np.linalg.norm(ref["gradients"]))) for a in gn
    )
    log["spread"] = worst
    log["per_variant"] = per
    log["gnorm"] = float(np.linalg.norm(ref["gradients"]))
    over = [k for k, v in worst.items() if v > 0.5 * LIMITS[k]]
    if over:
        log["dropped"] = "moves by more than half the limit: " + ",".join(over)
        return log, None
    rec = {
        "kind": "pbc",
        "elements": el,
        "keywords": kw,
        "n_translation_vectors": ntv,
        "heat_of_formation": ref["heat_of_formation"],
        "gradients": ref["gradients"],
        "atom_charges": ref["atom_charges"],
        "ionization_potential": ref["ionization_potential"],
    }
    return log, (rec, mop_text(kw, "pbc_" + name, el, x, tv), keep)


# Selection (2026-12-07) from the 51 of 63 candidates that passed every check: one case per system; a system that is visible is
# not hidden, and of the systems that differ only by the number of repeat units in the cell (polyethylene with 3, 4, 5
# CH2-CH2 units, PTFE with 3 and 4) one is used; the water sheet (a layer of the visible water chain), the HF layer and
# the sulfur layer (layers of hidden chains) are left out.
# Added 2026-12-08: the oblique layers and non-orthogonal crystals (hexagonal graphane and fluorographene, an oblique PVDF
# layer, primitive diamond, monoclinic methane and CO2, triclinic water and HCl, rhombohedral ammonia; the oblique
# polyethylene layer failed the screen) are all hidden: every earlier cell had translation vectors within 0.6 degrees
# of perpendicular.
VISIBLE = {
    "polyethylene",
    "water_chain",
    "pe_layer",
    "n2_crystal",
    "methyl_chloride_crystal",
}
NOT_USED = {
    "polyethylene_4",
    "polyethylene_5",
    "ptfe_4",
    "water_sheet",
    "hf_layer",
    "sulfur_layer",
}


def select():
    """Copy the pool into /out/visible (with the AUX file of the original) and /out/hidden (.mop and .json only)."""
    names = sorted(d[4:] for d in os.listdir(f"{OUT}/pool"))
    count = {"visible": 0, "hidden": 0}
    for name in names:
        if name in NOT_USED:
            continue
        group = "visible" if name in VISIBLE else "hidden"
        src = f"{OUT}/pool/pbc_{name}/pbc_{name}"
        dst = f"{OUT}/{group}/pbc_{name}"
        os.makedirs(dst, exist_ok=True)
        for ext in ("mop", "json") + (("aux",) if group == "visible" else ()):
            shutil.copy(f"{src}.{ext}", f"{dst}/pbc_{name}.{ext}")
        count[group] += 1
    print(count)


def main():
    os.makedirs(OUT, exist_ok=True)
    if len(sys.argv) > 2 and sys.argv[2] == "select":
        select()
        return
    only = sys.argv[2].split(",") if len(sys.argv) > 2 else None
    names = sorted(only or CASES)
    with ThreadPoolExecutor(WORKERS) as ex:
        results = list(ex.map(process, names))
    logs = []
    for name, (log, res) in zip(names, results):
        if res is not None:
            rec, mop, aux = res
            d = f"{OUT}/pool/pbc_{name}"
            os.makedirs(d, exist_ok=True)
            open(f"{d}/pbc_{name}.mop", "w").write(mop)
            json.dump(rec, open(f"{d}/pbc_{name}.json", "w"), indent=1)
            shutil.copy(aux, f"{d}/pbc_{name}.aux")
            shutil.copy(aux[:-4] + ".out", f"{d}/pbc_{name}.out")
            log["kept"] = True
        status = "passes" if res is not None else "DROPPED " + log["dropped"]
        sp = log.get("spread", {})
        print(
            f"{name:28s} {log['atoms']:4d} atoms  {status}  "
            + " ".join(f"{k[:6]}={v:.1e}" for k, v in sp.items()),
            flush=True,
        )
        logs.append(log)
    tag = "_".join(names) if only and len(names) < 4 else ("subset" if only else "all")
    json.dump(logs, open(f"{OUT}/generation_log_{tag}.json", "w"), indent=1)


if __name__ == "__main__":
    main()
