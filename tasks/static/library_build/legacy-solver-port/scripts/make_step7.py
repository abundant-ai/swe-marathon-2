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
  * (optimizations) the original did not report its gradient test as passed (GRADIENT IS LESS THAN CUTOFF) in every
    run, or the optimized structure falls apart into fragments (added 2026-12-06; the earlier optimization cases pass it).
Output layout: /out/{visible,hidden}/<case>/<case>.{mop,json,aux} (aux only for visible cases).
Subset mode: `make_step7.py /out name1,name2,...` runs only the named cases; one that passes every check and is not visible
or in HIDDEN goes to /out/pool/<case>/ (with its aux), the log to /out/generation_log_names.json.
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


def ammines(center, dirs, r_mn, r_nh=1.02):
    """NH3 ligands bound through N along `dirs`."""
    m = M(center)
    for k, d in enumerate(dirs):
        n = m.add("N", r_mn * unit(d))
        for e, p in cone(m.xyz[n], -unit(d), 3, r_nh, "H", 30.0 * k):
            m.add(e, p)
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


def _moocl4():
    m = M("Mo")
    m.add("O", [0, 0, 1.67])
    for d in SQP:
        m.add("Cl", 2.30 * unit(d + np.array([0, 0, -0.35])))
    return m


def _disilane():
    m = M("Si")
    m.add("Si", [0, 0, 2.34])
    for e, p in cone(np.zeros(3), Z, 3, 1.48, "H", 0):
        m.add(e, p)
    for e, p in cone(np.array([0, 0, 2.34]), -Z, 3, 1.48, "H", 60):
        m.add(e, p)
    return m


def _methylarsine():
    m = M("As")
    m.methyl(0, TD[0], 1.96)
    m.add("H", 1.52 * TD[1])
    m.add("H", 1.52 * TD[2])
    return m


def _cu_oh2():
    """Cu(OH)2, linear O-Cu-O with bent hydroxyls (trans)."""
    m = M("Cu")
    for s in (1, -1):
        m.add("O", [s * 1.80, 0, 0])
    for s in (1, -1):
        m.add("H", [s * (1.80 + 0.33), s * 0.91, 0])
    return m


def _hcoco4():
    """HCo(CO)4: H axial, one CO trans to it, three equatorial."""
    m = M("Co")
    m.add("H", [0, 0, 1.52])
    m.diatomic_ligand(0, "C", "O", -Z, 1.80, 1.15)
    for d in TRI:
        m.diatomic_ligand(0, "C", "O", d + np.array([0, 0, 0.15]), 1.80, 1.15)
    return m


def _trans_ml2cl2(metal, donor, r_ml, r_dh, r_mcl=2.30):
    """trans-MCl2L2 with L = NH3 (donor N) or PH3 (donor P)."""
    m = M(metal)
    for s in (1, -1):
        m.add("Cl", [s * r_mcl, 0, 0])
    for s in (1, -1):
        pos = np.array([0, s * r_ml, 0])
        m.add(donor, pos)
        for e, p in cone(pos, np.array([0, -s, 0]), 3, r_dh, "H", 30 if s > 0 else 90):
            m.add(e, p)
    return m


