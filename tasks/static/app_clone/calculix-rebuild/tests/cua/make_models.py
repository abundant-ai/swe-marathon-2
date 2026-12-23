#!/usr/bin/env python3
"""Seeded models for the CUA stage, new on every run, so the session cannot be rehearsed.

    make_models.py <models_dir> [--seed N]

Writes, next to the fixed example files the stage already copied there:
- params.json   the drawn values; the rubric's procedures name them as {L}, {W}, ... and
                cua-verify fills them in before the explorer and the judge see the text;
- seeded.inp    a cantilever block (C3D8, clamped at x=0, a tip load, then a second load case
                and a frequency step), solved here by the gold ccx into
- seeded.frd    the result file the post-processing criteria open (4 static datasets per load
                case plus the mode shapes), which neither program has seen before.
A gold failure exits non-zero: a grader failure, not a score.
"""
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

GOLD_CCX = "/opt/gold/bin/ccx"


def draw(seed: int) -> dict:
    r = random.Random(seed)
    p = {
        "seed": seed,
        "L": r.choice(range(80, 161, 5)), "W": r.choice(range(12, 31, 2)), "H": r.choice(range(8, 21, 2)),
        "nL": r.randint(8, 14), "nW": r.randint(2, 4), "nH": r.randint(2, 3),
        "E": r.choice(range(150000, 220001, 5000)), "nu": 0.3,
        "F": r.choice(range(120, 990, 7)),            # per-node tip load of load case 1 (-z)
        "Fy": r.choice(range(60, 600, 11)),           # per-node tip load of load case 2 (+y)
        "modes": r.randint(4, 7),
        "mode_pick": r.randint(2, 4),                 # the mode shape the post-processing criterion shows
        # the swept-plate geometry of the interactive build criterion
        "a": r.choice(range(6, 15)), "b": r.choice(range(4, 11)), "div": r.choice((2, 4, 6)),
        "len": r.choice(range(10, 31, 2)), "sdiv": r.choice((2, 3, 4, 5)),
        # a value the agent types (load, scale) that appears nowhere else
        "value": r.randint(1013, 9871),
    }
    p["face_nodes"] = (p["nW"] + 1) * (p["nH"] + 1)   # nodes on one end face of the he8 mesh
    # Independent cantilever parameters for Session 13 (engineer_session), distinct from seeded.inp/frd
    # so a submission cannot copy seeded.frd results instead of solving its own job.
    eng_nW = r.randint(2, 4)
    eng_nH = r.randint(2, 3)
    p.update({
        "eng_L": r.choice([v for v in range(80, 161, 5) if v != p["L"]]),
        "eng_W": r.choice([v for v in range(12, 31, 2) if v != p["W"]]),
        "eng_H": r.choice([v for v in range(8, 21, 2) if v != p["H"]]),
        "eng_nL": r.randint(8, 14),
        "eng_nW": eng_nW,
        "eng_nH": eng_nH,
        "eng_E": r.choice([v for v in range(150000, 220001, 5000) if v != p["E"]]),
        "eng_F": r.choice([v for v in range(120, 990, 7) if v != p["F"]]),
        "eng_face_nodes": (eng_nW + 1) * (eng_nH + 1),
    })
    return p


