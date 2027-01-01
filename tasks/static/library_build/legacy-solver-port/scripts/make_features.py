"""Hidden cases for features of the original that the earlier versions did not use (version 49).

Run inside the mopac-linref image:

  docker run --rm -v <task>/tests/private:/src:ro -v <task>/scripts:/scripts:ro -v <out>:/out mopac-linref \
      python3 -u /scripts/make_features.py /src /out FEATURE [stepN/case ...]

FEATURE (seeds default to every hidden case of the area that the feature accepts):

* thermo (area 2): the seed FORCE input with `THERMO`, `THERMO(T1)`, `THERMO(T1,T2)` or `THERMO(T1,T2,dT)` added
  (the variant is fixed per case), on seeds without degenerate or imaginary vibrations. Reference: the seed's FORCE
  fields plus the transition dipole and the reduced mass of every vibrational mode (`VIB._T_DIP`, `VIB._RED_MASS`, in
  the order of the frequencies) and the temperatures, enthalpies, heat capacities, entropies and heats of formation of
  the thermochemistry table (`THERMODYNAMIC_PROPERTIES_TEMPS`, `ENTHALPY_TOT`, `HEAT_CAPACITY_TOT`, `ENTROPY_TOT`,
  `H_O_F(T)`), all from the AUX file at `AUX(PRECISION=9)`.

Screening as in make_methods.py: no error, the same result repeated and with one thread, and on three rotated and
translated copies every field within half its limit. Rejected cases go to /out/rejected_<feature>.json with the reason.
"""

import glob
import json
import math
import os
import re
import zlib
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

import numpy as np

MOPAC = "/build/mopac"
SRC, OUT, FEATURE = sys.argv[1], sys.argv[2], sys.argv[3]
SEEDS = sys.argv[4:]
NUM = r"[-+]?\d*\.?\d+(?:[EeDd][-+]?\d+)?"
BAD = (
    "EXCESS NUMBER OF OPTIMIZATION CYCLES",
    "SCF FAILED",
    "FAILED TO ACHIEVE SCF",
    "ERROR",
    "Error",
)

# limits of the verifier (tests/verify_core.py); screening keeps a case only if every spread is below half of them
LIMITS = {
    "thermo": {
        "heat_of_formation": 1e-4,
        "zero_point_energy": 1e-3,
        "frequencies": 0.2,
        "vibrational_dipoles": 1e-3,
        "reduced_masses": 1e-3,
        "thermo_temperatures": 0.0,
        "enthalpy": 0.5,
        "heat_capacity": 2e-3,
        "entropy": 2e-3,
        "thermo_heat_of_formation": 1e-3,
    },
    "irc": {
        "heat_of_formation": 1e-3,
        "irc_potentials": 1e-3,
        "irc_movements": 1e-4,
    },
    "drc": {
        "heat_of_formation": 1e-3,
        "drc_potentials": 1e-3,
        "drc_kinetic": 1e-3,
        "drc_movements": 1e-4,
    },
    "static": {
        "heat_of_formation": 1e-3,
        "polarizability_energy": 0.02,
        "polarizability_dipole": 0.05,
    },
}

THERMO_VARIANTS = [
    "THERMO",
    "THERMO(300)",
    "THERMO(250,600)",
    "THERMO(150,450,75)",
    "THERMO=(298,1000)",
    "THERMO(50,200)",
    "THERMO(200,230)",
    "THERMO(100,300,500)",
    "THERMO(273,373,20)",
    "THERMO(500,300)",
    "THERMO(120,1220)",
    "THERMO(298)",
]


def scal(t, tag):
    ms = re.findall(re.escape(tag) + r"=\s*(" + NUM + ")", t)
    return float(ms[-1].replace("D", "E")) if ms else None


def blk(t, tag):
    ms = list(re.finditer(re.escape(tag) + r"\[\d+\]=\s*((?:\s*" + NUM + r")+)", t))
    return [float(x.replace("D", "E")) for x in ms[-1].group(1).split()] if ms else None


