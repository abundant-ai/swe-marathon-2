#!/usr/bin/env python3
"""Area 4: Z-matrix optimizations with a fixed bond angle (v14 audit: the fixed-flag cases fixed only bonds and
dihedrals). Same construction as the `fixed` variant of make_pilot7.py (step-1 optimization molecules, Z-matrix from
zmat.py, PRECISE EF GNORM=0.001), with the flag of one bond angle and of one bond set to 0.
usage (mopac-linref image): python3 make_fixed_angle.py /build/mopac /src/step1 /out NAME...
With VARIANT=plain in the environment: plain Z-matrix jobs (all flags 1; 1SCF for a single point, PRECISE EF GNORM=0.01
for an optimization), named zmat_<name> (v15 audit: no scored Z-matrix job was a UHF triplet).
With VARIANT=allfixed: an optimization (PRECISE EF GNORM=0.001) with every flag 0, named allfixed_<name>; the original
then runs a single SCF on the fixed geometry (v17 audit).
"""

import json, os, re, shutil, subprocess, sys
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import zmat

BIN, REF, OUT = sys.argv[1:4]
NAMES = sys.argv[4:]
rng = np.random.default_rng(41)
BAD = ("CONVERGERS ARE NOW FORCED ON", "UNABLE", "FAILED", "NOT ACHIEVED", "ERROR")


def vec(t, key):
    m = re.search(re.escape(key) + r"\[\d+\]=\s*\n(.*?)\n [A-Z]", t, re.S)
    return [float(v.replace("D", "E")) for v in m.group(1).split()]


def parse_arc(path):
    L = open(path).read().split("\n")
    i = max(k for k, l in enumerate(L) if "FINAL GEOMETRY OBTAINED" in l)
    rows = []
    for l in L[i + 4 :]:
        p = l.split()
        if len(p) < 9 or not re.match(r"^[A-Za-z]{1,2}$", p[0]):
            break
        rows.append([float(p[1]), float(p[3]), float(p[5])])
    return rows


for name in NAMES:
    mp = [
        f"{REF}/{g}/{name}/{name}.mop"
        for g in ("hidden", "visible")
        if os.path.exists(f"{REF}/{g}/{name}/{name}.mop")
    ][0]
    L = open(mp).read().split("\n")
    at = [l.split() for l in L[3:] if l.strip()]
    els = [a[0] for a in at]
    x = np.array([[float(a[1]), float(a[3]), float(a[5])] for a in at])
    base = [
        t
        for t in L[0].split()
        if t not in ("XYZ", "GRAD", "1SCF", "NOINTER", "PRECISE", "EF")
        and not t.startswith(("AUX", "GNORM", "T="))
    ]
    plain = os.environ.get("VARIANT") == "plain"
    allfixed = os.environ.get("VARIANT") == "allfixed"
    is_opt = "EF" in L[0].split()
    if plain:
        job = ["PRECISE", "EF", "GNORM=0.01"] if is_opt else ["1SCF"]
        tail = ["T=1200"] if is_opt else []
    else:
        is_opt, job, tail = True, ["PRECISE", "EF", "GNORM=0.001"], ["T=1200"]
    kw = " ".join(base + job + ["AUX(PRECISION=9)", "NOINTER"] + tail)
    refs = zmat.build_refs(x)
    if refs is None:
        print("skip (collinear)", name, flush=True)
        continue
    zr = zmat.to_zmat(x, refs)
    flags = [[0 if allfixed else 1] * 3 for _ in zr]
    if not plain and not allfixed:
        flags[int(rng.integers(2, len(zr)))][1] = 0  # fix one bond angle
        flags[int(rng.integers(1, len(zr)))][0] = 0  # and one bond
    key = (
        f"zmat_{name}"
        if plain
        else (f"allfixed_{name}" if allfixed else f"fixed_angle_{name}")
    )
    body = zmat.write_zmat(els, zr, flags)
    w = f"{OUT}/_work/{key}"
    os.makedirs(w, exist_ok=True)
    open(f"{w}/{key}.mop", "w").write(f"{kw}\n{key}\n\n" + "\n".join(body) + "\n")
    subprocess.run(
        [BIN, f"{key}.mop"], cwd=w, env={"PATH": "/usr/bin:/bin"}, capture_output=True
    )
    out = open(f"{w}/{key}.out").read()
    bad = [b for b in BAD if b in out]
    if bad or not os.path.exists(f"{w}/{key}.aux"):
        print("skip", key, bad, flush=True)
        continue
    a = open(f"{w}/{key}.aux").read()
    g = lambda tag: float(re.search(tag + r"=\s*(\S+)", a).group(1).replace("D", "E"))
    ref = dict(
        kind="fmt",
        variant="zmat" if plain else "fixed",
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
        assert len(ref["optimized_geometry"]) == 3 * len(els)
    d = f"{OUT}/hidden/{key}"
    os.makedirs(d, exist_ok=True)
    json.dump(ref, open(f"{d}/{key}.json", "w"))
    shutil.copy(f"{w}/{key}.mop", d)
    print("hidden", key, ref["heat_of_formation"], flush=True)
