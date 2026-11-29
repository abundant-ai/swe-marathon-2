"""Small structured-mesh writer for the control-group decks.

All meshes live on a "doubled" grid (2n+1 points per direction) so that
midside nodes of quadratic elements are grid points too.  Only nodes that
belong to at least one element are written.
"""


def fmt(x):
    s = "%.10g" % x
    return s if ("." in s or "e" in s) else s + "."


class Mesh:
    def __init__(self, n0=1, e0=1):
        self.nodes = {}      # id -> (x, y, z)
        self.elems = {}      # type -> list of (id, [nodes])
        self.order = []      # element types in first-use order
        self.n0, self.e0 = n0, e0
        self.next_e = e0

    def add_elem(self, etype, conn, eid=None):
        if eid is None:
            eid = self.next_e
        self.next_e = max(self.next_e, eid + 1)
        if etype not in self.elems:
            self.elems[etype] = []
            self.order.append(etype)
        self.elems[etype].append((eid, conn))
        return eid

    # ------------------------------------------------------------------ output
    def node_block(self, nset="NALL"):
        s = "*NODE,NSET=%s\n" % nset
        for i in sorted(self.nodes):
            x, y, z = self.nodes[i]
            s += "%d,%s,%s,%s\n" % (i, fmt(x), fmt(y), fmt(z))
        return s

    def elem_block(self, elset_for=None):
        s = ""
        for t in self.order:
            name = (elset_for or {}).get(t, "E" + t)
            s += "*ELEMENT,TYPE=%s,ELSET=%s\n" % (t, name)
            for eid, conn in self.elems[t]:
                line = "%d" % eid
                parts = [str(c) for c in conn]
                # max 16 entries per line incl. element number; continue lines
                first, rest = parts[:15], parts[15:]
                line += "," + ",".join(first)
                if rest:
                    line += ",\n" + ",".join(rest)
                s += line + "\n"
        return s


def nset(name, ids, per=10):
    ids = sorted(set(ids))
    s = "*NSET,NSET=%s\n" % name
    for i in range(0, len(ids), per):
        s += ",".join(str(x) for x in ids[i:i + per]) + ",\n"
    return s


def elset(name, ids, per=10):
    ids = sorted(set(ids))
    s = "*ELSET,ELSET=%s\n" % name
    for i in range(0, len(ids), per):
        s += ",".join(str(x) for x in ids[i:i + per]) + ",\n"
    return s


