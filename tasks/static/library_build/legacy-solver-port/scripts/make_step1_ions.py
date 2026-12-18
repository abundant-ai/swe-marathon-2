"""Build extra hidden area-1 references: EF geometry optimizations of ions and open-shell species (UHF doublets and triplets).

Run inside the mopac-linref image:

  docker run --rm -m 2g --cpuset-cpus 0-3 -v <task>/scripts:/scripts:ro -v <out>:/out mopac-linref \
      python3 /scripts/make_step1_ions.py /out [pool | name1,name2,...]

Why: the scope of the area names ions (CHARGE=n) and UHF doublets and triplets, but the first set of hidden optimization cases
(make_pilot4.py) was neutral and closed-shell. The jobs here use the same keywords as those cases,
`PM7 [CHARGE=n] [UHF DOUBLET|TRIPLET] PRECISE EF GNORM=0.01 AUX(PRECISION=9) NOINTER XYZ T=1200`, Cartesian coordinates with
all flags 1, a geometry that is a once-relaxed structure plus seeded noise of 0.08 A (as make_pilot4.py). The candidates at the
end of CANDS (added 2026-12-06) are fluorine-containing molecules and ions: no hidden area-1 optimization had an F atom.

Screen (same practice as scripts/check_opt_reproducibility.py, with the stricter rule of half the tolerance): the original is run
on the input, on 5 randomly rotated and translated copies, again unchanged and with one OpenMP thread. A candidate is dropped
(reason and spreads go to /out/generation_log.json: names and spreads only) when
  * the original did not finish, did not report its gradient test as passed, printed a failure or had to switch on its fallback
    convergers ("ALL CONVERGERS ARE NOW FORCED ON": the SCF path of those runs is not reproducible), or
  * the optimized structure falls apart into fragments, or
  * any compared quantity of a copy differs from the unchanged run by more than half of its optimization tolerance (heat 5e-3
    kcal/mol, every interatomic distance 3e-3 A, atom charges 1e-3, ionization potential 1e-3 eV, dipole 1e-3 Debye) or the
    repeated run is not identical.
Output: /out/pool/<case>/<case>.{mop,json,aux} for every candidate that passes (argument `pool`), or /out/hidden/<case>/ for the
named cases only.
"""

import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import make_pilot3 as b3  # noqa: E402  (mop writer)
import make_step8 as m8  # noqa: E402  (Z-matrix builder, AUX readers, rotation)

OUT = sys.argv[1] if len(sys.argv) > 1 else "/out"
MODE = sys.argv[2] if len(sys.argv) > 2 else "pool"
MOPAC = "/build/mopac"
NOISE = 0.08  # Angstrom, as the existing area-1 optimization cases
TOL = {
    "heat_of_formation": 5e-3,
    "geometry": 3e-3,
    "atom_charges": 1e-3,
    "ionization_potential": 1e-3,
    "dipole": 1e-3,
}
TORE = {"H": 1, "C": 4, "N": 5, "O": 6, "F": 7, "P": 5, "S": 6, "Cl": 7, "Br": 7}
RCOV = {
    "H": 0.31,
    "C": 0.76,
    "N": 0.71,
    "O": 0.66,
    "F": 0.57,
    "P": 1.07,
    "S": 1.05,
    "Cl": 1.02,
    "Br": 1.20,
}


def sub(rows, extra):
    return list(rows) + list(extra)


M = m8.MOLS
RING = [
    ("C",),
    ("C", 0, 1.40),
    ("C", 1, 1.40, 0, 120.0),
    ("C", 2, 1.40, 1, 120.0, 0, 0.0),
    ("C", 3, 1.40, 2, 120.0, 1, 0.0),
    ("C", 4, 1.40, 3, 120.0, 2, 0.0),
]


def ring_h(i, d=1.08):
    return ("H", i, d, (i + 1) % 6, 120.0, (i + 2) % 6, 180.0)


