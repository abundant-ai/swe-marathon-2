"""Probe candidates aimed at the weak spots of a full-score solver (version 39, trial 280: its notes and code name these
paths as approximations or as not checked against the original). Run inside the mopac-linref image:

  docker run --rm -v <task>/scripts:/scripts:ro -v <out>:/out mopac-linref python3 -u /scripts/make_fable_probe.py /out [area ...]

Areas (default all):
  * 1: single points (`1SCF GRAD`) and optimizations (`PRECISE EF GNORM=0.01`) of molecules with cumulated C=C bonds or
    C#C / C#N triple bonds (the triple-bond correction and its switching window), including Cartesian optimizations of
    linear molecules;
  * 2: `PRECISE FORCE` of symmetric tops and of exactly linear polyatomic molecules (the symmetry frame and the linear
    test of the original's FORCE);
  * 7: Al, Si and Mo/Ni compounds that the hidden set lacks (Al-Cl/Al-Br/Al-O, Si-O-H, MoS4 2-, Ni(CN)4 2-).
Construction and screening are those of make_step7.py (areas 1 and 7: loose relaxation by the original, seeded noise, the
original on 3 rotated copies, repeated and with one thread; tolerances of the area) and make_examples_v35.py (area 2:
`PRECISE EF GNORM=0.01`, then `PRECISE FORCE`; same rotated/repeated runs). Area-1 cases use the area-1 tolerances.
Output: /out/step<N>/<case>/<case>.{mop,json,aux}; /out/probe_log.json (names and spreads only).
"""

import json
import math
import os
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import make_examples_v35 as v35  # noqa: E402
import make_step7 as m7  # noqa: E402

OUT = sys.argv[1]
AREAS = set(sys.argv[2:]) or {"1", "2", "7"}
M = m7.M
Z = np.array([0.0, 0.0, 1.0])


def zm(rows):
    el, x = v35.cartesian(rows)
    m = M()
    for e, p in zip(el, x):
        m.add(e, p)
    return m


def lin(*parts):
    return m7.linear(*parts)


def ring6(atoms, subs, r=1.39):
    """Planar six-membered ring: atoms[k] at angle 60k, substituent subs[k] = (element, bond) radially outside."""
    m = M()
    for k, (a, (s, b)) in enumerate(zip(atoms, subs)):
        u = np.array([math.cos(math.radians(60 * k)), math.sin(math.radians(60 * k)), 0.0])
        m.add(a, r * u)
        if s:
            m.add(s, (r + b) * u)
    return m


def ring_n(atoms, subs, bond):
    """Planar regular ring of len(atoms) atoms with ring bond `bond`; substituent subs[k] = (element, bond)."""
    n = len(atoms)
    r = bond / (2 * math.sin(math.pi / n))
    m = M()
    for k, (a, (s, b)) in enumerate(zip(atoms, subs)):
        u = np.array([math.cos(2 * math.pi * k / n), math.sin(2 * math.pi * k / n), 0.0])
        m.add(a, r * u)
        if s:
            m.add(s, (r + b) * u)
    return m


def top(center, apex, r_apex, lig, r_lig, angle=109.5):
    """center with one atom on +z and three ligands at `angle` from +z (C3v)."""
    m = M(center)
    if apex:
        m.add(apex, r_apex * Z)
    for e, p in m7.cone(np.zeros(3), Z, 3, r_lig, lig, angle=angle):
        m.add(e, p)
    return m


def ethane_like(x, r_cc, r_cx, a="C"):
    m = M()
    m.add(a, [0, 0, r_cc / 2])
    m.add(a, [0, 0, -r_cc / 2])
    for e, p in m7.cone(np.array([0, 0, r_cc / 2]), -Z, 3, r_cx, x):
        m.add(e, p)
    for e, p in m7.cone(np.array([0, 0, -r_cc / 2]), Z, 3, r_cx, x, phase=60.0):
        m.add(e, p)
    return m


def methyl_on_axis(parts):
    """CH3 at the origin followed by a linear chain along +z (CH3CN, propyne)."""
    m = M("C")
    z = 0.0
    for e, gap in parts:
        z += gap
        m.add(e, [0, 0, z])
    for e, p in m7.cone(np.zeros(3), Z, 3, 1.09, "H"):
        m.add(e, p)
    return m