def deck(p: dict) -> str:
    L, W, H, nL, nW, nH = p["L"], p["W"], p["H"], p["nL"], p["nW"], p["nH"]
    nid = lambda i, j, k: 1 + i + (nL + 1) * (j + (nW + 1) * k)
    out = ["** seeded cantilever for the CUA stage", "*NODE, NSET=NALL"]
    for k in range(nH + 1):
        for j in range(nW + 1):
            for i in range(nL + 1):
                out.append(f"{nid(i, j, k)}, {L * i / nL:.6g}, {W * j / nW:.6g}, {H * k / nH:.6g}")
    out.append("*ELEMENT, TYPE=C3D8, ELSET=EALL")
    e = 0
    for k in range(nH):
        for j in range(nW):
            for i in range(nL):
                e += 1
                n = [nid(i, j, k), nid(i + 1, j, k), nid(i + 1, j + 1, k), nid(i, j + 1, k),
                     nid(i, j, k + 1), nid(i + 1, j, k + 1), nid(i + 1, j + 1, k + 1), nid(i, j + 1, k + 1)]
                out.append(f"{e}, " + ", ".join(map(str, n)))
    fix = [nid(0, j, k) for k in range(nH + 1) for j in range(nW + 1)]
    tip = [nid(nL, j, k) for k in range(nH + 1) for j in range(nW + 1)]
    for name, ids in (("FIX", fix), ("TIP", tip)):
        out.append(f"*NSET, NSET={name}")
        out += [", ".join(map(str, ids[i:i + 8])) for i in range(0, len(ids), 8)]
    out += ["*MATERIAL, NAME=STEEL", "*ELASTIC", f"{p['E']}, {p['nu']}", "*DENSITY", "7.85e-9",
            "*SOLID SECTION, ELSET=EALL, MATERIAL=STEEL",
            "*STEP", "*STATIC", "*BOUNDARY", "FIX, 1, 3", "*CLOAD", f"TIP, 3, -{p['F']}",
            "*NODE FILE", "U, RF", "*EL FILE", "S, E", "*END STEP",
            "*STEP", "*STATIC", "*CLOAD, OP=NEW", f"TIP, 2, {p['Fy']}",
            "*NODE FILE", "U, RF", "*EL FILE", "S, E", "*END STEP",
            "*STEP", "*FREQUENCY", f"{p['modes']}", "*NODE FILE", "U", "*END STEP"]
    return "\n".join(out) + "\n"


def mixed(p: dict) -> str:
    """One element of each shape cgx draws (he8 he20 pe6 pe15 te4 te10 qu4 qu8 tr3 tr6 be2 be3),
    side by side along x with a drawn gap, scaled by a drawn size; read by `cgx -c` (no solve)."""
    r = random.Random(p["seed"] + 1)
    a = r.choice((8, 10, 12))
    nodes, elems, sets = [], [], {}
    def node(x, y, z):
        nodes.append((x, y, z)); return len(nodes)
    def mid(i, j, dx=0.0, dy=0.0, dz=0.0):
        (x1, y1, z1), (x2, y2, z2) = nodes[i - 1], nodes[j - 1]
        return node((x1 + x2) / 2 + dx, (y1 + y2) / 2 + dy, (z1 + z2) / 2 + dz)
    x0 = 0.0
    def block(x, quad):
        c = [node(x, 0, 0), node(x + a, 0, 0), node(x + a, a, 0), node(x, a, 0),
             node(x, 0, a), node(x + a, 0, a), node(x + a, a, a), node(x, a, a)]
        if quad:
            c += [mid(c[i], c[j]) for i, j in ((0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4),
                                                (0, 4), (1, 5), (2, 6), (3, 7))]
        return c
    def wedge(x, quad):
        c = [node(x, 0, 0), node(x + a, 0, 0), node(x, a, 0), node(x, 0, a), node(x + a, 0, a), node(x, a, a)]
        if quad:
            c += [mid(c[i], c[j]) for i, j in ((0, 1), (1, 2), (2, 0), (3, 4), (4, 5), (5, 3), (0, 3), (1, 4), (2, 5))]
        return c
    def tet(x, quad):
        c = [node(x, 0, 0), node(x + a, 0, 0), node(x, a, 0), node(x, 0, a)]
        if quad:
            c += [mid(c[i], c[j]) for i, j in ((0, 1), (1, 2), (2, 0), (0, 3), (1, 3), (2, 3))]
        return c
    def quad4(x, quad):
        c = [node(x, 0, 0), node(x + a, 0, 0), node(x + a, a, 0), node(x, a, 0)]
        if quad:
            # Bow midside nodes smoothly outward and upward so quadratic curvature is unmistakable.
            bow = 0.15 * a
            offsets = ((0.0, -bow, bow), (bow, 0.0, bow), (0.0, bow, bow), (-bow, 0.0, bow))
            c += [mid(c[i], c[j], *off) for (i, j), off in zip(((0, 1), (1, 2), (2, 3), (3, 0)), offsets)]
        return c
    def tri(x, quad):
        c = [node(x, 0, 0), node(x + a, 0, 0), node(x, a, 0)]
        if quad:
            bow = 0.15 * a
            offsets = ((0.0, -bow, bow), (0.12 * a, 0.12 * a, bow), (-bow, 0.0, bow))
            c += [mid(c[i], c[j], *off) for (i, j), off in zip(((0, 1), (1, 2), (2, 0)), offsets)]
        return c
    def beam(x, quad):
        c = [node(x, 0, 0)]
        if quad:
            c.append(node(x + a / 2, a / 2, 0.2 * a))
        c.append(node(x + a, a, 0))
        return c
    shapes = [("C3D8", block, False), ("C3D20", block, True), ("C3D6", wedge, False), ("C3D15", wedge, True),
              ("C3D4", tet, False), ("C3D10", tet, True), ("S4", quad4, False), ("S8", quad4, True),
              ("S3", tri, False), ("S6", tri, True), ("B31", beam, False), ("B32", beam, True)]
    for typ, make, quad in shapes:
        elems.append((typ, make(x0, quad)))
        x0 += a * 1.6
    out = ["** one element of each shape, for the CUA stage", "*NODE, NSET=NALL"]
    out += [f"{i}, {x:.6g}, {y:.6g}, {z:.6g}" for i, (x, y, z) in enumerate(nodes, 1)]
    for n, (typ, conn) in enumerate(elems, 1):
        out.append(f"*ELEMENT, TYPE={typ}, ELSET=E{typ}")
        line = [str(n)] + [str(c) for c in conn]
        # at most 16 entries on a line, continuation lines after a trailing comma
        chunks = [line[i:i + 16] for i in range(0, len(line), 16)]
        out += [", ".join(ch) + ("," if k < len(chunks) - 1 else "") for k, ch in enumerate(chunks)]
    return "\n".join(out) + "\n"


