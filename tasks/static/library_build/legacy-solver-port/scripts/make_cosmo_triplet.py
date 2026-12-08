"""Add COSMO cases that are charged UHF triplets (v21 audit: the triplets of areas 5 and 6 were all neutral). Run inside
the mopac-linref image:

  docker run --rm -v <task>/scripts:/scripts:ro -v <out>:/out mopac-linref python3 /scripts/make_cosmo_triplet.py /out

Molecules: the nitrenium ion NH2+ and the cyclopentadienyl cation C5H5+, both with a triplet ground state
(`CHARGE=1 UHF TRIPLET`). The built geometry is relaxed once by the original in the gas phase (EF, GNORM=1) and perturbed
with seeded noise of 0.02 A; then the original is run on the area-5 job (`1SCF EPS=`) and the area-6 job
(`1SCF GRAD EPS=`) of that geometry and a second time unchanged. A case is dropped when the original prints an error or
switches on its fallback convergers, or when the repeated run is not identical (the screen of scripts/make_cosmo_eps.py).
Two rotated and translated copies are also run and their spread is printed only: the original's discrete solvent surface
depends on the orientation (for these small ions by more than half of some limits), and every job is graded in the
frame of its own input. Output: /out/step5/<case>/ and /out/step6/<case>/ with <case>.mop, <case>.json and <case>.aux.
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

import numpy as np

OUT = sys.argv[1] if len(sys.argv) > 1 else "/out"
BAD = ("CONVERGERS ARE NOW FORCED ON", "UNABLE", "FAILED", "NOT ACHIEVED", "ERROR")
HALF = {
    "heat_of_formation": 0.025,
    "atom_charges": 1e-3,
    "ionization_potential": 1e-3,
    "dipole": 1e-3,
    "area": 5e-3,
    "volume": 2.5e-2,
    "gradients": 2.5e-3,
}


def nitrenium():
    t = math.radians(150 / 2)
    return ["N", "H", "H"], np.array(
        [
            [0, 0, 0],
            [1.03 * math.sin(t), 1.03 * math.cos(t), 0],
            [-1.03 * math.sin(t), 1.03 * math.cos(t), 0],
        ]
    )


def cyclopentadienyl():
    r = 1.42 / (2 * math.sin(math.radians(36)))
    el, x = [], []
    for k in range(5):
        a = math.radians(72 * k)
        el.append("C")
        x.append([r * math.cos(a), r * math.sin(a), 0])
    for k in range(5):
        a = math.radians(72 * k)
        el.append("H")
        x.append([(r + 1.08) * math.cos(a), (r + 1.08) * math.sin(a), 0])
    return el, np.array(x)


MOLECULES = {
    "nitrenium_triplet": (nitrenium, 12.4, 46.7),
    "cyclopentadienyl_cation_triplet": (cyclopentadienyl, 31.2, 7.8),
}


def fl(block):
    return [float(v.replace("D", "E")) for v in block.split()]


def blk(t, tag):
    m = re.search(tag + r"\[\d+\]=\s*\n(.*?)(?=\n [A-Z_.:/()\-]+[\[=]|\Z)", t, re.S)
    return fl(m.group(1)) if m else None


def scal(t, tag):
    return float(re.search(tag + r"=\s*(\S+)", t).group(1).replace("D", "E"))


def body(el, x, flag=1):
    return "".join(
        f" {e} {v[0]:.8f} {flag} {v[1]:.8f} {flag} {v[2]:.8f} {flag}\n"
        for e, v in zip(el, x)
    )


def mopac(text, keep=None):
    d = tempfile.mkdtemp()
    try:
        open(f"{d}/j.mop", "w").write(text)
        subprocess.run(
            ["env", "-i", "PATH=/usr/bin:/bin", "/build/mopac", "j.mop"],
            cwd=d,
            capture_output=True,
            timeout=900,
            check=False,
        )
        out = open(f"{d}/j.out").read() if os.path.exists(f"{d}/j.out") else ""
        bad = [w for w in BAD if w in out]
        if bad or not os.path.exists(f"{d}/j.aux"):
            raise RuntimeError("output flags " + ",".join(bad or ["no aux"]))
        if keep:
            shutil.copy(f"{d}/j.aux", keep)
        return open(f"{d}/j.aux").read()
    finally:
        shutil.rmtree(d, ignore_errors=True)


def run(kw, el, x, grad, keep=None):
    t = mopac(f"{kw}\nx\n\n{body(el, x)}", keep)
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


def rot(seed):
    q = np.random.RandomState(seed).randn(4)
    a, b, c, d = q / np.linalg.norm(q)
    return np.array(
        [
            [a * a + b * b - c * c - d * d, 2 * (b * c - a * d), 2 * (b * d + a * c)],
            [2 * (b * c + a * d), a * a - b * b + c * c - d * d, 2 * (c * d - a * b)],
            [2 * (b * d - a * c), 2 * (c * d + a * b), a * a - b * b - c * c + d * d],
        ]
    )


def main():
    rng = random.Random(21)
    for name, (build, eps5, eps6) in MOLECULES.items():
        el, x = build()
        t = mopac(
            f"PM7 CHARGE=1 UHF TRIPLET EF GNORM=1 AUX(PRECISION=9) NOINTER XYZ\npre\n\n{body(el, x)}"
        )
        x = np.array(blk(t, "ATOM_X_OPT:ANGSTROMS")).reshape(-1, 3)
        x = x + np.array([[rng.gauss(0, 0.02) for _ in range(3)] for _ in x])
        for step, kind, job, eps in (
            ("step5", "cosmo", "1SCF", eps5),
            ("step6", "cosmograd", "1SCF GRAD", eps6),
        ):
            grad = kind == "cosmograd"
            case = f"{kind.replace('cosmograd', 'cosmo_grad')}_{name}"
            kw = (
                f"PM7 CHARGE=1 UHF TRIPLET {job} EPS={eps} AUX(PRECISION=9) NOINTER XYZ"
            )
            keep = f"/tmp/{case}.aux"
            try:
                r0 = run(kw, el, x, grad, keep)
                r1 = run(kw, el, x, grad)
                spread = {}
                for s in (1, 2):
                    R = rot(s)
                    rr = run(kw, el, x @ R.T + np.array([0.7, -1.3, 0.4]) * s, grad)
                    if grad:
                        rr["gradients"] = (
                            (np.array(rr["gradients"]).reshape(-1, 3) @ R)
                            .ravel()
                            .tolist()
                        )
                    for k, lim in HALF.items():
                        if k in r0:
                            dv = float(
                                np.max(
                                    np.abs(
                                        np.array(r0[k], float) - np.array(rr[k], float)
                                    )
                                )
                            )
                            spread[k] = max(spread.get(k, 0.0), dv)
            except Exception as e:  # noqa: BLE001
                print("DROPPED", case, e, flush=True)
                continue
            if r0 != r1:
                print("DROPPED", case, "not reproducible", flush=True)
                continue
            d = f"{OUT}/{step}/{case}"
            os.makedirs(d, exist_ok=True)
            open(f"{d}/{case}.mop", "w").write(f"{kw}\n{case}\n\n{body(el, x)}")
            json.dump(
                {"kind": kind, "elements": el, "keywords": kw, **r0},
                open(f"{d}/{case}.json", "w"),
                indent=1,
            )
            shutil.copy(keep, f"{d}/{case}.aux")
            print(
                "kept",
                step,
                case,
                "heat %.4f area %.3f" % (r0["heat_of_formation"], r0["area"]),
                spread,
                flush=True,
            )


if __name__ == "__main__":
    main()
