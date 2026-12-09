"""cgx_gap area 'send': the writers behind `send` (pre_write, senddata, sendSet.c, write2*.c,
writefbd.c, writebp.c), two-set MPCs (sendMpc.c: areampc, cycmpc, gap) and the mapper that shares
areampc's code (`map ... x|y|z|rx|ry|rz`).

Meshes that cgx cannot generate in batch without a tet mesher (tet4, tet10, penta6, penta15) are
written here as small ccx decks; results are synthetic .frd files (a 4x2x2 he8 box with three
temperature steps, displacements and stresses; flat qu4 meshes with temperatures for 2D-to-3D
mapping). Ring sectors (arcs about an axis), 2D/3D multi-block channels and the named 2x1x1 block
are generated as .fbd files.
"""
import math

# ------------------------------------------------------------------ shared geometry/mesh files

SBLK = """# block 2 x 1 x 1 with named faces
pnt p1 0 0 0
pnt p2 2 0 0
pnt p3 2 1 0
pnt p4 0 1 0
pnt p5 0 0 1
pnt p6 2 0 1
pnt p7 2 1 1
pnt p8 0 1 1
line l12 p1 p2 4
line l23 p2 p3 2
line l34 p3 p4 4
line l41 p4 p1 2
line l56 p5 p6 4
line l67 p6 p7 2
line l78 p7 p8 4
line l85 p8 p5 2
line l15 p1 p5 2
line l26 p2 p6 2
line l37 p3 p7 2
line l48 p4 p8 2
surf sbot blend l12 l23 l34 l41
surf stop blend l56 l67 l78 l85
surf sx0 blend l41 l15 l85 l48
surf sx2 blend l23 l37 l67 l26
surf sy0 blend l12 l26 l56 l15
surf sy1 blend l34 l48 l78 l37
body b1 sbot stop sx0 sx2 sy0 sy1
seta X0 s sx0
seta X2 s sx2
seta TOP s stop
seta BOT s sbot
seta Y0 s sy0
seta Y1 s sy1
"""


def nset(src, dst):
    """node set dst (with its faces) from the geometry set src (after meshing)"""
    return f"comp {src} d\nseta {dst} n {src}\ncomp {dst} f\n"


def blk_mesh(et):
    s = f"read xg_sblk.fbd\nelty all {et}\nmesh all\n"
    for g, n in [("X0", "NX0"), ("X2", "NX2"), ("TOP", "NTOP"), ("BOT", "NBOT"), ("Y0", "NY0"), ("Y1", "NY1")]:
        s += nset(g, n)
    return s


# ------------------------------------------------------------------ frd writer

FRD_HEAD = """    1C
    1Ucgx_gap synthetic result
    1UUSER
    1UDATE              01.december.2026
    1UTIME              12:00:00
    1UHOST
    1UPGM               CalculiX
    1UVERSION           Version 2.24
    1UCOMPILETIME       Dec 01 2026 12:00:00
    1UDIR
    1UDBN
    1UMAT    1STEEL
"""
COMP = {  # name: (ncomp written, ictype, component names, with ALL)
    "NDTEMP": (1, 1, ["T"], False),
    "DISP": (3, 2, ["D1", "D2", "D3"], True),
    "STRESS": (6, 4, ["SXX", "SYY", "SZZ", "SXY", "SYZ", "SZX"], False),
}
SIDX = [(1, 1), (2, 2), (3, 3), (1, 2), (2, 3), (3, 1)]


def frd(nodes, elems, datasets):
    """nodes: {nr: (x,y,z)}; elems: [(nr, type, [nodes])]; datasets: [(name, step, time, {nr: values})]"""
    o = [FRD_HEAD.rstrip("\n")]
    o.append("    2C" + f"{len(nodes):30d}" + " " * 37 + "1")
    for n in sorted(nodes):
        o.append(" -1" + f"{n:10d}" + "".join(f"{v:12.5E}" for v in nodes[n]))
    o.append(" -3")
    o.append("    3C" + f"{len(elems):30d}" + " " * 37 + "1")
    for nr, typ, nod in elems:
        o.append(" -1" + f"{nr:10d}{typ:5d}{0:5d}{1:5d}")
        for i in range(0, len(nod), 10):
            o.append(" -2" + "".join(f"{x:10d}" for x in nod[i:i + 10]))
    o.append(" -3")
    for k, (name, step, time, vals) in enumerate(datasets):
        nc, ict, cn, alls = COMP[name]
        o.append("    1PSTEP" + f"{k + 1:26d}" + f"{1:12d}" + f"{step:12d}")
        o.append("  100CL" + f"{100 + step:5d}" + f"{time:12.5E}" + f"{len(nodes):12d}"
                 + " " * 21 + "0" + f"{step:5d}" + " " * 11 + "1")
        o.append(" -4  " + name.ljust(8) + f"{nc + (1 if alls else 0):5d}" + f"{1:5d}")
        for i, c in enumerate(cn):
            if ict == 4:
                a, b = SIDX[i]
            else:
                a, b = (i + 1 if nc > 1 else 0), 0
            o.append(" -5  " + c.ljust(8) + f"{1:5d}{ict:5d}{a:5d}{b:5d}")
        if alls:
            o.append(" -5  " + "ALL".ljust(8) + f"{1:5d}{ict:5d}{0:5d}{0:5d}" + "    1ALL")
        for n in sorted(vals):
            o.append(" -1" + f"{n:10d}" + "".join(f"{v:12.5E}" for v in vals[n]))
        o.append(" -3")
    o.append(" 9999")
    return "\n".join(o) + "\n"


