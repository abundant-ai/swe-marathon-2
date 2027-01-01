"""Area 5 (v44): COSMO single points of proteins. Run inside the mopac-linref image:

  docker run --rm --cpus 8 -v <task>/tests/private/step3/hidden:/src:ro -v <task>/scripts:/scripts:ro -v <out>:/out \\
      -v <scratch>:/work mopac-linref python3 -u /scripts/make_protein_cosmo.py [case:eps ...]

Inputs: the Cartesian protein inputs of area 3 (same geometries, same charges) with `EPS=eps` added.
Reference: the original's MOZYME PM7 1SCF with COSMO on that input (`PM7 1SCF MOZYME CHARGE=q EPS=eps`), as for the
other protein references; heat of formation, atom charges, COSMO area and volume from its AUX file (read as a stream: for
the 11,613-atom trimer the file holds all localized orbitals, about 15 GB; it is deleted).
Checks: no error or fallback converger. Up to 8,000 atoms, a rotated and translated copy agrees within half the limits
(heat 0.25 kcal/mol, charges 0.01). Above 8,000 atoms the original couples distant atoms and surface segments through a
truncated multipole expansion on a box tree laid on the input coordinates; the result then depends on the orientation of
the input by several kcal/mol, which is part of the reference (no rotated-copy check).
Output: /out/hidden/<case>_eps/<case>_eps.{mop,json} (kind "cosmoscale").
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

import numpy as np

OUT = "/out"
MOPAC = "/build/mopac"
BAD = ("CONVERGERS ARE NOW FORCED ON", "UNABLE", "FAILED", "NOT ACHIEVED", "ERROR")
DEFAULT = [
    "bR_1at9:78.4",
    "bR_1c3w:20.7",
    "bR_1brx:4.81",
    "bR_1brr_noret:78.4",
    "bR_1brr_noret_s02:33.0",
]
WANT = ("ATOM_EL", "ATOM_X:ANGSTROMS", "ATOM_CHARGES")
SCALAR = (
    "HEAT_OF_FORMATION:KCAL/MOL",
    "AREA:SQUARE ANGSTROMS",
    "VOLUME:CUBIC ANGSTROMS",
)


def stream_aux(path):
    data, key, sc = {}, None, {}
    with open(path) as f:
        for line in f:
            m = re.match(r"\s*([A-Z_]+(?::[A-Z/() ]+)?)(?:\[\d+\])?=\s*(.*)$", line)
            if m:
                name = m.group(1).strip()
                if name in SCALAR and name not in sc:
                    sc[name] = float(m.group(2).replace("D", "E"))
                key = name if name in WANT else None
                if key:
                    data[key] = m.group(2).split()
                elif len(sc) == len(SCALAR) and all(k in data for k in WANT):
                    break
                continue
            if key:
                data[key] += line.split()
    q = np.array([float(v.replace("D", "E")) for v in data["ATOM_CHARGES"]])
    return [sc[k] for k in SCALAR], q


def read_mop(path):
    lines = open(path).read().splitlines()
    charge = int(re.search(r"CHARGE=([+-]?\d+)", lines[0]).group(1))
    rows = [ln.split() for ln in lines[3:] if ln.strip()]
    el = [r[0] for r in rows]
    x = np.array([[float(r[1]), float(r[3]), float(r[5])] for r in rows])
    return el, x, charge


def run(el, x, charge, eps):
    d = tempfile.mkdtemp(dir="/work")
    try:
        body = "".join(
            f" {e} {v[0]:.6f} 1 {v[1]:.6f} 1 {v[2]:.6f} 1\n" for e, v in zip(el, x)
        )
        open(f"{d}/m.mop", "w").write(
            f"PM7 1SCF MOZYME CHARGE={charge} EPS={eps} AUX(PRECISION=9) NOINTER XYZ\nm\n\n{body}"
        )
        subprocess.run(
            [MOPAC, "m.mop"],
            cwd=d,
            capture_output=True,
            env={"PATH": "/usr/bin:/bin"},
            timeout=7200,
        )
        o = open(f"{d}/m.out").read() if os.path.exists(f"{d}/m.out") else ""
        bad = [b for b in BAD if b in o]
        if bad or not os.path.exists(f"{d}/m.aux"):
            raise RuntimeError(",".join(bad) or "no aux")
        return stream_aux(f"{d}/m.aux")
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


def main():
    for spec in sys.argv[1:] or DEFAULT:
        mol, eps = spec.split(":")
        el, x, charge = read_mop(f"/src/{mol}/{mol}.mop")
        name = f"{mol}_eps"
        try:
            (heat, area, vol), q = run(el, x, charge, eps)
            note = "no rotated-copy check (multipole coupling)"
            if len(el) <= 8000:
                (heat_r, _, _), q_r = run(
                    el, x @ rot(5).T + np.array([0.4, -0.3, 0.2]), charge, eps
                )
                dh, dq = abs(heat - heat_r), float(np.max(np.abs(q - q_r)))
                if dh > 0.25 or dq > 0.01:
                    print(
                        name,
                        "DROPPED rotated copy: heat %.4f charges %.4f" % (dh, dq),
                        flush=True,
                    )
                    continue
                note = "rotated copy heat %.4f charges %.4f" % (dh, dq)
        except Exception as e:  # noqa: BLE001
            print(name, "DROPPED", e, flush=True)
            continue
        d = f"{OUT}/hidden/{name}"
        os.makedirs(d, exist_ok=True)
        kw = f"PM7 1SCF CHARGE={charge} EPS={eps} AUX(PRECISION=9) NOINTER XYZ"
        body = "\n".join(
            f" {e} {v[0]:.6f} 1 {v[1]:.6f} 1 {v[2]:.6f} 1" for e, v in zip(el, x)
        )
        open(f"{d}/{name}.mop", "w").write(f"{kw}\n{name}\n\n{body}\n")
        rec = dict(
            kind="cosmoscale",
            elements=list(el),
            keywords=kw,
            heat_of_formation=heat,
            atom_charges=list(map(float, q)),
            area=area,
            volume=vol,
        )
        json.dump(rec, open(f"{d}/{name}.json", "w"))
        print(
            name,
            "kept",
            len(el),
            "atoms, heat %.6f area %.4f volume %.4f;" % (heat, area, vol),
            note,
            flush=True,
        )


if __name__ == "__main__":
    main()
