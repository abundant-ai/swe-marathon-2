"""Build area-1 references for Cartesian inputs whose numbers are written with Fortran exponents (D or d, as the original's
READA reads them). Run inside the mopac-linref image:

  docker run --rm -v <task>/scripts:/scripts:ro -v <task>/tests/private:/refs:ro -v <out>:/out mopac-linref \
      python3 /scripts/make_dexp.py /out

For each source case (an existing hidden area-1 case) the coordinates are rewritten with exponents in several spellings
(1.2345678D+00, 12.345678d-1, -3.729880D-02, ...) and the original is run on the source input and on the rewritten input.
The reference of the new case is read from the original's AUX file of the rewritten input. The run on the source input
must reproduce the stored reference of the source case exactly (the parser is the one that made it), and the two runs must
agree within half of every limit of the area; otherwise the case is dropped.
Output: /out/hidden/<case>/<case>.{mop,json,aux}.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

OUT = sys.argv[1] if len(sys.argv) > 1 else "/out"
REFS = "/refs/step1/hidden"
MOPAC = "/build/mopac"
SOURCES = {"phenol": "phenol_dexp", "urea_opt": "urea_dexp_opt"}
HALF = {
    "sp": {
        "heat_of_formation": 5e-5,
        "gradients": 5e-4,
        "atom_charges": 5e-6,
        "ionization_potential": 5e-5,
        "dipole": 5e-5,
    },
    "opt": {
        "heat_of_formation": 2.5e-3,
        "atom_charges": 5e-4,
        "ionization_potential": 5e-4,
        "dipole": 5e-4,
    },
}


def fl(block):
    return [float(x.replace("D", "E")) for x in block.split()]


def blk(t, tag):
    m = re.search(
        tag + r"(?:\[\d+\])?=\s*\n(.*?)(?=\n [A-Z_.:/()\-]+[\[=]|\Z)", t, re.S
    )
    return fl(m.group(1)) if m else None


def scal(t, tag):
    m = re.search(tag + r"=\s*(\S+)", t)
    return float(m.group(1).replace("D", "E")) if m else None


def spell(v, k):
    """the number v (as written in the source, a fixed-point string) with a Fortran exponent; k picks the spelling."""
    x = float(v)
    if x == 0.0:
        return "0.0D+00"
    mant, exp = f"{x:.8E}".split("E")
    e = int(exp)
    if k % 3 == 0:
        return f"{mant}D{e:+03d}"
    if k % 3 == 1:
        m2 = f"{x * 10.0 ** (1 - e):.8f}"
        return f"{m2}d{e - 1:+d}"
    return f"{mant}d{e}"


def run(text):
    d = tempfile.mkdtemp()
    try:
        open(f"{d}/j.mop", "w").write(text)
        subprocess.run(
            ["env", "-i", "PATH=/usr/bin:/bin", MOPAC, "j.mop"],
            cwd=d,
            capture_output=True,
            timeout=600,
            check=False,
        )
        out = open(f"{d}/j.out").read() if os.path.exists(f"{d}/j.out") else ""
        t = open(f"{d}/j.aux").read() if os.path.exists(f"{d}/j.aux") else ""
        r = {
            "heat_of_formation": scal(t, "HEAT_OF_FORMATION:KCAL/MOL"),
            "ionization_potential": scal(t, "IONIZATION_POTENTIAL:EV"),
            "dipole": scal(t, "DIPOLE:DEBYE"),
            "atom_charges": blk(t, "ATOM_CHARGES"),
            "gradients": blk(t, "GRADIENTS:KCAL/MOL/ANGSTROM"),
            "optimized_geometry": blk(t, "ATOM_X_OPT:ANGSTROMS"),
        }
        r["flags"] = [
            w
            for w in ("CONVERGERS ARE NOW FORCED ON", "UNABLE", "FAILED", "ERROR")
            if w in out
        ]
        return r, t
    finally:
        shutil.rmtree(d, ignore_errors=True)


def main():
    for src, case in SOURCES.items():
        ref = json.load(open(f"{REFS}/{src}/{src}.json"))
        lines = open(f"{REFS}/{src}/{src}.mop").read().splitlines()
        body, k = [], 0
        for ln in lines[3:]:
            t = ln.split()
            if not t:
                continue
            for i in (1, 3, 5):
                t[i] = spell(t[i], k)
                k += 1
            body.append(
                " " + " ".join(f"{w:>16s}" if j else f"{w:2s}" for j, w in enumerate(t))
            )
        text = "\n".join([lines[0], case, ""] + body) + "\n"
        a, _ = run("\n".join(lines) + "\n")
        b, aux = run(text)
        fields = [f for f in ref if f not in ("kind", "elements", "keywords")]
        same = all(a[f] == ref[f] for f in fields)
        half = HALF[ref["kind"]]
        spread = {
            f: max(
                abs(x - y)
                for x, y in zip(
                    *(([a[f]], [b[f]]) if not isinstance(a[f], list) else (a[f], b[f]))
                )
            )
            for f in half
        }
        if ref["kind"] == "opt":
            # every interatomic distance within half of the 3e-3 A limit
            xa, xb = a["optimized_geometry"], b["optimized_geometry"]
            n = len(xa) // 3

            def r(x, i, j):
                return sum((x[3 * i + c] - x[3 * j + c]) ** 2 for c in range(3)) ** 0.5

            spread["distances"] = max(
                abs(r(xa, i, j) - r(xb, i, j)) for i in range(n) for j in range(i)
            )
            half = {**half, "distances": 1.5e-3}
        ok = same and not b["flags"] and all(spread[f] <= half[f] for f in half)
        print(
            case,
            "source reproduced" if same else "SOURCE NOT REPRODUCED",
            "spread",
            spread,
            "flags",
            b["flags"],
        )
        if not ok:
            print(case, "DROPPED")
            continue
        rec = {
            "kind": ref["kind"],
            "elements": ref["elements"],
            "keywords": ref["keywords"],
        }
        rec.update({f: b[f] for f in fields})
        d = f"{OUT}/hidden/{case}"
        os.makedirs(d, exist_ok=True)
        open(f"{d}/{case}.mop", "w").write(text)
        json.dump(rec, open(f"{d}/{case}.json", "w"), indent=1)
        open(f"{d}/{case}.aux", "w").write(aux)
        print(case, "kept")


if __name__ == "__main__":
    main()
