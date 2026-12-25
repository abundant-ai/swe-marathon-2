"""Area 3: a ~640-atom protein single point with charge +1 (v15 audit: the only ~640-atom case had charge 0).
Run inside the mopac-linref image:

  docker run --rm -v <task>/tests/private:/src:ro -v <task>/scripts:/scripts:ro -v <out>:/out mopac-linref \\
      python3 /scripts/make_protein_charged.py

Input: the hydrogenated crambin of the area-3 references (642 atoms, charge 0 as the original's ADD-H leaves it: neutral
amine and carboxylic acid groups). One proton is added to the amine nitrogen with the most room (N-H 1.03 A, the fourth
tetrahedral position), which makes a closed-shell ammonium group and a system of charge +1. Reference: the original's MOZYME
PM7 1SCF (as for the other protein references). Checks: no error or fallback converger; a rotated and translated copy agrees
within half the limits (heat 0.5 kcal/mol, charges 0.01).
Output: /out/hidden/<case>/<case>.{mop,json}.
"""

import json
import os
import re
import subprocess
import tempfile

import numpy as np

SRC, OUT = "/src", "/out"
BAD = ("CONVERGERS ARE NOW FORCED ON", "UNABLE", "FAILED", "NOT ACHIEVED", "ERROR")


def vec(t, key):
    m = re.search(re.escape(key) + r"\[\d+\]=\s*\n(.*?)\n [A-Z]", t, re.S)
    return m.group(1).split()


def run(el, x, charge):
    d = tempfile.mkdtemp()
    body = "".join(
        f" {e} {v[0]:.6f} 1 {v[1]:.6f} 1 {v[2]:.6f} 1\n" for e, v in zip(el, x)
    )
    open(f"{d}/m.mop", "w").write(
        f"PM7 1SCF MOZYME CHARGE={charge} AUX(PRECISION=9) NOINTER XYZ\nm\n\n{body}"
    )
    subprocess.run(
        ["env", "-i", "PATH=/usr/bin:/bin", "/build/mopac", "m.mop"],
        cwd=d,
        capture_output=True,
        timeout=1800,
    )
    o = open(f"{d}/m.out").read()
    bad = [b for b in BAD if b in o]
    if bad:
        raise RuntimeError(",".join(bad))
    a = open(f"{d}/m.aux").read()
    heat = float(
        re.search(r"HEAT_OF_FORMATION:KCAL/MOL=\s*(\S+)", a).group(1).replace("D", "E")
    )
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


base = f"{SRC}/step3/hidden/crambin_1ejg/crambin_1ejg"
el = json.load(open(base + ".json"))["elements"]
lines = [ln.split() for ln in open(base + ".mop").read().splitlines()[3:] if ln.strip()]
x = np.array([[float(p[1]), float(p[3]), float(p[5])] for p in lines])
D = np.linalg.norm(x[:, None] - x[None], axis=2)
bonded = (D < 1.75) & (D > 0)
# the amine nitrogens: N with one carbon and two hydrogens (the N terminus as ADD-H leaves it, NH2)
cands = []
for n in range(len(el)):
    nb = np.nonzero(bonded[n])[0]
    if el[n] == "N" and len(nb) == 3 and sorted(el[k] for k in nb) == ["C", "H", "H"]:
        u = sum((x[k] - x[n]) / np.linalg.norm(x[k] - x[n]) for k in nb)
        h = x[n] - 1.03 * u / np.linalg.norm(u)  # the fourth tetrahedral position
        room = np.min(np.linalg.norm(x - h, axis=1)[np.arange(len(el)) != n])
        cands.append((room, n, h))
print("amine nitrogens", [(n, round(r, 2)) for r, n, _ in cands], flush=True)
room, o, h = max(cands, key=lambda t: t[0])
print("protonated nitrogen", o, "nearest other atom %.2f A" % room, flush=True)
el2 = el[: o + 1] + ["H"] + el[o + 1 :]
x2 = np.vstack([x[: o + 1], h, x[o + 1 :]])
heat, q = run(el2, x2, 1)
heat_r, q_r = run(el2, x2 @ rot(3).T + np.array([0.4, -0.3, 0.2]), 1)
dq = float(np.max(np.abs(np.array(q) - np.array(q_r))))
print(
    "heat %.4f, rotated copy: heat %.4f charges %.4f" % (heat, abs(heat - heat_r), dq),
    flush=True,
)
assert abs(heat - heat_r) <= 0.5 and dq <= 0.01, (
    "not reproducible within half the limits"
)
name = "crambin_1ejg_h"
d = f"{OUT}/hidden/{name}"
os.makedirs(d, exist_ok=True)
kw = "PM7 1SCF CHARGE=1 AUX(PRECISION=9) NOINTER XYZ"
body = "\n".join(
    f" {e} {v[0]:.6f} 1 {v[1]:.6f} 1 {v[2]:.6f} 1" for e, v in zip(el2, x2)
)
open(f"{d}/{name}.mop", "w").write(f"{kw}\n{name}\n\n{body}\n")
json.dump(
    dict(
        kind="scale", elements=el2, keywords=kw, heat_of_formation=heat, atom_charges=q
    ),
    open(f"{d}/{name}.json", "w"),
)
print("hidden", name, len(el2), "charge 1", flush=True)