class Grid3:
    """Doubled 3D grid of a box [x0,x0+L]x[0,W]x[0,H] with nx,ny,nz cells."""

    def __init__(self, mesh, nx, ny, nz, L, W, H, x0=0.0, y0=0.0, z0=0.0, n0=None):
        self.m, self.nx, self.ny, self.nz = mesh, nx, ny, nz
        self.L, self.W, self.H = L, W, H
        self.x0, self.y0, self.z0 = x0, y0, z0
        self.n0 = mesh.n0 if n0 is None else n0
        self.Nx, self.Ny, self.Nz = 2 * nx + 1, 2 * ny + 1, 2 * nz + 1

    def nid(self, I, J, K):
        i = self.n0 + I + self.Nx * (J + self.Ny * K)
        if i not in self.m.nodes:
            self.m.nodes[i] = (self.x0 + self.L * I / (2 * self.nx),
                               self.y0 + self.W * J / (2 * self.ny),
                               self.z0 + self.H * K / (2 * self.nz))
        return i

    def maxid(self):
        return self.n0 + self.Nx * self.Ny * self.Nz

    def hex_corners(self, i, j, k):
        I, J, K = 2 * i, 2 * j, 2 * k
        c = [(I, J, K), (I + 2, J, K), (I + 2, J + 2, K), (I, J + 2, K),
             (I, J, K + 2), (I + 2, J, K + 2), (I + 2, J + 2, K + 2), (I, J + 2, K + 2)]
        return c

    def hexes(self, etype="C3D8"):
        ids = []
        quad = etype.startswith("C3D20")
        for k in range(self.nz):
            for j in range(self.ny):
                for i in range(self.nx):
                    c = self.hex_corners(i, j, k)
                    conn = [self.nid(*p) for p in c]
                    if quad:
                        edges = [(0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4),
                                 (0, 4), (1, 5), (2, 6), (3, 7)]
                        for a, b in edges:
                            p = tuple((c[a][d] + c[b][d]) // 2 for d in range(3))
                            conn.append(self.nid(*p))
                    ids.append(self.m.add_elem(etype, conn))
        return ids

    def tets(self, etype="C3D10"):
        quad = etype.startswith("C3D10")
        split = [(0, 1, 2, 6), (0, 2, 3, 6), (0, 3, 7, 6), (0, 7, 4, 6), (0, 4, 5, 6), (0, 5, 1, 6)]
        ids = []
        for k in range(self.nz):
            for j in range(self.ny):
                for i in range(self.nx):
                    c = self.hex_corners(i, j, k)
                    for t in split:
                        p = [c[q] for q in t]
                        # positive volume ordering (ccx: 1-2-3 counterclockwise seen from 4)
                        a = [p[1][d] - p[0][d] for d in range(3)]
                        b = [p[2][d] - p[0][d] for d in range(3)]
                        cc = [p[3][d] - p[0][d] for d in range(3)]
                        vol = (a[0] * (b[1] * cc[2] - b[2] * cc[1]) - a[1] * (b[0] * cc[2] - b[2] * cc[0])
                               + a[2] * (b[0] * cc[1] - b[1] * cc[0]))
                        if vol < 0:
                            p[1], p[2] = p[2], p[1]
                        conn = [self.nid(*q) for q in p]
                        if quad:
                            for a_, b_ in [(0, 1), (1, 2), (2, 0), (0, 3), (1, 3), (2, 3)]:
                                q = tuple((p[a_][d] + p[b_][d]) // 2 for d in range(3))
                                conn.append(self.nid(*q))
                        ids.append(self.m.add_elem(etype, conn))
        return ids

    def wedges(self, etype="C3D6"):
        quad = etype == "C3D15"
        ids = []
        for k in range(self.nz):
            for j in range(self.ny):
                for i in range(self.nx):
                    c = self.hex_corners(i, j, k)
                    for t in [(0, 1, 2, 4, 5, 6), (0, 2, 3, 4, 6, 7)]:
                        p = [c[q] for q in t]
                        conn = [self.nid(*q) for q in p]
                        if quad:
                            for a, b in [(0, 1), (1, 2), (2, 0), (3, 4), (4, 5), (5, 3), (0, 3), (1, 4), (2, 5)]:
                                q = tuple((p[a][d] + p[b][d]) // 2 for d in range(3))
                                conn.append(self.nid(*q))
                        ids.append(self.m.add_elem(etype, conn))
        return ids

    def face_nodes(self, axis, side):
        """Node ids on a boundary face (axis 0/1/2, side 0=min,1=max) among used nodes."""
        N = (self.Nx, self.Ny, self.Nz)[axis]
        val = 0 if side == 0 else N - 1
        out = []
        for K in range(self.Nz):
            for J in range(self.Ny):
                for I in range(self.Nx):
                    if (I, J, K)[axis] != val:
                        continue
                    i = self.n0 + I + self.Nx * (J + self.Ny * K)
                    if i in self.m.nodes:
                        out.append(i)
        return out

    def node_at(self, I, J, K):
        i = self.n0 + I + self.Nx * (J + self.Ny * K)
        return i if i in self.m.nodes else None


class Grid2:
    """Doubled 2D grid in a plane; coordinates (x,y) mapped via 'place'."""

    def __init__(self, mesh, nx, ny, L, W, x0=0.0, y0=0.0, z=0.0, n0=None, place=None):
        self.m, self.nx, self.ny, self.L, self.W = mesh, nx, ny, L, W
        self.x0, self.y0, self.z = x0, y0, z
        self.n0 = mesh.n0 if n0 is None else n0
        self.Nx, self.Ny = 2 * nx + 1, 2 * ny + 1
        self.place = place or (lambda x, y: (x, y, z))

    def nid(self, I, J):
        i = self.n0 + I + self.Nx * J
        if i not in self.m.nodes:
            self.m.nodes[i] = self.place(self.x0 + self.L * I / (2 * self.nx),
                                         self.y0 + self.W * J / (2 * self.ny))
        return i

    def maxid(self):
        return self.n0 + self.Nx * self.Ny

    def quads(self, etype, eid0=None):
        quad = etype[-1] in "8" or etype.endswith("8R")
        ids = []
        for j in range(self.ny):
            for i in range(self.nx):
                I, J = 2 * i, 2 * j
                c = [(I, J), (I + 2, J), (I + 2, J + 2), (I, J + 2)]
                conn = [self.nid(*p) for p in c]
                if quad:
                    for a, b in [(0, 1), (1, 2), (2, 3), (3, 0)]:
                        conn.append(self.nid((c[a][0] + c[b][0]) // 2, (c[a][1] + c[b][1]) // 2))
                ids.append(self.m.add_elem(etype, conn))
        return ids

    def tris(self, etype):
        quad = etype[-1] == "6"
        ids = []
        for j in range(self.ny):
            for i in range(self.nx):
                I, J = 2 * i, 2 * j
                c = [(I, J), (I + 2, J), (I + 2, J + 2), (I, J + 2)]
                for t in [(0, 1, 2), (0, 2, 3)]:
                    p = [c[q] for q in t]
                    conn = [self.nid(*q) for q in p]
                    if quad:
                        for a, b in [(0, 1), (1, 2), (2, 0)]:
                            conn.append(self.nid((p[a][0] + p[b][0]) // 2, (p[a][1] + p[b][1]) // 2))
                    ids.append(self.m.add_elem(etype, conn))
        return ids

    def edge_nodes(self, axis, side):
        N = (self.Nx, self.Ny)[axis]
        val = 0 if side == 0 else N - 1
        out = []
        for J in range(self.Ny):
            for I in range(self.Nx):
                if (I, J)[axis] != val:
                    continue
                i = self.n0 + I + self.Nx * J
                if i in self.m.nodes:
                    out.append(i)
        return out

    def node_at(self, I, J):
        i = self.n0 + I + self.Nx * J
        return i if i in self.m.nodes else None


STEEL = """*MATERIAL,NAME=STEEL
*ELASTIC
210000.,0.3
*DENSITY
7.85E-9
*EXPANSION
1.2E-5
"""

ALU = """*MATERIAL,NAME=ALU
*ELASTIC
70000.,0.33
*DENSITY
2.7E-9
*EXPANSION
2.3E-5
"""