def ring_with(first, skip_h=()):
    """Benzene ring (atoms 0 to 5), then the rows in `first` (the substituent of atom 0, atom 6 on), then an H on each of the other
    ring atoms."""
    rows = list(RING) + list(first)
    return rows + [ring_h(i) for i in range(1, 6) if i not in skip_h]


def pyridine_h():  # protonated pyridine: ring atom 0 is N, with its H
    rows = [("N",)] + RING[1:]
    rows += [ring_h(i) for i in range(1, 6)]
    rows += [("H", 0, 1.02, 1, 120.0, 2, 180.0)]
    return rows


# name -> (Z-matrix rows, charge, spin) ; spin: None (closed shell), "DOUBLET" or "TRIPLET"
CANDS = {
    # closed-shell cations
    "methyloxonium": (
        sub(
            M["methanol"][:5],
            [("H", 1, 0.98, 0, 114.0, 2, 60.0), ("H", 1, 0.98, 0, 114.0, 2, -60.0)],
        ),
        +1,
        None,
    ),
    "dimethylammonium": (
        [
            ("N",),
            ("C", 0, 1.50),
            ("C", 0, 1.50, 1, 112.0),
            ("H", 1, 1.09, 0, 108.0, 2, 180.0),
            ("H", 1, 1.09, 0, 110.0, 2, 60.0),
            ("H", 1, 1.09, 0, 110.0, 2, -60.0),
            ("H", 2, 1.09, 0, 108.0, 1, 180.0),
            ("H", 2, 1.09, 0, 110.0, 1, 60.0),
            ("H", 2, 1.09, 0, 110.0, 1, -60.0),
            ("H", 0, 1.03, 1, 107.0, 2, 120.0),
            ("H", 0, 1.03, 1, 107.0, 2, -120.0),
        ],
        +1,
        None,
    ),
    "hydrazinium": (
        [
            ("N",),
            ("N", 0, 1.45),
            ("H", 0, 1.03, 1, 108.0),
            ("H", 0, 1.03, 1, 108.0, 2, 120.0),
            ("H", 0, 1.03, 1, 108.0, 2, -120.0),
            ("H", 1, 1.02, 0, 108.0, 2, 60.0),
            ("H", 1, 1.02, 0, 108.0, 2, -60.0),
        ],
        +1,
        None,
    ),
    "phosphonium": (
        [
            ("P",),
            ("H", 0, 1.40),
            ("H", 0, 1.40, 1, 109.5),
            ("H", 0, 1.40, 1, 109.5, 2, 120.0),
            ("H", 0, 1.40, 1, 109.5, 2, -120.0),
        ],
        +1,
        None,
    ),
    "sulfonium": (
        [
            ("S",),
            ("H", 0, 1.36),
            ("H", 0, 1.36, 1, 95.0),
            ("H", 0, 1.36, 1, 95.0, 2, 100.0),
        ],
        +1,
        None,
    ),
    "protonated_dimethyl_ether": (
        [
            ("O",),
            ("C", 0, 1.50),
            ("C", 0, 1.50, 1, 115.0),
            ("H", 0, 0.98, 1, 110.0, 2, 120.0),
            ("H", 1, 1.09, 0, 107.0, 2, 180.0),
            ("H", 1, 1.09, 0, 110.0, 2, 60.0),
            ("H", 1, 1.09, 0, 110.0, 2, -60.0),
            ("H", 2, 1.09, 0, 107.0, 1, 180.0),
            ("H", 2, 1.09, 0, 110.0, 1, 60.0),
            ("H", 2, 1.09, 0, 110.0, 1, -60.0),
        ],
        +1,
        None,
    ),
    "protonated_formaldehyde": (
        [
            ("C",),
            ("O", 0, 1.26),
            ("H", 0, 1.09, 1, 120.0),
            ("H", 0, 1.09, 1, 120.0, 2, 180.0),
            ("H", 1, 0.98, 0, 115.0, 2, 180.0),
        ],
        +1,
        None,
    ),
    "allyl_cation": (M["allyl_radical"], +1, None),
    "protonated_pyridine": (pyridine_h(), +1, None),
    # closed-shell anions
    "formate": (M["formate"], -1, None),
    "nitrite": (M["nitrite"], -1, None),
    "methoxide": (M["methoxy"], -1, None),
    "methanethiolate": (M["methylthiyl_radical"], -1, None),
    "ethoxide": (M["ethanol"][:-1], -1, None),
    "hydroperoxide": (M["hydroperoxyl"], -1, None),
    "allyl_anion": (M["allyl_radical"], -1, None),
    "dihydrogen_phosphate": (
        [
            ("P",),
            ("O", 0, 1.50),
            ("O", 0, 1.62, 1, 112.0),
            ("O", 0, 1.62, 1, 112.0, 2, 120.0),
            ("O", 0, 1.62, 1, 112.0, 2, -120.0),
            ("H", 2, 0.96, 0, 115.0, 1, 60.0),
            ("H", 3, 0.96, 0, 115.0, 1, 60.0),
        ],
        -1,
        None,
    ),
    "phenoxide": (
        ring_with([("O", 0, 1.27, 1, 120.0, 2, 180.0)], skip_h=(0,)),
        -1,
        None,
    ),
    "chloroacetate": (
        [
            ("C",),
            ("O", 0, 1.26),
            ("O", 0, 1.26, 1, 125.0),
            ("C", 0, 1.54, 1, 117.0, 2, 180.0),
            ("Cl", 3, 1.80, 0, 112.0, 1, 0.0),
            ("H", 3, 1.09, 0, 110.0, 1, 120.0),
            ("H", 3, 1.09, 0, 110.0, 1, -120.0),
        ],
        -1,
        None,
    ),
    # radical cations and anions (UHF doublets)
    "methanol_radical_cation": (M["methanol"], +1, "DOUBLET"),
    "methylamine_radical_cation": (M["methylamine"], +1, "DOUBLET"),
    "dimethyl_sulfide_radical_cation": (M["dimethyl_sulfide"], +1, "DOUBLET"),
    "hydrazine_radical_cation": (M["hydrazine"], +1, "DOUBLET"),
    "butadiene_radical_cation": (M["butadiene"], +1, "DOUBLET"),
    "formamide_radical_cation": (M["formamide"], +1, "DOUBLET"),
    "nitromethane_radical_anion": (M["nitromethane"], -1, "DOUBLET"),
    "acrylonitrile_radical_anion": (M["acrylonitrile"], -1, "DOUBLET"),
    "sulfur_dioxide_radical_anion": (M["sulfur_dioxide"], -1, "DOUBLET"),
    "ozone_radical_anion": (M["ozone"], -1, "DOUBLET"),
    "carbon_dioxide_radical_anion": (M["carbon_dioxide"], -1, "DOUBLET"),
    # neutral radicals (UHF doublets)
    "methoxy_radical": (M["methoxy"], 0, "DOUBLET"),
    "methylthiyl_radical": (M["methylthiyl_radical"], 0, "DOUBLET"),
    "hydroperoxyl_radical": (M["hydroperoxyl"], 0, "DOUBLET"),
    "formyl_radical": (M["formyl_radical"], 0, "DOUBLET"),
    "vinyl_radical": (M["vinyl_radical"], 0, "DOUBLET"),
    "allyl_radical": (M["allyl_radical"], 0, "DOUBLET"),
    "ethyl_radical": (M["ethyl_radical"], 0, "DOUBLET"),
    "hydroxymethyl_radical": (M["hydroxymethyl_radical"], 0, "DOUBLET"),
    "bromomethyl_radical": (
        [
            ("C",),
            ("Br", 0, 1.90),
            ("H", 0, 1.08, 1, 116.0),
            ("H", 0, 1.08, 1, 116.0, 2, 180.0),
        ],
        0,
        "DOUBLET",
    ),
    "phenoxy_radical": (
        ring_with([("O", 0, 1.25, 1, 120.0, 2, 180.0)], skip_h=(0,)),
        0,
        "DOUBLET",
    ),
    "phenyl_radical": (ring_with([], skip_h=(0,)), 0, "DOUBLET"),
    "benzyl_radical": (
        ring_with(
            [
                ("C", 0, 1.40, 1, 120.0, 2, 180.0),
                ("H", 6, 1.08, 0, 120.0, 1, 0.0),
                ("H", 6, 1.08, 0, 120.0, 1, 180.0),
            ]
        ),
        0,
        "DOUBLET",
    ),
    # triplets
    "formaldehyde_triplet": (M["formaldehyde"], 0, "TRIPLET"),
    "thioformaldehyde_triplet": (M["thioformaldehyde"], 0, "TRIPLET"),
    "ethylene_triplet": (M["ethylene"], 0, "TRIPLET"),
    "acetaldehyde_triplet": (M["acetaldehyde"], 0, "TRIPLET"),
    "acetylene_triplet": (M["acetylene"], 0, "TRIPLET"),
    "methylnitrene": (
        [
            ("C",),
            ("N", 0, 1.45),
            ("H", 0, 1.09, 1, 108.0),
            ("H", 0, 1.09, 1, 108.0, 2, 120.0),
            ("H", 0, 1.09, 1, 108.0, 2, -120.0),
        ],
        0,
        "TRIPLET",
    ),
    "butadiene_triplet": (M["butadiene"], 0, "TRIPLET"),
    "acrolein_triplet": (M["acrolein"], 0, "TRIPLET"),
    "carbonyl_fluoride_triplet": (M["carbonyl_fluoride"], 0, "TRIPLET"),
    "nitrogen_dioxide_cation_triplet": (M["nitrogen_dioxide"], +1, "TRIPLET"),
    "formamide_triplet": (M["formamide"], 0, "TRIPLET"),
    "methylamine_cation_triplet": (M["methylamine"], +1, "TRIPLET"),
    "formate_anion_triplet": (M["formate"], -1, "TRIPLET"),
    # fluorine-containing optimizations (added 2026-12-06: the hidden area-1 optimizations had no F atom)
    "trifluoroacetate": (
        [
            ("C",),
            ("O", 0, 1.25),
            ("O", 0, 1.25, 1, 128.0),
            ("C", 0, 1.55, 1, 116.0, 2, 180.0),
            ("F", 3, 1.35, 0, 111.0, 1, 0.0),
            ("F", 3, 1.35, 0, 111.0, 1, 120.0),
            ("F", 3, 1.35, 0, 111.0, 1, -120.0),
        ],
        -1,
        None,
    ),
    "fluoroacetate": (
        [
            ("C",),
            ("O", 0, 1.26),
            ("O", 0, 1.26, 1, 125.0),
            ("C", 0, 1.54, 1, 117.0, 2, 180.0),
            ("F", 3, 1.38, 0, 112.0, 1, 0.0),
            ("H", 3, 1.09, 0, 110.0, 1, 120.0),
            ("H", 3, 1.09, 0, 110.0, 1, -120.0),
        ],
        -1,
        None,
    ),
    "trifluoromethoxide": (
        [
            ("C",),
            ("O", 0, 1.23),
            ("F", 0, 1.40, 1, 115.0),
            ("F", 0, 1.40, 1, 115.0, 2, 120.0),
            ("F", 0, 1.40, 1, 115.0, 2, -120.0),
        ],
        -1,
        None,
    ),
    "bifluoride": ([("F",), ("H", 0, 1.14), ("F", 1, 1.14, 0, 179.0)], -1, None),
    "fluoroacetonitrile": (
        [
            ("C",),
            ("C", 0, 1.46),
            ("N", 1, 1.16, 0, 179.0),
            ("F", 0, 1.38, 1, 110.0, 2, 0.0),
            ("H", 0, 1.09, 1, 109.5, 3, 120.0),
            ("H", 0, 1.09, 1, 109.5, 3, -120.0),
        ],
        0,
        None,
    ),
    "difluoroethylene": (
        [
            ("C",),
            ("C", 0, 1.32),
            ("F", 0, 1.33, 1, 125.0),
            ("F", 0, 1.33, 1, 125.0, 2, 180.0),
            ("H", 1, 1.08, 0, 120.0, 2, 0.0),
            ("H", 1, 1.08, 0, 120.0, 2, 180.0),
        ],
        0,
        None,
    ),
    "tetrafluoroethylene": (
        [
            ("C",),
            ("C", 0, 1.33),
            ("F", 0, 1.33, 1, 123.5),
            ("F", 0, 1.33, 1, 123.5, 2, 180.0),
            ("F", 1, 1.33, 0, 123.5, 2, 0.0),
            ("F", 1, 1.33, 0, 123.5, 2, 180.0),
        ],
        0,
        None,
    ),
    "vinyl_fluoride": (M["vinyl_fluoride"], 0, None),
    "formyl_fluoride": (M["formyl_fluoride"], 0, None),
    "fluoropyridine": (
        [
            ("C",),
            ("N", 0, 1.34),
            ("C", 1, 1.34, 0, 120.0),
            ("C", 2, 1.39, 1, 120.0, 0, 0.0),
            ("C", 3, 1.39, 2, 120.0, 1, 0.0),
            ("C", 4, 1.39, 3, 120.0, 2, 0.0),
            ("F", 0, 1.35, 1, 118.0, 2, 180.0),
        ]
        + [ring_h(i) for i in range(2, 6)],
        0,
        None,
    ),
    "trifluoromethyl_radical": (
        [
            ("C",),
            ("F", 0, 1.32),
            ("F", 0, 1.32, 1, 111.0),
            ("F", 0, 1.32, 1, 111.0, 2, 120.0),
        ],
        0,
        "DOUBLET",
    ),
    "difluoromethyl_radical": (
        [
            ("C",),
            ("F", 0, 1.34),
            ("F", 0, 1.34, 1, 112.0),
            ("H", 0, 1.08, 1, 115.0, 2, 140.0),
        ],
        0,
        "DOUBLET",
    ),
}


