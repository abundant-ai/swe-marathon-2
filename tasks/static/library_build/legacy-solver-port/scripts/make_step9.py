"""Build the area-9 (protein geometry optimization with a fixed number of cycles) references with the original MOPAC.
Run inside the mopac-linref image (the structures are those of area 3, mounted read-only):

  docker run --rm -m 7g -v <task>/scripts:/scripts:ro -v <task>/solution/solver:/solver:ro \
      -v <task>/tests/private/step3:/step3:ro -v <out>:/out mopac-linref python3 /scripts/make_step9.py /out STAGE

STAGE is one of
  build    write the candidate inputs (/out/cand/<name>/base.mop) from the area-3 structures (whole structures and windows of
           consecutive residues, cut at peptide bonds and capped with hydrogens),
  screen   run the original with CYCLES=3 on each candidate (base and one rotated and translated copy) and keep the
           candidates whose result after 3 cycles moves by less than half of the limits,
  probe    for the survivors: run the original with CYCLES=NMAX (base, two rotated and translated copies, one OpenMP thread),
           record the path of every run (heat, gradient norm and geometry of each cycle, from the AUX file) and decide for
           every n whether the result after n cycles is reproducible,
  final    run the original with the exact keyword CYCLES=n on the chosen (candidate, n) listed in /out/chosen.json and write
           the references.

What the original does with CYCLES=n and no 1SCF on a protein (more than 100 variables): the L-BFGS optimizer (nvar > 100
without EF/BFGS/TS); one cycle is one SCF plus gradient evaluation, the first one at the input geometry; the geometry and the
heat that are kept after n cycles are those of the lowest heat among the evaluated points (the last point only replaces it
unless the best one is lower by more than 5e-4 kcal/mol), see solution/solver/pm7/lbfgs.py. The AUX file holds heat, gradient
norm, geometry and gradient of every cycle; the output file holds the kept geometry (8 decimals) and the kept heat (6 decimals).

A (candidate, n) pair is dropped (scripts/refs_excluded/step9_candidates.txt: names and spreads only) when
  * the original did not finish or printed an error, or
  * the kept heat or any interatomic distance of the kept geometry moves between the runs by more than half of the limit
    (HEAT_TOL, GEOM_TOL of tests/verify_core.py; the copies are rotated and translated, or run with one thread), or
  * the cycle that is kept differs between the runs (the decisions of the optimizer are not reproducible).
Output layout: /out/{visible,hidden}/<case>/<case>.{mop,json}; /out/*_log.json hold the spreads.
"""

import json
import os
import re
import subprocess
import sys
import time

import numpy as np

sys.path.insert(0, "/solver")
from pm7.scale_corr import connectivity

OUT = sys.argv[1] if len(sys.argv) > 1 else "/out"
STAGE = sys.argv[2] if len(sys.argv) > 2 else "build"
MOPAC = "/build/mopac"
NMAX = 8  # cycles of the probe runs
NMIN, NATOMS_MAX = 640, 900  # size of the proteins of the area (atoms)
HEAT_TOL = 0.5  # kcal/mol (tests/verify_core.py: POPT)
GEOM_TOL = 3e-3  # Angstrom, all interatomic distances

SYM = {1: "H", 6: "C", 7: "N", 8: "O", 16: "S"}
NUM = {v: k for k, v in SYM.items()}
CAPLEN = {6: 1.09, 7: 1.01, 8: 0.96, 16: 1.34}