def box8_frd():
    """4x2x2 he8 box [0,2]x[0,1]x[0,1]; nodes numbered x-fastest (5 x 3 x 3 = 45)"""
    nx, ny, nz = 4, 2, 2
    nodes = {}
    nid = lambda i, j, k: 1 + i + j * (nx + 1) + k * (nx + 1) * (ny + 1)
    for k in range(nz + 1):
        for j in range(ny + 1):
            for i in range(nx + 1):
                nodes[nid(i, j, k)] = (2.0 * i / nx, 1.0 * j / ny, 1.0 * k / nz)
    elems, e = [], 1
    for k in range(nz):
        for j in range(ny):
            for i in range(nx):
                elems.append((e, 1, [nid(i, j, k), nid(i + 1, j, k), nid(i + 1, j + 1, k), nid(i, j + 1, k),
                                     nid(i, j, k + 1), nid(i + 1, j, k + 1), nid(i + 1, j + 1, k + 1), nid(i, j + 1, k + 1)]))
                e += 1
    ds = []
    for s, f in [(1, 100.), (2, 200.), (3, 300.)]:
        ds.append(("NDTEMP", s, float(s), {n: (20. + f * x + 10. * z,) for n, (x, y, z) in nodes.items()}))
    ds.append(("DISP", 4, 4.0, {n: (1e-3 * x * z, -2e-4 * y, 5e-4 * x * x) for n, (x, y, z) in nodes.items()}))
    ds.append(("STRESS", 4, 4.0, {n: (100. * x, 20. * y, -50. * z, 5. * x * y, 2. * z, 1. + x) for n, (x, y, z) in nodes.items()}))
    return frd(nodes, elems, ds)


def plane_frd(plane, a0, a1, b0, b1, nstart=5001, estart=5001):
    """flat 6x5 qu4 mesh with two temperature steps in plane 'xz' (a=x, b=z) or 'xy' (a=x, b=y)"""
    na, nb = 6, 5
    if plane == "xz":
        pos = lambda a, b: (a, 0.0, b)
    else:
        pos = lambda a, b: (a, b, 0.0)
    nodes = {}
    nid = lambda i, j: nstart + i + j * (na + 1)
    for j in range(nb + 1):
        for i in range(na + 1):
            nodes[nid(i, j)] = pos(a0 + (a1 - a0) * i / na, b0 + (b1 - b0) * j / nb)
    elems = []
    for j in range(nb):
        for i in range(na):
            elems.append((estart + i + j * na, 9, [nid(i, j), nid(i + 1, j), nid(i + 1, j + 1), nid(i, j + 1)]))
    ds = []
    for s in (1, 2):
        ds.append(("NDTEMP", s, float(s), {n: (100. * s + 50. * x + 20. * y + 10. * z,) for n, (x, y, z) in nodes.items()}))
    return frd(nodes, elems, ds)


# ------------------------------------------------------------------ ccx decks with tets and wedges

KUHN = [(0, 1, 2, 6), (0, 2, 3, 6), (0, 3, 7, 6), (0, 7, 4, 6), (0, 4, 5, 6), (0, 5, 1, 6)]
PRISM = [(0, 1, 2, 4, 5, 6), (0, 2, 3, 4, 6, 7)]
HEX = [(0, 1, 2, 3, 4, 5, 6, 7)]
EDGES = {"C3D10": [(0, 1), (1, 2), (2, 0), (0, 3), (1, 3), (2, 3)],
         "C3D15": [(0, 1), (1, 2), (2, 0), (3, 4), (4, 5), (5, 3), (0, 3), (1, 4), (2, 5)],
         "C3D20": [(0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4), (0, 4), (1, 5), (2, 6), (3, 7)]}


def _vol(p, q, r, s):
    a = [q[i] - p[i] for i in range(3)]
    b = [r[i] - p[i] for i in range(3)]
    c = [s[i] - p[i] for i in range(3)]
    return (a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0]) + a[2] * (b[0] * c[1] - b[1] * c[0]))


