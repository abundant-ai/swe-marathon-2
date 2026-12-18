#!/usr/bin/env python3
"""Area 4 probe candidates (v25). Run in the mopac-linref image:

  python3 make_zmat_probe.py /build/mopac /src/step1 /out

Two families of Z-matrix jobs, both inside the brief's Z-matrix scope:
  * linear groups: hand-written Z-matrices of molecules with a linear chain (nitriles, alkynes) and no dummy atoms, so that
    some atom's three reference atoms are collinear; its dihedral is then not defined by the geometry and the original
    reports the value of its own Z-matrix (single points `1SCF` and optimizations `PRECISE EF GNORM=0.01`);
  * soft rotors: area-1 molecules with a methyl group, Z-matrix from zmat.py, every methyl hydrogen turned by 12 degrees
    about its bond, optimized with `PRECISE EF GNORM=0.01` (the original stops where its EF test is met).
A candidate is kept when the original finishes without an error or fallback convergers and a second run of the same input
gives identical numbers. With PROBE_NVAR=1 (v40): optimizations in which only one or two coordinates are marked for
optimization (nvar 1 or 2; the original then optimizes with its line-search driver even when EF is given); the other
families are skipped. Output: /out/hidden/<case>/<case>.{mop,json} (kind fmt, variant zmat).
"""

import json
import os
import re
import shutil
import subprocess
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import zmat  # noqa: E402

BIN, REF, OUT = sys.argv[1:4]
BAD = ("CONVERGERS ARE NOW FORCED ON", "UNABLE", "FAILED", "NOT ACHIEVED", "ERROR")
SP = "PM7 1SCF AUX(PRECISION=9) NOINTER"
OPT = "PM7 PRECISE EF GNORM=0.01 AUX(PRECISION=9) NOINTER T=1200"

# element, r, angle, dihedral, na, nb, nc (1-based; 0 = none); every flag 1
LINEAR = {
    "acetonitrile": [
        ("N", 0, 0, 0, 0, 0, 0),
        ("C", 1.16, 0, 0, 1, 0, 0),
        ("C", 1.44, 180.0, 0, 2, 1, 0),
        ("H", 1.10, 110.2, 60.0, 3, 2, 1),
        ("H", 1.10, 110.2, 120.0, 3, 2, 4),
        ("H", 1.10, 110.2, -120.0, 3, 2, 4),
    ],
    "propyne": [
        ("H", 0, 0, 0, 0, 0, 0),
        ("C", 1.06, 0, 0, 1, 0, 0),
        ("C", 1.20, 180.0, 0, 2, 1, 0),
        ("C", 1.46, 180.0, 0, 3, 2, 1),
        ("H", 1.10, 110.5, 45.0, 4, 3, 2),
        ("H", 1.10, 110.5, 120.0, 4, 3, 5),
        ("H", 1.10, 110.5, -120.0, 4, 3, 5),
    ],
    "butyne": [
        ("C", 0, 0, 0, 0, 0, 0),
        ("C", 1.20, 0, 0, 1, 0, 0),
        ("C", 1.46, 180.0, 0, 1, 2, 0),
        ("C", 1.46, 180.0, 0, 2, 1, 3),
        ("H", 1.10, 110.5, 30.0, 3, 1, 2),
        ("H", 1.10, 110.5, 120.0, 3, 1, 5),
        ("H", 1.10, 110.5, -120.0, 3, 1, 5),
        ("H", 1.10, 110.5, 75.0, 4, 2, 1),
        ("H", 1.10, 110.5, 120.0, 4, 2, 8),
        ("H", 1.10, 110.5, -120.0, 4, 2, 8),
    ],
    "chloroacetonitrile": [
        ("N", 0, 0, 0, 0, 0, 0),
        ("C", 1.16, 0, 0, 1, 0, 0),
        ("C", 1.46, 179.0, 0, 2, 1, 0),
        ("Cl", 1.78, 110.0, 100.0, 3, 2, 1),
        ("H", 1.10, 109.0, 120.0, 3, 2, 4),
        ("H", 1.10, 109.0, -120.0, 3, 2, 4),
    ],
    "propiolic_aldehyde": [
        ("H", 0, 0, 0, 0, 0, 0),
        ("C", 1.06, 0, 0, 1, 0, 0),
        ("C", 1.20, 180.0, 0, 2, 1, 0),
        ("C", 1.44, 180.0, 0, 3, 2, 1),
        ("O", 1.22, 124.0, 30.0, 4, 3, 2),
        ("H", 1.11, 115.0, 180.0, 4, 3, 5),
    ],
    "cyanamide_methyl": [
        ("N", 0, 0, 0, 0, 0, 0),
        ("C", 1.16, 0, 0, 1, 0, 0),
        ("N", 1.34, 180.0, 0, 2, 1, 0),
        ("C", 1.46, 118.0, 150.0, 3, 2, 1),
        ("H", 1.01, 115.0, 180.0, 3, 2, 4),
        ("H", 1.10, 110.0, 60.0, 4, 3, 2),
        ("H", 1.10, 110.0, 120.0, 4, 3, 6),
        ("H", 1.10, 110.0, -120.0, 4, 3, 6),
    ],
}
# second pass (PROBE_A0=1, v26 audit): a row whose angle is exactly 0 (the atom continues the line of its first two
# references) or a nonzero dihedral on an atom that lies on the line of its first two references; either way the dihedral
# is not fixed by the geometry and the original reports its own value
LINEAR_A0 = {
    "acetonitrile_a0": [
        ("N", 0, 0, 0, 0, 0, 0),
        ("C", 1.16, 0, 0, 1, 0, 0),
        ("C", 2.60, 0.0, 0, 1, 2, 0),
        ("H", 1.10, 110.2, 60.0, 3, 2, 1),
        ("H", 1.10, 110.2, 120.0, 3, 2, 4),
        ("H", 1.10, 110.2, -120.0, 3, 2, 4),
    ],
    "propyne_d37": [
        ("H", 0, 0, 0, 0, 0, 0),
        ("C", 1.06, 0, 0, 1, 0, 0),
        ("C", 1.20, 180.0, 0, 2, 1, 0),
        ("C", 1.46, 180.0, 37.0, 3, 2, 1),
        ("H", 1.10, 110.5, 45.0, 4, 3, 2),
        ("H", 1.10, 110.5, 120.0, 4, 3, 5),
        ("H", 1.10, 110.5, -120.0, 4, 3, 5),
    ],
    "chloroacetylene_a0": [
        ("Cl", 0, 0, 0, 0, 0, 0),
        ("C", 1.64, 0, 0, 1, 0, 0),
        ("C", 2.84, 0.0, 0, 1, 2, 0),
        ("H", 3.90, 0.0, 25.0, 1, 2, 3),
    ],
    "methyl_isocyanide_a0": [
        ("C", 0, 0, 0, 0, 0, 0),
        ("N", 1.17, 0, 0, 1, 0, 0),
        ("C", 2.59, 0.0, 0, 1, 2, 0),
        ("H", 1.09, 109.5, 15.0, 3, 2, 1),
        ("H", 1.09, 109.5, 120.0, 3, 2, 4),
        ("H", 1.09, 109.5, -120.0, 3, 2, 4),
    ],
}

