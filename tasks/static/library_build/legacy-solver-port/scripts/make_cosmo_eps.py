"""Add COSMO cases at dielectric constants other than those of areas 5 and 6 (v14 audit: both areas used only six values).
Run inside the mopac-linref image:

  docker run --rm -v <task>/tests/private:/src:ro -v <task>/scripts:/scripts:ro -v <out>:/out mopac-linref \
      python3 /scripts/make_cosmo_eps.py

Each molecule (a single point of the step-1 references, geometry perturbed with seeded noise) is run at two dielectric
constants on the same geometry, so a pair differs only in EPS. Area 5 jobs are `1SCF EPS=`, area 6 jobs `1SCF GRAD EPS=`.
A case is dropped when the original prints an error or switches on its fallback convergers, or when a second run of the
same input gives other numbers. The `_opt` molecules (charged UHF doublets, v17 audit: neither area had a job that is both
charged and open-shell) use the starting geometry of their step-1 optimization. Names given on the command line restrict
the run to those molecules. Output: /out/step5/<case>/ and /out/step6/<case>/ with <case>.mop and <case>.json.
"""

import glob
import json
import os
import random
import re
import subprocess
import sys
import tempfile

import numpy as np

SRC, OUT = "/src", "/out"
AREAS = {
    "step5": (
        "cosmo",
        "1SCF",
        [
            ("phenol", 5.62, 64.3),
            ("hydroxide", 13.1, 29.6),
            ("nitrogen_dioxide", 8.93, 42.5),
            ("methylammonium", 17.9, 71.9),
            ("acrylonitrile_radical_anion_opt", 9.6),
            ("methylamine_radical_cation_opt", 24.3),
        ],
    ),
    "step6": (
        "cosmograd",
        "1SCF GRAD",
        [
            ("pyridine", 6.35, 55.8),
            ("acetate", 11.7, 33.0),
            ("methylene_triplet", 20.6, 68.2),
            ("dmso", 4.2, 79.5),
            ("acrylonitrile_radical_anion_opt", 15.2),
            ("methylamine_radical_cation_opt", 6.9),
        ],
    ),
}
BAD = ("CONVERGERS ARE NOW FORCED ON", "UNABLE", "FAILED", "NOT ACHIEVED", "ERROR")


def fl(block):
    return [float(x.replace("D", "E")) for x in block.split()]


def blk(t, tag):
    m = re.search(tag + r"\[\d+\]=\s*\n(.*?)(?=\n [A-Z_.:/()\-]+[\[=]|\Z)", t, re.S)
    return fl(m.group(1)) if m else None


def scal(t, tag):
    return float(re.search(tag + r"=\s*(\S+)", t).group(1).replace("D", "E"))


def body(el, x):
    return "".join(
        f" {e} {v[0]:.8f} 1 {v[1]:.8f} 1 {v[2]:.8f} 1\n" for e, v in zip(el, x)
    )


def run(kw, el, x, grad):
    d = tempfile.mkdtemp()
    open(f"{d}/j.mop", "w").write(f"{kw}\nx\n\n{body(el, x)}")
    subprocess.run(
        ["env", "-i", "PATH=/usr/bin:/bin", "/build/mopac", "j.mop"],
        cwd=d,
        capture_output=True,
        timeout=900,
        check=False,
    )
    out = open(f"{d}/j.out").read()
    bad = [w for w in BAD if w in out]
    if bad:
        raise RuntimeError("output flags " + ",".join(bad))
    t = open(f"{d}/j.aux").read()
    r = {
        "heat_of_formation": scal(t, "HEAT_OF_FORMATION:KCAL/MOL"),
        "atom_charges": blk(t, "ATOM_CHARGES"),
        "ionization_potential": scal(t, "IONIZATION_POTENTIAL:EV"),
        "dipole": scal(t, "DIPOLE:DEBYE"),
        "area": scal(t, "AREA:SQUARE ANGSTROMS"),
        "volume": scal(t, "VOLUME:CUBIC ANGSTROMS"),
    }
    if grad:
        r = {"gradients": blk(t, "GRADIENTS:KCAL/MOL/ANGSTROM"), **r}
    return r


refs = {os.path.basename(f)[:-5]: f for f in glob.glob(f"{SRC}/step1/*/*/*.json")}
rng = random.Random(15)
ONLY = set(sys.argv[1:])
for step, (kind, job, cases) in AREAS.items():
    for name, *epss in cases:
        if ONLY and name not in ONLY:
            continue
        jf = refs[name]
        ref = json.load(open(jf))
        assert ref["kind"] in ("sp", "opt"), name
        lines = open(jf[:-5] + ".mop").read().splitlines()
        extras = " ".join(
            t
            for t in lines[0].split()
            if t in ("UHF", "DOUBLET", "TRIPLET") or t.startswith("CHARGE=")
        )
        el = ref["elements"]
        x = np.array(
            [[float(v) for v in ln.split()[1:6:2]] for ln in lines[3:] if ln.strip()]
        )
        x = x + np.array([[rng.gauss(0, 0.02) for _ in range(3)] for _ in x])
        for eps in epss:
            case = f"{kind.replace('cosmograd', 'cosmo_grad')}_{name.removesuffix('_opt')}_eps{str(eps).replace('.', '_')}"
            kw = f"PM7 {extras} {job} EPS={eps} AUX(PRECISION=9) NOINTER XYZ".replace(
                "  ", " "
            )
            try:
                r0 = run(kw, el, x, kind == "cosmograd")
                r1 = run(kw, el, x, kind == "cosmograd")
            except Exception as e:  # noqa: BLE001
                print("skip", case, e, flush=True)
                continue
            if r0 != r1:
                print("skip", case, "not reproducible", flush=True)
                continue
            d = f"{OUT}/{step}/{case}"
            os.makedirs(d, exist_ok=True)
            open(f"{d}/{case}.mop", "w").write(f"{kw}\n{case}\n\n{body(el, x)}")
            json.dump(
                {"kind": kind, "elements": el, "keywords": kw, **r0},
                open(f"{d}/{case}.json", "w"),
                indent=1,
            )
            print(
                step,
                case,
                "heat %.4f area %.3f" % (r0["heat_of_formation"], r0["area"]),
                flush=True,
            )