def solid_inp(etype, n, pre, origin=(0., 0., 0.), size=1.0, nstart=1, estart=1):
    """cube origin..origin+size split into n^3 cells of etype (C3D4/C3D10/C3D6/C3D15/C3D8/C3D20),
    node sets <pre>X0 .. <pre>Z1 (faces), <pre>SURF (all surface nodes), elset <pre>E"""
    corner = {}
    coords = {}
    nxt = [nstart]

    def node(key, xyz):
        if key not in corner:
            corner[key] = nxt[0]
            coords[nxt[0]] = xyz
            nxt[0] += 1
        return corner[key]

    gx = lambda i: origin[0] + size * i / n
    gy = lambda j: origin[1] + size * j / n
    gz = lambda k: origin[2] + size * k / n
    lin = {"C3D10": "C3D4", "C3D15": "C3D6", "C3D20": "C3D8"}.get(etype, etype)
    split = {"C3D4": KUHN, "C3D6": PRISM, "C3D8": HEX}[lin]
    elems = []
    for k in range(n):
        for j in range(n):
            for i in range(n):
                hv = [(i, j, k), (i + 1, j, k), (i + 1, j + 1, k), (i, j + 1, k),
                      (i, j, k + 1), (i + 1, j, k + 1), (i + 1, j + 1, k + 1), (i, j + 1, k + 1)]
                for sub in split:
                    keys = [hv[s] for s in sub]
                    if lin == "C3D4":
                        pts = [(gx(a), gy(b), gz(c)) for a, b, c in keys]
                        if _vol(*pts) < 0:
                            keys[1], keys[2] = keys[2], keys[1]
                    ids = [node(("c",) + kk, (gx(kk[0]), gy(kk[1]), gz(kk[2]))) for kk in keys]
                    if etype in EDGES:
                        for a, b in EDGES[etype]:
                            ka, kb = keys[a], keys[b]
                            mk = ("m",) + tuple(sorted([ka, kb]))
                            mid = tuple((gx(ka[0]) + gx(kb[0])) / 2 if t == 0 else
                                        (gy(ka[1]) + gy(kb[1])) / 2 if t == 1 else (gz(ka[2]) + gz(kb[2])) / 2
                                        for t in range(3))
                            ids.append(node(mk, mid))
                    elems.append(ids)
    o = ["** cgx_gap: %s cube, %d cells per edge" % (etype, n), "*NODE, NSET=%sN" % pre]
    for nr in sorted(coords):
        x, y, z = coords[nr]
        o.append("%d, %.6f, %.6f, %.6f" % (nr, x, y, z))
    o.append("*ELEMENT, TYPE=%s, ELSET=%sE" % (etype, pre))
    for i, ids in enumerate(elems):
        line = [str(estart + i)] + [str(x) for x in ids]
        txt = ", ".join(line)
        # ccx: at most 16 entries per line
        parts = [line[a:a + 15] for a in range(0, len(line), 15)]
        o.append(",\n".join(", ".join(p) for p in parts))
    eps = 1e-9
    faces = {"X0": (0, origin[0]), "X1": (0, origin[0] + size), "Y0": (1, origin[1]), "Y1": (1, origin[1] + size),
             "Z0": (2, origin[2]), "Z1": (2, origin[2] + size)}
    surf = set()
    for fn, (ax, val) in faces.items():
        ids = [nr for nr, c in sorted(coords.items()) if abs(c[ax] - val) < eps]
        surf.update(ids)
        o.append("*NSET, NSET=%s%s" % (pre, fn))
        for a in range(0, len(ids), 10):
            o.append(", ".join(str(x) for x in ids[a:a + 10]) + ",")
    ids = sorted(surf)
    o.append("*NSET, NSET=%sSURF" % pre)
    for a in range(0, len(ids), 10):
        o.append(", ".join(str(x) for x in ids[a:a + 10]) + ",")
    return "\n".join(o) + "\n"


# ------------------------------------------------------------------ ring sectors (arcs about an axis)

def ring(n, r0, r1, th0, th1, z0, z1, dr, dth, dz, axis="z"):
    """body n+'B' between radii r0..r1, angles th0..th1 (deg) and axial z0..z1 about `axis`;
    surfaces n+'ri' (r0), 'ro' (r1), 't0', 't1', 'zb', 'zt'; geometry sets n+'RI', ... and n+'ALL'"""
    def xyz(r, th, z):
        c, s = r * math.cos(math.radians(th)), r * math.sin(math.radians(th))
        return {"z": (c, s, z), "x": (z, c, s), "y": (s, z, c)}[axis]
    R, T, Z = (r0, r1), (th0, th1), (z0, z1)
    o = [f"seto {n}ALL"]
    for zi in (0, 1):
        o.append(f"pnt {n}c{zi} %.6f %.6f %.6f" % xyz(0., 0., Z[zi]))
    for ri in (0, 1):
        for ti in (0, 1):
            for zi in (0, 1):
                o.append(f"pnt {n}p{ri}{ti}{zi} %.6f %.6f %.6f" % xyz(R[ri], T[ti], Z[zi]))
    for ti in (0, 1):
        for zi in (0, 1):
            o.append(f"line {n}r{ti}{zi} {n}p0{ti}{zi} {n}p1{ti}{zi} {dr}")
    for ri in (0, 1):
        for zi in (0, 1):
            o.append(f"line {n}a{ri}{zi} {n}p{ri}0{zi} {n}p{ri}1{zi} {n}c{zi} {dth}")
    for ri in (0, 1):
        for ti in (0, 1):
            o.append(f"line {n}z{ri}{ti} {n}p{ri}{ti}0 {n}p{ri}{ti}1 {dz}")
    o += [f"surf {n}zb blend {n}r00 {n}a10 {n}r10 {n}a00",
          f"surf {n}zt blend {n}r01 {n}a11 {n}r11 {n}a01",
          f"surf {n}ri blend {n}a00 {n}z01 {n}a01 {n}z00",
          f"surf {n}ro blend {n}a10 {n}z11 {n}a11 {n}z10",
          f"surf {n}t0 blend {n}r00 {n}z10 {n}r01 {n}z00",
          f"surf {n}t1 blend {n}r10 {n}z11 {n}r11 {n}z01",
          f"body {n}B {n}zb {n}zt {n}ri {n}ro {n}t0 {n}t1",
          f"setc {n}ALL"]
    for s in ("ri", "ro", "t0", "t1", "zb", "zt"):
        o.append(f"seta {n}{s.upper()} s {n}{s}")
    return "\n".join(o) + "\n"