def _iodotoluene():
    """4-iodotoluene (15 atoms): iodobenzene with a methyl group in place of the para hydrogen."""
    m = M()
    for k in range(6):
        a = math.radians(60 * k)
        m.add("C", [1.40 * math.cos(a), 1.40 * math.sin(a), 0])
    for k in (1, 2, 4, 5):
        a = math.radians(60 * k)
        m.add("H", [2.49 * math.cos(a), 2.49 * math.sin(a), 0])
    m.add("I", [3.50, 0, 0])
    m.methyl(3, [-1, 0, 0], 1.51, phase=30)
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
    # ---- 13 to 15 atoms (v14 audit: the largest scored d-element molecule had 12 atoms; the brief says about 15)
    "trimethylchlorosilane": (
        lambda: methylmetal("Si", 3, "Cl", 1.87, 2.07),
        0,
        S1,
        "opt",
    ),
    "iodotoluene": (_iodotoluene, 0, S1, "sp"),
    "trimethylchlorosilane_sp": (
        lambda: methylmetal("Si", 3, "Cl", 1.87, 2.07),
        0,
        S1,
        "sp",
    ),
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
    # optimization coverage additions (2026-12-06; run with the `names` argument, see main): Si, Ti, Cu, Co, Mo, Pd, As and
    # UHF doublet, triplet and quartet optimizations; molecules that are not hidden single points or public examples
    "methylsilane_opt": (lambda: methylmetal("Si", 1, "H", 1.87, 1.48), 0, S1, "opt"),
    "dichlorosilane_opt": (
        lambda: mixed("Si", ["Cl", "Cl", "H", "H"], TD, [2.05, 2.05, 1.48, 1.48]),
        0,
        S1,
        "opt",
    ),
    "disilane_opt": (_disilane, 0, S1, "opt"),
    "trifluorosilyl_radical_opt": (
        lambda: ax("Si", "F", TD[:3], 1.58),
        0,
        "UHF DOUBLET",
        "opt",
    ),
    "titanium_trichloride_opt": (
        lambda: ax("Ti", "Cl", TRI, 2.20),
        0,
        "UHF DOUBLET",
        "opt",
    ),
    "titanium_difluoride_triplet_opt": (
        lambda: ax("Ti", "F", np.array([[1, 0, 0.4], [-1, 0, 0.4]]), 1.80),
        0,
        "UHF TRIPLET",
        "opt",
    ),
    "titanium_oxide_dichloride_opt": (
        lambda: mixed("Ti", ["O", "Cl", "Cl"], TRI, [1.62, 2.20, 2.20]),
        0,
        S1,
        "opt",
    ),
    "copper_dichloride_opt": (
        lambda: ax("Cu", "Cl", LIN, 2.10),
        0,
        "UHF DOUBLET",
        "opt",
    ),
    "trichlorocuprate_opt": (
        lambda: ax("Cu", "Cl", TRI, 2.15),
        -1,
        "UHF DOUBLET",
        "opt",
    ),
    "tetrachlorocuprate_opt": (
        lambda: ax("Cu", "Cl", TD, 2.25),
        -2,
        "UHF DOUBLET",
        "opt",
    ),
    "methylcopper_opt": (_mecu, 0, S1, "opt"),
    "chloro_carbonyl_copper_opt": (
        lambda: linear(("Cl", 0.0), ("Cu", 2.10), ("C", 1.80), ("O", 1.15)),
        0,
        S1,
        "opt",
    ),
    "cobalt_dichloride_opt": (
        lambda: ax("Co", "Cl", LIN, 2.12),
        0,
        "UHF QUARTET",
        "opt",
    ),
    "tetrachlorocobaltate_opt": (
        lambda: ax("Co", "Cl", TD, 2.28),
        -2,
        "UHF QUARTET",
        "opt",
    ),
    "cobalt_trichloride_opt": (
        lambda: ax("Co", "Cl", TRI, 2.15),
        0,
        "UHF TRIPLET",
        "opt",
    ),
    "cobalt_tetracarbonyl_hydride_opt": (_hcoco4, 0, S1, "opt"),
    # optimizations of molecules made only of d-orbital elements (v27 audit, subset mode)
    "diiodine_opt": (lambda: linear(("I", 0.0), ("I", 2.75)), 0, S1, "opt"),
    "iodine_cation_opt": (lambda: linear(("I", 0.0), ("I", 2.60)), 1, "UHF DOUBLET", "opt"),
    "aluminum_triiodide_opt": (lambda: ax("Al", "I", TRI, 2.50), 0, S1, "opt"),
    "silicon_tetraiodide_opt": (lambda: ax("Si", "I", TD, 2.43), 0, S1, "opt"),
    "titanium_tetraiodide_opt": (lambda: ax("Ti", "I", TD, 2.55), 0, S1, "opt"),
    "arsenic_triiodide_opt": (
        lambda: ax("As", "I", np.array([[0.94, 0, -0.34], [-0.47, 0.814, -0.34], [-0.47, -0.814, -0.34]]), 2.55),
        0,
        S1,
        "opt",
    ),
    "tetraiodoaluminate_opt": (lambda: ax("Al", "I", TD, 2.55), -1, S1, "opt"),
    # cation optimizations (added 2026-12-08, subset mode)
    "silver_diammine_opt": (lambda: ammines("Ag", LIN, 2.15), 1, S1, "opt"),
    "copper_diammine_opt": (lambda: ammines("Cu", LIN, 1.95), 1, S1, "opt"),
    "copper_dicarbonyl_opt": (lambda: carbonyl("Cu", LIN, 1.90), 1, S1, "opt"),
    "silver_dicarbonyl_opt": (lambda: carbonyl("Ag", LIN, 2.10), 1, S1, "opt"),
    "titanium_trichloride_cation_opt": (
        lambda: ax("Ti", "Cl", TRI, 2.12),
        1,
        S1,
        "opt",
    ),
    "zirconium_trichloride_cation_opt": (
        lambda: ax("Zr", "Cl", TRI, 2.30),
        1,
        S1,
        "opt",
    ),
    "iron_dichloride_cation_opt": (
        lambda: ax("Fe", "Cl", LIN, 2.08),
        1,
        "UHF SEXTET",
        "opt",
    ),
    "nickel_chloride_cation_opt": (
        lambda: linear(("Ni", 0.0), ("Cl", 2.05)),
        1,
        "UHF TRIPLET",
        "opt",
    ),
    "molybdenum_oxotrichloride_cation_opt": (
        lambda: mixed("Mo", ["O", "Cl", "Cl", "Cl"], TD, [1.66, 2.22, 2.22, 2.22]),
        1,
        S1,
        "opt",
    ),
    "trimethylsilylium_opt": (
        lambda: (
            lambda m: (
                [m.methyl(0, d, 1.85, phase=15 * k) for k, d in enumerate(TRI)] and m
            )
        )(M("Si")),
        1,
        S1,
        "opt",
    ),
    "dichloroiodonium_opt": (
        lambda: mixed("I", ["Cl", "Cl"], [[1, 0, 0], [-0.3, 0.95, 0]], [2.30, 2.30]),
        1,
        S1,
        "opt",
    ),
    "molybdenum_oxotetrachloride_opt": (_moocl4, 0, S1, "opt"),
    "molybdenum_dioxodifluoride_opt": (
        lambda: mixed("Mo", ["O", "O", "F", "F"], TD, [1.70, 1.70, 1.85, 1.85]),
        0,
        S1,
        "opt",
    ),
    "tetrathiomolybdate_opt": (lambda: ax("Mo", "S", TD, 2.18), -2, S1, "opt"),
    "molybdenum_trichloride_opt": (
        lambda: ax("Mo", "Cl", TRI, 2.25),
        0,
        "UHF QUARTET",
        "opt",
    ),
    "molybdenum_oxotrichloride_opt": (
        lambda: mixed("Mo", ["O", "Cl", "Cl", "Cl"], TD, [1.68, 2.28, 2.28, 2.28]),
        0,
        "UHF DOUBLET",
        "opt",
    ),
    "diamminedichloropalladium_opt": (
        lambda: _trans_ml2cl2("Pd", "N", 2.05, 1.02),
        0,
        S1,
        "opt",
    ),
    "dichlorobisphosphinepalladium_opt": (
        lambda: _trans_ml2cl2("Pd", "P", 2.33, 1.42),
        0,
        S1,
        "opt",
    ),
    "palladium_dihydride_opt": (lambda: ax("Pd", "H", LIN, 1.55), 0, S1, "opt"),
    "arsenic_trifluoride_opt": (lambda: ax("As", "F", TD[:3], 1.74), 0, S1, "opt"),
    "arsenic_trichloride_opt": (lambda: ax("As", "Cl", TD[:3], 2.17), 0, S1, "opt"),
    "arsenic_pentafluoride_opt": (
        lambda: M("As").ligands(0, "F", np.vstack([LIN, TRI]), 1.70),
        0,
        S1,
        "opt",
    ),
    "methylarsine_opt": (_methylarsine, 0, S1, "opt"),
    "dichloroarsino_radical_opt": (
        lambda: ax("As", "Cl", np.array([[0.7, 0, 0.7], [-0.7, 0, 0.7]]), 2.17),
        0,
        "UHF DOUBLET",
        "opt",
    ),
    "copper_difluoride_opt": (
        lambda: ax("Cu", "F", LIN, 1.75),
        0,
        "UHF DOUBLET",
        "opt",
    ),
    "trifluorocuprate_opt": (
        lambda: ax("Cu", "F", TRI, 1.82),
        -1,
        "UHF DOUBLET",
        "opt",
    ),
    "tetrafluorocuprate_opt": (
        lambda: ax("Cu", "F", SQP, 1.92),
        -2,
        "UHF DOUBLET",
        "opt",
    ),
    "copper_dihydroxide_opt": (_cu_oh2, 0, "UHF DOUBLET", "opt"),
    "copper_monoxide_opt": (
        lambda: linear(("Cu", 0.0), ("O", 1.75)),
        0,
        "UHF DOUBLET",
        "opt",
    ),
    "diamminedichlorocopper_opt": (
        lambda: _trans_ml2cl2("Cu", "N", 2.02, 1.02, 2.28),
        0,
        "UHF DOUBLET",
        "opt",
    ),
    "molybdenum_trifluoride_opt": (
        lambda: ax("Mo", "F", TRI, 1.90),
        0,
        "UHF QUARTET",
        "opt",
    ),
    "molybdenum_oxotrifluoride_opt": (
        lambda: mixed("Mo", ["O", "F", "F", "F"], TD, [1.68, 1.88, 1.88, 1.88]),
        0,
        "UHF DOUBLET",
        "opt",
    ),
    "arsinidene_triplet_opt": (
        lambda: linear(("As", 0.0), ("H", 1.52)),
        0,
        "UHF TRIPLET",
        "opt",
    ),
}


