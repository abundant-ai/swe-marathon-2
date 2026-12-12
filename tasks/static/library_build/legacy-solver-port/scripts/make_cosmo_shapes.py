"""Area 5/6 probe candidates (v25): COSMO jobs on molecular shapes the earlier sets do not have: single-atom anions,
linear molecules, molecules with atoms that have no exposed surface, and intramolecular hydrogen bonds. Geometries are
written below (approximate; the jobs are single points), perturbed with seeded noise. Same screen as make_cosmo_eps.py
(no error, no fallback convergers, a second run identical). Run in the mopac-linref image:

  python3 make_cosmo_shapes.py /out
Output: /out/step5/<case>/ and /out/step6/<case>/.
"""

import json
import os
import random
import re
import subprocess
import sys
import tempfile

import numpy as np

OUT = sys.argv[1] if len(sys.argv) > 1 else "/out"
BAD = ("CONVERGERS ARE NOW FORCED ON", "UNABLE", "FAILED", "NOT ACHIEVED", "ERROR")


def tet(r):
    return [np.array(v) * r / np.sqrt(3) for v in ([1, 1, 1], [1, -1, -1], [-1, 1, -1], [-1, -1, 1])]


def methyl(c, axis, rch=1.09):
    axis = np.asarray(axis, float) / np.linalg.norm(axis)
    p = np.cross(axis, [0.3, 0.5, 0.8])
    p /= np.linalg.norm(p)
    q = np.cross(axis, p)
    out = []
    for k in range(3):
        a = np.radians(120 * k)
        d = -axis * np.cos(np.radians(70.5)) + np.sin(np.radians(70.5)) * (np.cos(a) * p + np.sin(a) * q)
        out.append(("H", np.asarray(c) + rch * d))
    return out


def neopentane():
    m = [("C", np.zeros(3))]
    for v in tet(1.53):
        m.append(("C", v))
        m += methyl(v, -v)
    return m


def ccl4():
    return [("C", np.zeros(3))] + [("Cl", v) for v in tet(1.77)]


def cbr4():
    return [("C", np.zeros(3))] + [("Br", v) for v in tet(1.93)]


def tbu_br():
    m = [("C", np.zeros(3))]
    t = tet(1.53)
    m.append(("Br", t[0] * 1.97 / 1.53))
    for v in t[1:]:
        m.append(("C", v))
        m += methyl(v, -v)
    return m


def hexafluoroethane():
    m = [("C", np.array([0, 0, 0.77])), ("C", np.array([0, 0, -0.77]))]
    for s in (1, -1):
        for k in range(3):
            a = np.radians(120 * k + (60 if s < 0 else 0))
            m.append(("F", np.array([1.26 * np.cos(a), 1.26 * np.sin(a), s * 1.22])))
    return m


SHAPES = {
    "chloride": ("CHARGE=-1", [("Cl", np.zeros(3))]),
    "bromide": ("CHARGE=-1", [("Br", np.zeros(3))]),
    "fluoride": ("CHARGE=-1", [("F", np.zeros(3))]),
    "carbon_dioxide": ("", [("C", np.zeros(3)), ("O", np.array([0, 0, 1.17])), ("O", np.array([0, 0, -1.17]))]),
    "hydrogen_cyanide": ("", [("H", np.array([0, 0, -1.07])), ("C", np.zeros(3)), ("N", np.array([0, 0, 1.16]))]),
    "acetylene": (
        "",
        [("H", np.array([0, 0, -1.66])), ("C", np.array([0, 0, -0.60])), ("C", np.array([0, 0, 0.60])), ("H", np.array([0, 0, 1.66]))],
    ),
    "cyanide": ("CHARGE=-1", [("C", np.zeros(3)), ("N", np.array([0, 0, 1.17]))]),
    "thiocyanate": ("CHARGE=-1", [("S", np.array([0, 0, -1.65])), ("C", np.zeros(3)), ("N", np.array([0, 0, 1.17]))]),
    "neopentane": ("", neopentane()),
    "carbon_tetrachloride": ("", ccl4()),
    "carbon_tetrabromide": ("", cbr4()),
    "tert_butyl_bromide": ("", tbu_br()),
    "hexafluoroethane": ("", hexafluoroethane()),
}
EPS = {5: (78.4, 33.0), 6: (46.7, 12.4)}


def body(el, x):
    return "".join(f" {e:2s} {p[0]:13.8f} 1 {p[1]:13.8f} 1 {p[2]:13.8f} 1\n" for e, p in zip(el, x))


def blk(t, tag):
    m = re.search(tag + r"\[\d+\]=\s*\n(.*?)(?=\n [A-Z_.:/()\-]+[\[=]|\Z)", t, re.S)
    return [float(v.replace("D", "E")) for v in m.group(1).split()] if m else None


def run(kw, el, x, grad):
    d = tempfile.mkdtemp()
    open(f"{d}/j.mop", "w").write(f"{kw}\nj\n\n{body(el, x)}")
    subprocess.run(["env", "-i", "PATH=/usr/bin:/bin", "/build/mopac", "j.mop"], cwd=d, capture_output=True, timeout=900)
    out = open(f"{d}/j.out").read()
    if any(b in out for b in BAD) or not os.path.exists(f"{d}/j.aux"):
        raise RuntimeError("error or fallback convergers")
    t = open(f"{d}/j.aux").read()
    g = lambda tag: float(re.search(tag + r"=\s*(\S+)", t).group(1).replace("D", "E"))  # noqa: E731
    r = {
        "heat_of_formation": g("HEAT_OF_FORMATION:KCAL/MOL"),
        "atom_charges": blk(t, "ATOM_CHARGES"),
        "ionization_potential": g("IONIZATION_POTENTIAL:EV"),
        "dipole": g("DIPOLE:DEBYE"),
        "area": g("AREA:SQUARE ANGSTROMS"),
        "volume": g("VOLUME:CUBIC ANGSTROMS"),
    }
    if grad:
        r["gradients"] = blk(t, "GRADIENTS:KCAL/MOL/ANGSTROM")
    return r


rng = random.Random(77)
for name, (extra, mol) in SHAPES.items():
    el = [e for e, _ in mol]
    x0 = np.array([p for _, p in mol], float)
    x = x0 + np.array([[rng.gauss(0, 0.02) for _ in range(3)] for _ in x0]) if len(el) > 1 else x0 + 0.1
    for area, epss in EPS.items():
        for eps in epss:
            grad = area == 6
            kind = "cosmograd" if grad else "cosmo"
            case = f"{'cosmo_grad' if grad else 'cosmo'}_{name}_eps{str(eps).replace('.', '_')}"
            kw = " ".join(w for w in ["PM7", extra, "1SCF GRAD" if grad else "1SCF", f"EPS={eps}", "AUX(PRECISION=9) NOINTER XYZ"] if w)
            try:
                r0 = run(kw, el, x, grad)
                r1 = run(kw, el, x, grad)
            except Exception as e:  # noqa: BLE001
                print("skip", case, e, flush=True)
                continue
            if r0 != r1:
                print("skip", case, "not reproducible", flush=True)
                continue
            d = f"{OUT}/step{area}/{case}"
            os.makedirs(d, exist_ok=True)
            open(f"{d}/{case}.mop", "w").write(f"{kw}\n{case}\n\n{body(el, x)}")
            json.dump({"kind": kind, "elements": el, "keywords": kw, **r0}, open(f"{d}/{case}.json", "w"), indent=1)
            print("kept", case, r0["heat_of_formation"], flush=True)