# second list (argument `ctriplet`, v29 audit: no area-1 optimization was a charged UHF triplet): even-electron ions in their
# triplet state, mostly ions of the radicals above; output goes to /out/pool like the first list
CTRIPLET = {
    "nitrenium_triplet": ([("N",), ("H", 0, 1.03), ("H", 0, 1.03, 1, 140.0)], +1, "TRIPLET"),
    "phosphenium_triplet": ([("P",), ("H", 0, 1.42), ("H", 0, 1.42, 1, 120.0)], +1, "TRIPLET"),
    "methylnitrenium_triplet": (
        [
            ("N",),
            ("C", 0, 1.35),
            ("H", 0, 1.03, 1, 130.0),
            ("H", 1, 1.09, 0, 110.0, 2, 180.0),
            ("H", 1, 1.09, 0, 110.0, 2, 60.0),
            ("H", 1, 1.09, 0, 110.0, 2, -60.0),
        ],
        +1,
        "TRIPLET",
    ),
    "phenylnitrenium_triplet": (
        ring_with([("N", 0, 1.35, 1, 120.0, 2, 180.0), ("H", 6, 1.03, 0, 120.0, 1, 0.0)]),
        +1,
        "TRIPLET",
    ),
    "benzyl_cation_triplet": (
        ring_with([("C", 0, 1.40, 1, 120.0, 2, 180.0), ("H", 6, 1.08, 0, 120.0, 1, 0.0), ("H", 6, 1.08, 0, 120.0, 1, 180.0)]),
        +1,
        "TRIPLET",
    ),
    "benzyl_anion_triplet": (
        ring_with([("C", 0, 1.40, 1, 120.0, 2, 180.0), ("H", 6, 1.08, 0, 120.0, 1, 0.0), ("H", 6, 1.08, 0, 120.0, 1, 180.0)]),
        -1,
        "TRIPLET",
    ),
    "phenoxenium_triplet": (ring_with([("O", 0, 1.28, 1, 120.0, 2, 180.0)]), +1, "TRIPLET"),
    "methyl_cation_triplet": (M["methyl_radical"], +1, "TRIPLET"),
    "methyl_anion_triplet": (M["methyl_radical"], -1, "TRIPLET"),
    "allyl_cation_triplet": (M["allyl_radical"], +1, "TRIPLET"),
    "allyl_anion_triplet": (M["allyl_radical"], -1, "TRIPLET"),
    "vinyl_cation_triplet": (M["vinyl_radical"], +1, "TRIPLET"),
    "ethyl_cation_triplet": (M["ethyl_radical"], +1, "TRIPLET"),
    "hydroxymethyl_anion_triplet": (M["hydroxymethyl_radical"], -1, "TRIPLET"),
    "methylthiyl_cation_triplet": (M["methylthiyl_radical"], +1, "TRIPLET"),
    "methoxy_cation_triplet": (M["methoxy"], +1, "TRIPLET"),
    "nitrogen_dioxide_anion_triplet": (M["nitrogen_dioxide"], -1, "TRIPLET"),
    "formyl_cation_triplet": (M["formyl_radical"], +1, "TRIPLET"),
    "hydroperoxyl_cation_triplet": (M["hydroperoxyl"], +1, "TRIPLET"),
    "ethanethiyl_cation_triplet": (M["ethanethiol_radical"], +1, "TRIPLET"),
}
CANDS.update(CTRIPLET)


