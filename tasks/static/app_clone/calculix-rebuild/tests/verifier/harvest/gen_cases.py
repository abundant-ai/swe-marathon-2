#!/usr/bin/env python3
"""Generate ccx input decks: element types x procedures, with seeded random geometry, material
constants and loads (so the answers are not in any public file).

    gen_cases.py <out_dir> [--seed N] [--variants K]

Writes <out_dir>/<id>.inp and <out_dir>/cases.jsonl ({"id", "family", "elem", "proc"}).
Meshes are structured and conforming: hexahedra, Kuhn tetrahedra, prisms, quads, triangles,
lines; quadratic types get shared mid-edge nodes. Every deck fixes the x=0 end and loads the
x=L end, and asks for .dat output (*NODE PRINT/*EL PRINT) and .frd output (*NODE FILE/*EL FILE).
"""
import argparse, itertools, json, random
from pathlib import Path

# ---------------------------------------------------------------- meshing


class Mesh:
    def __init__(self):
        self.nodes = {}        # id -> (x, y, z)
        self.by_key = {}       # grid key -> id
        self.mid = {}          # (a, b) -> id
        self.elems = []        # list of node-id lists

    def node(self, key, xyz):
        if key not in self.by_key:
            nid = len(self.nodes) + 1
            self.nodes[nid] = xyz
            self.by_key[key] = nid
        return self.by_key[key]

    def midnode(self, a, b):
        k = (min(a, b), max(a, b))
        if k not in self.mid:
            pa, pb = self.nodes[a], self.nodes[b]
            nid = len(self.nodes) + 1
            self.nodes[nid] = tuple((u + v) / 2 for u, v in zip(pa, pb))
            self.mid[k] = nid
        return self.mid[k]


def vol6(p, a, b, c, d):
    P = [p[i] for i in (a, b, c, d)]
    u = [P[1][i] - P[0][i] for i in range(3)]
    v = [P[2][i] - P[0][i] for i in range(3)]
    w = [P[3][i] - P[0][i] for i in range(3)]
    return (u[0] * (v[1] * w[2] - v[2] * w[1]) - u[1] * (v[0] * w[2] - v[2] * w[0])
            + u[2] * (v[0] * w[1] - v[1] * w[0]))


def area2(p, a, b, c):
    return ((p[b][0] - p[a][0]) * (p[c][1] - p[a][1]) - (p[b][1] - p[a][1]) * (p[c][0] - p[a][0]))


# edges (corner index pairs) in Abaqus mid-node order
EDGES = {
    "hex": [(0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4), (0, 4), (1, 5), (2, 6), (3, 7)],
    "tet": [(0, 1), (1, 2), (2, 0), (0, 3), (1, 3), (2, 3)],
    "wedge": [(0, 1), (1, 2), (2, 0), (3, 4), (4, 5), (5, 3), (0, 3), (1, 4), (2, 5)],
    "quad": [(0, 1), (1, 2), (2, 3), (3, 0)],
    "tri": [(0, 1), (1, 2), (2, 0)],
    "line": [(0, 1)],
}


