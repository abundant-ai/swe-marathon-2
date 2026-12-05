import gmsh, sys, math

REF = {'P': [(0, 0, 0)], 'L': [(0, 0, 0), (1, 0, 0)], 'T': [(0, 0, 0), (1, 0, 0), (0, 1, 0)], 'Q': [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], 'S': [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)], 'H': [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)], 'I': [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (0, 1, 1)], 'Y': [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0.5, 0.5, 1)]}
HO = {'L': [[(0, 1)]], 'T': [[(0, 1)], [(1, 2)], [(2, 0)]], 'Q': [[(0, 1)], [(1, 2)], [(2, 3)], [(3, 0)], [(0, 1, 2, 3)]], 'S': [[(0, 1)], [(1, 2)], [(2, 0)], [(3, 0)], [(3, 2)], [(3, 1)]], 'H': [[(0, 1)], [(0, 3)], [(0, 4)], [(1, 2)], [(1, 5)], [(2, 3)], [(2, 6)], [(3, 7)], [(4, 5)], [(4, 7)], [(5, 6)], [(6, 7)], [(0, 1, 2, 3)], [(0, 1, 5, 4)], [(0, 3, 7, 4)], [(1, 2, 6, 5)], [(2, 3, 7, 6)], [(4, 5, 6, 7)], [(0, 1, 2, 3, 4, 5, 6, 7)]], 'I': [[(0, 1)], [(0, 2)], [(0, 3)], [(1, 2)], [(1, 4)], [(2, 5)], [(3, 4)], [(3, 5)], [(4, 5)], [(0, 1, 4, 3)], [(0, 2, 5, 3)], [(1, 2, 5, 4)]], 'Y': [[(0, 1)], [(0, 3)], [(0, 4)], [(1, 2)], [(1, 4)], [(2, 3)], [(2, 4)], [(3, 4)], [(0, 1, 2, 3)]]}
DIM = {'P': 0, 'L': 1, 'T': 2, 'Q': 2, 'S': 3, 'H': 3, 'I': 3, 'Y': 3}
TYPES = {1: {"P": 15, "L": 1, "T": 2, "Q": 3, "S": 4, "H": 5, "I": 6, "Y": 7},
         2: {"L": 8, "T": 9, "Q": 10, "S": 11, "H": 12, "I": 13, "Y": 14}}


def nodes_of(g, order):
    n = list(REF[g])
    if order == 2:
        for (idx,) in HO[g]:
            n.append(tuple(sum(REF[g][i][c] for i in idx) / len(idx) for c in range(3)))
    return n


def build(geoms="PLTQSHIY", order=1, copies=2, name="mixed"):
    """A discrete model with `copies` elements of each type, one entity per type."""
    gmsh.model.add(name)
    nt, et = 1, 1
    for gi, g in enumerate(geoms):
        if order == 2 and g == "P":
            continue
        ent = gmsh.model.addDiscreteEntity(DIM[g])
        ntags, coords, etags, conn = [], [], [], []
        for k in range(copies):
            for (x, y, z) in nodes_of(g, order):
                ntags.append(nt); coords += [gi * 1.6 + x + 0.15 * k * y, k * 1.6 + y, z]; conn.append(nt); nt += 1
            etags.append(et); et += 1
        gmsh.model.mesh.addNodes(DIM[g], ent, ntags, coords)
        gmsh.model.mesh.addElementsByType(ent, TYPES[order][g], etags, conn)
    return nt - 1, et - 1


def fs(x, y, z, t=0):
    return math.sin(1.3 * x + 0.2 * t) + 0.5 * y * y - 0.7 * z + 0.3 * x * y + t


def fv(x, y, z, t=0):
    return [y - 0.2 * z + 0.1 * t, -x + 0.3 * t, 0.5 * z + 0.25 * x * y]


def ft(x, y, z, t=0):
    a, b, c = 1 + x, 0.3 * y + 0.1 * t, 0.5 + z * z
    d, e, f = 0.2 * x * y, 0.1 + 0.05 * z, -0.3 * x
    return [a, d, e, d, b, f, e, f, c]


F = {1: lambda x, y, z, t: [fs(x, y, z, t)], 3: fv, 9: ft}


def node_data(nc, t):
    tags, xyz, _ = gmsh.model.mesh.getNodes()
    return list(tags), [F[nc](xyz[3*i], xyz[3*i+1], xyz[3*i+2], t) for i in range(len(tags))]