# ---- v30 audit (F1): no scored job combined a d element with S or Br, and P only in one optimization. Mixed molecules
# with S, Br and P, single points and optimizations (no molecule is used both ways).
def _on(m, at, back, el, r, angle, n=1, phase=0.0):
    """n atoms of element el bound to atom `at` at distance r, at `angle` degrees from the bond back along `back`."""
    for e, p in cone(np.array(m.xyz[at]), -unit(back), n, r, el, phase, angle):
        m.add(e, p)
    return m


def _xsh(metal, r_ms, angle=96.0):
    m = M(metal)
    m.add("S", [0.0, 0.0, r_ms])
    return _on(m, 1, Z, "H", 1.34, angle)


def _silyl(donor, r_sid, tail):
    m = mixed("Si", [donor, "H", "H", "H"], TD, [r_sid, 1.48, 1.48, 1.48])
    return tail(m) if tail else m


def _silyl_methyl_sulfide():
    m = mixed("Si", ["S", "H", "H", "H"], TD, [2.14, 1.48, 1.48, 1.48])
    (_, c), = cone(np.array(m.xyz[1]), -unit(TD[0]), 1, 1.0, "C", 0.0, 100.0)
    m.methyl(1, c - np.array(m.xyz[1]), 1.81)
    return m


def _ni_co3_ph3():
    m = carbonyl("Ni", TD[:3], 1.82)
    m.add("P", 2.22 * unit(TD[3]))
    return _on(m, len(m.el) - 1, TD[3], "H", 1.42, 118.0, n=3)


