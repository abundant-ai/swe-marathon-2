"""Extra examples (visible cases) for areas 2, 5 and 6 (version 35; the area-4 example comes from make_zmat_probe.py with
PROBE_EX=1, its single point). Run inside the mopac-linref image:

  docker run --rm -v <task>/scripts:/scripts:ro -v <out>:/out mopac-linref python3 -u /scripts/make_examples_v35.py /out

The examples are new molecules, none of them in the hidden set of any area. Geometry from a hand-written Z-matrix,
converted to Cartesian coordinates here, then
  * FORCE (area 2): optimized by the original (`PRECISE EF GNORM=0.01`), `PRECISE FORCE` at that geometry;
  * COSMO (areas 5, 6): relaxed once by the original (loose EF), perturbed with seeded noise of 0.02 A, `1SCF EPS=` (area 5)
    or `1SCF GRAD EPS=` (area 6).
Screen as make_charged_uhf.py: the original on 3 rotated and translated copies, again unchanged and with one OpenMP
thread; a candidate is dropped when a run fails, prints an error or fallback convergers, or a quantity moves by more than
half of the area's tolerance (gradients of rotated copies are not compared). Output: /out/visible/<case>/<case>.{mop,json,aux}.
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

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import make_step7 as m7  # noqa: E402

OUT = sys.argv[1]
FORCE_TOL = {"heat_of_formation": 1e-4, "zero_point_energy": 1e-3, "frequencies": 0.2}
COSMO_TOL = {
    "heat_of_formation": 0.05,
    "atom_charges": 2e-3,
    "ionization_potential": 2e-3,
    "dipole": 2e-3,
    "area": 1e-2,
    "volume": 5e-2,
    "gradients": 5e-3,
}
BAD = ("CONVERGERS ARE NOW FORCED ON", "UNABLE", "FAILED", "NOT ACHIEVED", "ERROR")

# element, r, angle, dihedral, na, nb, nc (1-based; 0 = none)
CYANOMETHYL = [
    ("N", 0, 0, 0, 0, 0, 0),
    ("C", 1.17, 0, 0, 1, 0, 0),
    ("C", 1.40, 178.0, 0, 2, 1, 0),
    ("H", 1.08, 119.0, 30.0, 3, 2, 1),
    ("H", 1.08, 119.0, 180.0, 3, 2, 4),
]
ETHYL_METHYL_SULFIDE = [
    ("C", 0, 0, 0, 0, 0, 0),
    ("S", 1.81, 0, 0, 1, 0, 0),
    ("C", 1.82, 100.0, 0, 2, 1, 0),
    ("C", 1.53, 112.0, 180.0, 3, 2, 1),
    ("H", 1.09, 109.5, 180.0, 1, 2, 3),
    ("H", 1.09, 109.5, 60.0, 1, 2, 3),
    ("H", 1.09, 109.5, -60.0, 1, 2, 3),
    ("H", 1.09, 109.5, 120.0, 3, 2, 4),
    ("H", 1.09, 109.5, -120.0, 3, 2, 4),
    ("H", 1.09, 110.0, 180.0, 4, 3, 2),
    ("H", 1.09, 110.0, 60.0, 4, 3, 2),
    ("H", 1.09, 110.0, -60.0, 4, 3, 2),
]
DICHLOROETHANE = [
    ("C", 0, 0, 0, 0, 0, 0),
    ("C", 1.52, 0, 0, 1, 0, 0),
    ("Cl", 1.79, 110.0, 0, 1, 2, 0),
    ("Cl", 1.79, 110.0, 180.0, 2, 1, 3),
    ("H", 1.09, 110.0, 120.0, 1, 2, 3),
    ("H", 1.09, 110.0, -120.0, 1, 2, 3),
    ("H", 1.09, 110.0, 120.0, 2, 1, 4),
    ("H", 1.09, 110.0, -120.0, 2, 1, 4),
]
PROPANETHIOL = [
    ("C", 0, 0, 0, 0, 0, 0),
    ("C", 1.53, 0, 0, 1, 0, 0),
    ("C", 1.53, 112.0, 0, 2, 1, 0),
    ("S", 1.82, 110.0, 180.0, 3, 2, 1),
    ("H", 1.34, 96.0, 180.0, 4, 3, 2),
    ("H", 1.09, 110.0, 60.0, 1, 2, 3),
    ("H", 1.09, 110.0, 180.0, 1, 2, 3),
    ("H", 1.09, 110.0, -60.0, 1, 2, 3),
    ("H", 1.09, 109.5, 120.0, 2, 1, 3),
    ("H", 1.09, 109.5, -120.0, 2, 1, 3),
    ("H", 1.09, 109.5, 120.0, 3, 2, 4),
    ("H", 1.09, 109.5, -120.0, 3, 2, 4),
]
BROMOETHANE = [
    ("C", 0, 0, 0, 0, 0, 0),
    ("C", 1.52, 0, 0, 1, 0, 0),
    ("Br", 1.95, 111.0, 0, 2, 1, 0),
    ("H", 1.09, 110.0, 60.0, 1, 2, 3),
    ("H", 1.09, 110.0, 180.0, 1, 2, 3),
    ("H", 1.09, 110.0, -60.0, 1, 2, 3),
    ("H", 1.09, 109.5, 120.0, 2, 1, 3),
    ("H", 1.09, 109.5, -120.0, 2, 1, 3),
]
CHLOROPROPANE = [
    ("C", 0, 0, 0, 0, 0, 0),
    ("Cl", 1.80, 0, 0, 1, 0, 0),
    ("C", 1.52, 108.5, 0, 1, 2, 0),
    ("C", 1.52, 108.5, 120.0, 1, 2, 3),
    ("H", 1.09, 108.5, -120.0, 1, 2, 3),
    ("H", 1.09, 110.0, 60.0, 3, 1, 2),
    ("H", 1.09, 110.0, 180.0, 3, 1, 2),
    ("H", 1.09, 110.0, -60.0, 3, 1, 2),
    ("H", 1.09, 110.0, 60.0, 4, 1, 2),
    ("H", 1.09, 110.0, 180.0, 4, 1, 2),
    ("H", 1.09, 110.0, -60.0, 4, 1, 2),
]
METHYLTHIO = [
    ("S", 0, 0, 0, 0, 0, 0),
    ("C", 1.80, 0, 0, 1, 0, 0),
    ("H", 1.09, 108.0, 0, 2, 1, 0),
    ("H", 1.09, 108.0, 120.0, 2, 1, 3),
    ("H", 1.09, 108.0, -120.0, 2, 1, 3),
]
TRIFLUOROMETHYL = [
    ("C", 0, 0, 0, 0, 0, 0),
    ("F", 1.32, 0, 0, 1, 0, 0),
    ("F", 1.32, 111.0, 0, 1, 2, 0),
    ("F", 1.32, 111.0, 112.0, 1, 2, 3),
]
TRIMETHYLAMINE = [
    ("N", 0, 0, 0, 0, 0, 0),
    ("C", 1.46, 0, 0, 1, 0, 0),
    ("C", 1.46, 111.0, 0, 1, 2, 0),
    ("C", 1.46, 111.0, 124.0, 1, 2, 3),
    ("H", 1.09, 110.0, 180.0, 2, 1, 3),
    ("H", 1.09, 110.0, 60.0, 2, 1, 3),
    ("H", 1.09, 110.0, -60.0, 2, 1, 3),
    ("H", 1.09, 110.0, 180.0, 3, 1, 4),
    ("H", 1.09, 110.0, 60.0, 3, 1, 4),
    ("H", 1.09, 110.0, -60.0, 3, 1, 4),
    ("H", 1.09, 110.0, 180.0, 4, 1, 2),
    ("H", 1.09, 110.0, 60.0, 4, 1, 2),
    ("H", 1.09, 110.0, -60.0, 4, 1, 2),
]
ETHOXY = [
    ("O", 0, 0, 0, 0, 0, 0),
    ("C", 1.40, 0, 0, 1, 0, 0),
    ("C", 1.52, 109.0, 0, 2, 1, 0),
    ("H", 1.10, 110.0, 120.0, 2, 3, 1),
    ("H", 1.10, 110.0, -120.0, 2, 3, 1),
    ("H", 1.09, 110.0, 180.0, 3, 2, 1),
    ("H", 1.09, 110.0, 60.0, 3, 2, 1),
    ("H", 1.09, 110.0, -60.0, 3, 2, 1),
]
# (case, Z-matrix, keyword head, kind, dielectric constant)
CANDS = [
    # area 2 (FORCE); kept: ethoxy_radical, trimethylamine, ethyl_methyl_sulfide
    ("ethoxy_radical", ETHOXY, "PM7 UHF DOUBLET", "force", None),
    ("trimethylamine", TRIMETHYLAMINE, "PM7", "force", None),
    ("ethyl_methyl_sulfide", ETHYL_METHYL_SULFIDE, "PM7", "force", None),
    ("methylthio_radical", METHYLTHIO, "PM7 UHF DOUBLET", "force", None),  # dropped: fallback convergers
    ("trifluoromethyl_radical", TRIFLUOROMETHYL, "PM7 UHF DOUBLET", "force", None),  # passes; not selected
    ("cyanomethyl_radical", CYANOMETHYL, "PM7 UHF DOUBLET", "force", None),  # passes; not selected
    # area 5 (1SCF EPS=); kept: cosmo_dichloroethane. The others move under rotation by more than half a tolerance
    # (sulfur compounds: heat about 0.2 kcal/mol; the bromide, the chloropropane and EPS=24.3: volume)
    ("cosmo_dichloroethane", DICHLOROETHANE, "PM7", "cosmo", 46.7),
    ("cosmo_dichloroethane_eps24_3", DICHLOROETHANE, "PM7", "cosmo", 24.3),
    ("cosmo_ethyl_methyl_sulfide", ETHYL_METHYL_SULFIDE, "PM7", "cosmo", 10.4),
    ("cosmo_propanethiol", PROPANETHIOL, "PM7", "cosmo", 37.5),
    ("cosmo_bromoethane", BROMOETHANE, "PM7", "cosmo", 46.7),
    ("cosmo_chloropropane", CHLOROPROPANE, "PM7", "cosmo", 24.3),
    # area 6 (1SCF GRAD EPS=); kept
    ("cosmo_grad_dichloroethane", DICHLOROETHANE, "PM7", "cosmograd", 10.4),
]


def cartesian(rows):
    x = []
    for k, (_, r, a, d, na, nb, nc) in enumerate(rows):
        if k == 0:
            x.append(np.zeros(3))
        elif k == 1:
            x.append(x[na - 1] + np.array([0.0, 0.0, r]))
        else:
            a_, b_ = x[na - 1], x[nb - 1]
            c_ = x[nc - 1] if nc else a_ + np.array([1.0, 0.3, 0.1])
            bc = m7.unit(a_ - b_)
            n = np.cross(b_ - c_, bc)
            if np.linalg.norm(n) < 1e-8:
                n = m7.perp(bc)
            n = m7.unit(n)
            mm = np.array([bc, np.cross(n, bc), n]).T
            ar, dr = math.radians(a), math.radians(d)
            v = np.array([-r * math.cos(ar), r * math.sin(ar) * math.cos(dr), r * math.sin(ar) * math.sin(dr)])
            x.append(a_ + mm @ v)
    return [rw[0] for rw in rows], np.array(x)


def run_job(kw, el, x, threads=None, keep=None):
    d = tempfile.mkdtemp()
    body = "".join(f" {e} {v[0]:.8f} 1 {v[1]:.8f} 1 {v[2]:.8f} 1\n" for e, v in zip(el, x))
    open(f"{d}/j.mop", "w").write(f"{kw}\nx\n\n{body}")
    env = ["env", "-i", "PATH=/usr/bin:/bin"] + ([f"OMP_NUM_THREADS={threads}"] if threads else [])
    subprocess.run(env + [m7.MOPAC, "j.mop"], cwd=d, capture_output=True, timeout=900, check=False)
    out = open(f"{d}/j.out").read() if os.path.exists(f"{d}/j.out") else ""
    if not os.path.exists(f"{d}/j.aux"):
        return {"error": "no aux"}
    bad = [w for w in BAD if w in out]
    if bad:
        return {"error": "output flags: " + ",".join(bad)}
    t = open(f"{d}/j.aux").read()
    if keep:
        shutil.copy(f"{d}/j.aux", keep)
    if "FORCE" in kw:
        fr = m7.blk(t, r"VIB\._FREQ:CM\(-1\)")
        if fr is None:
            return {"error": "no frequencies"}
        lin = "POINT_GROUP=D*h" in t or "POINT_GROUP=C*v" in t
        nv = 3 * len(el) - (5 if lin else 6)
        return {
            "heat_of_formation": m7.scal(t, "HEAT_OF_FORMATION:KCAL/MOL"),
            "zero_point_energy": m7.scal(t, "ZERO_POINT_ENERGY:KCAL/MOL"),
            "frequencies": sorted(fr[:nv]),
        }
    r = {
        "heat_of_formation": m7.scal(t, "HEAT_OF_FORMATION:KCAL/MOL"),
        "atom_charges": m7.blk(t, "ATOM_CHARGES"),
        "ionization_potential": m7.scal(t, "IONIZATION_POTENTIAL:EV"),
        "dipole": m7.scal(t, "DIPOLE:DEBYE"),
        "area": m7.scal(t, "AREA:SQUARE ANGSTROMS"),
        "volume": m7.scal(t, "VOLUME:CUBIC ANGSTROMS"),
    }
    if "GRAD" in kw.split():
        r["gradients"] = m7.blk(t, "GRADIENTS:KCAL/MOL/ANGSTROM")
    if any(v is None for v in r.values()):
        return {"error": "incomplete aux"}
    return r


def spread(a, b, tol, rotated):
    s = {}
    for k in tol:
        if (k == "gradients" and rotated) or a.get(k) is None or b.get(k) is None:
            continue
        s[k] = float(np.max(np.abs(np.array(a[k], float) - np.array(b[k], float))))
    return s


def process(cand):
    name, rows, head, kind, eps = cand
    log = {"name": name}
    el, x0 = cartesian(rows)
    if kind == "force":
        pre = m7.run_mopac(f"{head} PRECISE EF GNORM=0.01 AUX(PRECISION=9) NOINTER XYZ T=1200", el, x0)
        if pre.get("x_opt") is None or not pre.get("converged") or pre.get("error"):
            log["dropped"] = "optimization failed: " + str(pre.get("error"))
            return name, log, None
        x = np.array(pre["x_opt"]).reshape(-1, 3)
        kw = f"{head} PRECISE FORCE AUX(PRECISION=9) NOINTER XYZ"
        tol = FORCE_TOL
    else:
        pre = m7.run_mopac(f"{head} EF GNORM=0.5 AUX(PRECISION=9) NOINTER XYZ T=1200", el, x0)
        if pre.get("x_opt") is None or pre.get("error"):
            log["dropped"] = "pre-relaxation failed: " + str(pre.get("error"))
            return name, log, None
        rng = random.Random(3500 + sum(map(ord, name)))
        xr = np.array(pre["x_opt"]).reshape(-1, 3)
        x = xr + np.array([[rng.gauss(0, 0.02) for _ in range(3)] for _ in xr])
        grad = " GRAD" if kind == "cosmograd" else ""
        kw = f"{head} 1SCF{grad} EPS={eps} AUX(PRECISION=9) NOINTER XYZ"
        tol = {k: v for k, v in COSMO_TOL.items() if k != "gradients" or grad}
    keep = f"/tmp/keep_{name}.aux"
    ref = run_job(kw, el, x, keep=keep)
    if "error" in ref:
        log["dropped"] = "reference run: " + ref["error"]
        return name, log, None
    worst = {}
    for sd in (1, 2, 3):
        r = run_job(kw, el, x @ m7.rot(sd).T + np.array([0.3, -0.2, 0.1]))
        if "error" in r:
            log["dropped"] = "rotated run: " + r["error"]
            return name, log, None
        for k, v in spread(ref, r, tol, True).items():
            worst[k] = max(worst.get(k, 0.0), v)
    again, one = run_job(kw, el, x), run_job(kw, el, x, threads=1)
    if "error" in again or "error" in one:
        log["dropped"] = "repeated run failed"
        return name, log, None
    log["rotation_spread"] = worst
    over = [k for k, v in worst.items() if v > 0.5 * tol[k]]
    if over:
        log["dropped"] = "moves under rotation by more than half the tolerance: " + ",".join(over)
        return name, log, None
    rep = max(spread(ref, again, tol, False).values())
    thr = max(spread(ref, one, tol, False).values())
    if rep > 1e-9 or thr > 0.5 * min(tol.values()):
        log["dropped"] = f"not reproducible (repeat {rep:.1e}, one thread {thr:.1e})"
        return name, log, None
    rec = {"kind": kind, "elements": el, "keywords": kw, **ref}
    body = "".join(f" {e:2s} {v[0]:14.8f} 1 {v[1]:14.8f} 1 {v[2]:14.8f} 1\n" for e, v in zip(el, x))
    return name, log, (rec, f"{kw}\n{name}\n\n{body}", keep)


def main():
    with ThreadPoolExecutor(4) as ex:
        results = list(ex.map(process, CANDS))
    logs = []
    for name, log, res in results:
        if res is not None:
            rec, text, keep = res
            d = f"{OUT}/visible/{name}"
            os.makedirs(d, exist_ok=True)
            open(f"{d}/{name}.mop", "w").write(text)
            json.dump(rec, open(f"{d}/{name}.json", "w"), indent=1)
            shutil.copy(keep, f"{d}/{name}.aux")
        print(f"{name:36s} {'kept' if res else 'DROPPED ' + log['dropped']} {log.get('rotation_spread', '')}", flush=True)
        logs.append(log)
    json.dump(logs, open(f"{OUT}/generation_log.json", "w"), indent=1)


if __name__ == "__main__":
    main()
