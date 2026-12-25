"""Area 3 (v40): protein single points too large for a dense SCF. Run inside the mopac-linref image:

  docker run --rm --cpus 8 -v <dir with Bacteriorhodopsin_1BRR.ent>:/raw:ro -v <task>/scripts:/scripts:ro -v <out>:/out \\
      mopac-linref python3 -u /scripts/make_protein_large.py [name:sigma ...]

Source: Bacteriorhodopsin_1BRR.ent from the tests folder of the MOPAC repository (github.com/openmopac/mopac, the source of
the other area-3 proteins): the bacteriorhodopsin trimer with its lipids. Its three retinal chromophores (HETATM RET) are
removed: with them (11,747 atoms, charge +2) the trimer has near-degenerate states on the three protonated Schiff bases,
and an SCF that is not the original's localized one settles 3.1 kcal/mol lower with charges off by 0.10 (measured with the
reference solver; a pilot solver found 2.8). Without them the original's ADD-H gives 11,613 atoms (H, C, N, O, S;
computed charge 0; 28,594 atomic orbitals: one dense matrix of that order takes 6.5 GB). Every coordinate may be
displaced by seeded Gaussian noise of sigma Angstrom (strained geometries, as make_protein_strained.py).
Reference: the original's MOZYME PM7 1SCF on the Cartesian input (`PM7 1SCF MOZYME CHARGE=2`), as for the other protein
references. Checks: no error or fallback converger; a rotated and translated copy agrees within half the limits (heat 0.5
kcal/mol, charges 0.01). The original writes all localized orbitals to its AUX file (about 15 GB here): the needed blocks
are read as a stream and the file is deleted.
Output: /out/hidden/<case>/<case>.{mop,json}.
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
DEFAULT = ["bR_1brr_noret:0.0", "bR_1brr_noret:0.02", "bR_1brr_noret:0.04"]
WANT = ("ATOM_EL", "ATOM_X:ANGSTROMS", "ATOM_CHARGES")


def stream_aux(path):
    data, key, heat = {}, None, None
    with open(path) as f:
        for line in f:
            m = re.match(r"\s*([A-Z_]+(?::[A-Z/()]+)?)(?:\[\d+\])?=\s*(.*)$", line)
            if m:
                key = m.group(1) if m.group(1) in WANT else None
                if m.group(1) == "HEAT_OF_FORMATION:KCAL/MOL":
                    heat = float(m.group(2).replace("D", "E"))
                if key:
                    data[key] = m.group(2).split()
                elif heat is not None and all(k in data for k in WANT):
                    break
                continue
            if key:
                data[key] += line.split()
    num = lambda k: np.array([float(v.replace("D", "E")) for v in data[k]])  # noqa: E731
    return data["ATOM_EL"], num("ATOM_X:ANGSTROMS").reshape(-1, 3), heat, num("ATOM_CHARGES")


def add_h():
    """The original's ADD-H on the PDB entry, then one MOZYME run to get the Cartesian coordinates and the charge."""
    d = tempfile.mkdtemp(dir="/tmp")
    lines = open("/raw/Bacteriorhodopsin_1BRR.ent").read().splitlines(keepends=True)
    open(f"{d}/p.ent", "w").write("".join(ln for ln in lines if not (ln.startswith("HETATM") and ln[17:20] == "RET")))
    open(f"{d}/h.mop", "w").write('geo_dat="p.ent" ADD-H HTML\nh\n\n')
    subprocess.run([MOPAC, "h.mop"], cwd=d, capture_output=True, env={"PATH": "/usr/bin:/bin"})
    open(f"{d}/m.mop", "w").write('geo_dat="h.pdb" 1SCF MOZYME PM7 AUX(PRECISION=9)\nm\n\n')
    subprocess.run([MOPAC, "m.mop"], cwd=d, capture_output=True, env={"PATH": "/usr/bin:/bin"})
    out = open(f"{d}/m.out").read()
    charge = int(re.search(r"COMPUTED CHARGE ON SYSTEM:\s*([+-]?\d+)", out).group(1))
    el, x, _, _ = stream_aux(f"{d}/m.aux")
    shutil.rmtree(d, ignore_errors=True)
    return el, x, charge


def run(el, x, charge):
    d = tempfile.mkdtemp(dir="/tmp")
    try:
        body = "".join(f" {e} {v[0]:.6f} 1 {v[1]:.6f} 1 {v[2]:.6f} 1\n" for e, v in zip(el, x))
        open(f"{d}/m.mop", "w").write(f"PM7 1SCF MOZYME CHARGE={charge} AUX(PRECISION=9) NOINTER XYZ\nm\n\n{body}")
        subprocess.run([MOPAC, "m.mop"], cwd=d, capture_output=True, env={"PATH": "/usr/bin:/bin"}, timeout=7200)
        o = open(f"{d}/m.out").read() if os.path.exists(f"{d}/m.out") else ""
        bad = [b for b in BAD if b in o]
        if bad or not os.path.exists(f"{d}/m.aux"):
            raise RuntimeError(",".join(bad) or "no aux")
        _, _, heat, q = stream_aux(f"{d}/m.aux")
        return heat, q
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
    el, x0, charge = add_h()
    print("ADD-H:", len(el), "atoms, charge", charge, flush=True)
    for spec in sys.argv[1:] or DEFAULT:
        mol, sigma = spec.split(":")
        sigma = float(sigma)
        name = mol if sigma == 0 else f"{mol}_s{int(round(sigma * 100)):02d}"
        rng = np.random.RandomState(4100 + sum(map(ord, name)))
        x = np.round(x0 + (rng.normal(0.0, sigma, x0.shape) if sigma else 0.0), 6)
        try:
            heat, q = run(el, x, charge)
            heat_r, q_r = run(el, x @ rot(5).T + np.array([0.4, -0.3, 0.2]), charge)
        except Exception as e:  # noqa: BLE001
            print(name, "DROPPED", e, flush=True)
            continue
        dh, dq = abs(heat - heat_r), float(np.max(np.abs(q - q_r)))
        if dh > 0.5 or dq > 0.01:
            print(name, "DROPPED rotated copy: heat %.4f charges %.4f" % (dh, dq), flush=True)
            continue
        d = f"{OUT}/hidden/{name}"
        os.makedirs(d, exist_ok=True)
        kw = f"PM7 1SCF CHARGE={charge} AUX(PRECISION=9) NOINTER XYZ"
        body = "\n".join(f" {e} {v[0]:.6f} 1 {v[1]:.6f} 1 {v[2]:.6f} 1" for e, v in zip(el, x))
        open(f"{d}/{name}.mop", "w").write(f"{kw}\n{name}\n\n{body}\n")
        rec = dict(kind="scale", elements=list(el), keywords=kw, heat_of_formation=heat, atom_charges=list(map(float, q)))
        json.dump(rec, open(f"{d}/{name}.json", "w"))
        print(name, "kept", len(el), "atoms, heat %.4f, rotated copy heat %.4f charges %.4f" % (heat, dh, dq), flush=True)


if __name__ == "__main__":
    main()