def _cucl_ph3():
    m = M("Cu")
    m.add("Cl", [0.0, 0.0, -2.10])
    m.add("P", [0.0, 0.0, 2.20])
    return _on(m, 2, Z, "H", 1.42, 118.0, n=3)


CASES.update({
    # sulfur: single points
    "silanethiol": (lambda: _silyl("S", 2.14, lambda m: _on(m, 1, TD[0], "H", 1.34, 96.0)), 0, S1, "sp"),
    "copper_hydrosulfide": (lambda: _xsh("Cu", 2.10, 95.0), 0, S1, "sp"),
    "titanium_thiodichloride": (lambda: mixed("Ti", ["S", "Cl", "Cl"], TRI, [2.10, 2.20, 2.20]), 0, S1, "sp"),
    "molybdenum_dithiodichloride": (
        lambda: mixed("Mo", ["S", "S", "Cl", "Cl"], TD, [2.10, 2.10, 2.28, 2.28]),
        0,
        S1,
        "sp",
    ),
    "tetrathiomolybdate": (lambda: ax("Mo", "S", TD, 2.18), -2, S1, "sp"),
    # sulfur: optimizations
    "silver_hydrosulfide_opt": (lambda: _xsh("Ag", 2.35, 95.0), 0, S1, "opt"),
    "trichlorotitanium_hydrosulfide_opt": (
        lambda: _on(mixed("Ti", ["S", "Cl", "Cl", "Cl"], TD, [2.25, 2.19, 2.19, 2.19]), 1, TD[0], "H", 1.34, 100.0),
        0,
        S1,
        "opt",
    ),
    "silyl_methyl_sulfide_opt": (_silyl_methyl_sulfide, 0, S1, "opt"),
    # bromine: single points (iodine_monobromide above)
    "silyl_bromide": (lambda: _silyl("Br", 2.21, None), 0, S1, "sp"),
    "silver_bromide": (lambda: linear(("Ag", 0.0), ("Br", 2.39)), 0, S1, "sp"),
    "dibromocuprate": (lambda: ax("Cu", "Br", LIN, 2.24), -1, S1, "sp"),
    "tetrabromoaluminate": (lambda: ax("Al", "Br", TD, 2.30), -1, S1, "sp"),
    # bromine: optimizations
    "titanium_tetrabromide_opt": (lambda: ax("Ti", "Br", TD, 2.34), 0, S1, "opt"),
    "aluminum_tribromide_opt": (lambda: ax("Al", "Br", TRI, 2.22), 0, S1, "opt"),
    "copper_bromide_opt": (lambda: linear(("Cu", 0.0), ("Br", 2.17)), 0, S1, "opt"),
    "silicon_tetrabromide_opt": (lambda: ax("Si", "Br", TD, 2.18), 0, S1, "opt"),
    "arsenic_tribromide_opt": (lambda: ax("As", "Br", TD[:3], 2.33), 0, S1, "opt"),
    # phosphorus: single points
    "silyl_phosphine": (lambda: _silyl("P", 2.25, lambda m: _on(m, 1, TD[0], "H", 1.42, 96.0, n=2)), 0, S1, "sp"),
    "phosphorus_triiodide": (lambda: ax("P", "I", TD[:3], 2.46), 0, S1, "sp"),
    "nickel_tricarbonyl_phosphine": (_ni_co3_ph3, 0, S1, "sp"),
    "chloro_phosphine_copper": (_cucl_ph3, 0, S1, "sp"),
})