# example pass (PROBE_EX=1, version 35): a linear-group molecule for the examples of the area, not in the hidden set
EXAMPLE = {
    "fluoroacetonitrile": [
        ("N", 0, 0, 0, 0, 0, 0),
        ("C", 1.16, 0, 0, 1, 0, 0),
        ("C", 1.45, 180.0, 0, 2, 1, 0),
        ("F", 1.38, 110.0, 70.0, 3, 2, 1),
        ("H", 1.10, 109.5, 120.0, 3, 2, 4),
        ("H", 1.10, 109.5, -120.0, 3, 2, 4),
    ],
}

# third pass (PROBE_ODD=1, v29): Z-matrices that are legal but not in the usual form: a bond angle above 180 degrees or below
# zero (the atom is placed as with the angle of the other sign or 360 minus it and the dihedral turned by 180 degrees), and
# atoms 2 and 3 written without reference atoms (the original supplies its default connectivity)
ODD = {
    "methanol_wide": [
        ("C", 0, 0, 0, 0, 0, 0),
        ("O", 1.43, 0, 0, 1, 0, 0),
        ("H", 0.96, 108.0, 0, 2, 1, 0),
        ("H", 1.10, 250.5, -120.0, 1, 2, 3),
        ("H", 1.10, 109.5, 180.0, 1, 2, 3),
        ("H", 1.10, 109.5, -60.0, 1, 2, 3),
    ],
    "methanol_neg": [
        ("C", 0, 0, 0, 0, 0, 0),
        ("O", 1.43, 0, 0, 1, 0, 0),
        ("H", 0.96, 108.0, 0, 2, 1, 0),
        ("H", 1.10, -109.5, -120.0, 1, 2, 3),
        ("H", 1.10, 109.5, 180.0, 1, 2, 3),
        ("H", 1.10, 109.5, -60.0, 1, 2, 3),
    ],
    "ethanol_wide": [
        ("C", 0, 0, 0, 0, 0, 0),
        ("C", 1.52, 0, 0, 1, 0, 0),
        ("O", 1.43, 109.5, 0, 2, 1, 0),
        ("H", 0.96, 108.5, 180.0, 3, 2, 1),
        ("H", 1.10, 250.5, -120.0, 1, 2, 3),
        ("H", 1.10, 110.5, 180.0, 1, 2, 3),
        ("H", 1.10, 110.5, -60.0, 1, 2, 3),
        ("H", 1.10, 109.5, 120.0, 2, 1, 3),
        ("H", 1.10, -109.5, 60.0, 2, 1, 3),
    ],
    "acetaldehyde_wide3": [
        ("C", 0, 0, 0, 0, 0, 0),
        ("C", 1.50, 0, 0, 1, 0, 0),
        ("O", 1.21, 236.0, 0, 2, 1, 0),
        ("H", 1.11, 115.0, 180.0, 2, 1, 3),
        ("H", 1.09, 110.0, 0.0, 1, 2, 3),
        ("H", 1.09, 110.0, 120.0, 1, 2, 3),
        ("H", 1.09, 110.0, -120.0, 1, 2, 3),
    ],
    "fluoroethane_neg3": [
        ("C", 0, 0, 0, 0, 0, 0),
        ("C", 1.52, 0, 0, 1, 0, 0),
        ("F", 1.38, -109.5, 0, 2, 1, 0),
        ("H", 1.09, 110.0, 120.0, 2, 1, 3),
        ("H", 1.09, 110.0, -120.0, 2, 1, 3),
        ("H", 1.09, 110.0, 180.0, 1, 2, 3),
        ("H", 1.09, 250.0, -120.0, 1, 2, 3),
        ("H", 1.09, 110.0, -60.0, 1, 2, 3),
    ],
    "formic_acid_neg3": [
        ("C", 0, 0, 0, 0, 0, 0),
        ("O", 1.20, 0, 0, 1, 0, 0),
        ("O", 1.34, -124.0, 0, 1, 2, 0),
        ("H", 0.97, 106.0, 0.0, 3, 1, 2),
        ("H", 1.10, 125.0, 180.0, 1, 2, 3),
    ],
    "propene_wide": [
        ("C", 0, 0, 0, 0, 0, 0),
        ("C", 1.34, 0, 0, 1, 0, 0),
        ("C", 1.50, 235.5, 0, 2, 1, 0),
        ("H", 1.09, 121.0, 0.0, 1, 2, 3),
        ("H", 1.09, 121.0, 180.0, 1, 2, 3),
        ("H", 1.09, 118.0, 180.0, 2, 1, 3),
        ("H", 1.10, -110.5, 120.0, 3, 2, 1),
        ("H", 1.10, 110.5, 120.0, 3, 2, 7),
        ("H", 1.10, 110.5, -120.0, 3, 2, 7),
    ],
    "dimethyl_ether_turns": [
        ("C", 0, 0, 0, 0, 0, 0),
        ("O", 1.42, 0, 0, 1, 0, 0),
        ("C", 1.42, -111.7, 0, 2, 1, 0),
        ("H", 1.10, 109.5, 180.0, 1, 2, 3),
        ("H", 1.10, 469.5, 60.0, 1, 2, 3),
        ("H", 1.10, 109.5, -60.0, 1, 2, 3),
        ("H", 1.10, 109.5, 180.0, 3, 2, 1),
        ("H", 1.10, -250.5, 60.0, 3, 2, 1),
        ("H", 1.10, 109.5, -60.0, 3, 2, 1),
    ],
}
# nvar 1 or 2 (PROBE_NVAR): rows as above; FLAGGED lists (row, coordinate) pairs that get flag 1, coordinate 0 = distance,
# 1 = angle, 2 = dihedral; every other flag is 0. Start values are off the minimum along a stiff coordinate.
NVAR = {
    "formaldehyde_co": ([("O", 0, 0, 0, 0, 0, 0), ("C", 1.26, 0, 0, 1, 0, 0), ("H", 1.10, 122.0, 0, 2, 1, 0),
                         ("H", 1.10, 122.0, 180.0, 2, 1, 3)], [(1, 0)]),
    "hydrogen_cyanide_ch": ([("N", 0, 0, 0, 0, 0, 0), ("C", 1.16, 0, 0, 1, 0, 0), ("H", 1.12, 180.0, 0, 2, 1, 0)],
                            [(2, 0)]),
    "water_angle": ([("O", 0, 0, 0, 0, 0, 0), ("H", 0.96, 0, 0, 1, 0, 0), ("H", 0.96, 99.0, 0, 1, 2, 0)], [(2, 1)]),
    "ethane_cc": ([("C", 0, 0, 0, 0, 0, 0), ("C", 1.58, 0, 0, 1, 0, 0), ("H", 1.10, 110.5, 0, 1, 2, 0),
                   ("H", 1.10, 110.5, 120.0, 1, 2, 3), ("H", 1.10, 110.5, -120.0, 1, 2, 3),
                   ("H", 1.10, 110.5, 60.0, 2, 1, 3), ("H", 1.10, 110.5, 180.0, 2, 1, 3),
                   ("H", 1.10, 110.5, -60.0, 2, 1, 3)], [(1, 0)]),
    "acetonitrile_cn": ([("N", 0, 0, 0, 0, 0, 0), ("C", 1.19, 0, 0, 1, 0, 0), ("C", 1.44, 180.0, 0, 2, 1, 0),
                         ("H", 1.10, 110.2, 60.0, 3, 2, 1), ("H", 1.10, 110.2, 120.0, 3, 2, 4),
                         ("H", 1.10, 110.2, -120.0, 3, 2, 4)], [(1, 0)]),
    "methanol_coh": ([("C", 0, 0, 0, 0, 0, 0), ("O", 1.42, 0, 0, 1, 0, 0), ("H", 0.96, 103.0, 0, 2, 1, 0),
                      ("H", 1.10, 109.5, 180.0, 1, 2, 3), ("H", 1.10, 109.5, 60.0, 1, 2, 3),
                      ("H", 1.10, 109.5, -60.0, 1, 2, 3)], [(2, 1)]),
    "chloromethane_ccl": ([("Cl", 0, 0, 0, 0, 0, 0), ("C", 1.83, 0, 0, 1, 0, 0), ("H", 1.10, 108.0, 0, 2, 1, 0),
                           ("H", 1.10, 108.0, 120.0, 2, 1, 3), ("H", 1.10, 108.0, -120.0, 2, 1, 3)], [(1, 0)]),
    "formamide_cn_co": ([("O", 0, 0, 0, 0, 0, 0), ("C", 1.22, 0, 0, 1, 0, 0), ("N", 1.40, 124.0, 0, 2, 1, 0),
                         ("H", 1.10, 120.0, 180.0, 2, 1, 3), ("H", 1.00, 120.0, 0.0, 3, 2, 1),
                         ("H", 1.00, 120.0, 180.0, 3, 2, 1)], [(1, 0), (2, 0)]),
    "acetaldehyde_cc_angle": ([("O", 0, 0, 0, 0, 0, 0), ("C", 1.22, 0, 0, 1, 0, 0), ("C", 1.50, 128.0, 0, 2, 1, 0),
                               ("H", 1.11, 120.0, 180.0, 2, 1, 3), ("H", 1.10, 110.0, 0.0, 3, 2, 1),
                               ("H", 1.10, 110.0, 120.0, 3, 2, 1), ("H", 1.10, 110.0, -120.0, 3, 2, 1)], [(2, 1)]),
}