def cyclopropane():
    m = M()
    for k in range(3):
        u = np.array([math.cos(2 * math.pi * k / 3), math.sin(2 * math.pi * k / 3), 0.0])
        c = 0.872 * u
        m.add("C", c)
        m.add("H", c + 0.6 * u + 0.9 * Z)
        m.add("H", c + 0.6 * u - 0.9 * Z)
    return m


def hydroxides(center, r_mo, n_dirs):
    m = M(center)
    for d in n_dirs:
        o = r_mo * m7.unit(d)
        m.add("O", o)
        m.add("H", o + 0.96 * m7.unit(m7.unit(d) + 0.8 * m7.perp(d)[0]))
    return m


def silanol():
    m = M("Si")
    o = m.add("O", 1.65 * Z)
    m.add("H", np.array([0.90, 0.0, 1.98]))
    for e, p in m7.cone(np.zeros(3), Z, 3, 1.48, "H"):
        m.add(e, p)
    return m


def trimethylsilanol():
    m = M("Si")
    m.add("O", 1.65 * Z)
    m.add("H", np.array([0.90, 0.0, 1.98]))
    for _, p in m7.cone(np.zeros(3), Z, 3, 1.0, "X", phase=60.0):
        m.methyl(0, p, r_cx=1.87)
    return m


def al2cl6():
    m = M()
    m.add("Al", [1.6, 0, 0])
    m.add("Al", [-1.6, 0, 0])
    m.add("Cl", [0, 1.6, 0])
    m.add("Cl", [0, -1.6, 0])
    for s in (1, -1):
        for t in (1, -1):
            m.add("Cl", [s * 2.55, 0, t * 1.8])
    return m


# ---------------------------------------------------------------- area 1 (kind sp / opt, area-1 tolerances)
A1 = {
    "allene": (lambda: zm([("C", 0, 0, 0, 0, 0, 0), ("C", 1.31, 0, 0, 1, 0, 0), ("C", 1.31, 179.0, 0, 2, 1, 0),
                           ("H", 1.09, 121.0, 0.0, 1, 2, 3), ("H", 1.09, 121.0, 180.0, 1, 2, 4),
                           ("H", 1.09, 121.0, 90.0, 3, 2, 4), ("H", 1.09, 121.0, -90.0, 3, 2, 4)])),
    "cyclopropene": (lambda: zm([("C", 0, 0, 0, 0, 0, 0), ("C", 1.30, 0, 0, 1, 0, 0), ("C", 1.51, 64.5, 0, 1, 2, 0),
                                 ("H", 1.08, 150.0, 180.0, 1, 2, 3), ("H", 1.08, 150.0, 180.0, 2, 1, 3),
                                 ("H", 1.09, 118.0, 110.0, 3, 1, 2), ("H", 1.09, 118.0, -110.0, 3, 1, 2)])),
    "methylenecyclopropane": (lambda: zm([
        ("C", 0, 0, 0, 0, 0, 0), ("C", 1.47, 0, 0, 1, 0, 0), ("C", 1.47, 61.0, 0, 1, 2, 0),
        ("C", 1.33, 150.0, 180.0, 1, 2, 3), ("H", 1.08, 121.0, 0.0, 4, 1, 2), ("H", 1.08, 121.0, 180.0, 4, 1, 2),
        ("H", 1.09, 118.0, 110.0, 2, 1, 3), ("H", 1.09, 118.0, -110.0, 2, 1, 3),
        ("H", 1.09, 118.0, 110.0, 3, 1, 2), ("H", 1.09, 118.0, -110.0, 3, 1, 2)])),
    "ketene": (lambda: zm([("C", 0, 0, 0, 0, 0, 0), ("C", 1.31, 0, 0, 1, 0, 0), ("O", 1.17, 179.0, 0, 2, 1, 0),
                           ("H", 1.08, 121.0, 0.0, 1, 2, 3), ("H", 1.08, 121.0, 180.0, 1, 2, 4)])),
    "butatriene": (lambda: zm([("C", 0, 0, 0, 0, 0, 0), ("C", 1.32, 0, 0, 1, 0, 0), ("C", 1.28, 179.0, 0, 2, 1, 0),
                               ("C", 1.32, 179.0, 180.0, 3, 2, 1), ("H", 1.09, 121.0, 0.0, 1, 2, 3),
                               ("H", 1.09, 121.0, 180.0, 1, 2, 5), ("H", 1.09, 121.0, 0.0, 4, 3, 5),
                               ("H", 1.09, 121.0, 180.0, 4, 3, 7)])),
    "carbon_suboxide": (lambda: zm([("O", 0, 0, 0, 0, 0, 0), ("C", 1.17, 0, 0, 1, 0, 0), ("C", 1.28, 179.0, 0, 2, 1, 0),
                                    ("C", 1.28, 179.0, 180.0, 3, 2, 1), ("O", 1.17, 179.0, 0.0, 4, 3, 2)])),
    "acetylene": (lambda: lin(("H", 0.0), ("C", 1.06), ("C", 1.20), ("H", 1.06))),
    "propyne": (lambda: methyl_on_axis([("C", 1.46), ("C", 1.21), ("H", 1.06)])),
    "but_2_yne": (lambda: zm([("C", 0, 0, 0, 0, 0, 0), ("C", 1.21, 0, 0, 1, 0, 0), ("C", 1.46, 179.5, 0, 1, 2, 0),
                              ("C", 1.46, 179.5, 180.0, 2, 1, 3), ("H", 1.09, 110.5, 0.0, 3, 1, 2),
                              ("H", 1.09, 110.5, 120.0, 3, 1, 5), ("H", 1.09, 110.5, -120.0, 3, 1, 5),
                              ("H", 1.09, 110.5, 60.0, 4, 2, 5), ("H", 1.09, 110.5, 180.0, 4, 2, 5),
                              ("H", 1.09, 110.5, -60.0, 4, 2, 5)])),
    "cyanoacetylene": (lambda: lin(("H", 0.0), ("C", 1.06), ("C", 1.21), ("C", 1.38), ("N", 1.16))),
    "diacetylene": (lambda: lin(("H", 0.0), ("C", 1.06), ("C", 1.21), ("C", 1.37), ("C", 1.21), ("H", 1.06))),
    "hydrogen_cyanide": (lambda: lin(("H", 0.0), ("C", 1.07), ("N", 1.16))),
    "chloroacetylene": (lambda: lin(("H", 0.0), ("C", 1.06), ("C", 1.20), ("Cl", 1.64))),
}
A1_CASES = {}
for _n, _b in A1.items():
    A1_CASES[_n] = (_b, 0, "", "sp")