# ---- v34 audit (F1): no scored job was a charged triplet (either operation), a charged quartet single point or a charged
# sextet optimization. High-spin ions of Ni(II), Co(II) and Fe(III).
CASES.update({
    # charged triplets: single points
    "tetrachloronickelate_triplet": (lambda: ax("Ni", "Cl", TD, 2.27), -2, "UHF TRIPLET", "sp"),
    "trifluoronickelate": (lambda: ax("Ni", "F", TRI, 1.85), -1, "UHF TRIPLET", "sp"),
    "nickel_chloride_cation": (lambda: linear(("Ni", 0.0), ("Cl", 2.05)), 1, "UHF TRIPLET", "sp"),
    # charged triplets: optimizations
    "trichloronickelate_opt": (lambda: ax("Ni", "Cl", TRI, 2.20), -1, "UHF TRIPLET", "opt"),
    "tetrafluoronickelate_opt": (lambda: ax("Ni", "F", TD, 1.90), -2, "UHF TRIPLET", "opt"),
    "nickel_fluoride_cation_opt": (lambda: linear(("Ni", 0.0), ("F", 1.70)), 1, "UHF TRIPLET", "opt"),
    # charged quartets: single points
    "trichlorocobaltate": (lambda: ax("Co", "Cl", TRI, 2.17), -1, "UHF QUARTET", "sp"),
    "tetrachlorocobaltate_sp": (lambda: ax("Co", "Cl", TD, 2.28), -2, "UHF QUARTET", "sp"),
    "cobalt_chloride_cation": (lambda: linear(("Co", 0.0), ("Cl", 2.05)), 1, "UHF QUARTET", "sp"),
    # charged sextets: optimizations
    "tetrachloroferrate_opt": (lambda: ax("Fe", "Cl", TD, 2.20), -1, "UHF SEXTET", "opt"),
    "tetrafluoroferrate_opt": (lambda: ax("Fe", "F", TD, 1.82), -1, "UHF SEXTET", "opt"),
    "iron_dichloride_cation_opt": (lambda: ax("Fe", "Cl", LIN, 2.10), 1, "UHF SEXTET", "opt"),
})

