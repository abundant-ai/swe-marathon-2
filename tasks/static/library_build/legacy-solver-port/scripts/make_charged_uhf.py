"""Charged UHF jobs for areas 1 (single points with gradients) and 2 (FORCE), v27 audit: no scored single point or FORCE job
combined a nonzero CHARGE with UHF. Run inside the mopac-linref image:

  docker run --rm -v <task>/scripts:/scripts:ro -v <task>/tests/private:/refs:ro -v <out>:/out mopac-linref \
      python3 /scripts/make_charged_uhf.py /out [triplet]

Each candidate is a radical cation or anion (UHF DOUBLET) of a neutral closed-shell molecule of the area-1 hidden single
points; the geometry is that molecule's input. Some inputs write the charge with an explicit sign (`CHARGE=+1`), which the
original reads like `CHARGE=1`.
  * single point: the ion is relaxed once by the original (loose EF), perturbed with seeded noise of 0.03 A, and run with
    `1SCF GRAD`;
  * FORCE: the ion is optimized by the original (`PRECISE EF GNORM=0.01`) and `PRECISE FORCE` is run at that geometry.
Screen as make_step7.py: the original on 3 rotated and translated copies, again unchanged and with one OpenMP thread; a
candidate is dropped when a run fails, prints an error or fallback convergers, or a quantity moves by more than half of the
area's tolerance (tests/verify_core.py SP, FORCE; gradients of rotated copies are not compared).
Output: /out/pool/<case>/<case>.{mop,json,aux}.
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

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import make_step7 as m7  # noqa: E402

OUT = sys.argv[1]
REFS = "/refs/step1/hidden"
SP_TOL = {"heat_of_formation": 1e-4, "gradients": 1e-3, "atom_charges": 1e-5, "ionization_potential": 1e-4, "dipole": 1e-4}
FORCE_TOL = {"heat_of_formation": 1e-4, "zero_point_energy": 1e-3, "frequencies": 0.2}

# (molecule of the area-1 hidden set, charge, charge as written, kind)
CANDS = [
    ("methane", 1, "+1", "sp"),
    ("formaldehyde", 1, "1", "sp"),
    ("benzene", -1, "-1", "sp"),
    ("pyridine", -1, "-1", "sp"),
    ("aniline", 1, "+1", "sp"),
    ("dimethyl_sulfide", 1, "1", "sp"),
    ("sulfur_dioxide", -1, "-1", "sp"),
    ("phenol", 1, "+1", "sp"),
    ("toluene", 1, "1", "sp"),
    ("formaldehyde", 1, "+1", "force"),
    ("sulfur_dioxide", -1, "-1", "force"),
    ("hydrogen_sulfide", 1, "1", "force"),
    ("methyl_chloride", 1, "+1", "force"),
    ("phosphine", 1, "1", "force"),
    ("fluoromethane", 1, "+1", "force"),
    ("methane", 1, "1", "force"),
]


# second list (argument `triplet`, v28 audit: no charged UHF triplet among the FORCE jobs): even-electron ions of the
# area-1 radicals, UHF TRIPLET
TRIPLET_CANDS = [
    ("hydroxyl_radical", 1, "+1", "force"),
    ("methyl_radical", 1, "1", "force"),
    ("methyl_radical", -1, "-1", "force"),
    ("nitrogen_dioxide", -1, "-1", "force"),
    ("nitrogen_dioxide", 1, "+1", "force"),
    ("methoxy_radical", 1, "1", "force"),
    ("methoxy_radical", -1, "-1", "force"),
]
TRIPLET = len(sys.argv) > 2 and sys.argv[2] == "triplet"
if TRIPLET:
    CANDS = TRIPLET_CANDS


def geometry(mol):
    lines = open(f"{REFS}/{mol}/{mol}.mop").read().split("\n")
    rows = [ln.split() for ln in lines[3:] if ln.strip()]
    return [r[0] for r in rows], np.array([[float(r[1]), float(r[3]), float(r[5])] for r in rows])


def run_force(kw, el, x, threads=None, keep=None):
    d = tempfile.mkdtemp()
    body = "".join(f" {e} {v[0]:.8f} 1 {v[1]:.8f} 1 {v[2]:.8f} 1\n" for e, v in zip(el, x))
    open(f"{d}/j.mop", "w").write(f"{kw}\nx\n\n{body}")
    env = ["env", "-i", "PATH=/usr/bin:/bin"] + ([f"OMP_NUM_THREADS={threads}"] if threads else [])
    subprocess.run(env + [m7.MOPAC, "j.mop"], cwd=d, capture_output=True, timeout=900, check=False)
    out = open(f"{d}/j.out").read() if os.path.exists(f"{d}/j.out") else ""
    if not os.path.exists(f"{d}/j.aux"):
        return {"error": "no aux"}
    bad = [w for w in ("CONVERGERS ARE NOW FORCED ON", "UNABLE", "FAILED", "NOT ACHIEVED", "ERROR") if w in out]
    if bad:
        return {"error": "output flags: " + ",".join(bad)}
    t = open(f"{d}/j.aux").read()
    fr = m7.blk(t, r"VIB\._FREQ:CM\(-1\)")
    if fr is None:
        return {"error": "no frequencies"}
    lin = "POINT_GROUP=D*h" in t or "POINT_GROUP=C*v" in t
    nv = 3 * len(el) - (5 if lin else 6)
    if keep:
        shutil.copy(f"{d}/j.aux", keep)
    return {
        "heat_of_formation": m7.scal(t, "HEAT_OF_FORMATION:KCAL/MOL"),
        "zero_point_energy": m7.scal(t, "ZERO_POINT_ENERGY:KCAL/MOL"),
        "frequencies": sorted(fr[:nv]),
    }


def spread(a, b, tol, rotated):
    s = {}
    for k in tol:
        if k == "gradients" and rotated:
            continue
        if a.get(k) is None or b.get(k) is None:
            continue
        s[k] = float(np.max(np.abs(np.array(a[k], float) - np.array(b[k], float))))
    return s


def process(cand):
    mol, charge, written, kind = cand
    ion = "cation" if charge > 0 else "anion"
    name = f"{mol.replace('_radical', '')}_{ion}_triplet" if TRIPLET else f"{mol}_{ion}_radical"
    name += "_force" if kind == "force" else ""
    log = {"name": name}
    el, x0 = geometry(mol)
    head = f"PM7 CHARGE={written} UHF {'TRIPLET' if TRIPLET else 'DOUBLET'}"
    rng = random.Random(2700 + sum(map(ord, name)))
    if kind == "sp":
        pre = m7.run_mopac(f"{head} EF GNORM=0.5 AUX(PRECISION=9) NOINTER XYZ T=1200", el, x0)
        if pre.get("x_opt") is None:
            log["dropped"] = "pre-relaxation failed: " + str(pre.get("error"))
            return name, log, None
        xr = np.array(pre["x_opt"]).reshape(-1, 3)
        x = xr + np.array([[rng.gauss(0, 0.03) for _ in range(3)] for _ in xr])
        kw = f"{head} 1SCF GRAD AUX(PRECISION=9) NOINTER XYZ"
        tol = SP_TOL

        def run(xx, threads=None, keep=None):
            return m7.run_mopac(kw, el, xx, threads=threads, keep=keep)
    else:
        pre = m7.run_mopac(f"{head} PRECISE EF GNORM=0.01 AUX(PRECISION=9) NOINTER XYZ T=1200", el, x0)
        if pre.get("x_opt") is None or not pre.get("converged"):
            log["dropped"] = "optimization failed: " + str(pre.get("error"))
            return name, log, None
        x = np.array(pre["x_opt"]).reshape(-1, 3)
        kw = f"{head} PRECISE FORCE AUX(PRECISION=9) NOINTER XYZ"
        tol = FORCE_TOL

        def run(xx, threads=None, keep=None):
            return run_force(kw, el, xx, threads=threads, keep=keep)

    keep = f"/tmp/keep_{name}.aux"
    ref = run(x, keep=keep)
    if "error" in ref:
        log["dropped"] = "reference run: " + ref["error"]
        return name, log, None
    worst = {}
    for sd in (1, 2, 3):
        r = run(x @ m7.rot(sd).T + np.array([0.3, -0.2, 0.1]))
        if "error" in r:
            log["dropped"] = "rotated run: " + r["error"]
            return name, log, None
        for k, v in spread(ref, r, tol, True).items():
            worst[k] = max(worst.get(k, 0.0), v)
    again, one = run(x), run(x, threads=1)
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
    rec = {"kind": kind, "elements": el, "keywords": kw}
    for k in tol:
        rec[k] = ref[k]
    body = "".join(f" {e:2s} {v[0]:14.8f} 1 {v[1]:14.8f} 1 {v[2]:14.8f} 1\n" for e, v in zip(el, x))
    return name, log, (rec, f"{kw}\n{name}\n\n{body}", keep)


def main():
    with ThreadPoolExecutor(4) as ex:
        results = list(ex.map(process, CANDS))
    logs = []
    for name, log, res in results:
        if res is not None:
            rec, text, keep = res
            d = f"{OUT}/pool/{name}"
            os.makedirs(d, exist_ok=True)
            open(f"{d}/{name}.mop", "w").write(text)
            json.dump(rec, open(f"{d}/{name}.json", "w"), indent=1)
            shutil.copy(keep, f"{d}/{name}.aux")
        print(f"{name:44s} {'kept' if res else 'DROPPED ' + log['dropped']}", flush=True)
        logs.append(log)
    json.dump(logs, open(f"{OUT}/generation_log.json", "w"), indent=1)


if __name__ == "__main__":
    main()