for _n in ("allene", "cyclopropene", "ketene", "butatriene", "carbon_suboxide", "acetylene", "propyne",
           "cyanoacetylene", "diacetylene", "hydrogen_cyanide", "chloroacetylene"):
    A1_CASES[_n + "_opt"] = (A1[_n], 0, "", "opt")

# ---------------------------------------------------------------- area 2 (FORCE)
H_ = ("H", 1.08)
A2 = {
    "hexafluorobenzene": lambda: ring6(["C"] * 6, [("F", 1.34)] * 6),
    "hexachlorobenzene": lambda: ring6(["C"] * 6, [("Cl", 1.73)] * 6),
    "trifluorobenzene_135": lambda: ring6(["C"] * 6, [("F", 1.34), H_] * 3),
    "trichlorobenzene_135": lambda: ring6(["C"] * 6, [("Cl", 1.73), H_] * 3),
    "triazine": lambda: ring6(["C", "N"] * 3, [H_, (None, 0)] * 3, r=1.34),
    "cyclopropane": cyclopropane,
    "ethane": lambda: ethane_like("H", 1.53, 1.09),
    "hexafluoroethane": lambda: ethane_like("F", 1.54, 1.33),
    "fluoroform": lambda: top("C", "H", 1.09, "F", 1.33),
    "chloroform": lambda: top("C", "H", 1.09, "Cl", 1.77),
    "chlorotrifluoromethane": lambda: top("C", "Cl", 1.75, "F", 1.33),
    "phosphorus_trichloride": lambda: top("P", None, 0, "Cl", 2.04, angle=100.0),
    "phosphorus_trifluoride": lambda: top("P", None, 0, "F", 1.57, angle=98.0),
    "nitrogen_trifluoride": lambda: top("N", None, 0, "F", 1.37, angle=102.0),
    "acetonitrile": lambda: methyl_on_axis([("C", 1.46), ("N", 1.16)]),
    "propyne": lambda: methyl_on_axis([("C", 1.46), ("C", 1.21), ("H", 1.06)]),
    "allene": A1["allene"],
    "hydrogen_cyanide": A1["hydrogen_cyanide"],
    "carbon_dioxide": lambda: lin(("O", 0.0), ("C", 1.16), ("O", 1.16)),
    "acetylene": A1["acetylene"],
    "carbonyl_sulfide": lambda: lin(("O", 0.0), ("C", 1.16), ("S", 1.56)),
    "carbon_disulfide": lambda: lin(("S", 0.0), ("C", 1.55), ("S", 1.55)),
    "cyanogen_chloride": lambda: lin(("Cl", 0.0), ("C", 1.63), ("N", 1.16)),
    "cyanogen_fluoride": lambda: lin(("F", 0.0), ("C", 1.26), ("N", 1.16)),
    "cyanogen_bromide": lambda: lin(("Br", 0.0), ("C", 1.79), ("N", 1.16)),
    "cyanoacetylene": A1["cyanoacetylene"],
    "diacetylene": A1["diacetylene"],
    "chloroacetylene": A1["chloroacetylene"],
    "nitrous_oxide": lambda: lin(("N", 0.0), ("N", 1.13), ("O", 1.19)),
}