def keywords(charge, spin, pre=False):
    parts = ["PM7"]
    if charge:
        parts.append(f"CHARGE={charge}")
    if spin:
        parts.append(f"UHF {spin}")
    if pre:
        parts.append("PRECISE EF GNORM=0.05 AUX(PRECISION=9) NOINTER XYZ T=600")
    else:
        parts.append("PRECISE EF GNORM=0.01 AUX(PRECISION=9) NOINTER XYZ T=1200")
    return " ".join(parts)


def run_mopac(kw, el, xyz, threads=None, keep=None):
    d = tempfile.mkdtemp()
    try:
        open(f"{d}/j.mop", "w").write(b3.mop("j", el, xyz, kw))
        env = ["env", "-i", "PATH=/usr/bin:/bin"] + (
            [f"OMP_NUM_THREADS={threads}"] if threads else []
        )
        try:
            subprocess.run(
                env + [MOPAC, "j.mop"],
                cwd=d,
                capture_output=True,
                timeout=400,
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
            "heat_of_formation": m8.scal(t, "HEAT_OF_FORMATION:KCAL/MOL"),
            "ionization_potential": m8.scal(t, "IONIZATION_POTENTIAL:EV"),
            "dipole": m8.scal(t, "DIPOLE:DEBYE"),
            "atom_charges": m8.blk(t, "ATOM_CHARGES"),
            "x_opt": m8.blk(t, "ATOM_X_OPT:ANGSTROMS"),
        }
        r["converged"] = bool(re.search(r"GRADIENT\s*=.*IS LESS THAN CUTOFF", out))
        if any(r[k] is None for k in TOL if k != "geometry") or r["x_opt"] is None:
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
                "EXCEEDED",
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


