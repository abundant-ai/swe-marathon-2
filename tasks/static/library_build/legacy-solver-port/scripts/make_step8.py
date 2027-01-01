"""Build the area-8 (configuration interaction and excited states) references with the original MOPAC.
Run inside the mopac-linref image:

  docker run --rm -v <task>/scripts:/scripts:ro -v <out>:/out mopac-linref python3 /scripts/make_step8.py /out [pool|extra|extra-pool]

Jobs: PM7 single points (1SCF, Cartesian) with the keywords that make the original run its multi-electron configuration
interaction (src/meci): C.I.=n or C.I.=(n,m) on closed-shell molecules (ground state, ROOT=k, SINGLET, TRIPLET), OPEN(2,2) /
EXCI / BIRAD (two half-filled levels, singlet and triplet states) and OPEN(1,1) (radicals with RHF: doublet and quartet
states). Elements H C N O F S Cl, up to 12 atoms, neutral molecules and ions.
For every candidate: geometry from a Z-matrix builder, relaxed once by the original (loose EF, UHF for open shells) and
perturbed with seeded noise; the original is run on it with the AUX file (PRECISION=9) and the MECI printout (state table);
then on 3 rotated and translated copies, again unchanged, and again with one OpenMP thread. A candidate is dropped (reason
logged to /out/generation_log.json: names and spreads only) when
  * the original did not finish, printed an error (for example "DEGENERATE ENERGY LEVELS DETECTED IN MECI") or had to switch on
    its fallback convergers ("ALL CONVERGERS ARE NOW FORCED ON": the SCF path of those runs is not reproducible), or
  * the state is not well defined: the selected root is degenerate or lies within 0.05 eV of the next state (the original
    averages the density over states within 0.01 eV), two of the listed states lie within 5e-3 eV of each other, a state has no
    pure spin, or the choice of the root depends on the point-group analysis of the original (the job is rerun with NOSYM, which
    sets the point group to C1, and the heat, the root and the spectrum must be identical; otherwise the original has counted
    degenerate states as one level, a rule that is not part of the task), or
  * any quantity moves between the copies by more than half of its tolerance (CI in tests/verify_core.py), the integer
    quantities (multiplicities, number of configurations) differ, or the repeated runs differ.
Output layout: /out/{visible,hidden}/<case>/<case>.{mop,json} (and .aux for visible cases); with the argument `pool` every
candidate that passes is written to /out/pool/<case>/ instead (used to choose the sets below).
The arguments `extra` and `extra-pool` (added after the first reference set was frozen, 2026-12-05) generate a second, separate
candidate list with the same checks: BIRAD-only and EXCI jobs on neutral closed-shell molecules that occur in neither of the
first two sets (EXTRA_VISIBLE, EXTRA_HIDDEN below). The first list and its seeds are unchanged.
The arguments `quartet` and `quartet-pool` (v18 audit: no scored job selected a quartet with ROOT) generate a third list with the
same checks: `C.I.=5 QUARTET ROOT=2` and `OPEN(1,1) C.I.=5 QUARTET ROOT=2` on the neutral radicals of no earlier set
(QUARTET_HIDDEN below).
The arguments `wide` and `wide-pool` (v25 audit: no scored job had an active space wider than six orbitals) generate a fourth
list with the same checks: C.I.=(n,1) with seven to nine orbitals (49 to 224 configurations) on every neutral molecule, one seeded
keyword set each (WIDE_HIDDEN below).
The arguments `edge` and `edge-pool` (v30 probe) generate a fifth list with the same checks: seeded C.I. keyword sets on neutral
and charged molecules and radicals of no earlier set, two per molecule (EDGE_EVEN, EDGE_ODD, seed 9500). The probe found no job
that separates working ports, so EDGE_HIDDEN is empty and no case of this list is scored.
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
EXTRA = len(sys.argv) > 2 and sys.argv[2].startswith("extra")
QUART = len(sys.argv) > 2 and sys.argv[2].startswith("quartet")
WIDE = len(sys.argv) > 2 and sys.argv[2].startswith("wide")
EDGE = len(sys.argv) > 2 and sys.argv[2].startswith("edge")
POOL = len(sys.argv) > 2 and sys.argv[2] in ("pool", "extra-pool", "quartet-pool", "wide-pool", "edge-pool")
MOPAC = "/build/mopac"
LISTED = 10  # states of the spectrum that are compared

# Verifier tolerances of the area (tests/verify_core.py: CI), chosen from the rotation spreads of a first pass over the
# candidates (heat: median 5e-5, 90th percentile 6e-4, largest 9e-3; state energies: median 2e-5, 90th percentile 1.2e-4)
TOL = {
    "heat_of_formation": 2e-3,
    "atom_charges": 5e-4,
    "ionization_potential": 5e-4,
    "dipole": 2e-3,
    "state_energy": 5e-4,
    "excitation_energy": 5e-4,
    "state_energies": 5e-4,
}
NOISE = 0.04  # Angstrom, seeded per case
TORE = {"H": 1, "C": 4, "N": 5, "O": 6, "F": 7, "S": 6, "Cl": 7}


# ------------------------------------------------------------------ geometry builders (Z-matrix rows, 0-based references)
def zmat(rows):
    xyz = []
    for k, row in enumerate(rows):
        if k == 0:
            xyz.append(np.zeros(3))
            continue
        a, r = row[1], row[2]
        if k == 1:
            xyz.append(np.array([0.0, 0.0, r]))
            continue
        b, ang = row[3], math.radians(row[4])
        if k == 2:
            u = xyz[b] - xyz[a]
            u /= np.linalg.norm(u)
            perp = np.cross(u, [0, 1, 0.0])
            if np.linalg.norm(perp) < 1e-6:
                perp = np.cross(u, [1, 0, 0.0])
            perp /= np.linalg.norm(perp)
            xyz.append(xyz[a] + r * (math.cos(ang) * u + math.sin(ang) * perp))
            continue
        c, dih = row[5], math.radians(row[6])
        A, B, C = xyz[a], xyz[b], xyz[c]
        bc = A - B
        bc /= np.linalg.norm(bc)
        n = np.cross(B - C, bc)
        n /= np.linalg.norm(n)
        m = np.cross(n, bc)
        d = r * np.array(
            [
                -math.cos(ang),
                math.sin(ang) * math.cos(dih),
                math.sin(ang) * math.sin(dih),
            ]
        )
        xyz.append(A + d[0] * bc + d[1] * m + d[2] * n)
    return [r[0] for r in rows], np.array(xyz)


def methyl(base, attach, r, ang, dref, d0, rch=1.09, hang=109.5):
    """Three H rows of a CH3 on atom `base`, attached to `attach` (angle ang from `attach`, dihedral against `dref`)."""
    return [
        ("H", base, rch, attach, hang, dref, d0),
        ("H", base, rch, attach, hang, dref, d0 + 120.0),
        ("H", base, rch, attach, hang, dref, d0 - 120.0),
    ]


MOLS = {
    "water": [("O",), ("H", 0, 0.96), ("H", 0, 0.96, 1, 104.5)],
    "ammonia": [
        ("N",),
        ("H", 0, 1.01),
        ("H", 0, 1.01, 1, 106.7),
        ("H", 0, 1.01, 1, 106.7, 2, 112.0),
    ],
    "methane": [
        ("C",),
        ("H", 0, 1.09),
        ("H", 0, 1.09, 1, 109.47),
        ("H", 0, 1.09, 1, 109.47, 2, 120.0),
        ("H", 0, 1.09, 1, 109.47, 2, -120.0),
    ],
    "formaldehyde": [
        ("C",),
        ("O", 0, 1.21),
        ("H", 0, 1.10, 1, 121.7),
        ("H", 0, 1.10, 1, 121.7, 2, 180.0),
    ],
    "hydrogen_sulfide": [("S",), ("H", 0, 1.34), ("H", 0, 1.34, 1, 92.0)],
    "thioformaldehyde": [
        ("C",),
        ("S", 0, 1.61),
        ("H", 0, 1.09, 1, 121.7),
        ("H", 0, 1.09, 1, 121.7, 2, 180.0),
    ],
    "sulfur_dioxide": [("S",), ("O", 0, 1.45), ("O", 0, 1.45, 1, 119.5)],
    "ethylene": [
        ("C",),
        ("C", 0, 1.34),
        ("H", 0, 1.09, 1, 121.0),
        ("H", 0, 1.09, 1, 121.0, 2, 180.0),
        ("H", 1, 1.09, 0, 121.0, 2, 0.0),
        ("H", 1, 1.09, 0, 121.0, 2, 180.0),
    ],
    "methanol": [
        ("C",),
        ("O", 0, 1.43),
        ("H", 0, 1.09, 1, 108.0),
        ("H", 0, 1.09, 1, 108.0, 2, 120.0),
        ("H", 0, 1.09, 1, 108.0, 2, -120.0),
        ("H", 1, 0.96, 0, 108.5, 2, 180.0),
    ],
    "methylamine": [
        ("C",),
        ("N", 0, 1.47),
        ("H", 0, 1.09, 1, 110.0),
        ("H", 0, 1.09, 1, 110.0, 2, 120.0),
        ("H", 0, 1.09, 1, 110.0, 2, -120.0),
        ("H", 1, 1.01, 0, 110.0, 2, 60.0),
        ("H", 1, 1.01, 0, 110.0, 2, -60.0),
    ],
    "acetaldehyde": [
        ("C",),
        ("C", 0, 1.50),
        ("O", 1, 1.21, 0, 124.0),
        ("H", 1, 1.11, 0, 115.0, 2, 180.0),
        ("H", 0, 1.09, 1, 110.0, 2, 0.0),
        ("H", 0, 1.09, 1, 110.0, 2, 120.0),
        ("H", 0, 1.09, 1, 110.0, 2, -120.0),
    ],
    "formic_acid": [
        ("C",),
        ("O", 0, 1.20),
        ("O", 0, 1.34, 1, 125.0),
        ("H", 0, 1.10, 1, 124.0, 2, 180.0),
        ("H", 2, 0.97, 0, 107.0, 1, 0.0),
    ],
    "formamide": [
        ("C",),
        ("O", 0, 1.22),
        ("N", 0, 1.36, 1, 124.5),
        ("H", 0, 1.10, 1, 122.0, 2, 180.0),
        ("H", 2, 1.01, 0, 119.0, 1, 180.0),
        ("H", 2, 1.01, 0, 119.0, 1, 0.0),
    ],
    "hydrogen_cyanide": [("C",), ("N", 0, 1.16), ("H", 0, 1.07, 1, 179.0)],
    "acetylene": [
        ("C",),
        ("C", 0, 1.20),
        ("H", 0, 1.06, 1, 179.0),
        ("H", 1, 1.06, 0, 179.0, 2, 180.0),
    ],
    "ketene": [
        ("C",),
        ("C", 0, 1.31),
        ("O", 0, 1.16, 1, 179.0),
        ("H", 1, 1.08, 0, 119.0, 2, 0.0),
        ("H", 1, 1.08, 0, 119.0, 2, 180.0),
    ],
    "methyl_chloride": [
        ("C",),
        ("Cl", 0, 1.78),
        ("H", 0, 1.09, 1, 108.5),
        ("H", 0, 1.09, 1, 108.5, 2, 120.0),
        ("H", 0, 1.09, 1, 108.5, 2, -120.0),
    ],
    "methyl_fluoride": [
        ("C",),
        ("F", 0, 1.39),
        ("H", 0, 1.09, 1, 109.0),
        ("H", 0, 1.09, 1, 109.0, 2, 120.0),
        ("H", 0, 1.09, 1, 109.0, 2, -120.0),
    ],
    "methanethiol": [
        ("C",),
        ("S", 0, 1.82),
        ("H", 0, 1.09, 1, 107.0),
        ("H", 0, 1.09, 1, 107.0, 2, 120.0),
        ("H", 0, 1.09, 1, 107.0, 2, -120.0),
        ("H", 1, 1.34, 0, 96.5, 2, 180.0),
    ],
    "carbon_dioxide": [("C",), ("O", 0, 1.16), ("O", 0, 1.16, 1, 178.0)],
    "nitrite": [("N",), ("O", 0, 1.26), ("O", 0, 1.26, 1, 115.0)],
    "formate": [
        ("C",),
        ("O", 0, 1.26),
        ("O", 0, 1.26, 1, 126.0),
        ("H", 0, 1.10, 1, 117.0, 2, 180.0),
    ],
    "methyl_radical": [
        ("C",),
        ("H", 0, 1.08),
        ("H", 0, 1.08, 1, 120.0),
        ("H", 0, 1.08, 1, 120.0, 2, 180.0),
    ],
    "methylene": [("C",), ("H", 0, 1.08), ("H", 0, 1.08, 1, 133.0)],
    "amino_radical": [("N",), ("H", 0, 1.02), ("H", 0, 1.02, 1, 103.0)],
    "formyl_radical": [("C",), ("O", 0, 1.18), ("H", 0, 1.12, 1, 127.0)],
    "methoxy": [
        ("C",),
        ("O", 0, 1.37),
        ("H", 0, 1.10, 1, 112.0),
        ("H", 0, 1.10, 1, 112.0, 2, 120.0),
        ("H", 0, 1.10, 1, 112.0, 2, -120.0),
    ],
    "hydroperoxyl": [("O",), ("O", 0, 1.33), ("H", 1, 0.98, 0, 104.0)],
    "vinyl_radical": [
        ("C",),
        ("C", 0, 1.31),
        ("H", 0, 1.09, 1, 137.0),
        ("H", 1, 1.09, 0, 120.0, 2, 180.0),
        ("H", 1, 1.09, 0, 120.0, 2, 0.0),
    ],
    "ethyl_radical": [
        ("C",),
        ("C", 0, 1.50),
        ("H", 0, 1.08, 1, 121.0),
        ("H", 0, 1.08, 1, 121.0, 2, 180.0),
        ("H", 1, 1.09, 0, 111.0, 2, 90.0),
        ("H", 1, 1.09, 0, 111.0, 2, -30.0),
        ("H", 1, 1.09, 0, 111.0, 2, 210.0),
    ],
    "allyl_radical": [
        ("C",),
        ("C", 0, 1.39),
        ("C", 1, 1.39, 0, 124.0),
        ("H", 0, 1.09, 1, 121.0, 2, 180.0),
        ("H", 0, 1.09, 1, 121.0, 2, 0.0),
        ("H", 1, 1.09, 0, 118.0, 2, 180.0),
        ("H", 2, 1.09, 1, 121.0, 0, 0.0),
        ("H", 2, 1.09, 1, 121.0, 0, 180.0),
    ],
    "butadiene": [
        ("C",),
        ("C", 0, 1.34),
        ("C", 1, 1.46, 0, 123.0),
        ("C", 2, 1.34, 1, 123.0, 0, 180.0),
        ("H", 0, 1.09, 1, 122.0, 2, 180.0),
        ("H", 0, 1.09, 1, 122.0, 2, 0.0),
        ("H", 1, 1.09, 0, 119.0, 2, 180.0),
        ("H", 2, 1.09, 1, 117.0, 0, 180.0),
        ("H", 3, 1.09, 2, 122.0, 1, 0.0),
        ("H", 3, 1.09, 2, 122.0, 1, 180.0),
    ],
    "nitromethane": [
        ("C",),
        ("N", 0, 1.49),
        ("O", 1, 1.22, 0, 117.0),
        ("O", 1, 1.22, 0, 117.0, 2, 180.0),
        ("H", 0, 1.09, 1, 107.0, 2, 0.0),
        ("H", 0, 1.09, 1, 107.0, 2, 120.0),
        ("H", 0, 1.09, 1, 107.0, 2, -120.0),
    ],
    "acrolein": [
        ("C",),
        ("C", 0, 1.34),
        ("C", 1, 1.47, 0, 121.0),
        ("O", 2, 1.21, 1, 124.0, 0, 180.0),
        ("H", 0, 1.09, 1, 122.0, 2, 180.0),
        ("H", 0, 1.09, 1, 122.0, 2, 0.0),
        ("H", 1, 1.09, 0, 120.0, 2, 180.0),
        ("H", 2, 1.11, 1, 115.0, 3, 180.0),
    ],
    # more molecules
    "ozone": [("O",), ("O", 0, 1.28), ("O", 0, 1.28, 1, 117.0)],
    "hypochlorous_acid": [("O",), ("Cl", 0, 1.69), ("H", 0, 0.96, 1, 103.0)],
    "nitrous_acid": [
        ("N",),
        ("O", 0, 1.17),
        ("O", 0, 1.43, 1, 110.6),
        ("H", 2, 0.96, 0, 102.0, 1, 180.0),
    ],
    "hydrazine": [
        ("N",),
        ("N", 0, 1.45),
        ("H", 0, 1.02, 1, 107.0),
        ("H", 0, 1.02, 1, 107.0, 2, 115.0),
        ("H", 1, 1.02, 0, 107.0, 2, 90.0),
        ("H", 1, 1.02, 0, 107.0, 4, 115.0),
    ],
    "hydroxylamine": [
        ("N",),
        ("O", 0, 1.45),
        ("H", 0, 1.02, 1, 105.0),
        ("H", 0, 1.02, 1, 105.0, 2, 115.0),
        ("H", 1, 0.97, 0, 102.0, 2, 180.0),
    ],
    "difluoromethane": [
        ("C",),
        ("F", 0, 1.36),
        ("F", 0, 1.36, 1, 108.5),
        ("H", 0, 1.09, 1, 110.0, 2, 120.0),
        ("H", 0, 1.09, 1, 110.0, 2, -120.0),
    ],
    "dichloromethane": [
        ("C",),
        ("Cl", 0, 1.77),
        ("Cl", 0, 1.77, 1, 112.0),
        ("H", 0, 1.09, 1, 108.5, 2, 120.0),
        ("H", 0, 1.09, 1, 108.5, 2, -120.0),
    ],
    "chloroform": [
        ("C",),
        ("Cl", 0, 1.76),
        ("Cl", 0, 1.76, 1, 111.3),
        ("Cl", 0, 1.76, 1, 111.3, 2, 120.0),
        ("H", 0, 1.08, 1, 107.5, 2, -120.0),
    ],
    "formyl_fluoride": [
        ("C",),
        ("O", 0, 1.18),
        ("F", 0, 1.34, 1, 122.5),
        ("H", 0, 1.09, 1, 127.0, 2, 180.0),
    ],
    "carbonyl_fluoride": [
        ("C",),
        ("O", 0, 1.17),
        ("F", 0, 1.32, 1, 126.0),
        ("F", 0, 1.32, 1, 126.0, 2, 180.0),
    ],
    "acetonitrile": [
        ("C",),
        ("C", 0, 1.46),
        ("N", 1, 1.16, 0, 179.0),
        ("H", 0, 1.09, 1, 109.5, 2, 0.0),
        ("H", 0, 1.09, 1, 109.5, 2, 120.0),
        ("H", 0, 1.09, 1, 109.5, 2, -120.0),
    ],
    "dimethyl_ether": [
        ("O",),
        ("C", 0, 1.41),
        ("C", 0, 1.41, 1, 111.7),
        ("H", 1, 1.10, 0, 107.0, 2, 180.0),
        ("H", 1, 1.10, 0, 111.0, 2, 60.0),
        ("H", 1, 1.10, 0, 111.0, 2, -60.0),
        ("H", 2, 1.10, 0, 107.0, 1, 180.0),
        ("H", 2, 1.10, 0, 111.0, 1, 60.0),
        ("H", 2, 1.10, 0, 111.0, 1, -60.0),
    ],
    "propene": [
        ("C",),
        ("C", 0, 1.34),
        ("C", 1, 1.50, 0, 125.0),
        ("H", 0, 1.09, 1, 121.5, 2, 180.0),
        ("H", 0, 1.09, 1, 121.5, 2, 0.0),
        ("H", 1, 1.09, 0, 119.0, 2, 180.0),
        ("H", 2, 1.09, 1, 111.0, 0, 0.0),
        ("H", 2, 1.09, 1, 111.0, 0, 120.0),
        ("H", 2, 1.09, 1, 111.0, 0, -120.0),
    ],
    "acetone": [
        ("C",),
        ("O", 0, 1.22),
        ("C", 0, 1.52, 1, 121.5),
        ("C", 0, 1.52, 1, 121.5, 2, 180.0),
        ("H", 2, 1.09, 0, 109.0, 1, 0.0),
        ("H", 2, 1.09, 0, 109.0, 1, 120.0),
        ("H", 2, 1.09, 0, 109.0, 1, -120.0),
        ("H", 3, 1.09, 0, 109.0, 1, 0.0),
        ("H", 3, 1.09, 0, 109.0, 1, 120.0),
        ("H", 3, 1.09, 0, 109.0, 1, -120.0),
    ],
    "vinyl_fluoride": [
        ("C",),
        ("C", 0, 1.33),
        ("F", 0, 1.35, 1, 121.0),
        ("H", 0, 1.09, 1, 123.0, 2, 180.0),
        ("H", 1, 1.09, 0, 121.0, 2, 0.0),
        ("H", 1, 1.09, 0, 121.0, 2, 180.0),
    ],
    "vinyl_chloride": [
        ("C",),
        ("C", 0, 1.33),
        ("Cl", 0, 1.73, 1, 122.0),
        ("H", 0, 1.09, 1, 122.0, 2, 180.0),
        ("H", 1, 1.09, 0, 121.0, 2, 0.0),
        ("H", 1, 1.09, 0, 121.0, 2, 180.0),
    ],
    "acrylonitrile": [
        ("C",),
        ("C", 0, 1.34),
        ("C", 1, 1.43, 0, 122.0),
        ("N", 2, 1.16, 1, 179.0, 0, 180.0),
        ("H", 0, 1.09, 1, 121.0, 2, 180.0),
        ("H", 0, 1.09, 1, 121.0, 2, 0.0),
        ("H", 1, 1.09, 0, 118.0, 2, 180.0),
    ],
    "diazomethane": [
        ("C",),
        ("N", 0, 1.30),
        ("N", 1, 1.13, 0, 179.0),
        ("H", 0, 1.08, 1, 120.0, 2, 0.0),
        ("H", 0, 1.08, 1, 120.0, 2, 180.0),
    ],
    "hydrazoic_acid": [
        ("N",),
        ("N", 0, 1.24),
        ("N", 1, 1.14, 0, 172.0),
        ("H", 0, 1.02, 1, 112.0, 2, 180.0),
    ],
    "formaldoxime": [
        ("C",),
        ("N", 0, 1.27),
        ("O", 1, 1.40, 0, 111.0),
        ("H", 2, 0.96, 1, 102.0, 0, 180.0),
        ("H", 0, 1.09, 1, 123.0, 2, 0.0),
        ("H", 0, 1.09, 1, 119.0, 2, 180.0),
    ],
    "methylenimine": [
        ("C",),
        ("N", 0, 1.27),
        ("H", 0, 1.10, 1, 122.0),
        ("H", 0, 1.09, 1, 119.0, 2, 180.0),
        ("H", 1, 1.03, 0, 110.0, 2, 180.0),
    ],
    "nitrogen_dioxide": [("N",), ("O", 0, 1.20), ("O", 0, 1.20, 1, 134.0)],
    "hydroxymethyl_radical": [
        ("C",),
        ("O", 0, 1.36),
        ("H", 0, 1.08, 1, 120.0),
        ("H", 0, 1.08, 1, 120.0, 2, 180.0),
        ("H", 1, 0.97, 0, 108.0, 2, 0.0),
    ],
    "methylthiyl_radical": [
        ("C",),
        ("S", 0, 1.77),
        ("H", 0, 1.09, 1, 110.0),
        ("H", 0, 1.09, 1, 110.0, 2, 120.0),
        ("H", 0, 1.09, 1, 110.0, 2, -120.0),
    ],
    "dimethyl_sulfide": [
        ("S",),
        ("C", 0, 1.81),
        ("C", 0, 1.81, 1, 99.0),
        ("H", 1, 1.09, 0, 107.0, 2, 180.0),
        ("H", 1, 1.09, 0, 111.0, 2, 60.0),
        ("H", 1, 1.09, 0, 111.0, 2, -60.0),
        ("H", 2, 1.09, 0, 107.0, 1, 180.0),
        ("H", 2, 1.09, 0, 111.0, 1, 60.0),
        ("H", 2, 1.09, 0, 111.0, 1, -60.0),
    ],
    "isocyanic_acid": [
        ("H",),
        ("N", 0, 1.00),
        ("C", 1, 1.21, 0, 128.0),
        ("O", 2, 1.17, 1, 172.0, 0, 180.0),
    ],
    "ethanol": [
        ("C",),
        ("C", 0, 1.52),
        ("O", 1, 1.43, 0, 108.0),
        ("H", 0, 1.09, 1, 110.0, 2, 180.0),
        ("H", 0, 1.09, 1, 110.0, 2, 60.0),
        ("H", 0, 1.09, 1, 110.0, 2, -60.0),
        ("H", 1, 1.10, 0, 109.0, 2, 120.0),
        ("H", 1, 1.10, 0, 109.0, 2, -120.0),
        ("H", 2, 0.96, 1, 108.5, 0, 180.0),
    ],
    "methyl_formate": [
        ("C",),
        ("O", 0, 1.20),
        ("O", 0, 1.34, 1, 125.0),
        ("C", 2, 1.44, 0, 116.0, 1, 0.0),
        ("H", 0, 1.10, 1, 124.0, 2, 180.0),
        ("H", 3, 1.09, 2, 106.0, 0, 180.0),
        ("H", 3, 1.09, 2, 110.0, 0, 60.0),
        ("H", 3, 1.09, 2, 110.0, 0, -60.0),
    ],
    "ethanethiol_radical": [
        ("C",),
        ("C", 0, 1.52),
        ("S", 1, 1.80, 0, 109.0),
        ("H", 0, 1.09, 1, 110.0, 2, 180.0),
        ("H", 0, 1.09, 1, 110.0, 2, 60.0),
        ("H", 0, 1.09, 1, 110.0, 2, -60.0),
        ("H", 1, 1.09, 0, 111.0, 2, 120.0),
        ("H", 1, 1.09, 0, 111.0, 2, -120.0),
    ],
    "sulfur_monoxide_dioxide": [
        ("S",),
        ("O", 0, 1.43),
        ("O", 0, 1.43, 1, 119.0),
        ("Cl", 0, 2.05, 1, 105.0, 2, 120.0),
        ("Cl", 0, 2.05, 1, 105.0, 2, -120.0),
    ],
}
RADICALS = {
    "methyl_radical",
    "amino_radical",
    "formyl_radical",
    "methoxy",
    "hydroperoxyl",
    "vinyl_radical",
    "ethyl_radical",
    "allyl_radical",
    "nitrogen_dioxide",
    "hydroxymethyl_radical",
    "methylthiyl_radical",
    "ethanethiol_radical",
}
RELAX_TRIPLET = {"methylene"}  # the molecule relaxes to its triplet


def nelec(el, charge):
    return sum(TORE[e] for e in el) - charge


# keyword families: (tag, keywords) valid for an even / odd number of electrons
EVEN = [
    ("c2", "C.I.=2"),
    ("c4", "C.I.=4"),
    ("c6", "C.I.=6"),
    ("c4r2", "C.I.=4 SINGLET ROOT=2"),
    ("c4r3", "C.I.=4 SINGLET ROOT=3"),
    ("c6r2", "C.I.=6 SINGLET ROOT=2"),
    ("c6r4", "C.I.=6 SINGLET ROOT=4"),
    ("c2t", "C.I.=2 TRIPLET"),
    ("c4t", "C.I.=4 TRIPLET"),
    ("c4t2", "C.I.=4 TRIPLET ROOT=2"),
    ("c6t", "C.I.=6 TRIPLET"),
    ("c6t2", "C.I.=6 TRIPLET ROOT=2"),
    ("c6t3", "C.I.=6 TRIPLET ROOT=3"),
    ("c5t", "C.I.=5 TRIPLET"),
    ("c3", "C.I.=3"),
    ("c42", "C.I.=(4,1)"),
    ("c62", "C.I.=(6,2)"),
    ("c62r2", "C.I.=(6,2) SINGLET ROOT=2"),
    ("c63t", "C.I.=(6,3) TRIPLET"),
    ("o22s", "OPEN(2,2) SINGLET"),
    ("o22t", "OPEN(2,2) TRIPLET"),
    ("o22", "OPEN(2,2)"),
    ("o22c4", "OPEN(2,2) C.I.=4"),
    ("o22c4r2", "OPEN(2,2) C.I.=4 ROOT=2"),
    ("o22c4t", "OPEN(2,2) C.I.=4 TRIPLET"),
    ("o22c6r3", "OPEN(2,2) C.I.=6 ROOT=3"),
    ("o22c6t2", "OPEN(2,2) C.I.=6 TRIPLET ROOT=2"),
    ("exci", "EXCI"),
    ("excic4", "EXCI C.I.=4"),
    ("birad", "BIRAD"),
    ("biradt", "BIRAD TRIPLET"),
    ("c4q", "C.I.=4 QUINTET"),
]
ODD = [
    ("o11", "OPEN(1,1)"),
    ("o11c3", "OPEN(1,1) C.I.=3"),
    ("o11c3r2", "OPEN(1,1) C.I.=3 ROOT=2"),
    ("o11c3d2", "OPEN(1,1) C.I.=3 DOUBLET ROOT=2"),
    ("o11c3r3", "OPEN(1,1) C.I.=3 ROOT=3"),
    ("o11c5", "OPEN(1,1) C.I.=5"),
    ("o11c5r3", "OPEN(1,1) C.I.=5 DOUBLET ROOT=3"),
    ("o11c5q", "OPEN(1,1) C.I.=5 QUARTET"),
    ("o11c4", "OPEN(1,1) C.I.=4"),
    ("c3", "C.I.=3"),
    ("c3r2", "C.I.=3 ROOT=2"),
    ("c5q", "C.I.=5 QUARTET"),
    ("c53", "C.I.=(5,2)"),
]


def candidates():
    """Candidate jobs: (name, molecule, charge, tag, keywords). Seeded, no reference to any result: every molecule gets two
    jobs as a neutral species (two keyword sets for its parity) and, with probability 0.7, one as a cation or anion."""
    out = []
    for mol in sorted(MOLS):
        rng = random.Random(8000 + sum(map(ord, mol)))
        el = [r[0] for r in MOLS[mol]]
        jobs = [(0, 2)]
        if rng.random() < 0.7:
            jobs.append((rng.choice([+1, -1]), 1))
        for charge, k in jobs:
            fams = ODD if nelec(el, charge) % 2 else EVEN
            for tag, kw in rng.sample(fams, k):
                suffix = "" if charge == 0 else ("_p" if charge > 0 else "_m")
                out.append((f"ci_{mol}_{tag}{suffix}", mol, charge, tag, kw))
    return out


def candidates_extra():
    """Second candidate list: BIRAD alone (the singlet ground state of a two-electron, two-level job) and EXCI (the second
    singlet) on every neutral closed-shell molecule that is not in the sets of the first list."""
    used = {
        mol
        for mol in MOLS
        for name in VISIBLE | HIDDEN
        if name.startswith(f"ci_{mol}_")
    }
    out = []
    for mol in sorted(MOLS):
        el = [r[0] for r in MOLS[mol]]
        if mol in used or mol in RADICALS or nelec(el, 0) % 2:
            continue
        for tag, kw in (("birad", "BIRAD"), ("exci", "EXCI")):
            out.append((f"ci_{mol}_{tag}", mol, 0, tag, kw))
    return out


def candidates_quartet():
    """Third candidate list: the second quartet state of a radical, on every neutral radical not in the earlier sets."""
    used = {
        mol
        for mol in MOLS
        for name in VISIBLE | HIDDEN | EXTRA_VISIBLE | EXTRA_HIDDEN
        if name.startswith(f"ci_{mol}_")
    }
    out = []
    for mol in sorted(MOLS):
        el = [r[0] for r in MOLS[mol]]
        if mol in used or not nelec(el, 0) % 2:
            continue
        for tag, kw in (
            ("c5qr2", "C.I.=5 QUARTET ROOT=2"),
            ("o11c5qr2", "OPEN(1,1) C.I.=5 QUARTET ROOT=2"),
        ):
            out.append((f"ci_{mol}_{tag}", mol, 0, tag, kw))
    return out


WIDE_EVEN = [
    ("c71", "C.I.=(7,1)"),
    ("c71r2", "C.I.=(7,1) SINGLET ROOT=2"),
    ("c81", "C.I.=(8,1)"),
    ("c81t2", "C.I.=(8,1) TRIPLET ROOT=2"),
    ("c91r3", "C.I.=(9,1) SINGLET ROOT=3"),
]
WIDE_ODD = [
    ("c71", "C.I.=(7,1)"),
    ("c71d2", "C.I.=(7,1) DOUBLET ROOT=2"),
    ("c81q", "C.I.=(8,1) QUARTET"),
]


def candidates_wide():
    """Fourth candidate list: active spaces of seven to nine orbitals, one seeded keyword set per neutral molecule."""
    out = []
    for mol in sorted(MOLS):
        rng = random.Random(9100 + sum(map(ord, mol)))
        el = [r[0] for r in MOLS[mol]]
        fams = WIDE_ODD if nelec(el, 0) % 2 else WIDE_EVEN
        tag, kw = rng.choice(fams)
        out.append((f"ci_{mol}_{tag}", mol, 0, tag, kw))
    return out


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
    try:
        return float(m.group(1).replace("D", "E")) if m else None
    except ValueError:
        return None


MULT = {
    "SINGLET": 1,
    "DOUBLET": 2,
    "TRIPLET": 3,
    "QUARTET": 4,
    "QUINTET": 5,
    "SEXTET": 6,
    "SEPTET": 7,
    "???????": 11,
}
ABELIAN = {"C1", "Cs", "Ci", "C2", "C2v", "C2h", "D2", "D2h"}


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
        try:
            subprocess.run(
                env + [MOPAC, "j.mop"],
                cwd=d,
                capture_output=True,
                timeout=300,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return {"error": "timeout"}
        out = open(f"{d}/j.out").read() if os.path.exists(f"{d}/j.out") else ""
        if not os.path.exists(f"{d}/j.aux"):
            return {
                "error": "no aux: "
                + " ".join(re.findall(r"\*\s+(.*?)\s+\*\n", out)[-3:])[:160]
            }
        t = open(f"{d}/j.aux").read()
        r = {
            "heat_of_formation": scal(t, "HEAT_OF_FORMATION:KCAL/MOL"),
            "ionization_potential": scal(t, "IONIZATION_POTENTIAL:EV"),
            "dipole": scal(t, "DIPOLE:DEBYE"),
            "atom_charges": blk(t, "ATOM_CHARGES"),
            "state_energy": scal(t, "STATE_ENERGY_ABSOLUTE:EV"),
            "excitation_energy": scal(t, "STATE_ENERGY_RELATIVE:EV"),
            "x_opt": blk(t, "ATOM_X_OPT:ANGSTROMS"),
        }
        m = re.search(r"POINT_GROUP=(\S+)", t)
        r["point_group"] = m.group(1) if m else None
        m = re.search(r"STATE_DEGENERACY=(\d+)", t)
        r["degeneracy"] = int(m.group(1)) if m else None
        m = re.search(r"STATE_REQUESTED=\s*(\d+)", t)
        r["root"] = int(m.group(1)) if m else None
        m = re.search(r"NO OF CONFIGURATIONS CONSIDERED =\s*(\d+)", out)
        r["n_configurations"] = int(m.group(1)) if m else None
        rows = []
        if "ABSOLUTE     RELATIVE" in out:
            for ln in out.split("ABSOLUTE     RELATIVE")[-1].splitlines():
                m = re.match(
                    r"^\s*(\d+)\+?\s+(-?\d+\.\d+)\s+(-?\d+\.\d+)\s+(\d+)\+?\s+(\S+)\s*(\S*)",
                    ln,
                )
                if m:
                    rows.append(
                        (
                            int(m.group(1)),
                            float(m.group(2)),
                            float(m.group(3)),
                            int(m.group(4)),
                            m.group(5),
                            m.group(6),
                        )
                    )
        r["table"] = rows
        if (
            rows
            and r["heat_of_formation"] is not None
            and r["atom_charges"] is not None
        ):
            n = min(len(rows), LISTED)
            r["state_energies"] = [x[2] for x in rows[:n]]
            r["state_multiplicities"] = [MULT.get(x[4], 0) for x in rows[:n]]
        if r["heat_of_formation"] is None or r["atom_charges"] is None:
            return {
                "error": "incomplete aux: "
                + " ".join(re.findall(r"\*\s+(.*?)\s+\*\n", out)[-3:])[:160]
            }
        bad = [
            w
            for w in (
                "CONVERGERS ARE NOW FORCED ON",
                "UNABLE",
                "FAILED",
                "NOT ACHIEVED",
                "ERROR",
                "DEGENERATE ENERGY LEVELS",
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


def keywords(charge, kw):
    parts = ["PM7", "1SCF"]
    if charge:
        parts.append(f"CHARGE={charge}")
    parts += [kw, "MECI", "AUX(PRECISION=9)", "NOINTER", "XYZ"]
    return " ".join(parts)


def spread(a, b):
    s = {}
    for k in TOL:
        va, vb = a[k] if k in a else None, b[k] if k in b else None
        if va is None or vb is None:
            continue
        s[k] = float(np.max(np.abs(np.array(va, float) - np.array(vb, float))))
    return s


def well_defined(r, root_info):
    """Reasons why the state of a reference run is not a well-defined, reproducible quantity (empty list: fine)."""
    why = []
    rows = r["table"]
    if r["degeneracy"] != 1:
        why.append(
            f"selected root is degenerate ({r['degeneracy']} states within 0.01 eV)"
        )
    if r["point_group"] not in ABELIAN and r["point_group"] is not None:
        why.append(f"point group {r['point_group']} has degenerate irreps")
    if not rows:
        return why + ["no state table"]
    upto = max(LISTED, (r["root"] or 1) + 2)
    sub = rows[:upto]
    for k in range(1, len(sub)):
        if sub[k][0] != sub[k - 1][0] + 1:
            why.append("hidden degenerate manifold in the table")
            break
    for k in range(1, len(sub)):
        gap = sub[k][1] - sub[k - 1][1]
        if gap < 5e-3:
            why.append(f"states {k} and {k + 1} are {gap:.1e} eV apart")
            break
    root = r["root"]
    if (
        root is not None
        and root < len(rows)
        and rows[root][1] - rows[root - 1][1] < 0.05
    ):
        why.append(
            f"next state is {rows[root][1] - rows[root - 1][1]:.3f} eV above the root"
        )
    if any(m == 11 for m in r.get("state_multiplicities", [])):
        why.append("a state without pure spin")
    return why


def process(case):
    name, mol, charge, tag, kw = case
    el, xyz0 = zmat(MOLS[mol])
    rng = random.Random(9000 + sum(map(ord, name)))
    log = {"name": name, "molecule": mol, "charge": charge, "keywords": kw}
    # relax once (loose) with the original, as the ground state: UHF doublet / triplet for open shells
    ne = nelec(el, charge)
    pre_kw = "PM7 EF GNORM=0.5 AUX(PRECISION=9) NOINTER XYZ" + (
        f" CHARGE={charge}" if charge else ""
    )
    if ne % 2:
        pre_kw += " UHF DOUBLET"
    elif mol in RELAX_TRIPLET:
        pre_kw += " UHF TRIPLET"
    pre = run_mopac(pre_kw, el, xyz0)
    if pre.get("x_opt") is None:
        log["dropped"] = "pre-relaxation failed: " + str(pre.get("error"))
        return log, None
    xr = np.array(pre["x_opt"]).reshape(-1, 3)
    x = xr + np.array([[rng.gauss(0, NOISE) for _ in range(3)] for _ in xr])
    full = keywords(charge, kw)
    ref = run_mopac(full, el, x, keep="/tmp/keep_" + name + ".aux")
    if "error" in ref:
        log["dropped"] = "reference run: " + ref["error"]
        return log, None
    why = well_defined(ref, None)
    if why:
        log["dropped"] = "not a well-defined state: " + "; ".join(why)
        return log, None
    runs = [
        run_mopac(full, el, x @ rot(s).T + np.array([0.3, -0.2, 0.1]))
        for s in (1, 2, 3)
    ]
    again = run_mopac(full, el, x)
    one = run_mopac(full, el, x, threads=1)
    nosym = run_mopac(full + " NOSYM", el, x)
    if "error" in nosym:
        log["dropped"] = "NOSYM run: " + nosym["error"]
        return log, None
    if (
        nosym["root"] != ref["root"]
        or nosym["state_multiplicities"] != ref["state_multiplicities"]
        or abs(nosym["heat_of_formation"] - ref["heat_of_formation"]) > 1e-7
        or max(spread(ref, nosym).values()) > 1e-5
    ):
        log["dropped"] = (
            "the root or the spectrum depends on the point-group analysis (differs with NOSYM)"
        )
        return log, None
    for r in runs + [again, one]:
        if "error" in r:
            log["dropped"] = "rotated/repeated run: " + r["error"]
            return log, None
        if (
            r["n_configurations"] != ref["n_configurations"]
            or r.get("state_multiplicities") != ref.get("state_multiplicities")
            or r["root"] != ref["root"]
        ):
            log["dropped"] = (
                "the states change under rotation (number of configurations, multiplicities or root)"
            )
            return log, None
    worst = {}
    for r in runs:
        for k, v in spread(ref, r).items():
            worst[k] = max(worst.get(k, 0.0), v)
    rep = max(spread(ref, again).values())
    thr = max(spread(ref, one).values())
    log["rotation_spread"] = worst
    log["repeat_spread"] = rep
    log["one_thread_spread"] = thr
    over = [k for k, v in worst.items() if v > 0.5 * TOL[k]]
    if over:
        log["dropped"] = (
            "moves under rotation by more than half the tolerance: " + ",".join(over)
        )
        return log, None
    if rep > 1e-9 or thr > 0.5 * min(TOL.values()):
        log["dropped"] = f"not reproducible (repeat {rep:.1e}, one thread {thr:.1e})"
        return log, None
    rec = {
        "kind": "ci",
        "elements": el,
        "keywords": full,
        "heat_of_formation": ref["heat_of_formation"],
        "atom_charges": ref["atom_charges"],
        "ionization_potential": ref["ionization_potential"],
        "dipole": ref["dipole"],
        "state_energy": ref["state_energy"],
        "excitation_energy": ref["excitation_energy"],
        "state_energies": ref["state_energies"],
        "state_multiplicities": ref["state_multiplicities"],
        "n_configurations": ref["n_configurations"],
    }
    body = "".join(
        f" {e:2s} {v[0]:14.8f} 1 {v[1]:14.8f} 1 {v[2]:14.8f} 1\n" for e, v in zip(el, x)
    )
    log["root"] = ref["root"]
    log["point_group"] = ref["point_group"]
    log["root_multiplicity"] = (
        ref["state_multiplicities"][
            min(ref["root"], len(ref["state_multiplicities"])) - 1
        ]
        if ref["root"]
        else None
    )
    return log, (rec, f"{full}\n{name}\n\n{body}", "/tmp/keep_" + name + ".aux")


# Sets chosen from the pool (every candidate that passed the checks): 6 visible cases and 36 other cases whose molecules do
# not occur among the visible ones, one case per molecule, spread over the job types (ground-state and excited singlets,
# triplets, quartets and quintets; C.I.=n, C.I.=(n,m), OPEN(2,2), EXCI, BIRAD, OPEN(1,1); neutral molecules, cations, anions).
VISIBLE = {
    "ci_water_c4",
    "ci_ammonia_c4r3",
    "ci_ketene_c4t",
    "ci_formaldehyde_o22c6t2",
    "ci_amino_radical_o11c3r2",
    "ci_dichloromethane_birad",
}
HIDDEN = {
    # closed-shell molecules: C.I. ground state and excited singlets
    "ci_acetone_c6",
    "ci_formic_acid_c6",
    "ci_methyl_formate_c62",
    "ci_carbonyl_fluoride_c62",
    "ci_ethanol_c3r2_p",
    "ci_acrylonitrile_o11c3r2_m",
    "ci_chloroform_c4r3",
    "ci_dimethyl_ether_c4r2",
    "ci_formamide_c4r3",
    "ci_hydrazine_c6r4",
    "ci_methanethiol_c6r4",
    "ci_thioformaldehyde_c6r2",
    "ci_formaldoxime_c53_m",
    # triplets of closed-shell molecules
    "ci_acetaldehyde_c6t2",
    "ci_isocyanic_acid_c6t2",
    "ci_hydrazoic_acid_c6t3",
    "ci_ethylene_c63t",
    "ci_methyl_chloride_c4t",
    "ci_nitrous_acid_c6t",
    # two half-filled levels
    "ci_nitromethane_o22c4r2",
    "ci_butadiene_o22c4t",
    "ci_sulfur_dioxide_o22s",
    "ci_ozone_o22s",
    "ci_methylamine_c53_p",
    "ci_hypochlorous_acid_o22s",
    "ci_propene_exci",
    "ci_hydroxylamine_exci",
    "ci_methyl_fluoride_o22c6t2",
    # radicals with RHF
    "ci_allyl_radical_o11c5r3",
    "ci_ethyl_radical_o11c3d2",
    "ci_hydroperoxyl_o11c3d2",
    "ci_methylthiyl_radical_o11c3r3",
    "ci_hydroxymethyl_radical_o11c3r3",
    "ci_methoxy_c5q",
    "ci_vinyl_radical_o11c5r3",
    "ci_methanol_o11c4_p",
}


# Sets chosen from the second list (`extra-pool`), same rules: one case per molecule, no molecule in both sets or in the first sets.
# The public EXCI example: the second state overall is a triplet, so the second singlet (what EXCI asks for) is another state.
EXTRA_VISIBLE = {"ci_methylenimine_exci"}
EXTRA_HIDDEN = {
    "ci_difluoromethane_birad",
    "ci_dimethyl_sulfide_birad",
    "ci_vinyl_chloride_birad",
}


# Chosen from the third list (`quartet-pool`): one case per molecule, both keyword sets.
QUARTET_HIDDEN = {
    "ci_ethanethiol_radical_o11c5qr2",
    "ci_formyl_radical_c5qr2",
    "ci_nitrogen_dioxide_o11c5qr2",
}


# Chosen from the fourth list (`wide-pool`).
WIDE_HIDDEN = {
    "ci_acetonitrile_c81",
    "ci_allyl_radical_c81q",
    "ci_diazomethane_c71",
    "ci_dimethyl_sulfide_c81t2",
    "ci_propene_c71r2",
    "ci_sulfur_monoxide_dioxide_c81",
    "ci_vinyl_radical_c71d2",
}


# fifth list (arguments `edge` and `edge-pool`, v30): active spaces with more doubly occupied than empty orbitals
# (C.I.=(n,m) with 2m > n), odd active spaces on closed shells with ROOT and no spin keyword, and C.I.=(n,m) with a root or
# spin keyword on radicals and ions; two seeded keyword sets per molecule, neutral or (probability 0.5) a cation or anion
EDGE_EVEN = [
    ("c43", "C.I.=(4,3)"),
    ("c64r2", "C.I.=(6,4) SINGLET ROOT=2"),
    ("c53t", "C.I.=(5,3) TRIPLET"),
    ("c74", "C.I.=(7,4)"),
    ("c5r3", "C.I.=5 ROOT=3"),
    ("c7t2", "C.I.=7 TRIPLET ROOT=2"),
    ("c41r4", "C.I.=(4,1) ROOT=4"),
    ("c63r5", "C.I.=(6,3) ROOT=5"),
    ("c32r2", "C.I.=(3,2) ROOT=2"),
]
EDGE_ODD = [
    ("c62d2", "C.I.=(6,2) DOUBLET ROOT=2"),
    ("c63q", "C.I.=(6,3) QUARTET"),
    ("c41", "C.I.=(4,1)"),
    ("c74d3", "C.I.=(7,4) DOUBLET ROOT=3"),
    ("o11c6r2", "OPEN(1,1) C.I.=6 ROOT=2"),
    ("c42r3", "C.I.=(4,2) ROOT=3"),
    ("c53q2", "C.I.=(5,3) QUARTET ROOT=2"),
]


def candidates_edge():
    """Fifth candidate list: two seeded keyword sets of EDGE_EVEN / EDGE_ODD per molecule."""
    out = []
    for mol in sorted(MOLS):
        rng = random.Random(9500 + sum(map(ord, mol)))
        el = [r[0] for r in MOLS[mol]]
        charge = rng.choice([+1, -1]) if rng.random() < 0.5 else 0
        fams = EDGE_ODD if nelec(el, charge) % 2 else EDGE_EVEN
        suffix = "" if charge == 0 else ("_p" if charge > 0 else "_m")
        for tag, kw in rng.sample(fams, 2):
            out.append((f"ci_{mol}_{tag}{suffix}", mol, charge, tag, kw))
    return out


EDGE_HIDDEN = set()


def main():
    os.makedirs(OUT, exist_ok=True)
    if EDGE:
        cands, visible, hidden = candidates_edge(), set(), EDGE_HIDDEN
    elif WIDE:
        cands, visible, hidden = candidates_wide(), set(), WIDE_HIDDEN
    elif QUART:
        cands, visible, hidden = candidates_quartet(), set(), QUARTET_HIDDEN
    elif EXTRA:
        cands, visible, hidden = candidates_extra(), EXTRA_VISIBLE, EXTRA_HIDDEN
    else:
        cands, visible, hidden = candidates(), VISIBLE, HIDDEN
    with ThreadPoolExecutor(3) as ex:
        results = list(ex.map(process, cands))
    logs = []
    kept = {"visible": 0, "hidden": 0, "pool": 0}
    for case, (log, res) in zip(cands, results):
        name = case[0]
        if POOL:
            group = "pool"
        else:
            group = "visible" if name in visible else "hidden"
        log["group"] = group
        if res is not None and not POOL and name not in visible and name not in hidden:
            log["kept"] = False
            log["note"] = "passes every check, not selected"
            print(f"{name:44s} passes, not selected", flush=True)
            logs.append(log)
            continue
        if res is not None:
            rec, mop_text, aux = res
            d = f"{OUT}/{group}/{name}"
            os.makedirs(d, exist_ok=True)
            open(f"{d}/{name}.mop", "w").write(mop_text)
            json.dump(rec, open(f"{d}/{name}.json", "w"), indent=1)
            if group in ("visible", "pool"):
                shutil.copy(aux, f"{d}/{name}.aux")
            kept[group] += 1
            log["kept"] = True
        status = "kept" if res is not None else "DROPPED " + log["dropped"]
        print(f"{name:44s} {status}", flush=True)
        logs.append(log)
    json.dump(
        {"kept": kept, "cases": logs}, open(f"{OUT}/generation_log.json", "w"), indent=1
    )
    print(kept)


if __name__ == "__main__":
    main()