def run(name, text, threads=None, timeout=900):
    """Run the original on one input; returns the texts of its output files."""
    d = tempfile.mkdtemp(prefix="mf_")
    try:
        open(os.path.join(d, name + ".mop"), "w").write(text)
        env = dict(os.environ)
        if threads:
            env["OMP_NUM_THREADS"] = str(threads)
        try:
            subprocess.run(
                [MOPAC, name + ".mop"],
                cwd=d,
                env=env,
                capture_output=True,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return {"error": "timeout"}
        res = {}
        for ext in ("aux", "out", "arc", "xyz"):
            p = os.path.join(d, name + "." + ext)
            if os.path.exists(p):
                res[ext] = open(p, errors="replace").read()
        return res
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


def cart_rows(text):
    """(head lines, [(el, xyz, flags)]) of a Cartesian .mop with three header lines."""
    lines = text.split("\n")
    rows = []
    for ln in lines[3:]:
        p = ln.split()
        if not p:
            break
        rows.append(
            (
                p[0],
                np.array([float(p[i].upper().replace("D", "E")) for i in (1, 3, 5)]),
                (p[2], p[4], p[6]),
            )
        )
    return lines[:3], rows


def write_cart(head, rows, xyz=None):
    xyz = np.array([r[1] for r in rows]) if xyz is None else xyz
    body = "\n".join(
        "%-2s %16.10f %s %16.10f %s %16.10f %s"
        % (r[0], x[0], r[2][0], x[1], r[2][1], x[2], r[2][2])
        for r, x in zip(rows, xyz)
    )
    return "\n".join(head) + "\n" + body + "\n"


# seeds whose results are SCF noise for the original (make_methods.py dropped the PM3 analogue for its frequencies;
# here the PM7 transition dipoles of the reference solution differ by 3e-3)
EXCLUDE = {"nitrogen_dioxide_cation_triplet_force"}


def rotated(text, k):
    head, rows = cart_rows(text)
    x = (
        np.array([r[1] for r in rows]) @ rot(4900 + k).T
        + np.array([0.31, -0.17, 0.23]) * k
    )
    return write_cart(head, rows, x)


# ---------------------------------------------------------------- thermo (area 2)
def thermo_cases(spec):
    step, case = spec.split("/")
    sd = os.path.join(SRC, step, "hidden", case)
    seed = json.load(open(os.path.join(sd, case + ".json")))
    if seed["kind"] != "force" or case in EXCLUDE:
        return []
    fr = sorted(seed["frequencies"])
    if fr[0] <= 0 or min((b - a for a, b in zip(fr, fr[1:])), default=math.inf) < 2.0:
        return []  # imaginary or (nearly) degenerate modes: the per-mode values are not defined
    text = open(os.path.join(sd, case + ".mop")).read()
    name = case + "_thermo"
    variant = THERMO_VARIANTS[thermo_cases.k % len(THERMO_VARIANTS)]
    thermo_cases.k += 1
    first, rest = text.split("\n", 1)
    first = re.sub(r"\bAUX(\([^)]*\))?", "", first)
    first = re.sub(r"\bFORCE\b", "FORCE " + variant, first)
    first = " ".join(first.split())
    return [(name, first + "\n" + rest, len(fr))]


thermo_cases.k = 0


def thermo_ref(res, nvib):
    t, out = res.get("aux", ""), res.get("out", "")
    if "HEAT_OF_FORMATION" not in t:
        return {"error": "no result"}
    bad = [w for w in BAD if w in out]
    if bad:
        return {"error": "output flags: " + ",".join(bad)}
    fr = blk(t, "VIB._FREQ:CM(-1)")
    td = blk(t, "VIB._T_DIP:ELECTRONS")
    rm = blk(t, "VIB._RED_MASS:AMU")
    temps = blk(t, "THERMODYNAMIC_PROPERTIES_TEMPS:K")
    if None in (fr, td, rm, temps):
        return {"error": "incomplete aux"}
    return {
        "heat_of_formation": scal(t, "HEAT_OF_FORMATION:KCAL/MOL"),
        "zero_point_energy": scal(t, "ZERO_POINT_ENERGY:KCAL/MOL"),
        "frequencies": fr[:nvib],
        "vibrational_dipoles": td[:nvib],
        "reduced_masses": rm[:nvib],
        "thermo_temperatures": temps,
        "enthalpy": blk(t, "ENTHALPY_TOT:CAL/MOL"),
        "heat_capacity": blk(t, "HEAT_CAPACITY_TOT:CAL/K/MOL"),
        "entropy": blk(t, "ENTROPY_TOT:CAL/K/MOL"),
        "thermo_heat_of_formation": blk(t, "H_O_F(T):KCAL/MOL"),
    }


# ---------------------------------------------------------------- keyword variants of existing jobs
# The reference keeps the seed's fields and is built and screened as in make_methods.py (its build(), spread() and
# limits; the same input repeated and with one thread within half the limit, rotated copies within the limit).
def _mm():
    argv = sys.argv
    sys.argv = [argv[0], SRC, OUT, "PM7"]
    try:
        import make_methods
    finally:
        sys.argv = argv
    return make_methods


def kw_cases(step, accept, variants, suffix):
    """Cases from every seed of the area that accept() takes, with the next keyword of variants added."""
    counter = {"k": 0}

    def cases(spec):
        st, case = spec.split("/")
        sd = os.path.join(SRC, st, "hidden", case)
        seed = json.load(open(os.path.join(sd, case + ".json")))
        text = open(os.path.join(sd, case + ".mop")).read()
        first, rest = text.split("\n", 1)
        if not accept(seed, " " + first.upper() + " "):
            return []
        v = variants[counter["k"] % len(variants)]
        counter["k"] += 1
        first = re.sub(r"\bAUX(\([^)]*\))?", "", first)
        first = " ".join((first + " " + v).split())
        name = case + "_" + suffix(v)
        return [(name, first + "\n" + rest, (st, seed))]

    return cases


def process_kw(item):
    """Reference and screening of a keyword variant: the seed's fields (make_methods.build) plus the feature's own
    fields (HOOKS: parser of the run's output files and their limits); rotated copies only for Cartesian inputs."""
    name, text, (st, seed) = item
    mm = _mm()
    kind = seed["kind"]
    extra_fn, extra_lim = HOOKS.get(FEATURE, (None, {}))
    sd = os.path.join(SRC, st, "hidden", re.sub(r"_[a-z]+$", "", name))
    extra = [
        (p, os.path.basename(p))
        for p in glob.glob(sd + "/*")
        if not p.endswith((".mop", ".json", ".aux"))
    ]
    first, rest = text.split("\n", 1)
    rtext = first + " AUX(PRECISION=9)\n" + rest

    def full(r):
        # MULLIK adds a MULLIKEN_ATOM_CHARGES block, which the seed's atom_charges must not be read from
        if "aux" in r:
            r = {
                **r,
                "aux": re.sub(r"MULLIKEN_ATOM_CHARGES\[\d+\]=[^A-Z]*", "", r["aux"]),
            }
        b = mm.build(kind, seed, r, first)
        if "error" in b or extra_fn is None:
            return b
        x = extra_fn(r)
        return x if "error" in x else {**b, **x}

    res = mm.run(name, rtext, extra)
    ref = full(res)
    if "error" in ref:
        return name, {"error": ref["error"]}
    # make_methods.MULT has no entry for the original's "???????" (a state without pure spin): it reads as 0. Dropped, as
    # make_step8.py drops such states
    if 0 in ref.get("state_multiplicities", []):
        return name, {"error": "a state without pure spin"}
    checks = [
        ("repeat", mm.run(name, rtext, extra), False),
        ("one thread", mm.run(name, rtext, extra, threads=1), False),
    ]
    # ESP: the original's surface points are fixed in space, so a rotated copy is a different fit (its charges move by
    # up to 0.03); the reference is defined for the input as given, screened by repeat and one thread only
    cart = (
        kind not in ("fmt", "path", "pbc")
        and "GEO_DAT" not in first.upper()
        and FEATURE != "esp"
    )
    if cart:
        for k in (1, 2, 3):
            checks.append(
                ("rotated %d" % k, mm.run(name, rotated(rtext, k), extra), True)
            )
    worst = 0.0
    for label, r2, inv in checks:
        b = full(r2)
        if "error" in b:
            return name, {"error": label + ": " + b["error"]}
        sp = mm.spread(kind, ref, b, inv) * (0.5 if inv else 1.0)
        fld = mm.spread.field
        if extra_lim:
            s2, f2 = spread(ref, b, extra_lim)
            s2 *= 0.5 if inv else 1.0
            if s2 > sp:
                sp, fld = s2, f2
        if sp > 1.0:
            return name, {
                "error": "%s differs in %s (%.2f of half the limit)" % (label, fld, sp)
            }
        worst = max(worst, sp)
    d = os.path.join(OUT, st, name)
    os.makedirs(d, exist_ok=True)
    open(os.path.join(d, name + ".mop"), "w").write(text)
    for src, dst in extra:
        shutil.copy(src, os.path.join(d, dst))
    json.dump(ref, open(os.path.join(d, name + ".json"), "w"))
    return name, {"kept": round(worst, 3)}


# ---------------------------------------------------------------- BONDS MULLIK (area 4)
# AUX BOND_ORDERS (lower triangle with the valencies on the diagonal, bonds.F90) and the Mulliken charges of the main
# output (mullik.F90 / mpcpop, six decimals)
def bonds_fields(res):
    aux, out = res.get("aux", ""), res.get("out", "")
    m = list(re.finditer(r"BOND_ORDERS\[(\d+)\]=", aux))
    if not m:
        return {"error": "no bond orders"}
    n = int(m[-1].group(1))
    toks = [
        x
        for ln in aux[m[-1].end() :].split("\n")
        if not ln.strip().startswith("#")
        for x in ln.split()
    ][:n]
    bo = [float(x.replace("D", "E")) for x in toks]
    i = out.rfind("MULLIKEN POPULATIONS AND CHARGES")
    if i < 0:
        return {"error": "no Mulliken charges"}
    q = []
    for ln in out[i:].split("\n")[3:]:
        p = ln.split()
        if len(p) != 4 or not p[0].isdigit():
            break
        q.append(float(p[3]))
    if len(q) * (len(q) + 1) // 2 != n:
        return {"error": "Mulliken table and bond orders disagree"}
    return {"bond_orders": bo, "mulliken_charges": q}


# ESP on the closed-shell COSMO single points of area 5 whose atoms have only s and p orbitals in the method: the
# original's ESP expands only s and p orbitals, and with d orbitals it multiplies the wrong block of the MO matrix
ESP_D = {"Si", "P", "S", "Cl", "Br", "I"}


def _esp_seed(seed, kw):
    if seed["kind"] != "cosmo" or any(
        w in kw for w in (" UHF ", " DOUBLET ", " TRIPLET ")
    ):
        return False
    meth = kw.split()[0]
    return not (meth in ("PM6", "PM7") and set(seed["elements"]) & ESP_D)


def esp_fields(res):
    aux = res.get("aux", "")
    m = list(re.finditer(r"ELECTROSTATIC_POTENTIAL_CHARGES\[(\d+)\]=", aux))
    if not m:
        return {"error": "no ESP charges"}
    n = int(m[-1].group(1))
    toks = aux[m[-1].end() :].split()[:n]
    return {"esp_charges": [float(x.replace("D", "E")) for x in toks]}


HOOKS = {
    "bonds": (
        bonds_fields,
        {"bond_orders": 1e-4, "mulliken_charges": 1e-4},
    ),
    "esp": (esp_fields, {"esp_charges": 1e-3}),
}


# ---------------------------------------------------------------- STATIC (area 1)
# 1SCF STATIC on the input geometry of every area-1 Cartesian seed (its run keywords, charge and spin kept; GRAD and
# the optimization keywords dropped); the reference is the heat and the ascending eigenvalues of the two printed
# polarizability tensors (static_polarizability.F90, after pol_vol), which the original writes only to its main output
# (six decimals).
STATIC_DROP = r"\b(1SCF|GRAD|PRECISE|EF|GNORM=\S+|T=\S+|AUX(\([^)]*\))?)\s*"
_static_seen = set()


def static_cases(spec):
    st, case = spec.split("/")
    sd = os.path.join(SRC, st, "hidden", case)
    seed = json.load(open(os.path.join(sd, case + ".json")))
    text = open(os.path.join(sd, case + ".mop")).read()
    first, rest = text.split("\n", 1)
    if seed["kind"] not in ("sp", "opt") or "XYZ" not in first.split():
        return []
    kw = " ".join(re.sub(STATIC_DROP, "", first).split())
    m, more = kw.split(" ", 1)
    kw = m + " 1SCF STATIC " + more
    head, rows = cart_rows(kw + "\n" + rest)
    key = (kw, tuple((r[0], tuple(np.round(r[1], 6))) for r in rows))
    if key in _static_seen:
        return []
    _static_seen.add(key)
    return [(case + "_static", write_cart(head, rows), (st, seed))]


def static_tensors(out):
    r = {}
    for k, tag in (
        ("polarizability_energy", "Polarizability Tensor from Heat of Formation:"),
        ("polarizability_dipole", "Polarizability Tensor from Dipole Moment:"),
    ):
        i = out.find(tag)
        if i < 0:
            return None
        rows = [
            ln
            for ln in out[i:].split("\n")[1:12]
            if re.match(r"\s+[123]\s+-?\d+\.\d+", ln)
        ][:3]
        a = np.zeros((3, 3))
        for x, ln in enumerate(rows):
            for y, v in enumerate(ln.split()[1:]):
                a[x, y] = a[y, x] = float(v)
        r[k] = [float(v) for v in np.linalg.eigvalsh(a)]
    return r


def static_ref(res):
    aux, out = res.get("aux", ""), res.get("out", "")
    if "HEAT_OF_FORMATION" not in aux or "JOB ENDED NORMALLY" not in out:
        return {"error": "no result"}
    bad = [w for w in BAD if w in out]
    if bad:
        return {"error": "output flags: " + ",".join(bad)}
    tens = static_tensors(out)
    if tens is None:
        return {"error": "no polarizability"}
    return {"heat_of_formation": scal(aux, "HEAT_OF_FORMATION:KCAL/MOL"), **tens}


def process_static(item):
    name, text, (st, seed) = item
    lim = LIMITS["static"]
    first, rest = text.split("\n", 1)
    rtext = first + " AUX(PRECISION=9)\n" + rest
    res = run(name, rtext)
    ref = static_ref(res)
    if "error" in ref:
        return name, ref
    worst = 0.0
    checks = [("repeat", rtext, {}, 1.0), ("one thread", rtext, {"threads": 1}, 1.0)]
    checks += [("rotated %d" % k, rotated(rtext, k), {}, 0.5) for k in (1, 2, 3)]
    for label, tx, kw, f in checks:
        r = static_ref(run(name, tx, **kw))
        if "error" in r:
            return name, {"error": label + ": " + r["error"]}
        s, fld = spread(ref, r, lim)
        s *= f
        if s > 1.0:
            return name, {"error": f"{label}: {fld} spread {s:.2f} of half the limit"}
        worst = max(worst, s)
    rec = {
        "kind": "static",
        "elements": [r[0] for r in cart_rows(text)[1]],
        "keywords": first,
        **ref,
    }
    d = os.path.join(OUT, st, name)
    os.makedirs(d, exist_ok=True)
    open(os.path.join(d, name + ".mop"), "w").write(text)
    open(os.path.join(d, name + ".out"), "w").write(res["out"])
    json.dump(rec, open(os.path.join(d, name + ".json"), "w"))
    return name, {"kept": round(worst, 3)}


# ---------------------------------------------------------------- IRC (area 13)
# IRC=1 / IRC=-1 (with and without PRECISE, in turn) from the saddle point of every area-13 job (its reference
# geometry, Cartesian, all coordinates flagged 1); the reference is the heat at the saddle and, for the first IRC_POINTS
# points of the path, POTENTIAL:KCAL/MOL and MOVEMENT:ANGSTROMS of the AUX file. Paths shorter than IRC_MIN points
# are not used.
IRC_POINTS = 100
IRC_MIN = 150
IRC_VARIANTS = ["IRC=1", "IRC=-1", "PRECISE IRC=-1", "PRECISE IRC=1"]
_irc_k = {"k": 0}


def irc_cases(spec):
    st, case = spec.split("/")
    sd = os.path.join(SRC, st, "hidden", case)
    seed = json.load(open(os.path.join(sd, case + ".json")))
    if seed["kind"] != "ts":
        return []
    meth = seed["keywords"].split()[0]
    x = np.array(seed["optimized_geometry"]).reshape(-1, 3)
    out = []
    for _ in range(2):
        v = IRC_VARIANTS[_irc_k["k"] % len(IRC_VARIANTS)]
        _irc_k["k"] += 1
        kw = f"{meth} {v} NOINTER XYZ"
        head = [kw, case + " " + v.lower(), ""]
        rows = [(e, xx, ("1", "1", "1")) for e, xx in zip(seed["elements"], x)]
        tag = (
            v.lower().replace("precise ", "p").replace("irc=", "irc").replace("-", "m")
        )
        out.append((case + "_" + tag, write_cart(head, rows), (st, seed)))
    return out


def irc_ref(res):
    aux = res.get("aux", "")
    out = res.get("out", "")
    if "HEAT_OF_FORMATION" not in aux:
        return {"error": "no result"}
    # the IRC table has an "ERROR" column
    bad = [w for w in BAD if w in out.replace("TOTAL      ERROR", "")]
    if bad:
        return {"error": "output flags: " + ",".join(bad)}
    pot = [
        float(v.replace("D", "E"))
        for v in re.findall(r"POTENTIAL:KCAL/MOL=(" + NUM + ")", aux)
    ]
    mov = [
        float(v.replace("D", "E"))
        for v in re.findall(r"MOVEMENT:ANGSTROMS=(" + NUM + ")", aux)
    ]
    if len(pot) < IRC_MIN or len(mov) != len(pot):
        return {"error": "path of %d points" % len(pot)}
    return {
        "heat_of_formation": scal(aux, "HEAT_OF_FORMATION:KCAL/MOL"),
        "irc_potentials": pot[:IRC_POINTS],
        "irc_movements": mov[:IRC_POINTS],
    }


def process_irc(item):
    name, text, (st, seed) = item
    kind = FEATURE
    irc_ref_ = drc_ref if kind == "drc" else irc_ref
    lim = LIMITS[kind]
    first, rest = text.split("\n", 1)
    rtext = first + " AUX(PRECISION=9)\n" + rest
    res = run(name, rtext, timeout=1800)
    ref = irc_ref_(res)
    if "error" in ref:
        return name, ref
    worst = 0.0
    checks = [("repeat", rtext, {}, 1.0), ("one thread", rtext, {"threads": 1}, 1.0)]
    checks += [("rotated %d" % k, rotated(rtext, k), {}, 0.5) for k in (1, 2, 3)]
    for label, tx, kw, f in checks:
        r = irc_ref_(run(name, tx, timeout=1800, **kw))
        if "error" in r:
            return name, {"error": label + ": " + r["error"]}
        s, fld = spread(ref, r, lim)
        s *= f
        if s > 1.0:
            return name, {"error": f"{label}: {fld} spread {s:.2f} of half the limit"}
        worst = max(worst, s)
    rec = {"kind": kind, "elements": list(seed["elements"]), "keywords": first, **ref}
    d = os.path.join(OUT, st, name)
    os.makedirs(d, exist_ok=True)
    open(os.path.join(d, name + ".mop"), "w").write(text)
    open(os.path.join(d, name + ".aux"), "w").write(res["aux"])
    json.dump(rec, open(os.path.join(d, name + ".json"), "w"))
    return name, {"kept": round(worst, 3)}


# ---------------------------------------------------------------- DRC (area 12)
# PRECISE DRC (classical trajectory from rest, total energy conserved; or DRC=t, a kinetic-energy half-life of t fs)
# from the last relaxed point of every area-12 scan, as it is and with every atom moved 0.05 Angstrom in a seeded random
# direction (Cartesian, all coordinates flagged 1), with the scan's method, charge and spin; the reference is the heat at
# the start and, for the first DRC_POINTS points of the trajectory (one per 0.1 fs), POTENTIAL:KCAL/MOL,
# KINETIC_ENERGY:KCAL/MOL and MOVEMENT:ANGSTROMS of the AUX file. Without PRECISE, rotated copies of the same input
# drift apart by more than the limits within 10 fs.
DRC_POINTS = 80
DRC_VARIANTS = ["PRECISE DRC", "PRECISE DRC=1", "PRECISE DRC", "PRECISE DRC=5"]
_drc_k = {"k": 0}


def drc_cases(spec):
    st, case = spec.split("/")
    sd = os.path.join(SRC, st, "hidden", case)
    seed = json.load(open(os.path.join(sd, case + ".json")))
    if seed["kind"] != "path":
        return []
    words = seed["keywords"].split()
    keep = [
        w
        for w in words[1:]
        if w.startswith("CHARGE=") or w in ("UHF", "DOUBLET", "TRIPLET")
    ]
    x0 = np.array(seed["path_points"][-1]["optimized_geometry"]).reshape(-1, 3)
    d = np.random.default_rng(zlib.crc32(case.encode())).normal(size=x0.shape)
    d /= np.linalg.norm(d, axis=1, keepdims=True)
    out = []
    for label, x in (("end", x0), ("kick", x0 + 0.05 * d)):
        v = DRC_VARIANTS[_drc_k["k"] % len(DRC_VARIANTS)]
        _drc_k["k"] += 1
        kw = " ".join([words[0], *keep, v, "NOINTER XYZ"])
        head = [kw, case + " " + label + " " + v.lower(), ""]
        rows = [(e, xx, ("1", "1", "1")) for e, xx in zip(seed["elements"], x)]
        tag = v.lower().replace("precise ", "p").replace("=", "")
        out.append((f"{case}_{label}_{tag}", write_cart(head, rows), (st, seed)))
    return out


def drc_ref(res):
    aux = res.get("aux", "")
    out = res.get("out", "")
    if "POTENTIAL:KCAL/MOL" not in aux:
        return {"error": "no result"}
    bad = [w for w in BAD if w in out.replace("TOTAL     ERROR", "")]
    if bad:
        return {"error": "output flags: " + ",".join(bad)}
    f = {}
    for k, key in (
        ("drc_potentials", "POTENTIAL:KCAL/MOL"),
        ("drc_kinetic", "KINETIC_ENERGY:KCAL/MOL"),
        ("drc_movements", "MOVEMENT:ANGSTROMS"),
    ):
        f[k] = [
            float(v.replace("D", "E")) for v in re.findall(key + r"=(" + NUM + ")", aux)
        ]
    n = len(f["drc_potentials"])
    if n < DRC_POINTS or any(len(v) != n for v in f.values()):
        return {"error": "trajectory of %d points" % n}
    return {
        # the original writes no separate heat for DRC: the potential at time zero is the heat at the start
        "heat_of_formation": f["drc_potentials"][0],
        **{k: v[:DRC_POINTS] for k, v in f.items()},
    }


def _ci_seed(seed, kw):
    return seed["kind"] in ("ci", "ciopt") and " C.I." in kw and " CIS" not in kw


FEATURES = {
    "thermo": ([2], thermo_cases, None),
    # CIS / CISD / CISDT on the C.I. jobs of areas 8 and 16 (meci.F90 limci; moldat.F90 MSDEL = 0)
    "cis": (
        [8, 16],
        kw_cases(None, _ci_seed, ["CIS", "CISD", "CISDT"], lambda v: v.lower()),
        process_kw,
    ),
    "static": ([1], static_cases, process_static),
    "irc": ([13], irc_cases, process_irc),
    "drc": ([12], drc_cases, process_irc),
    "esp": ([5], kw_cases(None, _esp_seed, ["ESP"], lambda v: "esp"), process_kw),
    "bonds": (
        [4],
        kw_cases(None, lambda seed, kw: True, ["BONDS MULLIK"], lambda v: "bonds"),
        process_kw,
    ),
}


def spread(a, b, lim):
    worst, field = 0.0, ""
    for k, tv in lim.items():
        x, y = (
            np.atleast_1d(np.array(a[k], float)),
            np.atleast_1d(np.array(b[k], float)),
        )
        if x.shape != y.shape:
            return math.inf, k
        e = float(np.max(np.abs(x - y)))
        r = e / (0.5 * tv) if tv else (0.0 if e == 0 else math.inf)
        if r > worst:
            worst, field = r, k
    return worst, field


def process(item):
    if FEATURES[FEATURE][2] is not None:
        return FEATURES[FEATURE][2](item)
    name, text, nvib = item
    step, kind, ref_fn = 2, "force", thermo_ref
    lim = LIMITS[FEATURE]
    first, rest = text.split("\n", 1)
    rtext = first + " AUX(PRECISION=9)\n" + rest
    res = run(name, rtext)
    ref = ref_fn(res, nvib)
    if "error" in ref:
        return name, {"error": ref["error"]}
    worst = {}
    for k in (1, 2, 3):
        r = ref_fn(run(name, rotated(rtext, k)), nvib)
        if "error" in r:
            return name, {"error": "rotated copy: " + r["error"]}
        s, f = spread(ref, r, lim)
        worst["rotated"] = max(worst.get("rotated", 0.0), s)
        if s >= 1.0:
            return name, {
                "error": f"rotated copy {k}: {f} spread {s:.2f} of half the limit"
            }
    for label, kw in (("repeat", {}), ("one thread", {"threads": 1})):
        r = ref_fn(run(name, rtext, **kw), nvib)
        if "error" in r:
            return name, {"error": label + ": " + r["error"]}
        s, f = spread(ref, r, lim)
        worst[label] = s
        if s >= 1.0:
            return name, {"error": f"{label}: {f} spread {s:.2f} of half the limit"}
    rec = {
        "kind": kind,
        "elements": [r[0] for r in cart_rows(text)[1]],
        "keywords": first,
        **ref,
    }
    d = os.path.join(OUT, f"step{step}", name)
    os.makedirs(d, exist_ok=True)
    open(os.path.join(d, name + ".mop"), "w").write(text)
    open(os.path.join(d, name + ".aux"), "w").write(res["aux"])
    json.dump(rec, open(os.path.join(d, name + ".json"), "w"))
    return name, {"kept": worst}


def main():
    steps, cases_fn, _ = FEATURES[FEATURE]
    seeds = SEEDS or [
        f"step{step}/" + os.path.basename(p)
        for step in steps
        for p in sorted(glob.glob(f"{SRC}/step{step}/hidden/*"))
    ]
    items = [c for s in seeds for c in cases_fn(s)]
    if FEATURES[FEATURE][2] is process_kw:
        _mm()  # import make_methods once, before the worker threads
    print(len(items), "candidates", flush=True)
    log = {}
    with ThreadPoolExecutor(max_workers=int(os.environ.get("JOBS", "6"))) as ex:
        for name, r in ex.map(process, items):
            log[name] = r
            print(name, json.dumps(r), flush=True)
    os.makedirs(OUT, exist_ok=True)
    json.dump(
        {k: v for k, v in log.items() if "error" in v},
        open(f"{OUT}/rejected_{FEATURE}.json", "w"),
        indent=1,
    )
    print("kept", sum("kept" in v for v in log.values()), "of", len(log))


if __name__ == "__main__":
    main()
