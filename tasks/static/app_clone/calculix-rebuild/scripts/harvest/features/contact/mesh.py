"""Small structured solid meshes for the contact/constraint decks.

block(m, x0,x1, y0,y1, z0,z1, nx,ny,nz, etype, elset) adds a brick meshed with hexahedra
(C3D8*, C3D20*), wedges (C3D6, C3D15) or tetrahedra (C3D4, C3D10) and returns a dict with
face lists for *SURFACE ('S1' z-, 'S2' z+, 'S3' y-, 'S4' x+, 'S5' y+, 'S6' x- -- the brick
sides, each a list of (element, face label)) and node lists ('zmin', 'zmax', 'xmin',
'xmax', 'ymin', 'ymax', 'all'). Node and element numbers continue from the mesh.
"""

FACES = {
    8: [(1, 2, 3, 4), (5, 8, 7, 6), (1, 5, 6, 2), (2, 6, 7, 3), (3, 7, 8, 4), (4, 8, 5, 1)],
    4: [(1, 2, 3), (1, 4, 2), (2, 4, 3), (3, 4, 1)],
    6: [(1, 2, 3), (4, 5, 6), (1, 2, 5, 4), (2, 3, 6, 5), (3, 1, 4, 6)],
}
HEX_EDGES = [(1, 2), (2, 3), (3, 4), (4, 1), (5, 6), (6, 7), (7, 8), (8, 5), (1, 5), (2, 6), (3, 7), (4, 8)]
TET_EDGES = [(1, 2), (2, 3), (3, 1), (1, 4), (2, 4), (3, 4)]
WED_EDGES = [(1, 2), (2, 3), (3, 1), (4, 5), (5, 6), (6, 4), (1, 4), (2, 5), (3, 6)]


class Mesh:
    def __init__(self):
        self.nodes = {}          # id -> (x, y, z)
        self.elems = []          # (etype, elset, id, [nodes])
        self.nn = 0
        self.ne = 0

    def node(self, x, y, z):
        self.nn += 1
        self.nodes[self.nn] = (x, y, z)
        return self.nn

    def text(self, nset="NALL"):
        out = ["*NODE,NSET=%s" % nset]
        for i, (x, y, z) in sorted(self.nodes.items()):
            out.append("%d,%.10g,%.10g,%.10g" % (i, x, y, z))
        byt = {}
        for et, es, i, con in self.elems:
            byt.setdefault((et, es), []).append((i, con))
        for (et, es), lst in byt.items():
            out.append("*ELEMENT,TYPE=%s,ELSET=%s" % (et, es))
            for i, con in lst:
                s = [str(i)] + [str(c) for c in con]
                line = ",".join(s[:16])
                if len(s) > 16:
                    line += ",\n" + ",".join(s[16:])
                out.append(line)
        return "\n".join(out) + "\n"


def nset_text(name, nodes, keep_order=False):
    out = ["*NSET,NSET=%s" % name]
    nodes = list(nodes) if keep_order else sorted(set(nodes))
    for i in range(0, len(nodes), 10):
        out.append(",".join(str(n) for n in nodes[i:i + 10]) + ",")
    return "\n".join(out) + "\n"


def elset_text(name, els):
    out = ["*ELSET,ELSET=%s" % name]
    els = sorted(set(els))
    for i in range(0, len(els), 10):
        out.append(",".join(str(n) for n in els[i:i + 10]) + ",")
    return "\n".join(out) + "\n"


def surf_text(name, pairs):
    out = ["*SURFACE,NAME=%s" % name]
    for e, f in pairs:
        out.append("%d,%s" % (e, f))
    return "\n".join(out) + "\n"


def nsurf_text(name, nodes):
    out = ["*SURFACE,NAME=%s,TYPE=NODE" % name]
    for n in sorted(set(nodes)):
        out.append(str(n))
    return "\n".join(out) + "\n"


def _vol(m, a, b, c, d):
    p = [m.nodes[n] for n in (a, b, c, d)]
    u = [p[1][i] - p[0][i] for i in range(3)]
    v = [p[2][i] - p[0][i] for i in range(3)]
    w = [p[3][i] - p[0][i] for i in range(3)]
    return (u[0] * (v[1] * w[2] - v[2] * w[1]) - u[1] * (v[0] * w[2] - v[2] * w[0])
            + u[2] * (v[0] * w[1] - v[1] * w[0]))