# ------------------------------------------------------------------ multi-block cfd channels

def channel2d(case_nr, nx=4):
    """2 rows x nx columns of 2D blocks (a cascade passage), every cell counter-clockwise (seen
    from +z) but each listing its edges from a different start edge, so that the block sides of the
    periodic pairs (bottom of the lower row, top of the upper row) take all side numbers."""
    o = ["# 2D cascade channel, rows y 0..0.5..1, columns x 0..%d" % nx]
    for j in range(3):
        for i in range(nx + 1):
            o.append(f"pnt P{i}{j} {i:.3f} {0.5 * j:.3f} 0.")
    for j in range(3):
        for i in range(nx):
            o.append(f"line H{i}{j} P{i}{j} P{i + 1}{j} 6")
    for j in range(2):
        for i in range(nx + 1):
            o.append(f"line V{i}{j} P{i}{j} P{i}{j + 1} 4")
    for j in range(2):
        for i in range(nx):
            e = [f"+ H{i}{j}", f"+ V{i + 1}{j}", f"- H{i}{j + 1}", f"- V{i}{j}"]
            r = i if j == 0 else (i + case_nr) % 4
            e = e[r:] + e[:r]
            o.append(f"gsur C{i}{j} + BLEND " + " ".join(e))
    o.append("seta in l V00 V01")
    o.append(f"seta out l V{nx}0 V{nx}1")
    for i in range(nx):
        o.append(f"seta cyc{i} l H{i}0 H{i}2")
    return "\n".join(o) + "\n"


def channel3d(order, nx=2, ny=2):
    """nx x ny bodies of a 3D channel slab (z 0..0.5) with explicit faces; `order` permutes the
    faces in the body definitions. Sets: in (x=0), out (x=nx), cyc<i> (y=0 and y=ny faces of
    column i), zlo/zhi (z faces)."""
    o = ["# 3D channel %dx%d blocks" % (nx, ny)]
    for k in range(2):
        for j in range(ny + 1):
            for i in range(nx + 1):
                o.append(f"pnt P{i}{j}{k} {i:.3f} {0.5 * j:.3f} {0.5 * k:.3f}")
    for k in range(2):
        for j in range(ny + 1):
            for i in range(nx):
                o.append(f"line X{i}{j}{k} P{i}{j}{k} P{i + 1}{j}{k} 4")
        for j in range(ny):
            for i in range(nx + 1):
                o.append(f"line Y{i}{j}{k} P{i}{j}{k} P{i}{j + 1}{k} 3")
    for j in range(ny + 1):
        for i in range(nx + 1):
            o.append(f"line Z{i}{j} P{i}{j}0 P{i}{j}1 2")
    for j in range(ny):
        for i in range(nx):
            o.append(f"surf B{i}{j} blend X{i}{j}0 Y{i + 1}{j}0 X{i}{j + 1}0 Y{i}{j}0")
            o.append(f"surf T{i}{j} blend X{i}{j}1 Y{i + 1}{j}1 X{i}{j + 1}1 Y{i}{j}1")
    for j in range(ny):
        for i in range(nx + 1):
            o.append(f"surf FX{i}{j} blend Y{i}{j}0 Z{i}{j + 1} Y{i}{j}1 Z{i}{j}")
    for j in range(ny + 1):
        for i in range(nx):
            o.append(f"surf FY{i}{j} blend X{i}{j}0 Z{i + 1}{j} X{i}{j}1 Z{i}{j}")
    for j in range(ny):
        for i in range(nx):
            f = {"b": f"B{i}{j}", "t": f"T{i}{j}", "x0": f"FX{i}{j}", "x1": f"FX{i + 1}{j}",
                 "y0": f"FY{i}{j}", "y1": f"FY{i}{j + 1}"}
            o.append(f"body K{i}{j} " + " ".join(f[x] for x in order))
    o.append("seta in s " + " ".join(f"FX0{j}" for j in range(ny)))
    o.append("seta out s " + " ".join(f"FX{nx}{j}" for j in range(ny)))
    for i in range(nx):
        o.append(f"seta cyc{i} s FY{i}0 FY{i}{ny}")
    o.append("seta zlo s " + " ".join(f"B{i}{j}" for i in range(nx) for j in range(ny)))
    o.append("seta zhi s " + " ".join(f"T{i}{j}" for i in range(nx) for j in range(ny)))
    return "\n".join(o) + "\n"


CFD_VALUES = """valu WallTemperature 320.
valu temperature 288.
valu pressure 1.e5
valu stagnation-pressure 1.2e5
valu stagnation-temperature 300.
valu u-velocity 120.
valu v-velocity 5.
valu ini-velocity-factor 0.8
"""

