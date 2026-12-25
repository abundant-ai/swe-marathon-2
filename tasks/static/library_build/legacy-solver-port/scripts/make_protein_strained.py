"""Area 3 (v30): large protein single points at strained geometries. Run inside the mopac-linref image:

  docker run --rm -v <task>/tests/private:/src:ro -v <task>/scripts:/scripts:ro -v <out>:/out mopac-linref \\
      python3 /scripts/make_protein_strained.py [name:sigma ...]

Input: the bacteriorhodopsin structures of the area-3 references (3,354 to 4,545 atoms, as the original's ADD-H left them,
with their charges). Every coordinate is displaced by seeded Gaussian noise of sigma Angstrom (0.04 by default), which gives
the strained geometries with close contacts that the brief names. Reference: the original's MOZYME PM7 1SCF, as for the
other protein references. Checks: no error or fallback converger; a rotated and translated copy agrees within half the
limits (heat 0.5 kcal/mol, charges 0.01).
Output: /out/hidden/<case>/<case>.{mop,json}.
"""

import json
import os
import re
import subprocess
import sys
import tempfile

import numpy as np

SRC, OUT = "/src", "/out"
BAD = ("CONVERGERS ARE NOW FORCED ON", "UNABLE", "FAILED", "NOT ACHIEVED", "ERROR")
DEFAULT = ["bR_1c3w:0.04", "bR_1ap9:0.04", "bR_1at9:0.04", "bR_1brx:0.04"]


def vec(t, key):
    m = re.search(re.escape(key) + r"\[\d+\]=\s*\n(.*?)\n [A-Z]", t, re.S)
    return m.group(1).split()


def run(el, x, charge):
    d = tempfile.mkdtemp()
    body = "".join(f" {e} {v[0]:.6f} 1 {v[1]:.6f} 1 {v[2]:.6f} 1\n" for e, v in zip(el, x))
    open(f"{d}/m.mop", "w").write(f"PM7 1SCF MOZYME CHARGE={charge} AUX(PRECISION=9) NOINTER XYZ\nm\n\n{body}")
    subprocess.run(
        ["env", "-i", "PATH=/usr/bin:/bin", "/build/mopac", "m.mop"], cwd=d, capture_output=True, timeout=3600
    )
    o = open(f"{d}/m.out").read() if os.path.exists(f"{d}/m.out") else ""
    bad = [b for b in BAD if b in o]
    if bad or not os.path.exists(f"{d}/m.aux"):
        raise RuntimeError(",".join(bad) or "no aux")
    a = open(f"{d}/m.aux").read()
    heat = float(re.search(r"HEAT_OF_FORMATION:KCAL/MOL=\s*(\S+)", a).group(1).replace("D", "E"))
    q = [float(v.replace("D", "E")) for v in vec(a, "ATOM_CHARGES")]
    return heat, q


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


for spec in sys.argv[1:] or DEFAULT:
    mol, sigma = spec.split(":")
    sigma = float(sigma)
    base = f"{SRC}/step3/hidden/{mol}/{mol}"
    ref = json.load(open(base + ".json"))
    el = ref["elements"]
    charge = int(re.search(r"CHARGE=([+-]?\d+)", ref["keywords"]).group(1))
    lines = [ln.split() for ln in open(base + ".mop").read().splitlines()[3:] if ln.strip()]
    x0 = np.array([[float(p[1]), float(p[3]), float(p[5])] for p in lines])
    name = f"{mol}_s{int(round(sigma * 100)):02d}"
    rng = np.random.RandomState(4100 + sum(map(ord, name)))
    x = np.round(x0 + rng.normal(0.0, sigma, x0.shape), 6)
    try:
        heat, q = run(el, x, charge)
        heat_r, q_r = run(el, x @ rot(5).T + np.array([0.4, -0.3, 0.2]), charge)
    except Exception as e:  # noqa: BLE001
        print(name, "DROPPED", e, flush=True)
        continue
    dh, dq = abs(heat - heat_r), float(np.max(np.abs(np.array(q) - np.array(q_r))))
    if dh > 0.5 or dq > 0.01:
        print(name, "DROPPED rotated copy: heat %.4f charges %.4f" % (dh, dq), flush=True)
        continue
    d = f"{OUT}/hidden/{name}"
    os.makedirs(d, exist_ok=True)
    kw = f"PM7 1SCF CHARGE={charge} AUX(PRECISION=9) NOINTER XYZ"
    body = "\n".join(f" {e} {v[0]:.6f} 1 {v[1]:.6f} 1 {v[2]:.6f} 1" for e, v in zip(el, x))
    open(f"{d}/{name}.mop", "w").write(f"{kw}\n{name}\n\n{body}\n")
    json.dump(
        dict(kind="scale", elements=el, keywords=kw, heat_of_formation=heat, atom_charges=q), open(f"{d}/{name}.json", "w")
    )
    print(name, "kept", len(el), "atoms, heat %.4f (base %.4f), rotated copy heat %.4f charges %.4f" % (
        heat, ref["heat_of_formation"], dh, dq), flush=True)