CHARGED_HIGH_SPIN = [
    "tetrachloronickelate_triplet", "trifluoronickelate", "nickel_chloride_cation", "trichloronickelate_opt",
    "tetrafluoronickelate_opt", "nickel_fluoride_cation_opt", "trichlorocobaltate", "tetrachlorocobaltate_sp",
    "cobalt_chloride_cation", "tetrachloroferrate_opt", "tetrafluoroferrate_opt", "iron_dichloride_cation_opt",
]

SPBRP = [
    "silanethiol", "copper_hydrosulfide", "titanium_thiodichloride", "molybdenum_dithiodichloride", "tetrathiomolybdate",
    "silver_hydrosulfide_opt", "trichlorotitanium_hydrosulfide_opt", "silyl_methyl_sulfide_opt", "iodine_monobromide",
    "silyl_bromide", "silver_bromide", "dibromocuprate", "tetrabromoaluminate", "titanium_tetrabromide_opt",
    "aluminum_tribromide_opt", "copper_bromide_opt", "silicon_tetrabromide_opt", "arsenic_tribromide_opt",
    "silyl_phosphine", "phosphorus_triiodide", "nickel_tricarbonyl_phosphine", "chloro_phosphine_copper",
]


VISIBLE = {
    "sih4",
    "iodomethane",
    "titanium_tetrachloride",
    "copper_chloride",
    "nickel_tetracarbonyl_opt",
    "titanium_dichloride",
}