# ------------------------------------------------------------------ cases


def add(case):
    F = {"xg_sblk.fbd": SBLK}
    BOX = {"xg_box8.frd": box8_frd()}
    # node sets of the synthetic box (x-fastest numbering, 5 x 3 x 3 nodes)
    BOXSETS = """read xg_box8.frd
seta BX0 n 1 - 41 5
seta BX2 n 5 - 45 5
seta BZ1 n 31 - 45 1
seta BZ0 n 1 - 15 1
seta BY0 n 1 - 5 1
seta BY0 n 16 - 20 1
seta BY0 n 31 - 35 1
comp BX0 f
comp BX2 f
comp BZ1 f
comp BZ0 f
comp BY0 f
ds 1 e 1
ds 2 e 1
ds 3 e 1
"""

    # ---- results-based loads: film/radiation/flux from temperature datasets (sendFilm, sendRadiate, sendDflux)
    case("send_box_film_rad", BOXSETS + """
send BZ1 abq film ds1 e1 25.
send BZ1 abq film ds1 e1 25. -
send BZ1 abq film 300. ds2 e1
send BZ1 abq film ds1 e1 ds2 e1
send BX2 abq film sq1-3 e1 40.
send BX0 abq film 350. sq1-3 e1
send BY0 abq film n45 sq1-3 e1
send BZ0 abq rad ds1 e1 0.8
send BZ0 abq rad 500. ds2 e1
send BZ0 abq rad ds1 e1 ds3 e1
send BX0 abq rad cr800. 0.6 -
send BZ1 abq dflux ds3 e1
send BZ1 abq dflux ds3 e1 -
send BX2 abq mflow ds2 e1
send BX2 abq mflow 0.3 +
send BZ1 abq cflux t 5.
""", files={**BOX})

    # ---- results-based BCs (sendSPC, sendSPCF, sendPressure incl. traction and track, getNodeNormalen)
    case("send_box_bc_ds", BOXSETS + """
send BX0 abq spc 123 ds4 e1
send BX0 abq spc t ds1 e1
send BX2 abq spc 1 ds4
send BX2 ans spc 2 ds4 e2
send BX2 nas spc 3 0.002
send BZ1 abq spc nor ds1 e1
send BZ1 ans spc nor 0.01
send BZ1 abq spc nor 0.1 0.2 0.3
send BZ0 abq spcf 123 ds4 e1
send BZ0 abq spcf t 300.
send BZ1 abq pres ds5 e1
send BZ1 abq pres ds5 e3 -
send BZ1 abq trac ds4 e1
send BZ1 abq trac ds4 e1 +
send BX2 ans pres ds5 e1
send BX2 nas pres ds5 e1
send BX0 abq force 1. -2. 0.5
send BX0 ans force 0. 0. 10.
send BX0 nas force 3. 0. 0.
send BX0 tcg force 1. 1. 1.
send BX0 tcg spc 123
send BZ1 tcg pres 1.5
""", files={**BOX})

    # ---- solver-context writers: tmf/sta/crp (abq, ans), dataset export in all formats
    case("send_box_solver_ctx", BOXSETS + """
send all abq tmf
send all abq sta 2900.
send all abq crp 2. 2900. 2
send all ans tmf
send all ans sta 2900.
send all ans crp 1. 2900. 1
send all abq ds5
send all abq ds4+
send all ans ds1
send all nas ds
send all tcg ds1
send all tcg c
send all abq c
send all ans c
send all nas c
send all ast c
send all sam c
""", files={**BOX})

    case("send_box_exports", BOXSETS + """
ds 4 e 1
ds 5 e 1
send all frd ds-1
send all frd dsl
send all frd ds5+ e1,4-6
send all vtk ds5
send all vtu ds4
send all vtk v
send all dar ds5
send all dar ds4 e1
send all lst
seqa SQ nod 1 2 3 4 5 10 15
ds 5 e 1
send SQ dar
send SQ seq
send SQ frd
send all stl
""", files={**BOX})

    case("send_box_frd_bin", BOXSETS + """
send BX0 frd bin
send all frd dbin
""", files={**BOX})

    # ---- OpenFOAM: dataset files (internalField / boundaryField), cyclic patches about z
    case("send_box_foam_ds", BOXSETS + """
ds 4 e 1
ds 5 e 1
send all foam patch BX0 patch BX2 wall BZ1 wall BZ0
send all foam ds1 e1
send all foam ds4 e1 e2 e3
send all foam ds5 e1 e2 e3 e4 e5 e6
send BX0 foam ds1 e1
send BZ1 foam ds4 e1 e2 e3
""", files={**BOX})
    case("send_foam_cyclic_ring", ring("A", 1., 2., 0., 30., 0., 1., 3, 4, 2) + """
elty all he8
mesh all
""" + "".join(nset(f"A{s}", f"N{s}") for s in ("RI", "RO", "T0", "T1", "ZB", "ZT")) + """
send all foam cyclic NT0 NT1 cz patch NRI patch NRO wall NZB wall NZT
send all foam cyclic NT0 NT1 rz patch NRI patch NRO wall NZB wall NZT
send all foam cyclic NT0 NT1 0.,0.,1. patch NRI patch NRO wall NZB wall NZT
""")

    # ---- set names: element sets in every names format, raw, dyn ids
    case("send_names_elsets", blk_mesh("he8") + """
seta EL e all
seta SMALL e 1 - 4 1
send EL ans names
send EL ast names
send EL sam names
send EL pat names
send SMALL abq names
send SMALL abq raw
seta EL#7 se EL
send EL#7 dyn names
seta F#9 se NTOP
send F#9 dyn sur
send NTOP gmp names
send NTOP pat names
send all gmp names
send NTOP gmp nix
send NTOP pat nix
send NTOP ast nix
send NTOP sam nix
send NTOP dyn nix
send NTOP adh
send NTOP adh spc 123
""", files=F)

    # ---- tets and wedges (decks): every mesh writer, face loads, surfaces, quadlin, names
    for et, tag in [("C3D4", "te4"), ("C3D10", "te10"), ("C3D6", "pe6"), ("C3D15", "pe15")]:
        deck = f"xg_cube_{tag}.inp"
        case(f"send_mesh_{tag}", f"""
read {deck}
comp CZ1 f
comp CX0 f
mata 1 all
send all abq
send all ans
send all nas
send all ast
send all sam
send all tcg
send all dyn
send all frd
send all frdm
send all vtk
send all vtu
send all dar
send all stl
send all lst
send all abq quadlin
send all dolfyn INLE CX0 WALL CZ1
send CE pat names
send CE ans names
send CE ast names
send CE sam names
send CZ1 abq sur
send CZ1 abq sur -
seta CZ#4 se CZ1
send CZ#4 dyn sur
send CZ1 frd sur
send CZ1 abq pres 1.5
send CZ1 ans pres 2.5
send CZ1 nas pres 3.5
send CZ1 abq film 300. 12.
send CZ1 abq rad 300. 0.7
send CZ1 abq dflux 0.4
send CZ1 abq spc nor 0.05
send CZ1 abq slide s
send CZ1 abq slidef s
send CZ1 ans slide s
""", files={deck: solid_inp(et, 2, "C")})

    # ---- shells, plane strain/stress, axisymmetric and beams: face loads on 2D elements
    case("send_shell_faces", """
read plate.fbd
elty all qu8
mesh all
seta SH n all
comp SH f
send SH abq pres 1.
send SH abq pres 1. -
send SH abq film 300. 10.
send SH abq film 300. 10. -
send SH abq rad 300. 0.5
send SH abq rad 300. 0.5 -
send SH abq dflux 2.
send SH abq dflux 2. -
send SH abq sur
send SH abq sur -
send SH ans pres 1.
send SH nas pres 1.
send all stl
""", inputs=["plate.fbd"])
    for et in ("qu8e", "qu4s", "qu8c"):
        case(f"send_plane_{et}", f"""
read plate.fbd
elty all {et}
mesh all
seta ED l l2
comp ED do
comp ED f
send ED abq pres 1.
send ED abq film 300. 10.
send ED abq rad 300. 0.5
send ED abq dflux 2.
send ED abq sur
send all abq
send all frd
""", inputs=["plate.fbd"])
    case("send_beam_edges", """
read plate.fbd
elty all be2
mesh all
send all stl
send all abq
send all ans
send all nas
send all frd
seta BM e all
send BM pat names
""", inputs=["plate.fbd"])

    # ---- sliders on curved faces: s (3-term equations on a sphere), rx..tz on a ring, cyc copies
    case("send_slide_sphere", """
read sphere_vol.fbd
mesh all
seta SPH s A006 A004
comp SPH do
seta SPN n SPH
comp SPN f
msg on
send SPN abq slide s
send SPN abq slidef s
send SPN ans slide s
msg off
send SPN abq spc nor 0.01
send SPN ans spc nor 0.01
send SPN abq slide c
send all stl
""", inputs=["sphere_vol.fbd"])
    for ax in ("x", "y", "z"):
        base = ring("A", 1., 2., 0., 40., 0., 1., 2, 4, 2, axis=ax) + "elty all he8\nmesh all\n" \
            + nset("ARI", "NRI") + nset("AT1", "NT1") + nset("AZT", "NZT") + "send all abq\n"
        # abq/ans 'slide r?/t?' on these rings segfaults the gold (cgx_gap NOTES.md); only 's' is kept
        case(f"send_slide_ring_{ax}_s", base + """
send NRI abq slide s
send NRI ans slide s
""")

    # ---- cycmpc: segments about x, y and z, every csys/format
    for ax, cmds in [("x", ["nas cycmpc cx12 c1", "ans cycmpc cx12 c1", "abq cycmpc px12 c", "ids cycmpc rx12 c",
                            "abq cycmpc tx12 u", "abq cycmpc rx-12 c"]),
                     ("y", ["abq cycmpc ry12 c", "ans cycmpc ry12 c1", "nas cycmpc ry12 c1", "abq cycmpc cy12 c",
                            "ans cycmpc cy12 c1", "nas cycmpc cy12 c1", "abq cycmpc ty u", "abq cycmpc py12 c",
                            "ids cycmpc ry12 c"]),
                     ("z", ["abq cycmpc rz12 c", "ans cycmpc rz12 c1", "nas cycmpc rz12 c1", "abq cycmpc cz12 c",
                            "ans cycmpc cz12 c1", "nas cycmpc cz12 c1", "abq cycmpc tz u", "abq cycmpc pz12 c",
                            "ids cycmpc rz12 c", "abq cycmpc rz10 u"])]:
        s = ring("S", 1., 2., 0., 30., 0., 1., 2, 3, 2, axis=ax) + "elty all he8\nmesh all\n" + nset("ST0", "DEP") + nset("ST1", "IND")
        for i, c in enumerate(cmds):
            s += f"seta D{i} se DEP\nseta I{i} se IND\nsend D{i} I{i} {c}\n"
        case(f"mpc_cyc_{ax}", s)
    case("mpc_cyc_printflag", ring("S", 1., 2., 0., 30., 0., 1., 2, 3, 2, axis="z") + "elty all he20\nmesh all\n"
         + nset("ST0", "DEP") + nset("ST1", "IND") + """
msg on
send DEP IND abq cycmpc rz12 c
send DEP IND abq cycmpcf rz12 c
msg off
send DEP IND abq cycmpcf tz12 u
send all abq
""")

    # ---- areampc onto every independent element type (submodel boundary tied to a coarse model)
    for et, tag in [("C3D8", "he8"), ("C3D20", "he20"), ("C3D6", "pe6"), ("C3D15", "pe15"), ("C3D4", "te4"), ("C3D10", "te10")]:
        ind = f"xg_ind_{tag}.inp"
        case(f"mpc_area_ind_{tag}", f"""
read {ind}
read xg_dep_he8.inp add
seta DA se DSURF
seta DB se DSURF
seta DC se DSURF
seta DD se DSURF
send DA ISURF abq areampc 123 u
send DB ISURF ans areampc 123 u100
send DC ISURF abq areampc t u
send DD ISURF abq areampc 123 c
send all abq
""", files={ind: solid_inp(et, 2, "I"), "xg_dep_he8.inp": solid_inp("C3D8", 3, "D", nstart=1, estart=1)})
    case("mpc_area_nas_rbe", """
read xg_ind_pe15.inp
read xg_dep_he8.inp add
mata 1 all
seta DA se DSURF
seta DB se DSURF
msg on
send DA ISURF nas areampc 123 u1
msg off
asgn rbe 1.2e-5
send DB ISURF nas areampc 123 u1000
asgn mpc
send all nas
""", files={"xg_ind_pe15.inp": solid_inp("C3D15", 2, "I"), "xg_dep_he8.inp": solid_inp("C3D8", 3, "D")})

    # ---- areampc in a cylindrical dof system: rings about z, coincident (B) and offset (C) partners
    RINGS = (ring("A", 1., 2., 0., 30., 0., 1., 2, 4, 2) + ring("B", 2., 3., 0., 30., 0., 1., 2, 4, 2)
             + ring("C", 1.98, 3., 0., 30., 0., 1., 2, 3, 3) + """
elty AALL he8
elty BALL he8
elty CALL he20
mesh all
""" + nset("ARO", "AO") + nset("BRI", "BI") + nset("CRI", "CI"))
    case("mpc_area_cylsys", RINGS + """
seta A1 se AO
seta A2 se AO
seta A3 se AO
seta A4 se AO
send A1 BI abq areampc 1,0,0,0,0,0,1 u
send A2 BI nas areampc 123,0,0,0,0,0,1 u1
send A3 CI abq areampc 12,0,0,0,0,0,1 u
send A4 CI nas areampc 3,0,0,0,0,0,1 u1
send all abq
""")
    case("mpc_area_presfit_ring", RINGS + """
seta A1 se AO
seta A2 se AO
seta A3 se AO
send A1 CI abq areampc presfit s
send A2 CI abq areampc presfit f0.05
send A3 CI abq areampc slide
prnt se NA*
send all abq
""")
    case("mpc_area_forced_ring", RINGS + """
seta A1 se AO
seta A2 se AO
send A1 BI abq areampc 123 f0.01
send A2 CI abq areampc 123 f
send A2 CI abq gap 1. 0. 0. 0.05
send all abq
""")

    # ---- map (areampc in mapping mode): 2D master results swept/projected onto 3D slaves
    MASTER = "seta M n all\nseta M e all\nasgn n 1\nasgn e 1\n"
    for ax, plane, rng in [("z", "xz", (0.8, 3.2, -0.2, 1.2)), ("x", "xy", (-0.2, 1.2, 0.8, 3.2)),
                           ("y", "xy", (0.8, 3.2, -0.2, 1.2))]:
        fn = f"xg_axi_r{ax}.frd"
        case(f"map_axisym_r{ax}", f"read {fn}\n" + MASTER + ring("A", 1., 3., 0., 60., 0., 1., 3, 4, 2, axis=ax) + f"""
elty AALL he8
mesh AALL
comp AALL do
seta SL n AALL
seta SL2 n AALL
map SL M r{ax} ds1
map SL2 M r{ax} ds nex
prnt se -notMapped
send SL frd ds1
send SL2 frd ds2
""", files={fn: plane_frd(plane, *rng)})
    case("map_planar_y_z", "read xg_pl_xz.frd\nread xg_pl_xy.frd add\nseta MXZ n 5001 - 5042 1\nseta MXZ e 5001 - 5030 1\n"
         "comp MXZ do\nasgn n 1\nasgn e 1\n" + """
seta MXY e all
setr MXY e MXZ
comp MXY do
read xg_sblk.fbd
seta B1 b b1
elty all he8
mesh B1
comp B1 do
seta SL n B1
seta SL2 n B1
map SL MXZ y ds1
map SL2 MXY z ds2
send SL frd ds1
send SL2 frd ds2
""", files={"xg_pl_xz.frd": plane_frd("xz", -0.2, 2.2, -0.2, 1.2), "xg_pl_xy.frd": plane_frd("xy", -0.2, 2.2, -0.2, 1.2, 6001, 6001), **F})

    # ---- duns and isaac: 2D cascade with periodic pairs on all block sides, boundary values
    for c in range(4):
        geo = f"xg_cas2d_{c}.fbd"
        case(f"cfd_duns2d_periodic_{c}", f"read {geo}\n" + CFD_VALUES + """elty all qu4
mesh all block
prnt in
send all duns subsonic-inflow in subsonic-outflow out periodic cyc0 periodic cyc1 periodic cyc2 periodic cyc3
""", files={geo: channel2d(c)})
        case(f"cfd_isaac2d_periodic_{c}", f"read {geo}\nlcmb CIN + V00 + V01\n" + CFD_VALUES + """elty all qu4
mesh all block
send all isaac FARFIELD in EXTRAPOLATE out periodic cyc0 periodic cyc1 periodic cyc2 periodic cyc3
""", files={geo: channel2d(c)})
    case("cfd_duns2d_open", "read xg_cas2d_0.fbd\n" + CFD_VALUES.replace("valu stagnation-temperature 300.\n", "") + """elty all qu4
mesh all block
send all duns subsonic-inflow in subsonic-outflow out
send all duns names
""", files={"xg_cas2d_0.fbd": channel2d(0)})
    for k, order in enumerate([("b", "t", "x0", "x1", "y0", "y1"), ("b", "t", "y0", "y1", "x0", "x1"),
                               ("y0", "y1", "b", "t", "x0", "x1")]):
        geo = f"xg_ch3d_{k}.fbd"
        case(f"cfd_duns3d_periodic_{k}", f"read {geo}\n" + CFD_VALUES + """elty all he8
mesh all block
send all duns subsonic-inflow in subsonic-outflow out inviscid-wall zlo periodic cyc0 periodic cyc1
""", files={geo: channel3d(order)})
    case("cfd_isaac3d", "read xg_ch3d_0.fbd\n" + CFD_VALUES + """elty all he8
mesh all block
send all isaac FARFIELD in EXTRAPOLATE out TANGENCY zlo TANGENCY zhi TANGENCY cyc0 TANGENCY cyc1
send all isaac FARFIELD in EXTRAPOLATE out periodic cyc0
""", files={"xg_ch3d_0.fbd": channel3d(("b", "t", "x0", "x1", "y0", "y1"))})

    # ---- geometry writers: fbd of a subset (arcs, splines, lcmb > 8 lines, shapes, mshp, seq sets), bp
    case("send_fbd_subset_writers", """
pnt c0 0 0 0
pnt pa 1 0 0
pnt pb 0 1 0
pnt pc -1 0 0
pnt s1 1.2 0.3 0
pnt s2 1.5 0.7 0
pnt s3 1.4 1.2 0
pnt pe 1.0 1.6 0
line arc1 pa pb c0 6
line arc2 pb pc c0 6
seqa SQ1 pnt s1 s2 s3
line spl1 pa pe SQ1 8
pnt q0 3 0 0
pnt q1 3.5 0 0
pnt q2 4 0 0
pnt q3 4.5 0 0
pnt q4 5 0 0
pnt q5 5.5 0 0
pnt q6 6 0 0
pnt q7 6.5 0 0
pnt q8 7 0 0
pnt q9 7.5 0 0
pnt q10 8 0 0
line m1 q0 q1 2
line m2 q1 q2 2
line m3 q2 q3 2
line m4 q3 q4 2
line m5 q4 q5 2
line m6 q5 q6 2
line m7 q6 q7 2
line m8 q7 q8 2
line m9 q8 q9 2
line m10 q9 q10 2
lcmb LC + m1 + m2 + m3 + m4 + m5 + m6 + m7 + m8 + m9 + m10
pnt h1 0 0 5
pnt h2 0 0 8
shpe CO con h1 h2 2. 1.
shpe SP sph h1 1.5
shpe TO tor h1 3. h2 0.5
shpe CY cyl h1 h2 1.
line bia1 pc c0 112
seta LA l arc1
elty LA be2
mesh LA
mshp arc2 l 11 0 1
seqa NQ nod 1 2 3 4
seta part l arc1 arc2 spl1 bia1
seta part c LC
seta part sh CO SP TO CY
seta part se NQ
send part fbd
send all fbd
send part fbd c
send all bp
send part bp c
send NQ fbd
""")