# ---------------------------------------------------------------- area 7 (kind dsp / dopt)
A7 = {
    "aluminium_trichloride": (lambda: m7.ax("Al", "Cl", m7.TRI, 2.08), 0, "", "sp"),
    "aluminium_trichloride_opt": (lambda: m7.ax("Al", "Cl", m7.TRI, 2.08), 0, "", "opt"),
    "aluminium_tribromide": (lambda: m7.ax("Al", "Br", m7.TRI, 2.23), 0, "", "sp"),
    "aluminium_chloride_dimer": (al2cl6, 0, "", "sp"),
    "tetrathiomolybdate": (lambda: m7.ax("Mo", "S", m7.TD, 2.20), -2, "", "sp"),
    "tetrathiomolybdate_opt": (lambda: m7.ax("Mo", "S", m7.TD, 2.20), -2, "", "opt"),
    "tetracyanonickelate": (lambda: m7.carbonyl("Ni", m7.SQP, 1.86, rco=1.16, c="C", o="N"), -2, "", "sp"),
    "tetrahydroxoaluminate": (lambda: hydroxides("Al", 1.76, m7.TD), -1, "", "sp"),
    "orthosilicic_acid": (lambda: hydroxides("Si", 1.64, m7.TD), 0, "", "sp"),
    "silanol": (silanol, 0, "", "sp"),
    "silanol_opt": (silanol, 0, "", "opt"),
    "trimethylsilanol": (trimethylsilanol, 0, "", "sp"),
    "trimethylsilanol_opt": (trimethylsilanol, 0, "", "opt"),
}

AREA1_SP = {"heat_of_formation": 1e-4, "gradients": 1e-3, "atom_charges": 1e-5, "ionization_potential": 1e-4,
            "dipole": 1e-4}
AREA1_OPT = {"heat_of_formation": 5e-3, "geometry": 3e-3, "atom_charges": 1e-3, "ionization_potential": 1e-3,
             "dipole": 1e-3}


def write(step, name, rec, text, aux):
    d = f"{OUT}/step{step}/{name}"
    os.makedirs(d, exist_ok=True)
    open(f"{d}/{name}.mop", "w").write(text)
    json.dump(rec, open(f"{d}/{name}.json", "w"), indent=1)
    if aux and os.path.exists(aux):
        shutil.copy(aux, f"{d}/{name}.aux")


def run_m7(cases, prefix, kinds, sp_tol=None, opt_tol=None):
    """Screen with make_step7.process; kinds maps sp/opt to the kind written in the reference."""
    m7.CASES.update(cases)
    for n in cases:
        m7.NAMES[n] = prefix + n
    if sp_tol:
        m7.SP_TOL, m7.OPT_TOL = sp_tol, opt_tol
    with ThreadPoolExecutor(4) as ex:
        res = list(ex.map(m7.process, list(cases)))
    out = []
    for n, (log, r) in zip(cases, res):
        if r is not None:
            rec, text, aux = r
            rec["kind"] = kinds[cases[n][3]]
            write(STEP[prefix], prefix + n, rec, text, aux)
        out.append(log)
        print(f"{prefix + n:40s} {'kept' if r else 'DROPPED ' + log['dropped']} {log.get('rotation_spread', '')}",
              flush=True)
    return out