def main() -> int:
    d = Path(sys.argv[1])
    seed = int(sys.argv[sys.argv.index("--seed") + 1]) if "--seed" in sys.argv else random.SystemRandom().randrange(1, 2**31)
    params_out = Path(sys.argv[sys.argv.index("--params-out") + 1]) if "--params-out" in sys.argv else (d / "params.json")
    p = draw(seed)
    params_out.parent.mkdir(parents=True, exist_ok=True)
    params_out.write_text(json.dumps(p, indent=1) + "\n")
    os.chmod(params_out, 0o600 if "--params-out" in sys.argv else 0o644)
    (d / "seeded.inp").write_text(deck(p))
    (d / "blank.fbd").write_text("# empty model: build the part with typed commands\n")
    (d / "mixed.inp").write_text(mixed(p))
    with tempfile.TemporaryDirectory() as t:
        shutil.copy(d / "seeded.inp", Path(t) / "seeded.inp")
        r = subprocess.run([GOLD_CCX, "-i", "seeded"], cwd=t, capture_output=True, text=True, timeout=600,
                           env={"PATH": "/usr/bin:/bin", "OMP_NUM_THREADS": "1", "HOME": t})
        frd = Path(t) / "seeded.frd"
        if r.returncode != 0 or not frd.is_file() or frd.stat().st_size == 0:
            print(r.stdout[-2000:], r.stderr[-2000:], file=sys.stderr)
            return 1
        shutil.copy(frd, d / "seeded.frd")
    for f in ("seeded.inp", "seeded.frd", "blank.fbd", "mixed.inp"):
        os.chmod(d / f, 0o644)
    print(f"[models] seed {seed}: L={p['L']} W={p['W']} H={p['H']} mesh {p['nL']}x{p['nW']}x{p['nH']}; "
          f"eng L={p['eng_L']} W={p['eng_W']} H={p['eng_H']} mesh {p['eng_nL']}x{p['eng_nW']}x{p['eng_nH']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