# Hidden set: 48 of the cases that pass every check (37, plus 8 optimizations added 2026-12-06; the others are kept out so
# that no molecule appears both as a single point and as an optimization, and to keep the area at a size comparable to the
# others).
HIDDEN = {
    "iodotoluene",
    "trimethylchlorosilane",
    "trimethylchlorosilane_sp",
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
    # optimizations added 2026-12-06 (subset mode; extra coverage of Si, Ti, Cu, Co, Mo, Pd, As and of UHF doublet, triplet
    # and quartet optimizations)
    "dichlorosilane_opt",
    "titanium_difluoride_triplet_opt",
    "trifluorocuprate_opt",
    "tetrachlorocobaltate_opt",
    "molybdenum_trifluoride_opt",
    "molybdenum_oxotrifluoride_opt",
    "dichlorobisphosphinepalladium_opt",
    "arsenic_pentafluoride_opt",
    # cation optimizations added 2026-12-08 (subset mode; 5 of 11 candidates pass every check, the three transition-metal
    # ones are selected)
    "silver_diammine_opt",
    "copper_dicarbonyl_opt",
    "titanium_trichloride_cation_opt",
    # molecules made only of d-orbital elements (v27 audit; the two aluminum iodides need the fallback convergers)
    "diiodine_opt",
    "iodine_cation_opt",
    "silicon_tetraiodide_opt",
    "titanium_tetraiodide_opt",
    "arsenic_triiodide_opt",
    # mixed molecules with S, Br and P (v30 audit F1; subset mode on SPBRP: 17 of 22 candidates pass every check, all kept)
    "arsenic_tribromide_opt",
    "chloro_phosphine_copper",
    "copper_bromide_opt",
    "copper_hydrosulfide",
    "dibromocuprate",
    "iodine_monobromide",
    "nickel_tricarbonyl_phosphine",
    "phosphorus_triiodide",
    "silanethiol",
    "silicon_tetrabromide_opt",
    "silver_bromide",
    "silver_hydrosulfide_opt",
    "silyl_bromide",
    "silyl_methyl_sulfide_opt",
    "silyl_phosphine",
    "titanium_tetrabromide_opt",
    "trichlorotitanium_hydrosulfide_opt",
    # charged high-spin ions (v34 audit F1; subset mode on CHARGED_HIGH_SPIN: 5 of 12 candidates pass every check; four are
    # kept, tetrafluoroferrate_opt is left out because tetrafluoroferrate is a hidden single point)
    "tetrachloronickelate_triplet",
    "nickel_fluoride_cation_opt",
    "trichlorocobaltate",
    "tetrachloroferrate_opt",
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
        r["converged"] = bool(re.search(r"GRADIENT\s*=.*IS LESS THAN CUTOFF", out))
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


def connected(x, bond=3.0):
    """True when every atom is linked to the others by a chain of distances below `bond` A."""
    d = dist(x)
    seen, todo = {0}, [0]
    while todo:
        i = todo.pop()
        for j in range(len(d)):
            if j not in seen and d[i, j] < bond:
                seen.add(j)
                todo.append(j)
    return len(seen) == len(d)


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
    if kind == "opt" and not ref["converged"]:
        log["dropped"] = (
            "reference run: the optimization did not report GRADIENT < CUTOFF"
        )
        return log, None
    if kind == "opt" and not connected(ref["x_opt"]):
        log["dropped"] = "the optimized structure falls apart into fragments"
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
        if kind == "opt" and not r["converged"]:
            log["dropped"] = "rotated/repeated run: not converged"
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
    """All cases, or (second argument) only the comma-separated names given; in that mode a case that passes every check and
    is neither visible nor in HIDDEN is written to /out/pool/ (with its aux) so that it can be inspected and selected."""
    os.makedirs(OUT, exist_ok=True)
    only = sys.argv[2].split(",") if len(sys.argv) > 2 else None
    names = sorted(only or CASES)
    with ThreadPoolExecutor(4) as ex:
        results = list(ex.map(process, names))
    logs = []
    kept = {"visible": 0, "hidden": 0, "pool": 0}
    for name, (log, res) in zip(names, results):
        group = "visible" if name in VISIBLE else "hidden"
        if only and group == "hidden" and name not in HIDDEN:
            group = "pool"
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
            if group in ("visible", "pool"):
                shutil.copy(aux, f"{d}/{NAMES[name]}.aux")
            kept[group] += 1
            log["kept"] = True
        status = "kept" if res is not None else "DROPPED " + log["dropped"]
        print(f"{group:7s} {name:34s} {status}", flush=True)
        logs.append(log)
    log_name = "generation_log_names.json" if only else "generation_log.json"
    json.dump({"kept": kept, "cases": logs}, open(f"{OUT}/{log_name}", "w"), indent=1)
    print(kept)


if __name__ == "__main__":
    main()