STEP = {"": 1, "d_": 7}


# Planar rings of D3h to D8h symmetry and ring ions (benzene, D6h, was the one FORCE case trial 319 missed).
# Each entry: (builder, keyword head).
A2R = {
    "cyclopropenyl_cation": (lambda: ring_n(["C"] * 3, [H_] * 3, 1.37), "PM7 CHARGE=1"),
    "cyclopentadienyl_anion": (lambda: ring_n(["C"] * 5, [H_] * 5, 1.41), "PM7 CHARGE=-1"),
    "tropylium": (lambda: ring_n(["C"] * 7, [H_] * 7, 1.40), "PM7 CHARGE=1"),
    "cyclooctatetraene_dianion": (lambda: ring_n(["C"] * 8, [H_] * 8, 1.41), "PM7 CHARGE=-2"),
    "borazine": (lambda: ring_n(["B", "N"] * 3, [("H", 1.19), ("H", 1.01)] * 3, 1.43), "PM7"),
    "boroxine": (lambda: ring_n(["B", "O"] * 3, [("H", 1.19), (None, 0)] * 3, 1.38), "PM7"),
    "pyrazine": (lambda: ring6(["N", "C", "C", "N", "C", "C"], [(None, 0), H_, H_, (None, 0), H_, H_], r=1.39), "PM7"),
    "s_tetrazine": (lambda: ring6(["C", "N", "N", "C", "N", "N"], [H_, (None, 0), (None, 0), H_, (None, 0), (None, 0)], r=1.34), "PM7"),
    "tetrafluorobenzene_1245": (lambda: ring6(["C"] * 6, [H_, ("F", 1.34), ("F", 1.34), H_, ("F", 1.34), ("F", 1.34)]), "PM7"),
    "difluorobenzene_14": (lambda: ring6(["C"] * 6, [("F", 1.34), H_, H_, ("F", 1.34), H_, H_]), "PM7"),
    "hexaiodobenzene": (lambda: ring6(["C"] * 6, [("I", 2.08)] * 6), "PM7"),
    "benzene_dication": (lambda: ring6(["C"] * 6, [H_] * 6), "PM7 CHARGE=2"),
    "trisilacyclopropane": (lambda: ring_n(["Si"] * 3, [(None, 0)] * 3, 2.33), "PM7"),
}

def main():
    logs = []
    orig_cart = v35.cartesian
    v35.cartesian = lambda rows: (list(rows.el), np.array(rows.xyz)) if isinstance(rows, M) else orig_cart(rows)
    if "2" in AREAS:
        cands = [(n, b(), "PM7", "force", None) for n, b in A2.items()]
        with ThreadPoolExecutor(4) as ex:
            res = list(ex.map(v35.process, cands))
        for name, log, r in res:
            if r is not None:
                rec, text, keep = r
                write(2, "force_" + name, rec, text.replace(f"\n{name}\n", f"\nforce_{name}\n", 1), keep)
            print(f"{'force_' + name:40s} {'kept' if r else 'DROPPED ' + log['dropped']} {log.get('rotation_spread', '')}",
                  flush=True)
            logs.append(log)
    if "2r" in AREAS:
        cands = [(n, b(), head, "force", None) for n, (b, head) in A2R.items()]
        with ThreadPoolExecutor(4) as ex:
            res = list(ex.map(v35.process, cands))
        for name, log, r in res:
            if r is not None:
                rec, text, keep = r
                write(2, "force_" + name, rec, text.replace(f"\n{name}\n", f"\nforce_{name}\n", 1), keep)
            print(f"{'force_' + name:40s} {'kept' if r else 'DROPPED ' + log['dropped']} {log.get('rotation_spread', '')}",
                  flush=True)
            logs.append(log)
    if "7" in AREAS:
        logs += run_m7(A7, "d_", {"sp": "dsp", "opt": "dopt"})
    if "1" in AREAS:
        logs += run_m7(A1_CASES, "", {"sp": "sp", "opt": "opt"}, AREA1_SP, AREA1_OPT)
    json.dump(logs, open(f"{OUT}/probe_log.json", "w"), indent=1, default=str)


if __name__ == "__main__":
    main()
