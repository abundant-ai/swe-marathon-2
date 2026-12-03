"""cgx_gap, area geo: geometry and meshing commands that the graded cases leave unexecuted.

split of tet/te10 meshes by plane shapes, faces and surfaces (pre_split element branch,
genSplitTrias), split of bodies, spline lines and surface sets (splitLine, body separation),
block meshing of several adjacent bodies (thread_genNodeFromBody neighbour search), one-element
triangle surfaces and unstructured meshing with lcmb edges (meshSurf, mesh_tr3u), surfaces on a
torus shape (torusToNurs, makeTorus), volume/area of every element type (pre_volu, pre_area,
shapeFunctions), NURBS sweeps (swep ... n: piaFitting, rotateBSpline), sweeps of quadratic shells
and nodes, copies of results (copyDatasetToNodes) and mirrored linear meshes (copy_set), nurs from
2/3/5-edge surfaces (pre_nurs), merging of duplicated parts (mergEntity), projections onto
rotational line sets (pre_proj rad), deletions (pre_del), bodies with lcmb edges (body_).

Meshes that cgx cannot generate in batch mode (tets, wedges) are written here as small ccx decks
(read with `read x.inp`).
"""
import itertools


# ----------------------------------------------------------------------------- mesh writer
class Mesh:
    """Tiny ccx mesh builder with node de-duplication and midside nodes."""

    def __init__(self):
        self.nodes = {}      # key -> id
        self.coords = []     # id-1 -> (x, y, z)
        self.groups = []     # (ccx type, elset, [conn])

    def n(self, x, y, z):
        k = (round(x, 6), round(y, 6), round(z, 6))
        if k not in self.nodes:
            self.coords.append(k)
            self.nodes[k] = len(self.coords)
        return self.nodes[k]

    def mid(self, a, b):
        pa, pb = self.coords[a - 1], self.coords[b - 1]
        return self.n(*[(u + v) / 2 for u, v in zip(pa, pb)])

    def add(self, typ, elset, conn):
        for g in self.groups:
            if g[0] == typ and g[1] == elset:
                g[2].append(conn)
                return
        self.groups.append((typ, elset, [conn]))

    def inp(self, title):
        out = [f"** {title}", "*NODE, NSET=NALL"]
        out += [f"{i + 1}, {x:.6g}, {y:.6g}, {z:.6g}" for i, (x, y, z) in enumerate(self.coords)]
        e = 0
        for typ, elset, conns in self.groups:
            out.append(f"*ELEMENT, TYPE={typ}, ELSET={elset}")
            for c in conns:
                e += 1
                row = [str(e)] + [str(v) for v in c]
                # ccx continuation lines: at most 16 entries per line
                lines = [", ".join(row[:16])]
                rest = row[16:]
                while rest:
                    lines[-1] += ","
                    lines.append(", ".join(rest[:15]))
                    rest = rest[15:]
                out += lines
        return "\n".join(out) + "\n"


def _vol(m, a, b, c, d):
    p = [m.coords[i - 1] for i in (a, b, c, d)]
    u = [p[1][i] - p[0][i] for i in range(3)]
    v = [p[2][i] - p[0][i] for i in range(3)]
    w = [p[3][i] - p[0][i] for i in range(3)]
    return (u[0] * (v[1] * w[2] - v[2] * w[1]) - u[1] * (v[0] * w[2] - v[2] * w[0])
            + u[2] * (v[0] * w[1] - v[1] * w[0]))


def hexnodes(m, x0, y0, z0, h):
    return [m.n(x0 + dx * h, y0 + dy * h, z0 + dz * h) for dz in (0, 1)
            for dx, dy in ((0, 0), (1, 0), (1, 1), (0, 1))]


def tet_box(m, nx, ny, nz, h, quad=False, elset="TETS", origin=(0, 0, 0)):
    """Conforming Kuhn subdivision: 6 tets per cube."""
    typ = "C3D10" if quad else "C3D4"
    for i, j, k in itertools.product(range(nx), range(ny), range(nz)):
        x0, y0, z0 = origin[0] + i * h, origin[1] + j * h, origin[2] + k * h
        for perm in itertools.permutations(range(3)):
            off = [0, 0, 0]
            pts = [m.n(x0, y0, z0)]
            for ax in perm:
                off[ax] += 1
                pts.append(m.n(x0 + off[0] * h, y0 + off[1] * h, z0 + off[2] * h))
            a, b, c, d = pts
            if _vol(m, a, b, c, d) < 0:
                b, c = c, b
            conn = [a, b, c, d]
            if quad:
                conn += [m.mid(a, b), m.mid(b, c), m.mid(c, a), m.mid(a, d), m.mid(b, d), m.mid(c, d)]
            m.add(typ, elset, conn)