def elem_data(nc, t):
    tags, out = [], []
    for ty in gmsh.model.mesh.getElementTypes():
        et, nt = gmsh.model.mesh.getElementsByType(ty)
        for e in et:
            _, en, _, _ = gmsh.model.mesh.getElement(e)
            c = [sum(gmsh.model.mesh.getNode(n)[0][i] for n in en) / len(en) for i in range(3)]
            tags.append(e); out.append(F[nc](*c, t))
    return tags, out


def elem_node_data(nc, t):
    tags, out = [], []
    for ty in gmsh.model.mesh.getElementTypes():
        et, nt = gmsh.model.mesh.getElementsByType(ty)
        for e in et:
            _, en, _, _ = gmsh.model.mesh.getElement(e)
            v = []
            for n in en:
                v += F[nc](*gmsh.model.mesh.getNode(n)[0], t)
            tags.append(e); out.append(v)
    return tags, out


def r(v):
    return "%.6g" % v if abs(v) > 1e-12 else "0"


def summary(tag):
    for s in range(int(gmsh.view.option.getNumber(tag, "NbTimeStep"))):
        try:
            dt, tags, data, time, nc = gmsh.view.getModelData(tag, s)
        except Exception as e:
            print("step", s, "error", e); continue
        print("step", s, dt, "time", r(time), "comps", nc, "n", len(tags),
              "sum", r(sum(sum(d) for d in data)), "first", [r(x) for x in (data[0] if len(data) else [])][:9])


def dump_list(tag, adaptive=False):
    types, nums, data = gmsh.view.getListData(tag, returnAdaptive=adaptive)
    for ty, n, d in zip(types, nums, data):
        print("list", ty, n, len(d), r(sum(d)), r(min(d)), r(max(d)))

gmsh.initialize(sys.argv)
gmsh.option.setNumber('General.Terminal', 1)
t = gmsh.view.add("sl2")
gmsh.view.setInterpolationMatrices(t, "Line", 3, [0, -0.5, 0.5, 0, 0.5, 0.5, 1, 0, -1], [0, 0, 0, 1, 0, 0, 2, 0, 0])
gmsh.view.addListData(t, "SL", 2, [-2, 3, -1, 9, 14, 12.5, 0, 0, 0, 1, 3.5, -1,
                                   3, 5, 5, 12.5, 11, 9, 0, 0, 0, -1, 2, 0.5])
q = gmsh.view.add("q2geo")
F = [0, 0, 0.25, 0, 0, -0.25, -0.25, 0, 0.25, 0, 0, 0.25, 0, 0, -0.25, 0.25, 0, -0.25,
     0, 0, 0.25, 0, 0, 0.25, 0.25, 0, 0.25, 0, 0, 0.25, 0, 0, 0.25, -0.25, 0, -0.25,
     0, 0, -0.5, 0.5, 0, 0.5, 0, -0.5, 0, 0, 0.5, -0.5, 0, 0.5, 0, -0.5, 0, 0,
     0, 0, -0.5, 0.5, 0, -0.5, 0, 0.5, 0, 0, 0.5, -0.5, 0, -0.5, 0, 0.5, 0, 0, 1, -1, 1, -1, 0, 0, 0, 0, 0]
Pm = [0, 0, 0, 2, 0, 0, 2, 2, 0, 0, 2, 0, 1, 0, 0, 2, 1, 0, 1, 2, 0, 0, 1, 0, 1, 1, 0]
gmsh.view.setInterpolationMatrices(q, "Quadrangle", 9, F, Pm, 9, F, Pm)
gmsh.view.addListData(q, "SQ", 1, [0, 1, 1, 0, 0.5, 1.1, 0.5, -0.1, 0.5,
                                   0, 0, 1, 1, -0.1, 0.5, 1.1, 0.5, 0.5,
                                   0, 0, 0, 0, 0, 0, 0, 0, 0,
                                   1, 1, 1, 1, 3, 3, 3, 3, -3])
try:
    gmsh.view.setInterpolationMatrices(q, "Bogus", 1, [1], [0, 0, 0])
except Exception as e:
    print("error:", e)
for tg in (t, q):
    gmsh.view.option.setNumber(tg, "MaxRecursionLevel", 3)
    gmsh.view.option.setNumber(tg, "TargetError", 1e-3)
    gmsh.view.option.setNumber(tg, "AdaptVisualizationGrid", 1)
    dump_list(tg, adaptive=True)
    dump_list(tg)
    gmsh.view.write(tg, "v%d.msh" % tg)

gmsh.finalize()