def block(m, x0, x1, y0, y1, z0, z1, nx, ny, nz, etype="C3D8", elset="EALL", xfun=None):
    et0 = etype[1:] if etype[0] in "DF" else etype
    base = et0[:5] if et0.startswith("C3D1") else et0[:4]
    kind = {"C3D8": 8, "C3D2": 8, "C3D4": 4, "C3D1": 4, "C3D6": 6}[base[:4]]
    if et0.startswith("C3D15"):
        kind = 6
    quad = et0.startswith(("C3D20", "C3D10", "C3D15"))
    ids = {}
    pc = {}      # parametric (unmapped) coordinates, used for side detection
    for kk in range(nz + 1):
        for j in range(ny + 1):
            for i in range(nx + 1):
                x = x0 + (x1 - x0) * i / nx
                y = y0 + (y1 - y0) * j / ny
                z = z0 + (z1 - z0) * kk / nz
                n = m.node(*(xfun(x, y, z) if xfun else (x, y, z)))
                pc[n] = (x, y, z)
                ids[(i, j, kk)] = n
    mid = {}

    def midnode(a, b):
        key = (min(a, b), max(a, b))
        if key not in mid:
            p = tuple((pc[a][t_] + pc[b][t_]) / 2 for t_ in range(3))
            n = m.node(*(xfun(*p) if xfun else p))
            pc[n] = p
            mid[key] = n
        return mid[key]

    els = []
    for c in range(nz):
        for b in range(ny):
            for a in range(nx):
                h = [ids[p] for p in [(a, b, c), (a + 1, b, c), (a + 1, b + 1, c), (a, b + 1, c),
                                      (a, b, c + 1), (a + 1, b, c + 1), (a + 1, b + 1, c + 1), (a, b + 1, c + 1)]]
                if kind == 8:
                    cells = [h]
                elif kind == 6:
                    cells = [[h[0], h[1], h[2], h[4], h[5], h[6]], [h[0], h[2], h[3], h[4], h[6], h[7]]]
                else:  # Kuhn subdivision along the 0-6 diagonal: conforming between cells
                    paths = [(1, 2), (1, 5), (3, 2), (3, 7), (4, 5), (4, 7)]
                    cells = []
                    for p, q in paths:
                        t = [h[0], h[p], h[q], h[6]]
                        if _vol(m, *t) < 0:
                            t = [t[0], t[2], t[1], t[3]]
                        cells.append(t)
                for con in cells:
                    if quad:
                        edges = {8: HEX_EDGES, 4: TET_EDGES, 6: WED_EDGES}[kind]
                        con = con + [midnode(con[p - 1], con[q - 1]) for p, q in edges]
                    m.ne += 1
                    m.elems.append((etype, elset, m.ne, con))
                    els.append((m.ne, con, kind))
    lo = (x0, y0, z0)
    hi = (x1, y1, z1)
    tol = 1e-9

    def on(n, axis, val):
        return abs(pc[n][axis] - val) < tol + 1e-6 * abs(val)

    faces = {f: [] for f in ("S1", "S2", "S3", "S4", "S5", "S6")}
    side = {"S1": (2, lo[2]), "S2": (2, hi[2]), "S3": (1, lo[1]), "S4": (0, hi[0]),
            "S5": (1, hi[1]), "S6": (0, lo[0])}
    for e, con, kd in els:
        for fi, fn in enumerate(FACES[kd]):
            nodes = [con[k - 1] for k in fn]
            for s, (ax, val) in side.items():
                if all(on(n, ax, val) for n in nodes):
                    faces[s].append((e, "S%d" % (fi + 1)))
    allnodes = list(ids.values()) + list(mid.values())
    N = {"all": allnodes}
    for s, key in (("S1", "zmin"), ("S2", "zmax"), ("S3", "ymin"), ("S4", "xmax"), ("S5", "ymax"),
                   ("S6", "xmin")):
        ns = set()
        for e, f in faces[s]:
            con = [c for (ee, c, kd) in els if ee == e][0]
            kd = [kd for (ee, c, kd) in els if ee == e][0]
            fn = FACES[kd][int(f[1:]) - 1]
            corner = [con[k - 1] for k in fn]
            ns.update(corner)
            if quad:
                for i in range(len(corner)):
                    a, b = corner[i], corner[(i + 1) % len(corner)]
                    ek = (min(a, b), max(a, b))
                    if ek in mid:
                        ns.add(mid[ek])
        N[key] = sorted(ns)
    return {"faces": faces, "nodes": N, "elems": [e for e, c, k in els], "ids": ids}




def block2d(m, x0, x1, y0, y1, nx, ny, etype="CPE4", elset="EALL"):
    """quadrilaterals in the x-y plane (CPE*, CPS*, CAX*); faces: S1 y-, S2 x+, S3 y+, S4 x-"""
    quad = etype[3] == "8"
    ids = {}
    for j in range(ny + 1):
        for i in range(nx + 1):
            ids[(i, j)] = m.node(x0 + (x1 - x0) * i / nx, y0 + (y1 - y0) * j / ny, 0.0)
    mid = {}

    def midnode(a, b):
        key = (min(a, b), max(a, b))
        if key not in mid:
            pa, pb = m.nodes[a], m.nodes[b]
            mid[key] = m.node(*[(pa[t] + pb[t]) / 2 for t in range(3)])
        return mid[key]
    faces = {"ymin": [], "xmax": [], "ymax": [], "xmin": []}
    nodes = {"ymin": set(), "xmax": set(), "ymax": set(), "xmin": set()}
    els = []
    for b in range(ny):
        for a in range(nx):
            con = [ids[(a, b)], ids[(a + 1, b)], ids[(a + 1, b + 1)], ids[(a, b + 1)]]
            if quad:
                con += [midnode(con[0], con[1]), midnode(con[1], con[2]), midnode(con[2], con[3]),
                        midnode(con[3], con[0])]
            m.ne += 1
            m.elems.append((etype, elset, m.ne, con))
            els.append(m.ne)
            for cond, key, f, idx in ((b == 0, "ymin", "S1", (0, 1, 4)), (a == nx - 1, "xmax", "S2", (1, 2, 5)),
                                      (b == ny - 1, "ymax", "S3", (2, 3, 6)), (a == 0, "xmin", "S4", (3, 0, 7))):
                if cond:
                    faces[key].append((m.ne, f))
                    nodes[key].update(con[k] for k in idx if k < len(con))
    N = {k: sorted(v) for k, v in nodes.items()}
    N["all"] = list(ids.values()) + list(mid.values())
    return {"faces": faces, "nodes": N, "elems": els}