def hex_box(m, nx, ny, nz, h, quad=False, elset="HEXS", origin=(0, 0, 0)):
    typ = "C3D20" if quad else "C3D8"
    for i, j, k in itertools.product(range(nx), range(ny), range(nz)):
        c = hexnodes(m, origin[0] + i * h, origin[1] + j * h, origin[2] + k * h, h)
        if quad:
            pairs = [(0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4),
                     (0, 4), (1, 5), (2, 6), (3, 7)]
            c = c + [m.mid(c[a], c[b]) for a, b in pairs]
        m.add(typ, elset, c)


def penta_box(m, nx, ny, nz, h, quad=False, elset="PENTS", origin=(0, 0, 0)):
    typ = "C3D15" if quad else "C3D6"
    for i, j, k in itertools.product(range(nx), range(ny), range(nz)):
        c = hexnodes(m, origin[0] + i * h, origin[1] + j * h, origin[2] + k * h, h)
        for t in ((0, 1, 2), (0, 2, 3)):
            w = [c[t[0]], c[t[1]], c[t[2]], c[t[0] + 4], c[t[1] + 4], c[t[2] + 4]]
            if quad:
                pairs = [(0, 1), (1, 2), (2, 0), (3, 4), (4, 5), (5, 3), (0, 3), (1, 4), (2, 5)]
                w = w + [m.mid(w[a], w[b]) for a, b in pairs]
            m.add(typ, elset, w)


def sheet(m, o, u, v, nu, nv, kind, elset):
    """Shell sheet over the parallelogram o + s*u + t*v: kind S3, S6, S4 or S8."""
    P = lambda s, t: m.n(*[o[i] + s / nu * u[i] + t / nv * v[i] for i in range(3)])
    for s, t in itertools.product(range(nu), range(nv)):
        q = [P(s, t), P(s + 1, t), P(s + 1, t + 1), P(s, t + 1)]
        if kind in ("S4", "S8"):
            c = q + ([m.mid(q[0], q[1]), m.mid(q[1], q[2]), m.mid(q[2], q[3]), m.mid(q[3], q[0])]
                     if kind == "S8" else [])
            m.add(kind, elset, c)
        else:
            for tri in ((q[0], q[1], q[2]), (q[0], q[2], q[3])):
                c = list(tri)
                if kind == "S6":
                    c += [m.mid(tri[0], tri[1]), m.mid(tri[1], tri[2]), m.mid(tri[2], tri[0])]
                m.add(kind, elset, c)


# ----------------------------------------------------------------------------- block geometry
def blocks(cells, h=1.0, div=2, prefix=""):
    """fbd text for unit cubes `cells` (set of (i,j,k)) sharing points, lines and surfaces."""
    pts, lines, surfs, out = {}, {}, {}, []

    def P(i, j, k):
        if (i, j, k) not in pts:
            pts[(i, j, k)] = f"{prefix}P{i}{j}{k}"
            out.append(f"pnt {pts[(i, j, k)]} {i * h:g} {j * h:g} {k * h:g}")
        return pts[(i, j, k)]

    def L(a, b):
        key = tuple(sorted((a, b)))
        if key not in lines:
            lines[key] = f"{prefix}L{len(lines) + 1}"
            out.append(f"line {lines[key]} {P(*key[0])} {P(*key[1])} {div}")
        return lines[key], ("+" if key[0] == a else "-")

    def S(corners):
        key = tuple(sorted(corners))
        if key not in surfs:
            name = f"{prefix}S{len(surfs) + 1}"
            edges = []
            for a, b in zip(corners, corners[1:] + corners[:1]):
                ln, sg = L(a, b)
                edges.append(f"{sg} {ln}")
            out.append(f"gsur {name} + BLEND " + " ".join(edges))
            surfs[key] = name
        return surfs[key]

    for n, (i, j, k) in enumerate(sorted(cells)):
        c = [(i + dx, j + dy, k + dz) for dz in (0, 1) for dx, dy in ((0, 0), (1, 0), (1, 1), (0, 1))]
        faces = [[c[0], c[3], c[2], c[1]], [c[4], c[5], c[6], c[7]], [c[0], c[1], c[5], c[4]],
                 [c[1], c[2], c[6], c[5]], [c[2], c[3], c[7], c[6]], [c[3], c[0], c[4], c[7]]]
        names = [S(f) for f in faces]
        out.append(f"gbod {prefix}B{n + 1} NORM " + " ".join(f"+ {s}" for s in names))
    return "\n".join(out) + "\n"