def candidates():
    """(name, structure of area 3, first and last residue (None: whole structure; last None: to the end), charge).
    Windows of 38 to 56 consecutive residues of the bacteriorhodopsin structures (640 to 900 atoms), every 1 to 3 residues, plus
    the two crambin structures and the window of 1at9 that ends with the retinal (its Schiff base makes the charge +1, as in
    the file; every other window is neutral)."""
    cand = [
        ("crambin_1cbn", "visible/crambin_1cbn", None, None, 0),
        ("crambin_1ejg", "hidden/crambin_1ejg", None, None, 0),
        ("bR1at9_a185_end", "hidden/bR_1at9", 185, None, 1),
    ]
    # windows every 12 residues, shifted by 0, 6, 3, 9, 1 and 7 residues (the screening is in this order); the length cycles through
    # 4 values
    for offset, lengths in (
        (0, (38, 44, 50, 56)),
        (6, (44, 50, 56, 38)),
        (3, (50, 56, 38, 44)),
        (9, (56, 38, 44, 50)),
        (1, (38, 50, 44, 56)),
        (7, (50, 38, 56, 44)),
    ):
        k = 0
        for tag in ("1ap9", "1at9", "1brx", "1c3w"):
            for first in range(offset, 170, 12):
                length = lengths[k % 4]
                k += 1
                cand.append(
                    (
                        f"bR{tag}_a{first}_{first + length}",
                        f"hidden/bR_{tag}",
                        first,
                        first + length,
                        0,
                    )
                )
    return cand


# ------------------------------------------------------------------ structures
def read_mop(path):
    with open(path) as f:
        lines = f.read().splitlines()
    z, xyz = [], []
    for ln in lines[3:]:
        t = ln.split()
        if len(t) >= 4:
            z.append(NUM[t[0]])
            xyz.append([float(t[1]), float(t[3]), float(t[5])])
    return z, np.array(xyz)


def write_mop(path, kw, title, z, xyz):
    with open(path, "w") as f:
        f.write(f"{kw}\n{title}\n\n")
        f.writelines(
            f" {SYM[e]} {v[0]:.10f} 1 {v[1]:.10f} 1 {v[2]:.10f} 1\n"
            for e, v in zip(z, xyz, strict=True)
        )


def residue_starts(z, nb, ib):
    """Backbone nitrogens: an N with two or more C neighbours, one of them a carbonyl carbon (one terminal O, one N)."""
    starts = []
    for a in range(len(z)):
        if z[a] != 7:
            continue
        cs = [c for c in ib[a] if z[c] == 6]
        carbonyl = [
            c
            for c in cs
            if sum(1 for o in ib[c] if z[o] == 8 and nb[o] == 1) == 1
            and any(z[x] == 7 for x in ib[c])
        ]
        if len(cs) >= 2 and carbonyl:
            starts.append(a)
    return starts


def cut_fragment(z, xyz, first, last):
    """Residues first..last (indices of the backbone nitrogens; the atoms of a residue follow its N in the file). Every
    bond to an atom outside is replaced by a bond to a hydrogen at the standard length."""
    nb, ib = connectivity(z, xyz)
    st = residue_starts(z, nb, ib)
    last = len(st) - 1 if last is None else last
    lo = st[first]
    hi = st[last + 1] if last + 1 < len(st) else len(z)
    keep = list(range(lo, hi))
    ks = set(keep)
    zf = [z[i] for i in keep]
    xf = [xyz[i] for i in keep]
    for i in keep:
        for j in ib[i]:
            if j not in ks:
                v = xyz[j] - xyz[i]
                zf.append(1)
                xf.append(xyz[i] + CAPLEN[z[i]] * v / np.linalg.norm(v))
    return zf, np.array(xf)


def rotation(seed):
    rng = np.random.default_rng(seed)
    q = rng.normal(size=4)
    a, b, c, d = q / np.linalg.norm(q)
    r = np.array(
        [
            [a * a + b * b - c * c - d * d, 2 * (b * c - a * d), 2 * (b * d + a * c)],
            [2 * (b * c + a * d), a * a - b * b + c * c - d * d, 2 * (c * d - a * b)],
            [2 * (b * d - a * c), 2 * (c * d + a * b), a * a - b * b - c * c + d * d],
        ]
    )
    return r, rng.normal(size=3) * 3.0


