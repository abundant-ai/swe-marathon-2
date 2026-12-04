"""Build the area-7 (elements with d orbitals) references with the original MOPAC. Run inside the mopac-linref image:

  docker run --rm -v <task>/scripts:/scripts:ro -v <out>:/out mopac-linref python3 /scripts/make_step7.py /out

Elements (PM7, natorb = 9): main group Al, Si, As, I; transition metals Ti, Fe, Co, Ni, Cu, Zr, Mo, Pd, Ag.
For every candidate molecule: geometry from an internal builder, relaxed once by the original program (loose EF) and
perturbed with seeded noise; then the original program is run on it (the reference) and, to test the reference,
on 3 rotated and translated copies, again unchanged, and again with one OpenMP thread. A candidate is dropped (and the
reason logged to /out/generation_log.json, names and spreads only) when
  * the original did not finish, printed an error, or had to switch on its fallback convergers ("ALL CONVERGERS ARE
    NOW FORCED ON": the SCF path of those runs is chaotic and not reproducible from the problem statement), or
  * any quantity moves between the copies by more than half of its verifier tolerance (single points: heat 1e-3,
    charges 5e-4, IP 5e-4, dipole 1e-3; optimizations: heat 5e-3, interatomic distances 3e-3, charges 1e-3, IP 1e-3,
    dipole 1e-3; the gradients of single points are not compared between frames because the original's forward
    difference depends on the frame by about 0.02 kcal/mol/A, the reference is the value in the input frame), or the
    repeated runs (same input, one thread) are not identical to 1e-9 (heat) / half the smallest tolerance.
Output layout: /out/{visible,hidden}/<case>/<case>.{mop,json,aux} (aux only for visible cases).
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

TD = np.array([[1, 1, 1], [1, -1, -1], [-1, 1, -1], [-1, -1, 1]]) / math.sqrt(3)
OH = np.array(
    [[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]], float
)
SQP = OH[:4]
TRI = np.array([[1, 0, 0], [-0.5, math.sqrt(3) / 2, 0], [-0.5, -math.sqrt(3) / 2, 0]])
LIN = np.array([[0, 0, 1], [0, 0, -1]], float)
Z = np.array([0.0, 0.0, 1.0])


# ------------------------------------------------------------------ geometry builders
def unit(v):
    return np.asarray(v, float) / np.linalg.norm(v)


def perp(v):
    v = unit(v)
    a = np.array([0.3, 0.5, 0.8]) if abs(v[0]) < 0.9 else np.array([0.0, 1.0, 0.1])
    p = unit(np.cross(v, a))
    return p, np.cross(v, p)


def cone(pos, axis, n, r, el, phase=0.0, angle=109.5):
    """n atoms of element el at distance r from pos, at `angle` degrees from the axis (the bond back to the rest)."""
    axis = unit(axis)
    p1, p2 = perp(axis)
    out = []
    for k in range(n):
        a = math.radians(phase + 360.0 * k / n)
        d = axis * math.cos(math.radians(angle)) + math.sin(math.radians(angle)) * (
            math.cos(a) * p1 + math.sin(a) * p2
        )
        out.append((el, pos + r * d))
    return out


class M:
    def __init__(self, center=None, el=None):
        self.el, self.xyz = [], []
        if center:
            self.add(center, [0, 0, 0])

    def add(self, el, pos):
        self.el.append(el)
        self.xyz.append(np.array(pos, float))
        return len(self.el) - 1

    def ligands(self, c, lig, dirs, r):
        for d in dirs:
            self.add(lig, np.array(self.xyz[c]) + r * unit(d))
        return self

    def methyl(self, c, axis, r_cx=None, el="C", rch=1.09, phase=0.0):
        """CH3 on atom c along `axis` (unit-ish direction from the metal)."""
        base = np.array(self.xyz[c]) + (r_cx or 1.9) * unit(axis)
        k = self.add(el, base)
        for e, p in cone(base, -unit(axis), 3, rch, "H", phase):
            self.add(e, p)
        return k

    def diatomic_ligand(self, c, a, b, d, r1, r2):
        base = np.array(self.xyz[c]) + r1 * unit(d)
        self.add(a, base)
        self.add(b, base + r2 * unit(d))


def ax(center, lig, dirs, r):
    return M(center).ligands(0, lig, dirs, r)


def mixed(center, ligs, dirs, rs):
    m = M(center)
    for lg, d, r in zip(ligs, dirs, rs):
        m.add(lg, r * unit(d))
    return m


def carbonyl(center, dirs, r, rco=1.15, c="C", o="O"):
    m = M(center)
    for d in dirs:
        m.diatomic_ligand(0, c, o, d, r, rco)
    return m


def methylmetal(center, n_me, other, r_m, r_x, rest=None):
    m = M(center)
    for k, d in enumerate(TD):
        if k < n_me:
            m.methyl(0, d, r_m, phase=20 * k)
        else:
            m.add(other, r_x * unit(d))
    return m


def disiloxane():
    m = M("O")
    for s in (-1, 1):
        d = unit([s * math.sin(math.radians(72)), 0, math.cos(math.radians(72))])
        k = m.add("Si", 1.64 * d)
        for e, p in cone(np.array(m.xyz[k]), -d, 3, 1.48, "H", 30 if s > 0 else 90):
            m.add(e, p)
    return m


def iodobenzene():
    m = M()
    for k in range(6):
        a = math.radians(60 * k)
        m.add("C", [1.40 * math.cos(a), 1.40 * math.sin(a), 0])
    for k in range(1, 6):
        a = math.radians(60 * k)
        m.add("H", [2.49 * math.cos(a), 2.49 * math.sin(a), 0])
    m.add("I", [3.50, 0, 0])
    return m


def cf3i():
    m = M("C")
    m.add("I", [0, 0, 2.14])
    for e, p in cone(np.zeros(3), Z, 3, 1.33, "F", 0, 109.5):
        m.add(e, p)
    return m


def ch3i():
    m = M("C")
    m.add("I", [0, 0, 2.14])
    for e, p in cone(np.zeros(3), Z, 3, 1.09, "H", 0, 109.5):
        m.add(e, p)
    return m


def linear(*parts):
    m = M()
    z = 0.0
    for el, gap in parts:
        z += gap
        m.add(el, [0, 0, z])
    return m


def tmx_cn(metal, r1, rcn=1.16):
    return linear((metal, 0.0), ("C", r1), ("N", rcn))


def ash_me3():
    m = M("As")
    for k, d in enumerate(TD[:3]):
        m.methyl(0, d, 1.95, phase=40 * k)
    return m


def alme3():
    m = M("Al")
    for k, d in enumerate(TRI):
        m.methyl(0, d, 1.96, phase=30 * k)
    return m


def ml_oxo_cl(metal, n_o, ro, rcl, extra_charge=0):
    m = M(metal)
    for k, d in enumerate(TD):
        if k < n_o:
            m.add("O", ro * d)
        else:
            m.add("Cl", rcl * d)
    return m


def _mecu():
    m = M("Cu")
    m.methyl(0, Z, 1.90)
    return m


def _hco4():
    m = carbonyl("Co", TD, 1.80)
    return m


def _moof4():
    m = M("Mo")
    m.add("O", [0, 0, 1.66])
    for d in SQP:
        m.add("F", 1.85 * unit(d + np.array([0, 0, -0.35])))
    return m


# name -> (builder, charge, multiplicity keyword or "", kind)
S1 = ""
CASES = {
    # ---- main group with d orbitals
    "sih4": (lambda: ax("Si", "H", TD, 1.48), 0, S1, "sp"),
    "sih3cl": (
        lambda: mixed("Si", ["Cl", "H", "H", "H"], TD, [2.05, 1.48, 1.48, 1.48]),
        0,
        S1,
        "sp",
    ),
    "sihcl3": (
        lambda: mixed("Si", ["H", "Cl", "Cl", "Cl"], TD, [1.48, 2.05, 2.05, 2.05]),
        0,
        S1,
        "sp",
    ),
    "sicl4": (lambda: ax("Si", "Cl", TD, 2.05), 0, S1, "sp"),
    "sif4": (lambda: ax("Si", "F", TD, 1.57), 0, S1, "sp"),
    "tetramethylsilane": (lambda: methylmetal("Si", 4, "Cl", 1.87, 2.0), 0, S1, "opt"),
    "disiloxane": (disiloxane, 0, S1, "sp"),
    "pentafluorosilicate": (
        lambda: M("Si").ligands(0, "F", np.vstack([LIN, TRI]), 1.65),
        -1,
        S1,
        "sp",
    ),
    "alf3": (lambda: ax("Al", "F", TRI, 1.63), 0, S1, "sp"),
    "alh3": (lambda: ax("Al", "H", TRI, 1.58), 0, S1, "sp"),
    "alh4_minus": (lambda: ax("Al", "H", TD, 1.64), -1, S1, "sp"),
    "alcl": (lambda: linear(("Al", 0.0), ("Cl", 2.13)), 0, S1, "sp"),
    "alcl4_minus": (lambda: ax("Al", "Cl", TD, 2.16), -1, S1, "sp"),
    "trimethylaluminium": (alme3, 0, S1, "sp"),
    "alf4_minus": (lambda: ax("Al", "F", TD, 1.72), -1, S1, "opt"),
    "arsine": (lambda: ax("As", "H", TD[:3], 1.52), 0, S1, "sp"),
    "arsenic_trichloride": (lambda: ax("As", "Cl", TD[:3], 2.17), 0, S1, "sp"),
    "arsenic_trifluoride": (lambda: ax("As", "F", TD[:3], 1.74), 0, S1, "sp"),
    "arsonium": (lambda: ax("As", "H", TD, 1.50), 1, S1, "sp"),
    "trimethylarsine": (ash_me3, 0, S1, "opt"),
    "hydrogen_iodide": (lambda: linear(("H", 0.0), ("I", 1.61)), 0, S1, "sp"),
    "iodine": (lambda: linear(("I", 0.0), ("I", 2.67)), 0, S1, "sp"),
    "iodine_monochloride": (lambda: linear(("I", 0.0), ("Cl", 2.32)), 0, S1, "sp"),
    "iodine_monobromide": (lambda: linear(("I", 0.0), ("Br", 2.47)), 0, S1, "sp"),
    "iodobenzene": (iodobenzene, 0, S1, "sp"),
    "trifluoroiodomethane": (cf3i, 0, S1, "sp"),
    "iodomethane": (ch3i, 0, S1, "sp"),
    "iodomethane_opt": (ch3i, 0, S1, "opt"),
    "iodine_cation": (lambda: linear(("I", 0.0), ("I", 2.60)), 1, "UHF DOUBLET", "sp"),
    # ---- transition metals
    "titanium_tetrachloride": (lambda: ax("Ti", "Cl", TD, 2.17), 0, S1, "sp"),
    "titanium_tetrafluoride": (lambda: ax("Ti", "F", TD, 1.76), 0, S1, "sp"),
    "titanium_trichloride": (lambda: ax("Ti", "Cl", TRI, 2.20), 0, "UHF DOUBLET", "sp"),
    "titanium_dichloride": (
        lambda: ax("Ti", "Cl", np.array([[1, 0, 0.4], [-1, 0, 0.4]]), 2.2),
        0,
        "UHF TRIPLET",
        "sp",
    ),
    "methyltitanium_trichloride": (
        lambda: methylmetal("Ti", 1, "Cl", 2.1, 2.17),
        0,
        S1,
        "sp",
    ),
    "tetramethyltitanium": (
        lambda: methylmetal("Ti", 4, "Cl", 2.1, 2.17),
        0,
        S1,
        "opt",
    ),
    "dimethyltitanium_dichloride": (
        lambda: methylmetal("Ti", 2, "Cl", 2.05, 2.17),
        0,
        S1,
        "sp",
    ),
    "iron_dichloride": (lambda: ax("Fe", "Cl", LIN, 2.15), 0, S1, "sp"),
    "iron_trichloride": (lambda: ax("Fe", "Cl", TRI, 2.12), 0, "UHF DOUBLET", "sp"),
    "iron_trichloride_sextet": (
        lambda: ax("Fe", "Cl", TRI, 2.14),
        0,
        "UHF SEXTET",
        "sp",
    ),
    "tetrachloroferrate": (lambda: ax("Fe", "Cl", TD, 2.20), -1, "UHF SEXTET", "sp"),
    "iron_dihydride": (lambda: ax("Fe", "H", LIN, 1.6), 0, "UHF TRIPLET", "sp"),
    "iron_dihydride_quintet": (
        lambda: ax("Fe", "H", LIN, 1.65),
        0,
        "UHF QUINTET",
        "sp",
    ),
    "iron_difluoride": (lambda: ax("Fe", "F", LIN, 1.75), 0, S1, "opt"),
    "cobalt_dichloride": (lambda: ax("Co", "Cl", LIN, 2.12), 0, "UHF QUARTET", "sp"),
    "cobalt_trichloride": (lambda: ax("Co", "Cl", TRI, 2.15), 0, "UHF TRIPLET", "sp"),
    "cobalt_hydride": (
        lambda: linear(("Co", 0.0), ("H", 1.55)),
        0,
        "UHF TRIPLET",
        "sp",
    ),
    "nickel_dichloride": (lambda: ax("Ni", "Cl", LIN, 2.10), 0, S1, "sp"),
    "nickel_dichloride_opt": (lambda: ax("Ni", "Cl", LIN, 2.10), 0, S1, "opt"),
    "nickel_dihydride": (lambda: ax("Ni", "H", LIN, 1.5), 0, S1, "sp"),
    "tetrachloronickelate": (lambda: ax("Ni", "Cl", SQP, 2.2), -2, S1, "sp"),
    "nickel_tetracarbonyl": (lambda: carbonyl("Ni", TD, 1.84), 0, S1, "sp"),
    "nickel_tetracarbonyl_opt": (lambda: carbonyl("Ni", TD, 1.84), 0, S1, "opt"),
    "copper_hydride": (lambda: linear(("Cu", 0.0), ("H", 1.5)), 0, S1, "sp"),
    "copper_chloride": (lambda: linear(("Cu", 0.0), ("Cl", 2.05)), 0, S1, "sp"),
    "copper_chloride_opt": (lambda: linear(("Cu", 0.0), ("Cl", 2.05)), 0, S1, "opt"),
    "copper_fluoride": (lambda: linear(("Cu", 0.0), ("F", 1.75)), 0, S1, "sp"),
    "copper_dichloride": (lambda: ax("Cu", "Cl", LIN, 2.10), 0, "UHF DOUBLET", "sp"),
    "dichlorocuprate": (lambda: ax("Cu", "Cl", LIN, 2.10), -1, S1, "sp"),
    "copper_cyanide": (lambda: tmx_cn("Cu", 1.85), 0, S1, "sp"),
    "methylcopper": (lambda: _mecu(), 0, S1, "sp"),
    "zirconium_tetrachloride": (lambda: ax("Zr", "Cl", TD, 2.33), 0, S1, "sp"),
    "zirconium_tetrafluoride": (lambda: ax("Zr", "F", TD, 1.92), 0, S1, "sp"),
    "dimethylzirconium_dichloride": (
        lambda: methylmetal("Zr", 2, "Cl", 2.2, 2.33),
        0,
        S1,
        "sp",
    ),
    "zirconium_trichloride": (
        lambda: ax("Zr", "Cl", TRI, 2.35),
        0,
        "UHF DOUBLET",
        "sp",
    ),
    "molybdenum_hexacarbonyl": (lambda: carbonyl("Mo", OH, 2.06), 0, S1, "sp"),
    "molybdenum_hexacarbonyl_opt": (lambda: carbonyl("Mo", OH, 2.06), 0, S1, "opt"),
    "molybdate": (lambda: ax("Mo", "O", TD, 1.77), -2, S1, "sp"),
    "molybdenum_dioxodichloride": (lambda: ml_oxo_cl("Mo", 2, 1.70, 2.28), 0, S1, "sp"),
    "molybdenum_hexafluoride": (lambda: ax("Mo", "F", OH, 1.83), 0, S1, "sp"),
    "palladium_dichloride": (lambda: ax("Pd", "Cl", LIN, 2.20), 0, S1, "sp"),
    "tetrachloropalladate": (lambda: ax("Pd", "Cl", SQP, 2.30), -2, S1, "sp"),
    "palladium_dihydride": (lambda: ax("Pd", "H", LIN, 1.55), 0, S1, "sp"),
    "palladium_carbonyl": (lambda: carbonyl("Pd", LIN[:1], 1.90), 0, S1, "sp"),
    "silver_chloride": (lambda: linear(("Ag", 0.0), ("Cl", 2.28)), 0, S1, "sp"),
    "silver_hydride": (lambda: linear(("Ag", 0.0), ("H", 1.62)), 0, S1, "sp"),
    "silver_fluoride": (lambda: linear(("Ag", 0.0), ("F", 1.98)), 0, S1, "sp"),
    "silver_cyanide": (lambda: tmx_cn("Ag", 2.05), 0, S1, "sp"),
    # open-shell and ionic additions
    "titanium_trifluoride": (lambda: ax("Ti", "F", TRI, 1.80), 0, "UHF DOUBLET", "sp"),
    "zirconium_trifluoride": (lambda: ax("Zr", "F", TRI, 1.95), 0, "UHF DOUBLET", "sp"),
    "palladium_hydride": (
        lambda: linear(("Pd", 0.0), ("H", 1.55)),
        0,
        "UHF DOUBLET",
        "sp",
    ),
    "copper_difluoride": (lambda: ax("Cu", "F", LIN, 1.75), 0, "UHF DOUBLET", "sp"),
    "iron_chloride_cation": (
        lambda: linear(("Fe", 0.0), ("Cl", 2.10)),
        1,
        "UHF TRIPLET",
        "sp",
    ),
    "nickel_chloride_cation": (
        lambda: linear(("Ni", 0.0), ("Cl", 2.05)),
        1,
        "UHF TRIPLET",
        "sp",
    ),
    "copper_chloride_cation": (
        lambda: linear(("Cu", 0.0), ("Cl", 2.10)),
        1,
        "UHF DOUBLET",
        "sp",
    ),
    "molybdenum_pentachloride": (
        lambda: M("Mo").ligands(0, "Cl", np.vstack([LIN, TRI]), 2.30),
        0,
        "UHF DOUBLET",
        "sp",
    ),
    "silyl_radical": (lambda: ax("Si", "H", TD[:3], 1.48), 0, "UHF DOUBLET", "sp"),
    "silylene_triplet": (
        lambda: ax("Si", "H", np.array([[0.5, 0, 0.8], [-0.5, 0, 0.8]]), 1.50),
        0,
        "UHF TRIPLET",
        "sp",
    ),
    "arsino_radical": (
        lambda: ax("As", "H", np.array([[0.7, 0, 0.7], [-0.7, 0, 0.7]]), 1.53),
        0,
        "UHF DOUBLET",
        "sp",
    ),
    "iodine_monoxide": (
        lambda: linear(("I", 0.0), ("O", 1.87)),
        0,
        "UHF DOUBLET",
        "sp",
    ),
    "iodine_pentafluoride_minus": (
        lambda: ax("I", "F", np.vstack([LIN, SQP[:2]]), 1.95),
        -1,
        S1,
        "sp",
    ),
    "aluminium_hydroxide_h2": (
        lambda: ax("Al", "H", TRI[:2], 1.60),
        0,
        "UHF DOUBLET",
        "sp",
    ),
    "iron_trifluoride_sextet": (
        lambda: ax("Fe", "F", TRI, 1.78),
        0,
        "UHF SEXTET",
        "sp",
    ),
    "iron_difluoride_singlet": (lambda: ax("Fe", "F", LIN, 1.75), 0, S1, "sp"),
    "iron_monofluoride": (
        lambda: linear(("Fe", 0.0), ("F", 1.80)),
        0,
        "UHF SEXTET",
        "sp",
    ),
    "tetrafluoroferrate": (lambda: ax("Fe", "F", TD, 1.82), -1, "UHF SEXTET", "sp"),
    "iron_trichloride_opt": (lambda: ax("Fe", "Cl", TRI, 2.14), 0, "UHF SEXTET", "opt"),
    "cobalt_difluoride": (lambda: ax("Co", "F", LIN, 1.75), 0, "UHF QUARTET", "sp"),
    "cobalt_monofluoride": (
        lambda: linear(("Co", 0.0), ("F", 1.75)),
        0,
        "UHF TRIPLET",
        "sp",
    ),
    "cobalt_trifluoride": (lambda: ax("Co", "F", TRI, 1.75), 0, "UHF TRIPLET", "sp"),
    "tetrafluorocobaltate": (lambda: ax("Co", "F", TD, 1.85), -2, "UHF QUARTET", "sp"),
    "cobalt_tetracarbonyl_cation": (_hco4, 1, "UHF DOUBLET", "sp"),
    "molybdenum_trioxide": (lambda: ax("Mo", "O", TRI, 1.70), 0, S1, "sp"),
    "molybdenum_tetrachloride": (lambda: ax("Mo", "Cl", TD, 2.25), 0, S1, "sp"),
    "molybdenum_oxotetrafluoride": (_moof4, 0, S1, "sp"),
    "silver_fluoride_opt": (lambda: linear(("Ag", 0.0), ("F", 1.98)), 0, S1, "opt"),
    "iodine_monochloride_opt": (lambda: linear(("I", 0.0), ("Cl", 2.32)), 0, S1, "opt"),
    "zirconium_tetrafluoride_opt": (lambda: ax("Zr", "F", TD, 1.92), 0, S1, "opt"),
    "titanium_trifluoride_opt": (
        lambda: ax("Ti", "F", TRI, 1.80),
        0,
        "UHF DOUBLET",
        "opt",
    ),
    "dicyanoargentate": (lambda: M("Ag").ligands(0, "C", LIN, 2.05), -1, S1, "sp"),
}


VISIBLE = {
    "sih4",
    "iodomethane",
    "titanium_tetrachloride",
    "copper_chloride",
    "nickel_tetracarbonyl_opt",
    "titanium_dichloride",
}

# Hidden set: 37 of the cases that pass every check (the others are kept out so that no molecule appears both as a single
# point and as an optimization, and to keep the area at a size comparable to the others).
HIDDEN = {
    # single points
    "alcl",
    "alf3",
    "sif4",
    "pentafluorosilicate",
    "silyl_radical",
    "silylene_triplet",
    "arsino_radical",
    "arsonium",
    "iodobenzene",
    "iodine_cation",
    "trifluoroiodomethane",
    "titanium_trifluoride",
    "methyltitanium_trichloride",
    "iron_monofluoride",
    "iron_trifluoride_sextet",
    "tetrafluoroferrate",
    "cobalt_difluoride",
    "tetrachloronickelate",
    "copper_chloride_cation",
    "copper_cyanide",
    "dichlorocuprate",
    "zirconium_trifluoride",
    "dimethylzirconium_dichloride",
    "molybdate",
    "molybdenum_dioxodichloride",
    "molybdenum_oxotetrafluoride",
    "palladium_carbonyl",
    "palladium_dichloride",
    "silver_chloride",
    "silver_cyanide",
    # optimizations
    "alf4_minus",
    "iron_difluoride",
    "iron_trichloride_opt",
    "nickel_dichloride_opt",
    "silver_fluoride_opt",
    "zirconium_tetrafluoride_opt",
    "iodine_monochloride_opt",
}

NAMES = {k: "d_" + k for k in CASES}

# ------------------------------------------------------------------ running the original program
# Verifier tolerances of the area (tests/verify_core.py: DSP, DOPT).  Chosen from the rotation spread of the original
# program's own single points, which is far above the area-1 values for many d-element molecules (SCF stop point).
SP_TOL = {
    "heat_of_formation": 1e-3,
    "gradients": 5e-3,
    "atom_charges": 5e-4,
    "ionization_potential": 5e-4,
    "dipole": 1e-3,
}
OPT_TOL = {
    "heat_of_formation": 5e-3,
    "geometry": 3e-3,
    "atom_charges": 1e-3,
    "ionization_potential": 1e-3,
    "dipole": 1e-3,
}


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


def run_mopac(kw, el, xyz, threads=None, keep=None):
    d = tempfile.mkdtemp()
    body = "".join(
        f" {e} {v[0]:.8f} 1 {v[1]:.8f} 1 {v[2]:.8f} 1\n" for e, v in zip(el, xyz)
    )
    open(f"{d}/j.mop", "w").write(f"{kw}\nx\n\n{body}")
    env = ["env", "-i", "PATH=/usr/bin:/bin"] + (
        [f"OMP_NUM_THREADS={threads}"] if threads else []
    )
    try:
        subprocess.run(
            env + [MOPAC, "j.mop"], cwd=d, capture_output=True, timeout=900, check=False
        )
        out = open(f"{d}/j.out").read() if os.path.exists(f"{d}/j.out") else ""
        if not os.path.exists(f"{d}/j.aux"):
            return {"error": "no aux"}
        t = open(f"{d}/j.aux").read()
        r = {
            "heat_of_formation": scal(t, "HEAT_OF_FORMATION:KCAL/MOL"),
            "ionization_potential": scal(t, "IONIZATION_POTENTIAL:EV"),
            "dipole": scal(t, "DIPOLE:DEBYE"),
            "atom_charges": blk(t, "ATOM_CHARGES"),
            "gradients": blk(t, "GRADIENTS:KCAL/MOL/ANGSTROM"),
            "x_opt": blk(t, "ATOM_X_OPT:ANGSTROMS"),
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


def dist(x):
    x = np.array(x, float).reshape(-1, 3)
    return np.linalg.norm(x[:, None] - x[None], axis=-1)


def keywords(charge, mult, kind):
    parts = ["PM7"]
    if charge:
        parts.append(f"CHARGE={charge}")
    if mult:
        parts.append(mult)
    if kind == "sp":
        parts += ["1SCF", "GRAD", "AUX(PRECISION=9)", "NOINTER", "XYZ"]
    else:
        parts += [
            "PRECISE",
            "EF",
            "GNORM=0.01",
            "AUX(PRECISION=9)",
            "NOINTER",
            "XYZ",
            "T=1200",
        ]
    return " ".join(parts)


def spread(a, b, kind, rmat=None):
    """Largest difference per quantity between two runs; rmat is not None for a rotated copy, whose gradients are not
    comparable (see the module docstring)."""
    s = {}
    tol = SP_TOL if kind == "sp" else OPT_TOL
    for k in tol:
        if k == "geometry":
            s[k] = float(np.max(np.abs(dist(a["x_opt"]) - dist(b["x_opt"]))))
        elif k in a and k in b and a[k] is not None:
            bv = np.array(b[k])
            if k == "gradients" and rmat is not None:
                continue
            s[k] = float(np.max(np.abs(np.array(a[k]) - bv)))
    return s


def process(name):
    builder, charge, mult, kind = CASES[name]
    m = builder()
    el = list(m.el)
    x0 = np.array(m.xyz)
    rng = random.Random(7000 + sum(map(ord, name)))
    log = {"name": name, "kind": kind}
    # relax once (loose) with the original program, then perturb
    pre = run_mopac(
        keywords(charge, mult, "opt").replace("GNORM=0.01", "GNORM=0.5"), el, x0
    )
    if "x_opt" not in pre or pre.get("x_opt") is None:
        log["dropped"] = "pre-relaxation failed: " + str(pre.get("error"))
        return log, None
    xr = np.array(pre["x_opt"]).reshape(-1, 3)
    sigma = 0.03 if kind == "sp" else 0.07
    x = xr + np.array([[rng.gauss(0, sigma) for _ in range(3)] for _ in xr])
    kw = keywords(charge, mult, kind)
    ref = run_mopac(kw, el, x, keep="/tmp/keep_" + name + ".aux")
    if "error" in ref:
        log["dropped"] = "reference run: " + ref["error"]
        return log, None
    runs = [
        run_mopac(kw, el, x @ rot(s).T + np.array([0.3, -0.2, 0.1])) for s in (1, 2, 3)
    ]
    again = run_mopac(kw, el, x)
    one = run_mopac(kw, el, x, threads=1)
    for r in runs + [again, one]:
        if "error" in r:
            log["dropped"] = "rotated/repeated run: " + r["error"]
            return log, None
    tol = SP_TOL if kind == "sp" else OPT_TOL
    worst = {}
    for r, sd in zip(runs, (1, 2, 3)):
        for k, v in spread(ref, r, kind, rot(sd)).items():
            worst[k] = max(worst.get(k, 0.0), v)
    rep = max(spread(ref, again, kind).values())
    thr = max(spread(ref, one, kind).values())
    log["rotation_spread"] = worst
    log["repeat_spread"] = rep
    log["one_thread_spread"] = thr
    over = [k for k, v in worst.items() if v > 0.5 * tol[k]]
    if over:
        log["dropped"] = (
            "moves under rotation by more than half the tolerance: " + ",".join(over)
        )
        return log, None
    if rep > 1e-9 or thr > 0.5 * min(tol.values()):
        log["dropped"] = f"not reproducible (repeat {rep:.1e}, one thread {thr:.1e})"
        return log, None
    rec = {
        "kind": "dsp" if kind == "sp" else "dopt",
        "elements": el,
        "keywords": kw,
        "heat_of_formation": ref["heat_of_formation"],
        "atom_charges": ref["atom_charges"],
        "ionization_potential": ref["ionization_potential"],
        "dipole": ref["dipole"],
    }
    if kind == "sp":
        rec["gradients"] = ref["gradients"]
    else:
        rec["optimized_geometry"] = ref["x_opt"]
    body = "".join(
        f" {e:2s} {v[0]:14.8f} 1 {v[1]:14.8f} 1 {v[2]:14.8f} 1\n" for e, v in zip(el, x)
    )
    return log, (rec, f"{kw}\n{NAMES[name]}\n\n{body}", "/tmp/keep_" + name + ".aux")


def main():
    os.makedirs(OUT, exist_ok=True)
    names = sorted(CASES)
    with ThreadPoolExecutor(4) as ex:
        results = list(ex.map(process, names))
    logs = []
    kept = {"visible": 0, "hidden": 0}
    for name, (log, res) in zip(names, results):
        group = "visible" if name in VISIBLE else "hidden"
        log["group"] = group
        if res is not None and group == "hidden" and name not in HIDDEN:
            log["kept"] = False
            log["note"] = "passes every check, not selected"
            print(f"{group:7s} {name:34s} passes, not selected", flush=True)
            logs.append(log)
            continue
        if res is not None:
            rec, mop_text, aux = res
            d = f"{OUT}/{group}/{NAMES[name]}"
            os.makedirs(d, exist_ok=True)
            open(f"{d}/{NAMES[name]}.mop", "w").write(mop_text)
            json.dump(rec, open(f"{d}/{NAMES[name]}.json", "w"), indent=1)
            if group == "visible":
                shutil.copy(aux, f"{d}/{NAMES[name]}.aux")
            kept[group] += 1
            log["kept"] = True
        status = "kept" if res is not None else "DROPPED " + log["dropped"]
        print(f"{group:7s} {name:34s} {status}", flush=True)
        logs.append(log)
    json.dump(
        {"kept": kept, "cases": logs}, open(f"{OUT}/generation_log.json", "w"), indent=1
    )
    print(kept)


if __name__ == "__main__":
    main()