# ----------------------------------------------------------------------------- inputs
def tet_mesh(quad, sheet_kind=None):
    m = Mesh()
    tet_box(m, 4, 2, 2, 0.5, quad=quad)
    if sheet_kind:
        # an oblique cutting sheet through the middle of the box, separate nodes
        for kind in sheet_kind:
            sheet(m, (0.88, -0.2, -0.2), (0.25, 1.4, 0.0), (0.12, 0.0, 1.4), 3, 3, kind, "SHEET")
    return m.inp("tets " + ("C3D10" if quad else "C3D4"))


def mixed_mesh(quad):
    m = Mesh()
    hex_box(m, 2, 1, 1, 1.0, quad=quad, elset="HEXS")
    penta_box(m, 2, 1, 1, 1.0, quad=quad, elset="PENTS", origin=(0, 1, 0))
    tet_box(m, 2, 1, 1, 1.0, quad=quad, elset="TETS", origin=(0, 2, 0))
    sheet(m, (3, 0, 0), (2, 0, 0), (0, 1, 0), 2, 1, "S8" if quad else "S4", "QUADS")
    sheet(m, (3, 1, 0), (2, 0, 0), (0, 1, 0), 2, 1, "S6" if quad else "S3", "TRIS")
    return m.inp("mixed " + ("quadratic" if quad else "linear") + " element types")


def shell_mesh():
    m = Mesh()
    sheet(m, (0, 0, 0), (2, 0, 0), (0, 1, 0), 2, 1, "S8", "QUADS")
    sheet(m, (0, 1, 0), (2, 0, 0), (0, 1, 0), 2, 1, "S6", "TRIS")
    return m.inp("quadratic shells for sweeping")


TET4 = {"xg_geo_tet4.inp": tet_mesh(False)}
TET10 = {"xg_geo_tet10.inp": tet_mesh(True)}
TET4S = {"xg_geo_tet4s.inp": tet_mesh(False, ("S3", "S8"))}
TET10S = {"xg_geo_tet10s.inp": tet_mesh(True, ("S6",))}
MIXL = {"xg_geo_mixl.inp": mixed_mesh(False)}
MIXQ = {"xg_geo_mixq.inp": mixed_mesh(True)}
SHQ = {"xg_geo_shq.inp": shell_mesh()}

# plane shape crossing the 2x1x1 tet box obliquely (no node in the plane)
OBLIQUE = """pnt a1 0.83 0 0
pnt a2 1.07 1 0
pnt a3 0.91 0 1
shpe HP pln a1 a2 a3
"""
# plane x=1: runs through a layer of nodes (collapsed-node cases)
NODAL = """pnt a1 1 0 0
pnt a2 1 1 0
pnt a3 1 0 1
shpe HP pln a1 a2 a3
"""
# plane x+z=1: through grid nodes and along element edges
DIAG = """pnt a1 1 0 0
pnt a2 1 1 0
pnt a3 0 0 1
shpe HP pln a1 a2 a3
"""

SPLIT_REPORT = """prnt se
volu tsplit
volu +etop
volu +ebot
seta fall n all
comp fall f
area fall
send all abq
"""

# torus: centre o, axis o-oz, radius 10 at o, tube radius 2; a patch phi 0..60, theta -60..60
TORUS = """pnt o 0 0 0
pnt oz 0 0 5
shpe TOR tor o 10. oz 2.
pnt t1 11 0 -1.7320508
pnt t2 11 0 1.7320508
pnt t3 5.5 9.5262794 1.7320508
pnt t4 5.5 9.5262794 -1.7320508
pnt t5 12 0 0
pnt t6 6 10.392305 0
pnt cl 0 0 -1.7320508
pnt cu 0 0 1.7320508
pnt c1 10 0 0
pnt c2 5 8.6602540 0
line u1 t1 t5 c1 4
line u2 t5 t2 c1 4
lcmb U + u1 + u2
line v1 t2 t3 cu 6
line w1 t3 t6 c2 4
line w2 t6 t4 c2 4
lcmb W + w1 + w2
line v2 t4 t1 cl 6
gsur T1 + TOR + U + v1 + W + v2
"""