# ------------------------------------------------------------------ running the original
def run_original(workdir, name, threads=None, timeout=3600):
    env = ["env", "-i", "PATH=/usr/bin:/bin"]
    if threads:
        env.append(f"OMP_NUM_THREADS={threads}")
    t0 = time.time()
    try:
        subprocess.run(
            [*env, MOPAC, name + ".mop"],
            cwd=workdir,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        pass
    return time.time() - t0


def parse_aux_path(aux):
    """Heat, gradient norm, geometry of every cycle (the *_UPDATED blocks of the AUX file)."""
    with open(aux) as f:
        text = re.sub(r"(\d)D([+-]\d)", r"\1E\2", f.read())
    heats = [
        float(v) for v in re.findall(r"HEAT_OF_FORM_UPDATED:KCAL/MOL=\s*(\S+)", text)
    ]
    gn = [
        float(v)
        for v in re.findall(r"GRADIENT_NORM_UPDATED:KCAL/MOL/ANG=\s*(\S+)", text)
    ]
    xs = [
        np.array(m.group(1).split(), float)
        for m in re.finditer(
            r"ATOM_X_UPDATED:ANGSTROMS\[\d+\]=\s*\n(.*?)GRADIENTS_UPDATED",
            text,
            re.DOTALL,
        )
    ]
    return heats, gn, xs


def kept_index(heats, n):
    """The cycle (0-based) whose heat and geometry the original reports after n cycles."""
    es = heats[:n]
    best = 0
    for i, e in enumerate(es):
        if e < es[best]:
            best = i
    return best if es[best] + 5e-4 < es[-1] else n - 1


def parse_final(out_text, nat):
    """Kept heat (CURRENT [BEST ]VALUE OF HEAT OF FORMATION) and geometry (8 decimals) of an unfinished optimization."""
    m = re.findall(
        r"CURRENT (?:BEST )?VALUE OF HEAT OF FORMATION =\s*(-?\d+\.\d+)", out_text
    )
    tail = out_text.split(m[-1])[-1] if m else ""
    xyz = re.findall(
        r"^\s*[A-Z][a-z]?\s+(-?\d+\.\d+)\s+\+1\s+(-?\d+\.\d+)\s+\+1\s+(-?\d+\.\d+)\s+\+1",
        tail,
        re.MULTILINE,
    )
    return float(m[-1]), np.array(xyz, float)[:nat].ravel()


def dist(x):
    x = np.asarray(x, float).reshape(-1, 3)
    return np.linalg.norm(x[:, None] - x[None], axis=-1)


def variants_of(name, xyz, one_thread, rotations=(1, 2)):
    v = {"base": (xyz, None)}
    for k in rotations:
        r, t = rotation(1000 * k + sum(map(ord, name)))
        v[f"rot{k}"] = (xyz @ r.T + t, None)
    if one_thread:
        v["one"] = (xyz, 1)
    return v


def run_variants(d, name, z, kw, variants):
    paths = {}
    for v, (x, threads) in variants.items():
        wd = f"{d}/{v}"
        os.makedirs(wd, exist_ok=True)
        if not os.path.exists(wd + "/j.aux"):
            write_mop(wd + "/j.mop", kw, name, z, x)
            run_original(wd, "j", threads)
        if os.path.exists(wd + "/j.aux"):
            paths[v] = parse_aux_path(wd + "/j.aux")
    return paths


def spread(paths, n):
    """Spreads of the result after n cycles between the runs, relative to the base run."""
    base = paths.get("base")
    if base is None or any(len(p[0]) < n for p in paths.values()):
        return {"ok": False, "why": "the original did not finish"}
    kb = kept_index(base[0], n)
    dh, dg, same = 0.0, 0.0, True
    for v, p in paths.items():
        if v == "base":
            continue
        kv = kept_index(p[0], n)
        same &= kv == kb
        dh = max(dh, abs(p[0][kv] - base[0][kb]))
        dg = max(dg, float(np.abs(dist(p[2][kv]) - dist(base[2][kb])).max()))
    return {
        "kept": kb + 1,
        "dheat": dh,
        "dgeom": dg,
        "same_cycle": bool(same),
        "ok": bool(same and dh <= 0.5 * HEAT_TOL and dg <= 0.5 * GEOM_TOL),
    }


def charge_of(mop):
    with open(mop) as f:
        return re.search(r"CHARGE=(-?\d+)", f.readline()).group(1)


# ------------------------------------------------------------------ stages
def stage_build():
    for name, src, first, last, charge in candidates():
        z, xyz = read_mop(f"/step3/{src}/{os.path.basename(src)}.mop")
        if first is not None:
            z, xyz = cut_fragment(z, xyz, first, last)
        d = f"{OUT}/cand/{name}"
        os.makedirs(d, exist_ok=True)
        kw = f"PM7 CYCLES={NMAX} CHARGE={charge} AUX(PRECISION=9) NOINTER XYZ"
        write_mop(d + "/base.mop", kw, name, z, xyz)
        print(name, len(z), "atoms, charge", charge)


def stage_screen():
    log = {}
    path = f"{OUT}/screen_log.json"
    if os.path.exists(path):
        with open(path) as f:
            log = json.load(f)
    for name, *_ in candidates():
        if name in log or not re.search(os.environ.get("ONLY", ""), name):
            continue
        d = f"{OUT}/cand/{name}"
        z, xyz = read_mop(d + "/base.mop")
        if not NMIN <= len(z) <= NATOMS_MAX:
            continue
        kw = f"PM7 CYCLES=3 CHARGE={charge_of(d + '/base.mop')} AUX(PRECISION=9) NOINTER XYZ"
        paths = run_variants(
            f"{d}/s3", name, z, kw, variants_of(name, xyz, False, (1,))
        )
        log[name] = {"atoms": len(z), **spread(paths, 3)}
        print(name, json.dumps(log[name]), flush=True)
        with open(path, "w") as f:
            json.dump(log, f, indent=1)


def stage_probe():
    with open(f"{OUT}/screen_log.json") as f:
        screen = json.load(f)
    log = {}
    for name, row in screen.items():
        if not row.get("ok"):
            continue
        d = f"{OUT}/cand/{name}"
        z, xyz = read_mop(d + "/base.mop")
        with open(d + "/base.mop") as f:
            kw = f.readline().strip()
        paths = run_variants(f"{d}/p", name, z, kw, variants_of(name, xyz, True))
        res = {n: spread(paths, n) for n in range(3, NMAX + 1)}
        log[name] = {"atoms": len(z), "n": res}
        print(name, len(z), json.dumps(res), flush=True)
    with open(f"{OUT}/probe_log.json", "w") as f:
        json.dump(log, f, indent=1)


def stage_final():
    """chosen.json: list of [case name, candidate, n, group]"""
    with open(f"{OUT}/chosen.json") as f:
        chosen = json.load(f)
    for case, cand, n, group in chosen:
        src = f"{OUT}/cand/{cand}"
        z, xyz = read_mop(src + "/base.mop")
        kw = f"PM7 CYCLES={n} CHARGE={charge_of(src + '/base.mop')} AUX(PRECISION=9) NOINTER XYZ"
        d = f"{OUT}/{group}/{case}"
        os.makedirs(d, exist_ok=True)
        write_mop(f"{d}/{case}.mop", kw, case, z, xyz)
        run_original(d, case)
        with open(f"{d}/{case}.out") as f:
            heat, geo = parse_final(f.read(), len(z))
        if len(geo) != 3 * len(z):
            raise RuntimeError(f"{case}: the geometry could not be read")
        ref = {
            "kind": "popt",
            "elements": [SYM[e] for e in z],
            "keywords": kw,
            "heat_of_formation": heat,
            "optimized_geometry": geo.tolist(),
        }
        with open(f"{d}/{case}.json", "w") as f:
            json.dump(ref, f)
        for ext in ("out", "res", "aux"):
            if os.path.exists(f"{d}/{case}.{ext}"):
                os.remove(f"{d}/{case}.{ext}")
        print(case, n, len(z), heat, flush=True)


if __name__ == "__main__":
    {
        "build": stage_build,
        "screen": stage_screen,
        "probe": stage_probe,
        "final": stage_final,
    }[STAGE]()