def dist(x):
    x = np.array(x, float).reshape(-1, 3)
    return np.linalg.norm(x[:, None] - x[None], axis=-1)


def connected(el, x):
    n = len(el)
    d = dist(x)
    seen, todo = {0}, [0]
    while todo:
        i = todo.pop()
        for j in range(n):
            if j not in seen and d[i, j] < RCOV[el[i]] + RCOV[el[j]] + 0.6:
                seen.add(j)
                todo.append(j)
    return len(seen) == n


def spread(a, b):
    s = {"geometry": float(np.max(np.abs(dist(a["x_opt"]) - dist(b["x_opt"]))))}
    for k in TOL:
        if k != "geometry":
            s[k] = float(
                np.max(
                    np.abs(
                        np.atleast_1d(np.array(a[k], float))
                        - np.atleast_1d(np.array(b[k], float))
                    )
                )
            )
    return s


def process(name):
    rows, charge, spin = CANDS[name]
    el, xyz0 = m8.zmat(rows)
    log = {"name": name, "charge": charge, "spin": spin, "atoms": len(el)}
    ne = sum(TORE[e] for e in el) - charge
    if ne % 2 != (1 if spin == "DOUBLET" else 0):
        log["dropped"] = "electron count does not match the spin"
        return log, None
    rng = random.Random(1000 + sum(map(ord, name)))
    pre = run_mopac(keywords(charge, spin, pre=True), el, xyz0)
    if "error" in pre:
        log["dropped"] = "pre-relaxation: " + pre["error"]
        return log, None
    xr = np.array(pre["x_opt"]).reshape(-1, 3)
    x = xr + np.array([[rng.gauss(0, NOISE) for _ in range(3)] for _ in xr])
    kw = keywords(charge, spin)
    ref = run_mopac(kw, el, x, keep="/tmp/keep_" + name + ".aux")
    if "error" in ref:
        log["dropped"] = "reference run: " + ref["error"]
        return log, None
    if not ref["converged"]:
        log["dropped"] = "the optimization did not report GRADIENT < CUTOFF"
        return log, None
    xo = np.array(ref["x_opt"]).reshape(-1, 3)
    if not connected(el, xo):
        log["dropped"] = "the optimized structure falls apart into fragments"
        return log, None
    runs = [
        run_mopac(kw, el, x @ m8.rot(s).T + np.array([0.3, -0.2, 0.1]))
        for s in (1, 2, 3, 4, 5)
    ]
    again = run_mopac(kw, el, x)
    one = run_mopac(kw, el, x, threads=1)
    for r in runs + [again, one]:
        if "error" in r or not r["converged"]:
            log["dropped"] = "rerun: " + r.get("error", "not converged")
            return log, None
    worst = {}
    for r in runs + [one]:
        for k, v in spread(ref, r).items():
            worst[k] = max(worst.get(k, 0.0), v)
    rep = max(spread(ref, again).values())
    log["rotation_spread"] = worst
    log["repeat_spread"] = rep
    over = [k for k, v in worst.items() if v > 0.5 * TOL[k]]
    if over:
        log["dropped"] = "moves by more than half the tolerance: " + ",".join(over)
        return log, None
    if rep > 1e-9:
        log["dropped"] = f"repeated run differs ({rep:.1e})"
        return log, None
    rec = {
        "kind": "opt",
        "elements": el,
        "keywords": kw,
        "heat_of_formation": ref["heat_of_formation"],
        "atom_charges": ref["atom_charges"],
        "ionization_potential": ref["ionization_potential"],
        "dipole": ref["dipole"],
        "optimized_geometry": ref["x_opt"],
    }
    return log, (
        rec,
        b3.mop(name + "_opt", el, x, kw, flag=1),
        "/tmp/keep_" + name + ".aux",
    )