def solid_mesh(shape, quad, L, W, H, n):
    m = Mesh()
    nx, ny, nz = n, max(1, n // 3), max(1, n // 3)
    g = lambda i, j, k: m.node((i, j, k), (L * i / nx, W * j / ny, H * k / nz))
    for i, j, k in itertools.product(range(nx), range(ny), range(nz)):
        v = [g(i, j, k), g(i + 1, j, k), g(i + 1, j + 1, k), g(i, j + 1, k),
             g(i, j, k + 1), g(i + 1, j, k + 1), g(i + 1, j + 1, k + 1), g(i, j + 1, k + 1)]
        if shape == "hex":
            cells = [v]
        elif shape == "wedge":
            cells = [[v[0], v[1], v[2], v[4], v[5], v[6]], [v[0], v[2], v[3], v[4], v[6], v[7]]]
        else:  # Kuhn subdivision into 6 tetrahedra (conforming on a structured grid)
            idx = {(0, 0, 0): v[0], (1, 0, 0): v[1], (1, 1, 0): v[2], (0, 1, 0): v[3],
                   (0, 0, 1): v[4], (1, 0, 1): v[5], (1, 1, 1): v[6], (0, 1, 1): v[7]}
            cells = []
            for perm in itertools.permutations(range(3)):
                p = [0, 0, 0]; path = [idx[tuple(p)]]
                for ax in perm:
                    p[ax] = 1; path.append(idx[tuple(p)])
                a, b, c, d = path
                if vol6(m.nodes, a, b, c, d) < 0:
                    b, c = c, b
                cells.append([a, b, c, d])
        for c in cells:
            if quad:
                c = c + [m.midnode(c[a], c[b]) for a, b in EDGES[shape]]
            m.elems.append(c)
    return m


def surf_mesh(shape, quad, L, W, n, x0=0.0):
    m = Mesh()
    nx, ny = n, max(1, n // 3)
    g = lambda i, j: m.node((i, j), (x0 + L * i / nx, W * j / ny, 0.0))
    for i, j in itertools.product(range(nx), range(ny)):
        v = [g(i, j), g(i + 1, j), g(i + 1, j + 1), g(i, j + 1)]
        cells = [v] if shape == "quad" else [[v[0], v[1], v[2]], [v[0], v[2], v[3]]]
        for c in cells:
            if shape == "tri" and area2(m.nodes, *c) < 0:
                c = [c[0], c[2], c[1]]
            if quad:
                c = c + [m.midnode(c[a], c[b]) for a, b in EDGES[shape]]
            m.elems.append(c)
    return m


def line_mesh(quad, L, n):
    m = Mesh()
    g = lambda i: m.node((i,), (L * i / n, 0.0, 0.0))
    for i in range(n):
        a, b = g(i), g(i + 1)
        m.elems.append([a, m.midnode(a, b), b] if quad else [a, b])
    return m


# element type -> (kind, shape, quadratic)
ELEMS = {
    "C3D8": ("solid", "hex", False), "C3D8R": ("solid", "hex", False), "C3D8I": ("solid", "hex", False),
    "C3D20": ("solid", "hex", True), "C3D20R": ("solid", "hex", True),
    "C3D4": ("solid", "tet", False), "C3D10": ("solid", "tet", True),
    "C3D6": ("solid", "wedge", False), "C3D15": ("solid", "wedge", True),
    "S4": ("shell", "quad", False), "S4R": ("shell", "quad", False), "S8": ("shell", "quad", True),
    "S8R": ("shell", "quad", True), "S3": ("shell", "tri", False), "S6": ("shell", "tri", True),
    "CPS4": ("plane", "quad", False), "CPE4": ("plane", "quad", False), "CPS8": ("plane", "quad", True),
    "CPE8R": ("plane", "quad", True), "CPS3": ("plane", "tri", False), "CPE6": ("plane", "tri", True),
    "CAX4": ("axi", "quad", False), "CAX8": ("axi", "quad", True), "CAX6": ("axi", "tri", True),
    "B31": ("beam", "line", False), "B32": ("beam", "line", True), "B32R": ("beam", "line", True),
    "T3D2": ("truss", "line", False), "T3D3": ("truss", "line", True),
}

# which procedures make sense for which element kinds
PROCS = {
    "static": {"solid", "shell", "plane", "axi", "beam", "truss"},
    "static_nlgeom": {"solid", "shell", "plane", "beam"},
    "plastic": {"solid", "plane", "axi"},
    "frequency": {"solid", "shell", "plane", "beam"},
    "buckle": {"solid", "shell", "beam"},
    "heat_steady": {"solid", "plane", "axi"},
    "heat_transient": {"solid", "plane"},
    "coupled": {"solid"},
    "dynamic": {"solid", "shell", "beam"},
    "modal_dynamic": {"solid"},  # beams crash the gold (segfault)
    "steady_state_dynamics": {"solid", "beam"},
}

# ---------------------------------------------------------------- decks


def fmt(x):
    return f"{x:.6g}"


def deck(elem, proc, rnd):
    kind, shape, quad = ELEMS[elem]
    L = rnd.uniform(5, 20); W = rnd.uniform(0.5, 2); H = rnd.uniform(0.5, 2)
    n = rnd.choice([3, 4, 6])
    E = rnd.uniform(50e3, 250e3); nu = rnd.uniform(0.2, 0.35); rho = rnd.uniform(2e-9, 9e-9)
    F = rnd.uniform(1, 100) * rnd.choice([1, -1])
    thermal = proc in ("heat_steady", "heat_transient", "coupled")
    if kind == "solid":
        m = solid_mesh(shape, quad, L, W, H, n)
    elif kind in ("shell", "plane"):
        m = surf_mesh(shape, quad, L, W, n)
    elif kind == "axi":
        m = surf_mesh(shape, quad, L, W, n, x0=rnd.uniform(1, 5))
    else:
        m = line_mesh(quad, L, n)
    xs = [p[0] for p in m.nodes.values()]
    xmin, xmax = min(xs), max(xs)
    fix = [i for i, p in m.nodes.items() if abs(p[0] - xmin) < 1e-9]
    tip = [i for i, p in m.nodes.items() if abs(p[0] - xmax) < 1e-9]
    if kind == "axi":  # axisymmetric: fix the bottom (y=0), load the top (y=W)
        fix = [i for i, p in m.nodes.items() if abs(p[1]) < 1e-9]
        tip = [i for i, p in m.nodes.items() if abs(p[1] - W) < 1e-9]

    out = [f"*HEADING\ngenerated {elem} {proc}", "*NODE, NSET=NALL"]
    out += [f"{i}, {fmt(x)}, {fmt(y)}, {fmt(z)}" for i, (x, y, z) in m.nodes.items()]
    out.append(f"*ELEMENT, TYPE={elem}, ELSET=EALL")
    for k, c in enumerate(m.elems, 1):
        line = [str(k)] + [str(x) for x in c]
        while len(line) > 16:  # continuation lines: at most 16 entries on the first line
            out.append(", ".join(line[:16]) + ","); line = line[16:]
        out.append(", ".join(line))
    for name, ns in (("FIX", fix), ("TIP", tip)):
        out.append(f"*NSET, NSET={name}")
        out += [", ".join(str(x) for x in ns[i:i + 8]) for i in range(0, len(ns), 8)]
    out += ["*MATERIAL, NAME=M", "*ELASTIC", f"{fmt(E)}, {fmt(nu)}", "*DENSITY", fmt(rho)]
    if thermal:
        out += ["*CONDUCTIVITY", fmt(rnd.uniform(10, 60)), "*SPECIFIC HEAT", fmt(rnd.uniform(3e8, 9e8)),
                "*EXPANSION", fmt(rnd.uniform(5e-6, 2e-5))]
    if proc == "plastic":
        # yield at a fraction of the elastic bending stress at the root, so the part yields
        # moderately under the final load (6 F L / (b h^2); plane parts bend about thickness)
        b, h = (W, H) if kind == "solid" else (H, W)
        sy = 6 * abs(F) * 2 * L / (b * h * h) * rnd.uniform(0.4, 0.8)
        out += ["*PLASTIC", f"{fmt(sy)}, 0.", f"{fmt(sy * 1.3)}, 0.05", f"{fmt(sy * 1.5)}, 0.2"]
    if kind in ("solid", "plane", "axi"):
        out.append("*SOLID SECTION, ELSET=EALL, MATERIAL=M")
        if kind == "plane":
            out.append(fmt(H))
    elif kind == "shell":
        out += ["*SHELL SECTION, ELSET=EALL, MATERIAL=M", fmt(H)]
    elif kind == "beam":
        out += ["*BEAM SECTION, ELSET=EALL, MATERIAL=M, SECTION=RECT", f"{fmt(W)}, {fmt(H)}", "0., 1., 0."]
    else:
        out += ["*SOLID SECTION, ELSET=EALL, MATERIAL=M", fmt(W * H)]

    dofs = {"solid": "1, 3", "shell": "1, 6", "beam": "1, 6", "truss": "1, 3", "plane": "1, 2", "axi": "2, 2"}[kind]
    if kind == "axi":
        out += ["*BOUNDARY", "FIX, 2, 2"]
    else:
        out += ["*BOUNDARY", f"FIX, {dofs}"]
    if kind == "truss":  # trusses need the transverse directions held
        out += ["NALL, 2, 3"]
    if thermal:
        out += ["*INITIAL CONDITIONS, TYPE=TEMPERATURE", f"NALL, {fmt(rnd.uniform(0, 50))}"]

    ld = 2 if kind != "truss" else 1
    if proc == "buckle":
        ld = 1
    per = F / len(tip)
    cload = ["*CLOAD"] + [f"{i}, {ld}, {fmt(per if proc != 'buckle' else -abs(per))}" for i in tip]
    keys_n, keys_e = "U", "S"
    if thermal:
        keys_n, keys_e = ("NT" if proc != "coupled" else "U, NT"), "HFL"

    def outputs():
        o = ["*NODE PRINT, NSET=TIP", keys_n.replace("U, NT", "U, NT"), "*EL PRINT, ELSET=EALL", keys_e,
             "*NODE FILE", "U" if not thermal else ("NT" if proc != "coupled" else "U, NT"),
             "*EL FILE", "S, E" if not thermal else "HFL"]
        if proc in ("static", "static_nlgeom", "plastic") and kind != "beam":
            o[-1] = "S, E, PEEQ" if proc == "plastic" else "S, E"
        if not thermal:
            o[1] = "U, RF"
        return o

    steps = []
    if proc == "static":
        steps.append(["*STEP", "*STATIC"] + cload + outputs() + ["*END STEP"])
    elif proc == "static_nlgeom":
        steps.append(["*STEP, NLGEOM", "*STATIC, DIRECT", "0.25, 1."] + cload + outputs() + ["*END STEP"])
    elif proc == "plastic":
        cl = ["*CLOAD"] + [f"{i}, {ld}, {fmt(per * 2)}" for i in tip]
        steps.append(["*STEP, INC=100", "*STATIC, DIRECT", "0.1, 1."] + cl + outputs() + ["*END STEP"])
    elif proc == "frequency":
        steps.append(["*STEP", "*FREQUENCY", str(rnd.choice([3, 5, 8]))] + outputs()[4:] + ["*END STEP"])
    elif proc == "buckle":
        steps.append(["*STEP", "*BUCKLE", str(rnd.choice([1, 2, 3]))] + cload + outputs()[4:] + ["*END STEP"])
    elif proc == "heat_steady":
        steps.append(["*STEP", "*HEAT TRANSFER, STEADY STATE", "*BOUNDARY", f"FIX, 11, 11, {fmt(rnd.uniform(0, 50))}",
                      f"TIP, 11, 11, {fmt(rnd.uniform(100, 400))}"] + outputs() + ["*END STEP"])
    elif proc == "heat_transient":
        steps.append(["*STEP, INC=200", "*HEAT TRANSFER, DIRECT", f"{fmt(rnd.uniform(0.5, 2))}, {fmt(rnd.uniform(5, 20))}",
                      "*BOUNDARY", f"TIP, 11, 11, {fmt(rnd.uniform(100, 400))}"] + outputs() + ["*END STEP"])
    elif proc == "coupled":
        steps.append(["*STEP", "*COUPLED TEMPERATURE-DISPLACEMENT, STEADY STATE", "*BOUNDARY",
                      f"FIX, 11, 11, {fmt(rnd.uniform(0, 50))}", f"TIP, 11, 11, {fmt(rnd.uniform(100, 400))}"]
                     + outputs() + ["*END STEP"])
    elif proc == "dynamic":
        steps.append(["*STEP, INC=1000", "*DYNAMIC, DIRECT", "1.e-5, 1.e-4"] + cload + outputs() + ["*END STEP"])
    elif proc in ("modal_dynamic", "steady_state_dynamics"):
        steps.append(["*STEP", "*FREQUENCY, STORAGE=YES", "6", "*END STEP"])
        if proc == "modal_dynamic":
            body = ["*MODAL DYNAMIC", "1.e-5, 1.e-4", "*MODAL DAMPING", "1, 6, 0.02"]
        else:
            body = ["*STEADY STATE DYNAMICS", f"{fmt(rnd.uniform(1, 50))}, {fmt(rnd.uniform(500, 5000))}, 10",
                    "*MODAL DAMPING", "1, 6, 0.02"]
        steps.append(["*STEP"] + body + cload + outputs() + ["*END STEP"])
    return "\n".join(out + [l for s in steps for l in s]) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("--seed", type=int, default=20261127)
    ap.add_argument("--variants", type=int, default=1)
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    rows = []
    with open(a.out / "cases.jsonl", "w") as f:
        for elem, (kind, _, _) in ELEMS.items():
            for proc, kinds in PROCS.items():
                if kind not in kinds:
                    continue
                for v in range(a.variants):
                    cid = f"g_{elem.lower()}_{proc}_{v}"
                    rnd = random.Random(f"{a.seed}:{cid}")
                    (a.out / f"{cid}.inp").write_text(deck(elem, proc, rnd))
                    row = {"id": cid, "family": proc, "elem": elem, "proc": proc}
                    f.write(json.dumps(row) + "\n"); rows.append(row)
    print(f"{len(rows)} decks in {a.out}")


if __name__ == "__main__":
    main()