ROTORS = [
    "toluene",
    "chloroethane",
    "dimethyl_sulfide",
    "methanethiol",
    "dmso",
    "trimethylphosphine",
    "bromomethane",
    "dimethyl_disulfide",
    "alanine",
]


def vec(t, key):
    m = re.search(re.escape(key) + r"\[\d+\]=\s*\n(.*?)\n [A-Z]", t, re.S)
    return [float(v.replace("D", "E")) for v in m.group(1).split()]


def parse_arc(path):
    L = open(path).read().split("\n")
    i = max(k for k, line in enumerate(L) if "FINAL GEOMETRY OBTAINED" in line)
    rows = []
    for line in L[i + 4 :]:
        p = line.split()
        if len(p) < 9 or not re.match(r"^[A-Za-z]{1,2}$", p[0]):
            break
        rows.append([float(p[1]), float(p[3]), float(p[5])])
    return rows


def lines_of(rows):
    out = []
    for k, (e, r, a, d, na, nb, nc) in enumerate(rows):
        fr, fa, fd = int(k >= 1), int(k >= 2), int(k >= 3)
        out.append(f" {e}  {r:.8f} {fr}  {a:.8f} {fa}  {d:.8f} {fd}  {na} {nb} {nc}")
    return out


def run(key, kw, els, body, is_opt, tag):
    w = f"{OUT}/_work/{key}_{tag}"
    os.makedirs(w, exist_ok=True)
    open(f"{w}/{key}.mop", "w").write(f"{kw}\n{key}\n\n" + "\n".join(body) + "\n")
    subprocess.run([BIN, f"{key}.mop"], cwd=w, env={"PATH": "/usr/bin:/bin"}, capture_output=True)
    out = open(f"{w}/{key}.out").read() if os.path.exists(f"{w}/{key}.out") else ""
    bad = [b for b in BAD if b in out]
    if bad or not os.path.exists(f"{w}/{key}.aux"):
        return None, bad or ["no aux"], w
    a = open(f"{w}/{key}.aux").read()
    g = lambda tag: float(re.search(tag + r"=\s*(\S+)", a).group(1).replace("D", "E"))  # noqa: E731
    ref = dict(
        kind="fmt",
        variant="zmat",
        elements=els,
        keywords=kw,
        heat_of_formation=g("HEAT_OF_FORMATION:KCAL/MOL"),
        atom_charges=vec(a, "ATOM_CHARGES"),
        ionization_potential=g("IONIZATION_POTENTIAL:EV"),
        dipole=g("DIPOLE:DEBYE"),
        internal_coordinates=parse_arc(f"{w}/{key}.arc"),
    )
    if is_opt:
        ref["optimized_geometry"] = vec(a, "ATOM_X_OPT:ANGSTROMS")
    return ref, [], w