def main():
    if MODE == "ctriplet":
        names, group = sorted(CTRIPLET), "pool"
    else:
        names = sorted(CANDS) if MODE == "pool" else MODE.split(",")
        group = "pool" if MODE == "pool" else "hidden"
    os.makedirs(OUT, exist_ok=True)
    with ThreadPoolExecutor(4) as ex:
        results = list(ex.map(process, names))
    logs, kept = [], 0
    for name, (log, res) in zip(names, results):
        if res is not None:
            rec, mop_text, aux = res
            case = name + "_opt"
            d = f"{OUT}/{group}/{case}"
            os.makedirs(d, exist_ok=True)
            open(f"{d}/{case}.mop", "w").write(mop_text)
            json.dump(rec, open(f"{d}/{case}.json", "w"), indent=1)
            shutil.copy(aux, f"{d}/{case}.aux")
            kept += 1
            log["kept"] = True
        print(
            f"{name:36s} {'kept' if res else 'DROPPED ' + log['dropped']}", flush=True
        )
        logs.append(log)
    json.dump(
        {"kept": kept, "cases": logs},
        open(f"{OUT}/generation_log_{MODE if MODE == 'ctriplet' else group}.json", "w"),
        indent=1,
    )
    print("kept", kept, "of", len(names))


if __name__ == "__main__":
    main()