# ----------------------------------------------------------------------------- cases
def add(case):
    # --- split of tet meshes (pre_split element branch, genSplitTrias) ---------------------
    for nm, inp, plane in (("split_tet4_oblique", TET4, OBLIQUE), ("split_tet4_nodal", TET4, NODAL),
                           ("split_tet4_diag", TET4, DIAG), ("split_tet10_oblique", TET10, OBLIQUE),
                           ("split_tet10_nodal", TET10, NODAL), ("split_tet10_diag", TET10, DIAG)):
        fn = next(iter(inp))
        case(nm, f"read {fn}\n" + plane + "seta tets e TETS\nsplit tets HP\n" + SPLIT_REPORT, files=inp)

    # only mark the elements a split would cut ('e')
    case("split_tet_mark", "read xg_geo_tet10.inp\n" + OBLIQUE + """seta tsplit e TETS
split tsplit HP e
prnt se
prnt se +eorig
send +eorig abq names
""", files=TET10)

    # split by element faces of a shell sheet (tri3 + quad8 faces, tri6 faces)
    case("split_tet4_by_faces", """read xg_geo_tet4s.inp
seta cut e SHEET
comp cut do
seta tsplit e TETS
split tsplit cut
prnt se
volu +etop
volu +ebot
send tsplit abq
""", files=TET4S)
    case("split_tet10_by_faces", """read xg_geo_tet10s.inp
seta cut e SHEET
comp cut do
seta tsplit e TETS
split tsplit cut
prnt se
volu +etop
volu +ebot
send tsplit abq
""", files=TET10S)

    # split by a geometric surface (target set with a surface, filled before splitting)
    case("split_tet10_by_surf", """read xg_geo_tet10.inp
pnt q1 0.9 -0.3 -0.3
pnt q2 1.2 1.3 -0.3
pnt q3 1.1 1.3 1.3
pnt q4 0.8 -0.3 1.3
line m1 q1 q2 3
line m2 q2 q3 3
line m3 q3 q4 3
line m4 q4 q1 3
gsur CUT + BLEND + m1 + m2 + m3 + m4
seta knife s CUT
seta tsplit e TETS
split tsplit knife
prnt se
volu +etop
volu +ebot
send tsplit abq
""", files=TET10)

    # --- split of geometry: a body, surfaces with 'nos', lines of every type -------------
    blk = blocks({(0, 0, 0), (1, 0, 0)}, div=2)
    case("split_body_plane", blocks({(0, 0, 0)}, h=2.0, div=4) + """pnt c1 0.7 -1 -1
pnt c2 0.7 3 -1
pnt c3 0.7 -1 3
shpe HX pln c1 c2 c3
seta part b B1
split part HX
prnt b
prnt s
prnt se
elty all he8
mesh all
prnt in
send all fbd
send all abq
""")
    case("split_surf_nos", blk + """pnt c1 0.4 -1 -1
pnt c2 1.6 2 -1
pnt c3 0.4 -1 2
shpe HX pln c1 c2 c3
seta sf s S2 S3 S4
seta cutter sh HX
split sf cutter nos
prnt s
prnt l
elty all qu4
mesh sf
prnt in
send all fbd
""")
    case("split_lines", """pnt p1 0 0 0
pnt p2 4 0 0
pnt s1 1 1 0
pnt s2 2 1.5 0
pnt s3 3 1 0
seqa SQ pnt s1 s2 s3
line SP p1 p2 SQ 12
pnt q1 0 3 0
pnt q2 4 3 0
pnt qc 2 3 0
pnt q3 0 5 0
pnt q4 4 7 0
line ST q3 q4 8
line AR q1 q2 qc 8
pnt m1 2.1 1.48 0
split SP m1
prnt l
pnt k1 2.6 -10 -1
pnt k2 2.6 10 -1
pnt k3 2.6 -10 1
shpe HK pln k1 k2 k3
seta ln l AR ST
split ln HK
prnt l
prnt p
prnt se
send all fbd
""")
    case("split_surf_by_surf", blk + """pnt q1 0.5 -0.5 -0.5
pnt q2 1.5 -0.5 -0.5
pnt q3 1.5 1.5 1.5
pnt q4 0.5 1.5 1.5
line n1 q1 q2 2
line n2 q2 q3 2
line n3 q3 q4 2
line n4 q4 q1 2
gsur KN + BLEND + n1 + n2 + n3 + n4
seta knife s KN
seta sf s S1 S2 S3 S4
split sf knife
prnt s
prnt l
prnt se
send all fbd
""")

    # --- block meshing of several adjacent bodies (cfd blocks with neighbours) --------------
    cross = blocks({(1, 0, 0), (0, 0, 0), (2, 0, 0), (1, 1, 0), (1, 0, 1)}, div=2)
    case("mesh_block_multi", cross + """elty all he8
mesh all block
prnt in
prnt se
send all abq
""")
    case("mesh_he20_multi", cross + """div all 3
elty all he20
mesh all
prnt in
volu all
send all abq
""")

    # --- surfaces meshed with exactly one triangle, unstructured meshes with lcmb edges ------
    case("mesh_tri_single", """pnt p1 0 0 0
pnt p2 1 0 0
pnt p3 0 1 0
pnt p4 2 0 0
pnt p5 3 0 0
pnt p6 2 1 0
pnt p7 4 0 0
pnt p8 5 0 0
pnt p9 4 1 0
pnt pm 4.5 0.5 0
line a1 p1 p2 1
line a2 p2 p3 1
line a3 p3 p1 1
gsur T3 + BLEND + a1 + a2 + a3
line b1 p4 p5 2
line b2 p5 p6 2
line b3 p6 p4 2
gsur T6 + BLEND + b1 + b2 + b3
line c1 p7 p8 1
line c2 p8 pm 1
line c3 pm p9 1
lcmb CC + c2 + c3
line c4 p9 p7 1
gsur TC + BLEND + c1 + CC + c4
seta ST3 s T3
seta ST6 s T6
seta STC s TC
elty ST3 tr3
elty ST6 tr6
elty STC tr3
mesh all
prnt in
seta fall n all
comp fall f
area fall
send all abq
""")
    case("mesh_tr3u_lcmb", """asgn thrds 1
pnt p1 0 0 0
pnt p2 1 0 0
pnt p3 2 0 0
pnt p4 2 1 0
pnt p5 0 1 0
line l1 p1 p2 5
line l2 p2 p3 3
lcmb CB + l1 + l2
line l3 p3 p4 4
line l4 p4 p5 8
line l5 p5 p1 4
gsur PL + BLEND + CB + l3 + l4 + l5
seta SPL s PL
elty SPL tr3u
mesh SPL
prnt in
seta fall n all
comp fall f
area fall
del mesh
elty SPL tr6u 0.7
mesh SPL
prnt in
seta fall2 n all
comp fall2 f
area fall2
send all abq
""")

    # --- surfaces on a torus shape (torusToNurs, makeTorus) -------------------------------
    case("mesh_torus_qu4", TORUS + """elty all qu4
mesh all
prnt in
prnt sh
seta fall n all
comp fall f
area fall
send all abq
""")
    case("mesh_torus_tr3u", TORUS + """elty all tr3u
mesh all
prnt in
seta fall n all
comp fall f
area fall
send T1 fbd
""")

    # --- volume and area of every element type ------------------------------------------
    for q in (False, True):
        inp = MIXQ if q else MIXL
        fn = next(iter(inp))
        case("volu_area_" + ("quad" if q else "lin"), f"""read {fn}
volu HEXS
volu PENTS
volu TETS
volu all
seta fq n QUADS
comp fq f
area fq
seta ft n TRIS
comp ft f
area ft
seta fv n HEXS PENTS TETS
comp fv f
area fv
prnt se
""", files=inp)

    # --- swep: NURBS from rotated/translated profiles, quadratic shells, nodes ------------
    case("swep_rot_nurbs", """pnt p0 0 0 0
pnt px 1 0 0
pnt a1 0 1 0
pnt a2 1 1.5 0
pnt a3 2 1.2 0
pnt a4 3 1 0
pnt a5 4 1 0
pnt ac 3.5 0.6 0
seqa SQ pnt a2
line l1 a1 a3 SQ 6
line l2 a3 a4 4
line l3 a4 a5 ac 4
seta prof l l1 l2 l3
comp prof do
swep prof ring rot x 90 6 n
prnt S
prnt s
prnt se ring
pnt b1 0 3 0
pnt b2 2 4 0
pnt b3 4 3 0
seqa SB pnt b2
line k1 b1 b3 SB 8
seta pr2 l k1
comp pr2 do
swep pr2 rg2 rot p0 px 60 4 n
prnt S
elty all qu4
mesh all
prnt in
send all fbd
""")
    case("swep_shell_quad", "read xg_geo_shq.inp\n" + """seta sh e all
swep sh top tra 0 0 0.5 2
prnt in
volu all
seta ns n 1 2 3
swep ns nl rot x 30 3
prnt l
prnt p
seta s2 e QUADS
swep s2 ring rot y 45 2 a
prnt in
prnt se
send all abq
""", files=SHQ)

    # --- copy: results (tensor/vector rotation, mirror), linear meshes, lcmb and nurbs -----
    case("copy_results_rot_mir", """read cant.frd
ds 1 e 1
ds 2 e 1
seta orig e all
comp orig do
copy orig c1 rot x 90
ds 2 e 1
prnt n 300
copy orig c2 mir y
ds 1 e 2
prnt n 600
copy orig c3 rad x 1.
copy orig c4 scal 2 2 2
prnt in
seta nn n 1 2 3 300 600 900
prnt se nn
send nn frd ds1
send nn frd ds2
seta sw n 1 2 3 4
swep sw sw2 tra 0 0 -1 2
prnt se sw2
ds 1 e 1
send sw2 frd ds1
""", inputs=["cant.frd"])
    case("copy_mir_lin", """read xg_geo_mixl.inp
seta orig e all
comp orig do
copy orig m1 mir x
copy orig m2 mir z
prnt in
volu all
send all abq
""", files=MIXL)
    case("copy_lcmb_nurs", """pnt p1 0 0 0
pnt p2 1 0 0
pnt p3 2 0 0
pnt p4 2 1 0
pnt p5 0 1 0
line l1 p1 p2 2
line l2 p2 p3 2
lcmb CB + l1 + l2
line l3 p3 p4 2
line l4 p4 p5 4
line l5 p5 p1 2
gsur S1 + BLEND + CB + l3 + l4 + l5
seta ns s S1
nurs ! ns
seta part s S1
comp part do
copy part cp tra 0 0 1 a
copy part cr rot x 30
prnt c
prnt S
prnt se
send all fbd
""")

    # --- nurs from surfaces with 2, 3 and 5 edges; nurs redefinition --------------------
    S2 = """pnt p1 0 0 0
pnt p2 2 0 0
pnt pc 1 -1 0
pnt pd 1 1 0
line a1 p1 p2 pc 6
line a2 p2 p1 pd 6
gsur S2 + BLEND + a1 + a2
"""
    S3 = """pnt q1 3 0 0
pnt q2 5 0 0
pnt q3 4 1.5 0
line b1 q1 q2 4
line b2 q2 q3 4
line b3 q3 q1 4
gsur S3 + BLEND + b1 + b2 + b3
"""
    S5 = """pnt r1 6 0 0
pnt r2 8 0 0
pnt r3 8.5 1 0
pnt r4 7 2 0
pnt r5 5.5 1 0
line c1 r1 r2 4
line c2 r2 r3 2
line c3 r3 r4 2
line c4 r4 r5 2
line c5 r5 r1 2
gsur S5 + BLEND + c1 + c2 + c3 + c4 + c5
"""
    for nm, g in (("2", S2), ("3", S3)):  # 5 edges: gold segfault (NOTES.md)
        case(f"nurs_edges_{nm}", g + f"""seta ns s S{nm}
nurs ! ns
prnt S
prnt s
elty all tr3u
mesh all
prnt in
send all abq
""")

    case("nurs_redefine", """nurs S1 DEFINE COMPACT 1 1 2 2 4 4
nurs S1 CONTROL 1 1 0 0 0 1.
nurs S1 CONTROL 1 2 0 2 0 1.
nurs S1 CONTROL 2 1 2 0 0 1.
nurs S1 CONTROL 2 2 2 2 0 1.
nurs S1 KNOT U 1 0.
nurs S1 KNOT U 2 0.
nurs S1 KNOT U 3 1.
nurs S1 KNOT U 4 1.
nurs S1 KNOT V 1 0.
nurs S1 KNOT V 2 0.
nurs S1 KNOT V 3 1.
nurs S1 KNOT V 4 1.
nurs S1 END
prnt S S1
nurs S1 DEFINE COMPACT 2 1 3 2 6 4
nurs S1 CONTROL 1 1 0 0 0 1.
nurs S1 CONTROL 1 2 0 2 0 1.
nurs S1 CONTROL 2 1 1 0 0.5 1.
nurs S1 CONTROL 2 2 1 2 0.5 1.
nurs S1 CONTROL 3 1 2 0 0 1.
nurs S1 CONTROL 3 2 2 2 0 1.
nurs S1 KNOT U 1 0.
nurs S1 KNOT U 2 0.
nurs S1 KNOT U 3 0.
nurs S1 KNOT U 4 1.
nurs S1 KNOT U 5 1.
nurs S1 KNOT U 6 1.
nurs S1 KNOT V 1 0.
nurs S1 KNOT V 2 0.
nurs S1 KNOT V 3 1.
nurs S1 KNOT V 4 1.
nurs S1 END
prnt S S1
pnt e1 0.2 0.2 0.1
pnt e2 1.8 0.2 0.1
pnt e3 1.8 1.8 0.1
pnt e4 0.2 1.8 0.1
line g1 e1 e2 4
line g2 e2 e3 4
line g3 e3 e4 4
line g4 e4 e1 4
gsur SN + S1 + g1 + g2 + g3 + g4
seta SSN s SN
elty SSN qu4
mesh SSN
prnt in
send all abq
del mesh
elty SSN tr3u
mesh SSN
prnt in
seta fs n all
comp fs f
area fs
""")
    # --- fillets and intersections with splines in all end-point orientations, lcmb update ---
    case("fillet_spline", """pnt p1 0 0 0
pnt p2 4 0 0
pnt pa 4.3 1.5 0
pnt p3 4.2 3 0
line l1 p1 p2 4
seqa SA pnt pa
line S1 p2 p3 SA 6
fil l1 S1 0.5
pnt r1 10 0 0
pnt rb 12 0.3 0
pnt r2 14 0 0
pnt r3 10 3 0
seqa SB pnt rb
line S2 r1 r2 SB 6
line l3 r1 r3 4
fil S2 l3 0.5
pnt t1 20 3 0
pnt t2 20 0 0
pnt tc 22 -0.2 0
pnt t3 24 0.2 0
pnt t4 26 0.2 0
line l5 t1 t2 4
seqa SC pnt tc
line S3 t3 t2 SC 6
line l6 t4 t3 2
lcmb CC + l6 + S3
fil l5 S3 0.5
pnt m1 30 0 0
pnt m2 33 0 0
pnt mb 31.6 0.1 0
pnt m3 31.5 -1 0
pnt m4 31.2 1.5 0
line n1 m1 m2 4
seqa SD pnt mb
line S4 m3 m4 SD 6
int n1 S4
pnt k1 40 0 0
pnt k2 42 0 0
pnt kc 41 -1 0
line ka k1 k2 kc 4
line kb k2 m2 2
fil ka kb 0.3
prnt l
prnt c
prnt p
length all
send all fbd
""")

    # --- merging two separately built parts (points, lines with arcs/splines, lcmb, surfs) --
    part = """pnt {p}1 0 0 0
pnt {p}2 2 0 0
pnt {p}3 2 1 0
pnt {p}4 0 1 0
pnt {p}c 1 0.5 0
pnt {p}m 1 1.2 0
pnt {p}5 0 0 1
pnt {p}6 2 0 1
pnt {p}7 2 1 1
pnt {p}8 0 1 1
pnt {p}9 1 0 0
seqa {p}Q pnt {p}m
line {p}a {p}1 {p}9 2
line {p}b {p}9 {p}2 2
lcmb {p}C + {p}a + {p}b
line {p}d {p}2 {p}3 {p}c 2
line {p}e {p}3 {p}4 {p}Q 4
line {p}f {p}4 {p}1 2
gsur {p}S + BLEND + {p}C + {p}d + {p}e + {p}f
line {p}g {p}5 {p}6 4
line {p}h {p}6 {p}7 2
line {p}i {p}7 {p}8 4
line {p}j {p}8 {p}5 2
gsur {p}T + BLEND + {p}g + {p}h + {p}i + {p}j
line {p}k {p}1 {p}5 2
line {p}l {p}2 {p}6 2
line {p}n {p}3 {p}7 2
line {p}o {p}4 {p}8 2
"""
    case("merge_parts", part.format(p="A") + part.format(p="B") + """prnt in
merg p all
merg l all
merg c all
merg s all
prnt in
prnt l
prnt c
prnt s
body BB AS AT
elty all he8
mesh all
prnt in
send all fbd
""")

    # --- bodies whose side edges are combined lines -------------------------------------
    case("body_lcmb_edges", """pnt p1 0 0 0
pnt p2 2 0 0
pnt p3 2 1 0
pnt p4 0 1 0
pnt p5 0 0 2
pnt p6 2 0 2
pnt p7 2 1 2
pnt p8 0 1 2
pnt m1 0 0 1
pnt m2 2 0 1
pnt m3 2 1 1
pnt m4 0 1 1
line l1 p1 p2 4
line l2 p2 p3 2
line l3 p3 p4 4
line l4 p4 p1 2
line l5 p5 p6 4
line l6 p6 p7 2
line l7 p7 p8 4
line l8 p8 p5 2
gsur S1 + BLEND + l1 + l2 + l3 + l4
gsur S2 + BLEND + l5 + l6 + l7 + l8
line v1 p1 m1 2
line v2 m1 p5 2
lcmb C1 + v1 + v2
line v3 p2 m2 2
line v4 m2 p6 2
lcmb C2 + v3 + v4
line v5 p3 m3 2
line v6 m3 p7 2
lcmb C3 + v5 + v6
line v7 p4 m4 2
line v8 m4 p8 2
lcmb C4 + v7 + v8
body B1 S1 S2
prnt b B1
prnt s
elty all he20
mesh all
prnt in
volu all
send all abq
""")

    # --- projection onto the rotational surface of a set of lines -----------------------
    case("proj_rad_lines", """pnt a1 0 1 0
pnt a2 2 1.5 0
pnt a3 4 1 0
seqa SQ pnt a2
line prof a1 a3 SQ 10
seta tgt l prof
pnt q1 0.5 3 0
pnt q2 1.5 0 2.5
pnt q3 3 -2 -2
pnt q4 3.5 0.2 0.1
seta mv p q1 q2 q3 q4
proj mv tgt rad x
prnt p q1
prnt p q2
prnt p q3
prnt p q4
prnt se -NOPRJ
pnt r1 1 0 0
pnt r2 1 5 0
pnt r3 3 0 5
pnt r4 3 5 5
line g1 r1 r2 4
line g2 r2 r4 4
line g3 r4 r3 4
line g4 r3 r1 4
gsur G + BLEND + g1 + g2 + g3 + g4
seta SG s G
elty SG qu4
mesh SG
seta gs s G
comp gs do
seta nd n gs
proj nd tgt rad x 0.1
seta nds n all
send nds abq
""")

    # --- deletions: sets by wildcard, lines used by lcmb, surfaces, shapes ----------------
    case("del_variants", blk + """pnt w1 5 0 0
pnt w2 6 0 0
pnt w3 7 0 0
line x1 w1 w2 2
line x2 w2 w3 2
lcmb XC + x1 + x2
seta setA1 p w1
seta setA2 p w2
seta setB1 p w3
prnt se
del se setA*
prnt se
del l x1
prnt c
prnt l
pnt h1 0 0 5
pnt h2 1 0 5
pnt h3 0 1 5
shpe HH pln h1 h2 h3
del sh HH
del b B1
del s S1
prnt b
prnt s
send all fbd
""")

    # --- shapes: automatic names, and errors for undefined points (error case) ------------
    case("shpe_errors", """pnt p1 0 0 0
pnt p2 0 0 1
pnt p3 1 0 0
shpe ! cyl p1 p2 1.
shpe ! con p1 p2 1. 0.5
shpe ! sph p1 2.
shpe ! tor p1 3. p2 0.5
shpe E1 pln p1 p3 nopnt
shpe E2 cyl nopnt p2 1.
shpe E3 cyl p1 nopnt 1.
shpe E4 con nopnt p2 1. 0.5
shpe E5 con p1 nopnt 1. 0.5
shpe E6 sph nopnt 2.
shpe E7 tor nopnt 3. p2 0.5
shpe E8 tor p1 3. nopnt 0.5
shpe E9 cyl p1 p2 -1.
prnt sh
""")