def keep(key, kw, els, body, is_opt):
    r0, bad, w = run(key, kw, els, body, is_opt, "a")
    if r0 is None:
        print("skip", key, bad, flush=True)
        return
    r1, bad, _ = run(key, kw, els, body, is_opt, "b")
    if r1 != r0:
        print("skip", key, "not reproducible", flush=True)
        return
    d = f"{OUT}/hidden/{key}"
    os.makedirs(d, exist_ok=True)
    json.dump(r0, open(f"{d}/{key}.json", "w"))
    shutil.copy(f"{w}/{key}.mop", d)
    print("kept", key, r0["heat_of_formation"], flush=True)


def lines_flagged(rows, flagged):
    out = []
    for k, (e, r, a, d, na, nb, nc) in enumerate(rows):
        f = [int((k, j) in flagged) for j in range(3)]
        out.append(f" {e}  {r:.8f} {f[0]}  {a:.8f} {f[1]}  {d:.8f} {f[2]}  {na} {nb} {nc}")
    return out


if os.environ.get("PROBE_NVAR"):
    for name, (rows, flagged) in NVAR.items():
        keep(f"zmat_nvar{len(flagged)}_{name}_opt", OPT, [r[0] for r in rows], lines_flagged(rows, set(flagged)), True)
    sys.exit(0)

if os.environ.get("PROBE_A0"):
    LINEAR, ROTORS = LINEAR_A0, []
if os.environ.get("PROBE_ODD"):
    LINEAR, ROTORS = ODD, []
if os.environ.get("PROBE_EX"):
    LINEAR, ROTORS = EXAMPLE, []

for name, rows in LINEAR.items():
    els = [r[0] for r in rows]
    pre = "zmat_odd_" if os.environ.get("PROBE_ODD") else "zmat_linear_"
    keep(f"{pre}{name}", SP, els, lines_of(rows), False)
    keep(f"{pre}{name}_opt", OPT, els, lines_of(rows), True)

for name in ROTORS:
    mp = f"{REF}/hidden/{name}/{name}.mop"
    L = open(mp).read().split("\n")
    head = [t for t in L[0].split() if t.startswith("CHARGE=") or t in ("UHF", "DOUBLET", "TRIPLET")]
    at = [line.split() for line in L[3:] if line.strip()]
    els = [a[0] for a in at]
    x = np.array([[float(a[1]), float(a[3]), float(a[5])] for a in at])
    refs = zmat.build_refs(x)
    if refs is None:
        print("skip (collinear)", name, flush=True)
        continue
    zr = zmat.to_zmat(x, refs)
    # methyl carbons: C with three H within 1.2 A
    methyl = {
        i
        for i, e in enumerate(els)
        if e == "C" and sum(els[j] == "H" and np.linalg.norm(x[i] - x[j]) < 1.2 for j in range(len(els))) == 3
    }
    turned = 0
    rows = []
    for k, (a, b, c, r, ang, dih) in enumerate(zr):
        if els[k] == "H" and a in methyl and b is not None and els[b] != "H" and dih is not None:
            dih = (dih + 12.0 + 180.0) % 360.0 - 180.0
            turned += 1
        rows.append((a, b, c, r, ang, dih))
    if not turned:
        print("skip (no methyl row)", name, flush=True)
        continue
    kw = " ".join(["PM7"] + head + OPT.split()[1:])
    keep(f"zmat_rotor_{name}_opt", kw, els, zmat.write_zmat(els, rows), True)
