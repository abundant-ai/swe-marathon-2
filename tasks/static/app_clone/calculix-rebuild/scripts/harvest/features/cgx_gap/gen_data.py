"""cgx_gap, area "data": reading files and result data in batch mode.

Targets (see GAPS.md): readccx.c (`read x.inp inp`: *BOUNDARYF, *EQUATIONF, *MASS FLOW,
*INITIAL CONDITIONS of every type, *CLOAD with sectors/moments/cylindrical systems, *DLOAD/*DSLOAD,
*FILM, *RADIATE, *CFLUX, *DFLUX, *INCLUDE, tets/wedges/shells/beams/fluid elements), readfrd.c
(short and long ASCII formats, old-style blocks, material dependent blocks, -6 records, element
data, binary float/double, `read .. add`), dataMesh.c (calcDatasets for 2D/cylindrical/complex
stresses and stress phases, transformDatasets `trfm` on tensors), copyEntity.c
copyDatasetToNodes (copying meshes with loaded results, cyclic symmetry), readVtk.c (cell types
and point data), readlist (`read x.lst -n/-e`), userFunction.c (`call move/set/dom/readskv`),
makeTriFromElems.c (`neigh` on tet/wedge meshes), sete/seti, enquireEntities on points, map volu.

All input files are generated here (small hand-written .frd/.inp/.vtk files with fixed headers).
"""
import math

# ---------------------------------------------------------------------------------- meshes


def hexgrid(nx, ny, nz, size=(1., 1., 1.), org=(0., 0., 0.), n0=1):
    """Structured grid: nodes {nr: (x, y, z)}, cells [8 node numbers in ccx order]."""
    def nid(i, j, k):
        return n0 + i + (nx + 1) * (j + (ny + 1) * k)
    nodes = {}
    for k in range(nz + 1):
        for j in range(ny + 1):
            for i in range(nx + 1):
                nodes[nid(i, j, k)] = (org[0] + size[0] * i / nx, org[1] + size[1] * j / ny,
                                       org[2] + size[2] * k / nz)
    cells = []
    for k in range(nz):
        for j in range(ny):
            for i in range(nx):
                b = [nid(i, j, k), nid(i + 1, j, k), nid(i + 1, j + 1, k), nid(i, j + 1, k)]
                t = [nid(i, j, k + 1), nid(i + 1, j, k + 1), nid(i + 1, j + 1, k + 1), nid(i, j + 1, k + 1)]
                cells.append(b + t)
    return nodes, cells


def _vol(nodes, a, b, c, d):
    pa, pb, pc, pd = (nodes[x] for x in (a, b, c, d))
    u = [pb[i] - pa[i] for i in range(3)]
    v = [pc[i] - pa[i] for i in range(3)]
    w = [pd[i] - pa[i] for i in range(3)]
    return (u[0] * (v[1] * w[2] - v[2] * w[1]) - u[1] * (v[0] * w[2] - v[2] * w[0])
            + u[2] * (v[0] * w[1] - v[1] * w[0]))


KUHN = [(0, 1, 2, 6), (0, 2, 3, 6), (0, 3, 7, 6), (0, 7, 4, 6), (0, 4, 5, 6), (0, 5, 1, 6)]


def tets(nodes, cells):
    out = []
    for c in cells:
        for t in KUHN:
            a, b, cc, d = (c[i] for i in t)
            if _vol(nodes, a, b, cc, d) < 0:
                b, cc = cc, b
            out.append([a, b, cc, d])
    return out


def wedges(cells):
    out = []
    for c in cells:
        out.append([c[0], c[1], c[2], c[4], c[5], c[6]])
        out.append([c[0], c[2], c[3], c[4], c[6], c[7]])
    return out


EDGES = {
    4: [(0, 1), (1, 2), (2, 0), (0, 3), (1, 3), (2, 3)],                       # C3D10
    6: [(0, 1), (1, 2), (2, 0), (3, 4), (4, 5), (5, 3), (0, 3), (1, 4), (2, 5)],  # C3D15
    8: [(0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4),
        (0, 4), (1, 5), (2, 6), (3, 7)],                                       # C3D20
    3: [(0, 1), (1, 2), (2, 0)],                                               # S6 / CPS6
}
EDGES[40] = [(0, 1), (1, 2), (2, 3), (3, 0)]                                    # S8 (key 40: quad)


def quadratic(nodes, elems, key=None):
    """Add midside nodes (shared along edges). Returns new element lists."""
    mid = {}
    nxt = max(nodes) + 1
    out = []
    for e in elems:
        ed = EDGES[key or len(e)]
        extra = []
        for a, b in ed:
            k = tuple(sorted((e[a], e[b])))
            if k not in mid:
                pa, pb = nodes[e[a]], nodes[e[b]]
                nodes[nxt] = tuple((pa[i] + pb[i]) / 2 for i in range(3))
                mid[k] = nxt
                nxt += 1
            extra.append(mid[k])
        out.append(list(e) + extra)
    return out


def f6(v):
    return f"{v:.6g}"


def inp_nodes(nodes, nset="Nall"):
    s = f"*NODE, NSET={nset}\n"
    for n in sorted(nodes):
        x, y, z = nodes[n]
        s += f"{n}, {f6(x)}, {f6(y)}, {f6(z)}\n"
    return s


def inp_elems(etype, elset, elems, e0):
    s = f"*ELEMENT, TYPE={etype}, ELSET={elset}\n"
    for i, e in enumerate(elems):
        ids = [str(e0 + i)] + [str(n) for n in e]
        if len(ids) > 16:
            s += ", ".join(ids[:16]) + ",\n" + ", ".join(ids[16:]) + "\n"
        else:
            s += ", ".join(ids) + "\n"
    return s


# ---------------------------------------------------------------------------------- frd writer

FMT_HDR = "    1C{name:<70}\n"


def E12(v):
    return f"{v:12.5E}"


def frd_head(model, users=()):
    s = f"    1C{model}\n"
    for u in users:
        s += f"    1U{u}\n"
    return s


def frd_nodes(nodes, fmt):
    s = f"    2C{'':18}{len(nodes):12d}{'':37}{fmt:2d}\n"
    for n in sorted(nodes):
        w = 10 if fmt else 5
        s += f" -1{n:{w}d}" + "".join(E12(c) for c in nodes[n]) + "\n"
    return s + " -3\n"


def frd_elems(elems, fmt):
    """elems: list of (nr, type, nodes)."""
    s = f"    3C{'':18}{len(elems):12d}{'':37}{fmt:2d}\n"
    for nr, t, nd in elems:
        if fmt:
            s += f" -1{nr:10d}{t:5d}{0:5d}{1:5d}\n"
            per, w = 10, 10
        else:
            s += f" -1{nr:5d}{t:5d}{0:5d}{1:5d}\n"
            per, w = 15, 5
        for i in range(0, len(nd), per):
            s += " -2" + "".join(f"{x:{w}d}" for x in nd[i:i + per]) + "\n"
    return s + " -3\n"


def frd_block(fmt, name, comps, vals, value=1.0, numnod=None, text="", ictype=0, step=1,
              analys="", irtype=1, pheaders=(), minus6=None, matdep=False):
    """comps: [(name, ictype, icind1, icind2, iexist)], vals: {node: [values]}"""
    s = "".join(f"    1{p}\n" for p in pheaders)   # p = "PHID  1", "PMODE  3", ...
    nn = len(vals) if numnod is None else numnod
    s += f"  100CL{101:5d}{E12(value)}{nn:12d}{text:<20}{ictype:2d}{step:5d}{analys:<10}{fmt:2d}\n"
    s += f" -4  {name:<8}{len(comps):5d}{irtype:5d}\n"
    for c in comps:
        s += f" -5  {c[0]:<8}{1:5d}{c[1]:5d}{c[2]:5d}{c[3]:5d}{c[4]:5d}\n"
    if minus6:
        s += f" -6{1:5d}{len(minus6):5d}" + "".join(f"{x:3d}" for x in minus6) + "\n"
    w = 10 if fmt else 5
    nv = sum(1 for c in comps if c[4] != 1)
    for n in sorted(vals):
        v = vals[n][:nv]
        if matdep:
            s += f" -1{n:{w}d}{1:5d}\n"
            for i in range(0, len(v), 6):
                s += f" -2{1:{w}d}" + "".join(E12(x) for x in v[i:i + 6]) + "\n"
            continue
        for i in range(0, len(v), 6):
            key = " -1" + f"{n:{w}d}" if i == 0 else " -2" + " " * w
            s += key + "".join(E12(x) for x in v[i:i + 6]) + "\n"
    return s + " -3\n"


def field(nodes, k, fn):
    return {n: [fn(*nodes[n], c) for c in range(k)] for n in nodes}


# a 2x2x1 hex8 block shifted away from the x-axis (y in [1, 2]): 18 nodes, 4 elements
BN, BC = hexgrid(2, 2, 1, size=(2., 1., 1.), org=(0., 1., 0.))
BELEMS = [(i + 1, 1, c) for i, c in enumerate(BC)]


def sxx(x, y, z, c):
    return round((c + 1) * 10. + 3. * x - 2. * y + z + 0.5 * c * x * y, 4)


STR6 = [("SXX", 4, 1, 1, 0), ("SYY", 4, 2, 2, 0), ("SZZ", 4, 3, 3, 0),
        ("SXY", 4, 1, 2, 0), ("SYZ", 4, 2, 3, 0), ("SZX", 4, 3, 1, 0)]
DISP4 = [("D1", 2, 1, 0, 0), ("D2", 2, 2, 0, 0), ("D3", 2, 3, 0, 0), ("ALL", 2, 0, 0, 1)]


def disp(x, y, z, c):
    return round(1e-3 * (c + 1) * (x + 0.3 * y - 0.2 * z), 6)


# ----------------------------------------------------------------- short-format frd (format 0)

def short_frd():
    nodes = dict(BN)
    el = list(BELEMS)
    # a quad4 shell and a beam on existing nodes (element types 9 and 11 in the short format)
    el.append((5, 9, [10, 11, 14, 13]))
    el.append((6, 11, [1, 2]))
    s = frd_head("short", ["USER  cgx_gap", "DATE  fixed", "TIME  fixed", "PGM   handwritten",
                           "MAT    1STEEL"])
    s += frd_nodes(nodes, 0) + frd_elems(el, 0)
    # frequency step: PHID/PMODE parameters end up in the dataset text
    s += frd_block(0, "DISP", DISP4, field(nodes, 3, disp), value=125.5, ictype=2, step=1,
                   analys="MODAL", pheaders=["PHID          0", "PMODE         3", "PFREQ   1.255E+02"])
    s += frd_block(0, "STRESS", STR6, field(nodes, 6, sxx), value=1., step=1)
    # 8 components: continuation (-2) lines
    comps8 = [(f"V{i + 1}", 1, 0, 0, 0) for i in range(8)]
    s += frd_block(0, "MYDATA", comps8, field(nodes, 8, sxx), value=2., step=2)
    # number of nodes not given: read immediately (no offset)
    s += frd_block(0, "TEMPA", [("T", 1, 0, 0, 0)], field(nodes, 1, sxx), value=3., numnod=0, step=3)
    s += frd_block(0, "MYDATB", comps8, field(nodes, 8, disp), value=3.5, numnod=0, step=3)
    # material dependent stresses (irtype 2)
    s += frd_block(0, "STRESS", STR6, field(nodes, 6, sxx), value=4., step=4, irtype=2, matdep=True)
    # -6 record: reorder of the components
    s += frd_block(0, "FORC", [("F1", 2, 1, 0, 0), ("F2", 2, 2, 0, 0), ("F3", 2, 3, 0, 0)],
                   field(nodes, 3, disp), value=5., step=5, minus6=[3, 1, 2])
    # element data (irtype 3): skipped by cgx
    s += frd_block(0, "ELDAT", [("E1", 1, 0, 0, 0)], field(nodes, 1, sxx), value=6., step=6, irtype=3)
    # old-style blocks: 4 (displacements), 5 (stresses, values on the following line), 7 and 9
    s += f"    4C{'':6}{E12(7.)}\n"
    for n in sorted(nodes):
        s += f" -1{n:5d}" + "".join(E12(disp(*nodes[n], c)) for c in range(3)) + "\n"
    s += " -3\n"
    s += f"    5C{'':6}{E12(8.)}\n"
    for n in sorted(nodes):
        s += f" -1{n:5d}\n -2{'':5}" + "".join(E12(sxx(*nodes[n], c)) for c in range(6)) + "\n"
    s += " -3\n"
    for k, v in ((7, 9.), (9, 10.)):
        s += f"    {k}C{'':6}{E12(v)}\n"
        for n in sorted(nodes):
            s += f" -1{n:5d}" + E12(sxx(*nodes[n], k)) + "\n"
        s += " -3\n"
    # unknown block and a second mesh: both skipped
    s += "    6C   unknown block\n -1    1 1.00000E+00\n -3\n"
    s += frd_nodes({1: (0., 0., 0.)}, 0)
    return s + "9999\n"


# ----------------------------------------------------------------- long-format stress variants

def stress_frd():
    nodes = dict(BN)
    s = frd_head("stress", ["USER  cgx_gap", "DATE  fixed", "TIME  fixed"])
    s += frd_nodes(nodes, 1) + frd_elems(BELEMS, 1)
    # plane-stress results with 4 tensor components: cgx adds the missing ones
    s += frd_block(1, "STRESS", [("SXX", 4, 1, 1, 0), ("SYY", 4, 2, 2, 0), ("SZZ", 4, 3, 3, 0),
                                 ("SXY", 4, 1, 2, 0)], field(nodes, 4, sxx), value=1., step=1)
    # abaqus cylindrical, abaqus cylindrical with swapped shear names, marc cylindrical
    for i, names in enumerate((["RR", "ZZ", "TT", "RZ", "ZT", "TR"], ["RR", "ZZ", "TT", "ZR", "TZ", "RT"],
                               ["ZZ", "RR", "TT", "ZR", "RT", "TZ"])):
        comps = [(f"S{nm}", 4, j + 1, j + 1, 0) for j, nm in enumerate(names)]
        s += frd_block(1, "STRESS", comps, field(nodes, 6, sxx), value=2. + i, step=2 + i)
    # stress amplitudes with phase angles (STRESP before STRESS, same value)
    s += frd_block(1, "STRESP", [(c[0].replace("S", "P", 1), 4, c[2], c[3], 0) for c in STR6],
                   field(nodes, 6, lambda x, y, z, c: round(15. * c + 10. * x, 3)), value=5., step=5)
    s += frd_block(1, "STRESS", STR6, field(nodes, 6, sxx), value=5., step=5)
    # complex stress tensor: 6 amplitudes, 6 phases (ictype 14)
    c14 = [(n, 14, a, b, 0) for n, _, a, b, _ in STR6] + \
          [("P" + n[1:], 14, a, b, 0) for n, _, a, b, _ in STR6]
    s += frd_block(1, "STRESS", c14, field(nodes, 12, lambda x, y, z, c: sxx(x, y, z, c) if c < 6
                                            else round(20. * (c - 6) + 5. * y, 3)), value=6., step=6)
    # strains (TOSTRAIN, ME... with the stress-to-strain factor) and plastic strain PE
    s += frd_block(1, "TOSTRAIN", [("EXX", 4, 1, 1, 0), ("EYY", 4, 2, 2, 0), ("EZZ", 4, 3, 3, 0),
                                   ("EXY", 4, 1, 2, 0), ("EYZ", 4, 2, 3, 0), ("EZX", 4, 3, 1, 0)],
                   field(nodes, 6, lambda x, y, z, c: 1e-4 * sxx(x, y, z, c)), value=7., step=7)
    s += frd_block(1, "PE", [("PE", 1, 0, 0, 0)], field(nodes, 1, lambda x, y, z, c: 1e-3 * x), value=7., step=7)
    # complex displacement (3 amplitudes, 3 phases, ictype 12)
    c12 = [("MAG1", 12, 1, 0, 0), ("MAG2", 12, 2, 0, 0), ("MAG3", 12, 3, 0, 0),
           ("PHA1", 12, 4, 0, 0), ("PHA2", 12, 5, 0, 0), ("PHA3", 12, 6, 0, 0)]
    s += frd_block(1, "DISP", c12, field(nodes, 6, lambda x, y, z, c: disp(x, y, z, c) if c < 3
                                          else 30. * c + 2. * x), value=8., ictype=2, step=8)
    return s + "9999\n"


# ----------------------------------------------------------------- cyclic symmetry results

def cyclic_frd():
    nodes = dict(BN)
    s = frd_head("cycsym", ["USER  cgx_gap", "DATE  fixed", "TIME  fixed"])
    s += frd_nodes(nodes, 1) + frd_elems(BELEMS, 1)
    ph = ["PHID          1", "PAX    0.00000E+00 0.00000E+00 0.00000E+00 1.00000E+00 0.00000E+00 0.00000E+00"]
    d3 = [("D1", 2, 1, 0, 0), ("D2", 2, 2, 0, 0), ("D3", 2, 3, 0, 0), ("ALL", 2, 0, 0, 1)]
    s += frd_block(1, "DISP", d3, field(nodes, 3, disp), value=100., ictype=2, step=1, pheaders=ph)
    s += frd_block(1, "DISPI", d3, field(nodes, 3, lambda x, y, z, c: -disp(x, y, z, c)), value=100.,
                   ictype=2, step=1, pheaders=ph)
    s += frd_block(1, "STRESS", STR6, field(nodes, 6, sxx), value=100., ictype=2, step=1, pheaders=ph)
    s += frd_block(1, "STRESSI", STR6, field(nodes, 6, lambda x, y, z, c: 0.5 * sxx(x, y, z, c)),
                   value=100., ictype=2, step=1, pheaders=ph)
    c12 = [("MAG1", 12, 1, 0, 0), ("MAG2", 12, 2, 0, 0), ("MAG3", 12, 3, 0, 0),
           ("PHA1", 12, 4, 0, 0), ("PHA2", 12, 5, 0, 0), ("PHA3", 12, 6, 0, 0)]
    s += frd_block(1, "PDISP", c12, field(nodes, 6, lambda x, y, z, c: disp(x, y, z, c) if c < 3
                                           else 10. * c + 5. * y), value=100., ictype=2, step=1, pheaders=ph)
    # a vector without imaginary part in another step: treated as nd=0
    s += frd_block(1, "VELO", d3, field(nodes, 3, disp), value=200., ictype=2, step=2, pheaders=ph)
    s += frd_block(1, "TEMP", [("T", 1, 0, 0, 0)], field(nodes, 1, sxx), value=200., ictype=2, step=2,
                   pheaders=ph)
    return s + "9999\n"


# ----------------------------------------------------------------- vtk

def vtk_file():
    nodes, cells = hexgrid(1, 1, 1, size=(1., 1., 1.))
    nodes = dict(nodes)
    tt = tets(nodes, cells)[:2]                                    # two linear tets
    t10 = quadratic(nodes, [tets(nodes, cells)[2]])                # one quadratic tet (adds nodes)
    ids = sorted(nodes)
    ix = {n: i for i, n in enumerate(ids)}
    tri = [[ids[0], ids[1], ids[2]]]
    q8n = quadratic(nodes, [[cells[0][4], cells[0][5], cells[0][6], cells[0][7]]], key=40)
    ids = sorted(nodes)
    ix = {n: i for i, n in enumerate(ids)}
    cl = [(10, t) for t in tt] + [(24, t10[0]), (5, tri[0]), (23, q8n[0])]
    s = "# vtk DataFile Version 3.0\ncgx_gap vtk\nASCII\nDATASET UNSTRUCTURED_GRID\n"
    s += f"POINTS {len(ids)} double\n"
    for n in ids:
        s += " ".join(f6(c) for c in nodes[n]) + "\n"
    s += f"\nCELLS {len(cl)} {sum(len(c[1]) + 1 for c in cl)}\n"
    for _, c in cl:
        s += f"{len(c)} " + " ".join(str(ix[n]) for n in c) + "\n"
    s += f"\nCELL_TYPES {len(cl)}\n" + "".join(f"{t}\n" for t, _ in cl)
    s += f"\nPOINT_DATA {len(ids)}\nSCALARS TEMP double\nLOOKUP_TABLE default\n"
    for n in ids:
        x, y, z = nodes[n]
        s += f"{f6(100 + 10 * x + 5 * y + z)}\n"
    s += "\nVECTORS DISP double\n"
    for n in ids:
        x, y, z = nodes[n]
        s += f"{f6(0.01 * x)} {f6(-0.02 * y)} {f6(0.03 * z)}\n"
    s += "\nTENSORS STRESS double\n"
    for n in ids:
        x, y, z = nodes[n]
        a, b, c = 100 * x, 50 * y, 25 * z
        s += " ".join(f6(v) for v in (a, 5., 2., 5., b, 3., 2., 3., c)) + "\n"
    return s


# ----------------------------------------------------------------- inp decks

MAT = """*MATERIAL, NAME=STEEL
*ELASTIC
210000., 0.3, 20.
200000., 0.3, 400.
*EXPANSION
1.2e-5, 20.
1.4e-5, 400.
*CONDUCTIVITY
50., 20.
40., 400.
*SPECIFIC HEAT
4.6e8, 20.
5.0e8, 400.
*DENSITY
7.85e-9
*PLASTIC
300., 0., 20.
400., 0.1, 20.
"""


def solid_types_deck():
    """One element of each solid type (separate nodes), all with initial stresses."""
    nodes = {}
    out = ""
    els = []

    def block(org):
        n, c = hexgrid(1, 1, 1, org=org, n0=(max(nodes) + 1) if nodes else 1)
        nodes.update(n)
        return n, c

    eid = 1
    order = []
    # (number of integration points); the one-point elements first: cgx extrapolates them with
    # the integration-point index left over from the previous element
    for k, (typ, nip) in enumerate((("C3D8R", 1), ("C3D4", 1), ("C3D8", 8), ("C3D20", 27),
                                     ("C3D20R", 8), ("C3D10", 4), ("C3D6", 2), ("C3D15", 9))):
        n, c = block((2. * k, 0., 0.))
        if typ.startswith("C3D8"):
            e = [c[0]]
        elif typ.startswith("C3D20"):
            e = quadratic(nodes, [c[0]])
        elif typ == "C3D4":
            e = tets(nodes, c)[:1]
        elif typ == "C3D10":
            e = quadratic(nodes, tets(nodes, c)[:1])
        elif typ == "C3D6":
            e = wedges(c)[:1]
        else:
            e = quadratic(nodes, wedges(c)[:1])
        els.append((typ, f"E{typ}", e, eid))
        order.append((eid, nip))
        eid += 1
    out += inp_nodes(nodes)
    for typ, es, e, e0 in els:
        out += inp_elems(typ, es, e, e0)
    out += "*ELSET, ELSET=Eall\n" + ", ".join(str(e) for e, _ in order) + "\n"
    out += "*NSET, NSET=NLEFT, GENERATE\n1, 4, 1\n"
    out += MAT + "*SOLID SECTION, ELSET=Eall, MATERIAL=STEEL\n"
    out += "*INITIAL CONDITIONS, TYPE=STRESS\n"
    for e, nip in order:
        for p in range(nip):
            out += f"{e}, {p + 1}, {10. * e + p}, {-5. * e}, {2. * p}, {1.5 * e}, {0.5 * p}, {-1.}\n"
    out += "*INITIAL CONDITIONS, TYPE=PLASTIC STRAIN\n"
    for e, nip in order:
        for p in range(nip):
            out += f"{e}, {p + 1}, {1e-3 * e}, {-5e-4 * e}, {1e-4 * p}, 0., 0., {2e-4}\n"
    out += "*INITIAL CONDITIONS, TYPE=TEMPERATURE\nNall, 20.\nNLEFT, 80.\n3, 120.\n"
    out += "*INITIAL CONDITIONS, TYPE=DISPLACEMENT\nNLEFT, 1, 0.01\n5, 2, -0.02\n6, 3, 0.005\n"
    out += "*INITIAL CONDITIONS, TYPE=FLUID VELOCITY\nNall, 1, 10.\n7, 2, 3.\n"
    out += "*INITIAL CONDITIONS, TYPE=PRESSURE\nNall, 1.e5\n8, 2.e5\n"
    out += "*INITIAL CONDITIONS, TYPE=TOTAL TEMPERATURE\nNall, 300.\n"
    out += "*INITIAL CONDITIONS, TYPE=MASS FLOW\nNLEFT, 0.5\n"
    out += "*INITIAL CONDITIONS, TYPE=SOLUTION\nEall, 1.\n"
    out += "*STEP\n*STATIC\n*BOUNDARY\nNLEFT, 1, 3\n*END STEP\n"
    return out


def cfd_deck():
    """Fluid hex block (F3D8) with face boundary conditions, face equations and mass flow."""
    nodes, cells = hexgrid(3, 2, 1, size=(3., 2., 1.))
    s = "*HEADING\ncgx_gap cfd deck\n" + inp_nodes(nodes)
    s += inp_elems("F3D8", "Efluid", cells, 1)
    s += "*ELSET, ELSET=INLET\n1, 4\n*ELSET, ELSET=OUTLET\n3, 6\n"
    s += "*SURFACE, NAME=SWALL, TYPE=ELEMENT\n1, S3\n2, S3\n3, S3\n4, S5\n5, S5\n6, S5\n"
    s += "*MATERIAL, NAME=AIR\n*DENSITY\n1.2\n*FLUID SECTION, ELSET=Efluid, MATERIAL=AIR\n"
    s += "*INITIAL CONDITIONS, TYPE=FLUID VELOCITY\nNall, 1, 1.\nNall, 2, 0.\nNall, 3, 0.\n"
    s += "*INITIAL CONDITIONS, TYPE=PRESSURE\nNall, 1.\n"
    s += "*EQUATIONF\n2\n3, S4, 1, 1., 1, S6, 1, -1.\n2\n6, S4, 2, 1., 4, S6, 2, -1.\n"
    s += "*STEP\n*CFD\n"
    s += "*BOUNDARYF\nINLET, S6, 1, 1, 1.\nINLET, S6, 2, 3, 0.\n2, S1, 1, 3, 0.\nSWALL, , 1, 3, 0.\n"
    s += "OUTLET, S4, 8, 8, 1.\n5, S2, 11, 11, 300.\n"
    s += "*MASS FLOW\nINLET, M6, 0.5\n3, M4, -0.2\nSWALL, M, 0.\n"
    s += "*DFLUX\n2, S1, 10.\nINLET, BF, 5.\n"
    s += "*END STEP\n*STEP\n*CFD\n*BOUNDARYF\nINLET, S6, 1, 1, 2.\n*END STEP\n"
    return s


def loads_deck():
    """Solid block + quad/tri shells + beams: loads in two steps, transforms, contact keywords."""
    nodes, cells = hexgrid(3, 2, 2, size=(3., 2., 2.), org=(0., 1., 0.))
    nmax = max(nodes)
    # shell plate above the block (separate nodes), quad and tri shells
    sn, sc = hexgrid(2, 2, 1, size=(2., 2., 0.1), org=(0., 1., 3.), n0=nmax + 1)
    sn = {k: v for k, v in sn.items() if abs(v[2] - 3.) < 1e-9}
    nodes.update(sn)
    quads = [c[:4] for c in sc]
    s4 = quads[:2]
    s3 = [[quads[2][0], quads[2][1], quads[2][2]], [quads[2][0], quads[2][2], quads[2][3]]]
    s8 = quadratic(nodes, [quads[3]], key=40)
    nmax = max(nodes)
    nodes[nmax + 1] = (5., 1., 0.)
    nodes[nmax + 2] = (6., 1., 0.)
    beam = [[nmax + 1, nmax + 2]]
    s = "*HEADING\ncgx_gap loads deck\n"
    s += "*INCLUDE, INPUT=xg_inp_loads_mesh.inp\n"
    mesh = inp_nodes(nodes) + inp_elems("C3D8R", "Esolid", cells, 1)
    mesh += inp_elems("S4R", "Eshell4", s4, 101) + inp_elems("S3", "Eshell3", s3, 111)
    mesh += inp_elems("S8R", "Eshell8", s8, 121) + inp_elems("B31", "Ebeam", beam, 131)
    mesh += inp_elems("T3D2", "Etruss", [[nmax + 1, 1]], 141)
    mesh += inp_elems("M3D4", "Emem", [quads[0]], 151)
    s += "*NSET, NSET=NFIX\n" + ", ".join(str(n) for n in sorted(nodes) if nodes[n][0] == 0. and nodes[n][2] < 2.5) + "\n"
    s += "*NSET, NSET=NTIP\n" + ", ".join(str(n) for n in sorted(nodes) if nodes[n][0] == 3. and nodes[n][2] < 2.5) + "\n"
    s += "*NSET, NSET=NCYL, GENERATE\n1, 12, 1\n"
    s += "*ELSET, ELSET=ETOP, GENERATE\n7, 12, 1\n"
    s += "*SURFACE, NAME=STOP, TYPE=ELEMENT\nETOP, S2\n"
    s += "*SURFACE, NAME=SBOT, TYPE=ELEMENT\n1, S1\n2, S1\n"
    s += "*SURFACE, NAME=SNODE, TYPE=NODE\nNTIP\n"
    s += "*TRANSFORM, NSET=NTIP, TYPE=R\n0., 1., 0., -1., 0., 0.\n"
    s += "*TRANSFORM, NSET=NCYL, TYPE=C\n0., 0., 0., 1., 0., 0.\n"
    s += MAT + "*AMPLITUDE, NAME=A1\n0., 0., 1., 1.\n*AMPLITUDE, NAME=A2, TIME=TOTAL TIME\n0., 1., 2., 0.5\n"
    s += "*SOLID SECTION, ELSET=Esolid, MATERIAL=STEEL\n*SHELL SECTION, ELSET=Eshell4, MATERIAL=STEEL\n0.1\n"
    s += "*SHELL SECTION, ELSET=Eshell3, MATERIAL=STEEL, OFFSET=0.5\n0.1\n"
    s += "*EQUATION\n2\n5, 1, 1., 6, 1, -1.\n*MPC\nBEAM, 7, 8\n"
    s += "*SURFACE INTERACTION, NAME=SI1\n*SURFACE BEHAVIOR, PRESSURE-OVERCLOSURE=LINEAR\n1e6\n"
    s += "*CONTACT PAIR, INTERACTION=SI1, TYPE=SURFACE TO SURFACE\nSBOT, STOP\n"
    s += "*TIE, NAME=T1\nSNODE, STOP\n"
    s += "*TEMPERATURE\nNall, 20.\nNFIX, 100.\n3, 150.\n"
    s += "*UNKNOWNKEYWORD, PARAM=1\n1, 2\n"
    s += "*STEP\n*STATIC\n0.1, 1.\n"
    s += "*BOUNDARY\nNFIX, 1, 3\n" + f"{nmax + 1}, 1, 6, 0.\n" + "NTIP, 2, 2, 0.01\n"
    s += "*CLOAD\nNTIP, 1, 10.\nNTIP, 2, -5.\n" + f"{nmax + 2}, 4, 2.5\n{nmax + 2}, 6, -1.\n" + "NCYL, 3, 1.\n7, 5, 3.\n"
    s += "*DLOAD\n1, P1, 1.5\nETOP, P2, -2.\n101, P, 0.3\n111, P, 0.2\n121, P, 0.4\nEsolid, GRAV, 9.81, 0., 0., -1.\n"
    s += "*DSLOAD\nSTOP, P, 0.7\n"
    s += "*CFLUX\nNTIP, 11, 5.\n9, 11, 1.\n"
    s += "*DFLUX\n1, S1, 2.\nETOP, S2, 3.\n101, S, 1.\n"
    s += "*FILM\n1, F1, 20., 5.\nETOP, F2, 30., 6.\n2, F1FC, 12, 3.\n"
    s += "4, F1NU, 1.\n5, F1FCNU, 12\n"
    s += "*RADIATE\n1, R1, 300., 0.8\nETOP, R2CR, 400., 0.7\n101, R, 350., 0.6\n3, R1NU, 0.5\n4, R1CRNU, 0.6\n"
    s += "*END STEP\n*STEP\n*STATIC\n"
    s += "*CLOAD, SECTOR=2\nNTIP, 1, 20.\n*CLOAD\nNFIX, 3, 1.\n"
    s += "*DLOAD, SECTOR=1\n1, P1, 3.\n*FILM\n1, F1, 50., 5.\n*RADIATE, CAVITY=C1\n1, R1CR, 300., 0.5\n"
    s += "*TEMPERATURE\nNall, 200.\n*END STEP\n"
    return s, mesh


def list_deck():
    """C3D8 block + C3D10 + C3D6 for readlist element faces."""
    nodes, cells = hexgrid(2, 1, 1, size=(2., 1., 1.))
    n2, c2 = hexgrid(1, 1, 1, org=(3., 0., 0.), n0=max(nodes) + 1)
    nodes.update(n2)
    t10 = quadratic(nodes, tets(nodes, c2)[:1])
    n3, c3 = hexgrid(1, 1, 1, org=(5., 0., 0.), n0=max(nodes) + 1)
    nodes.update(n3)
    w6 = wedges(c3)[:1]
    s = inp_nodes(nodes) + inp_elems("C3D8", "Ehex", cells, 1) + inp_elems("C3D10", "Etet", t10, 3)
    s += inp_elems("C3D6", "Ewed", w6, 4)
    return s


def neigh_deck(kind):
    """Two touching meshes: lower block of wedges (or C3D15), upper block of tets (or C3D10)."""
    lo, lc = hexgrid(2, 2, 1, size=(2., 2., 1.))
    up, uc = hexgrid(2, 2, 1, size=(2., 2., 1.), org=(0., 0., 1.), n0=max(lo) + 1)
    nodes = dict(lo)
    nodes.update(up)
    w = wedges(lc)
    t = tets(nodes, uc)
    if kind == "quad":
        w = quadratic(nodes, w)
        t = quadratic(nodes, t)
        return inp_nodes(nodes) + inp_elems("C3D15", "Elow", w, 1) + inp_elems("C3D10", "Eup", t, 101)
    return inp_nodes(nodes) + inp_elems("C3D6", "Elow", w, 1) + inp_elems("C3D4", "Eup", t, 101)


def skv_file():
    names = ["x", "y", "pt", "ps", "ts", "tt", "cz", "cr", "cu", "ro", "ma", "c2z", "c2r", "c2u"]
    s = "skv result export\n"
    for sec in range(3):
        s += "Gitterlinie %d\n" % (sec + 1)
        s += "  ".join(names) + "\n"
        s += "units\n"
        for sl in range(4):
            x = 0.1 * sec
            y = 0.2 + 0.05 * sl
            v = [101325. + 100 * sl, 100000. + 50 * sec, 290. + sl, 300. + sec, 50. + sl, 2. * sec,
                 10. + sl, 1.2, 0.3, 60. + sec, 3. * sl, 12.]
            s += f"{x:.3f} {y:.3f} " + " ".join(f"{a:.4f}" for a in v) + "\n"
        s += "\n"
    return s


# --------------------------------------------------------------------------------- cases

def add(case):
    SF = "xg_read_frd_short.frd"
    short = short_frd()
    # writing all datasets of this file back ('send out frd ds') segfaults the gold (NOTES.md): mesh only
    case("read_frd_short_lazy", """
read xg_read_frd_short.frd
prnt usr
ds 1 e 1
prnt par
ds 1 e 4
ds 2 e 1
ds 2 e 7
ds 3 e 8
ds 4 e 1
ds 5 e 6
ds 6 e 2
ds 7 e 1
ds 8 e 1
ds 9 e 3
ds 10 e 1
ds 11 e 1
prnt se all
seta out e all
comp out do
send out frd
""", files={SF: short})

    case("read_frd_short_direct", """
read xg_read_frd_short.frd add
ds 2 e 3
ds 3 e 5
ds 6 e 1
ds 7 e 2
seta out e all
comp out do
send out frd
send out abq
""", files={SF: short})

    SFS = "xg_read_frd_stress.frd"
    case("ds_calc_stress_variants", """
read xg_read_frd_stress.frd
ds 1 e 1
ds 1 e 7
ds 2 e 7
ds 2 e 9
ds 3 e 7
ds 4 e 8
ds 5 e 1
ds 6 e 7
ds 6 e 10
ds 7 e 13
ds 7 e 24
ds 8 e 7
ds 9 e 1
ds 10 e 4
prnt se all
seta out e all
comp out do
send out frd ds+
""", files={SFS: stress_frd()})

    case("ds_calc_stress_direct", """
read xg_read_frd_stress.frd add
ds 6 e 13
ds 7 e 13
enq all hi rec 1. 1.5 _ 0.6 h
enq all lo rec 1. 1.5 _ 0.6 l
seta out e all
comp out do
send out frd ds7
""", files={SFS: stress_frd()})

    CF = "xg_read_frd_cyclic.frd"
    case("post_copy_cyclic_results", """
read xg_read_frd_cyclic.frd add
ds 1 e 1
ds 3 e 7
ds 5 e 1
copy all seg1 rot x 30
ds 1 e 2
ds 2 e 2
ds 3 e 1
ds 4 e 1
ds 5 e 4
ds 6 e 1
seta out e all
comp out do
send out frd ds
""", files={CF: cyclic_frd()})

    case("post_copy_results_rot_mir", """
read cant.frd add
ds 2 e 1
ds 4 e 1
copy all r90 rot z 90
copy all m1 mir x
ds 2 e 7
ds 4 e 1
prnt info
seta out e all
comp out do
send out frd ds2
send out frd ds4
""", inputs=["cant.frd"])

    # binary frd written by cgx (pre-step) and read back, lazily and immediately
    case("read_frd_bin_back", """
read tobin.frd
ds 2 e 1
ds 2 e 7
ds 3 e 2
ds l e 1
prnt se all
seta out e all
comp out do
send out frd ds2
""", inputs=["cant.frd"], files={"xg_read_frd_bin_pre.fbl": "read cant.frd\nseta tobin e all\ncomp tobin do\nsend tobin frd bin\n"},
         steps=[{"cgx": "xg_read_frd_bin_pre.fbl"}])
    case("read_frd_dbin_back", """
read todb.frd add
ds 1 e 3
ds 2 e 1
ds 4 e 1
seta out e all
comp out do
send out frd ds1
send out frd ds2
""", inputs=["cant.frd"], files={"xg_read_frd_dbin_pre.fbl": "read cant.frd\nseta todb e all\ncomp todb do\nsend todb frd dbin\n"},
         steps=[{"cgx": "xg_read_frd_dbin_pre.fbl"}])
    case("read_frd_dbin_lazy", """
read todb.frd
ds 2 e 1
ds 5 e 2
ds 6 e 7
seta out e all
comp out do
send out frd ds6
""", inputs=["cant.frd"], files={"xg_read_frd_dbin_pre.fbl": "read cant.frd\nseta todb e all\ncomp todb do\nsend todb frd dbin\n"},
         steps=[{"cgx": "xg_read_frd_dbin_pre.fbl"}])

    case("read_frd_new_and_set", """
read cant.frd
ds 1 e 1
ds 2 e 1
read cant.frd new
read xg_read_frd_pos.frd pos1
prnt se pos1
ds 2 e 7
enq all hit set pos1 1. h
prnt se hit
""", inputs=["cant.frd"], files={"xg_read_frd_pos.frd":
                                 frd_head("pos") + frd_nodes({40: (0.5, 0.5, 4.)}, 1) + "9999\n"})

    # trfm on tensors (cylindrical about x, y, z and back), on a vector, range form
    case("ds_trfm_tensor", """
read cant.frd
ds 2 e 1
trfm cyl x
ds 2 e 1
ds 2 e 6
trfm rec x
ds 2 e 1
ds 6 e 1
trfm cyl y
trfm rec y
ds 10 e 1
trfm cyl z
ds 10 e 4
trfm rec z
ds 14 e 1
trfm cyl z 14 21
trfm rec q
prnt par
seta out e all
comp out do
send out frd ds2
send out frd ds6
send out frd ds10
send out frd ds14
""", inputs=["cant.frd"])

    # ccx input files
    case("inp_solid_types_initial", """
read xg_inp_solid.inp inp
prnt se
prnt mat
ds 1 e 1
ds 1 e 7
ds 2 e 1
ds 3 e 1
ds 4 e 1
ds 5 e 2
ds 6 e 1
ds 7 e 1
ds 8 e 1
elty
send all frd ds
""", files={"xg_inp_solid.inp": solid_types_deck()})

    case("inp_cfd_faces", """
read xg_inp_cfd.inp inp
prnt se
prnt se *stp*
ds 1 e 1
ds 2 e 1
ds l e 1
send all frd ds
send all abq
""", files={"xg_inp_cfd.inp": cfd_deck()})

    deck, mesh = loads_deck()
    case("inp_loads_steps", """
read xg_inp_loads.inp inp
prnt se
prnt amp
prnt amp A*
prnt mat STEEL
ds 1 e 1
ds 2 e 1
ds 3 e 1
ds 4 e 1
ds 5 e 1
ds 6 e 1
ds 7 e 1
ds l e 1
send all frd ds
""", files={"xg_inp_loads.inp": deck, "xg_inp_loads_mesh.inp": mesh})

    case("inp_read_modes", """
read xg_inp_list.inp inp
read xg_inp_list.inp inp add
prnt info
read xg_inp_list.inp inp nom
read xg_inp_solid.inp inp add
prnt info
send all abq
""", files={"xg_inp_list.inp": list_deck(), "xg_inp_solid.inp": solid_types_deck()})

    case("inp_user_temp_include", """
read xg_inp_utemp.inp inp
prnt se
""", files={"xg_inp_utemp.inp": list_deck() + "*STEP\n*STATIC\n*TEMPERATURE, USER\n*UTEMPINCLUDE, INPUT=nofile.txt\n*END STEP\n"})

    case("read_list_nodes_faces", """
read xg_inp_list.inp inp
read xg_rl_faces.lst -e
prnt sq
read xg_rl_faces2.lst -e2
read xg_rl_nodes.lst -n
read xg_rl_nodes.lst -n2
read xg_rl_nodes.lst -x
prnt se xg_rl*
send xg_rl_faces abq names
""", files={"xg_inp_list.inp": list_deck(),
            "xg_rl_faces.lst": "1, S1\n1, S2\n1, S3\n2, S4\n2, S5\n2, S6\n2, S7\n3, S1\n3, S2\n3, S3\n3, S4\n4, S1\n",
            "xg_rl_faces2.lst": "a 1, S3\nb 2, S5\nc 3, S2\n",
            "xg_rl_nodes.lst": "1 3\n2 5\n5 7\n7 9\n"})

    case("read_vtk_cells_data", """
read xg_read_vtk.vtk vtk
prnt info
ds 1 e 1
ds 2 e 3
ds 3 e 1
ds 3 e 7
send all frd ds
send all abq
""", files={"xg_read_vtk.vtk": vtk_file()})

    case("post_call_userfunctions", """
read xg_inp_neigh.inp inp
call
seta zs n 1 2
call set zs z 0.
call set zs q 0.
call move Nall xg_call_move.txt
seta top n all
call add top 1 1
call dom
prnt se dom
call readskv
ds 1 e 1
ds 2 e 4
call add top 1 3
call add top 2 5
call abs 1 2
call unknownfn
send all frd ds
send all abq
""", files={"xg_inp_neigh.inp": neigh_deck("lin"), "xg_call_move.txt": "x x *\n0. 1.\n1. 1.5\n2. 2.\n",
            "skv.txt": skv_file()})

    case("post_neigh_tet_wedge", """
read xg_inp_neigh.inp inp
neigh all 0.01 abq tie
prnt se +*
neigh all 0.01 abq equ
neigh all 0.01 abq con 1e6 0.2
""", files={"xg_inp_neigh.inp": neigh_deck("lin")})

    case("post_neigh_quadratic", """
read xg_inp_neighq.inp inp
neigh all 0.01 abq tie yes
neigh all 0.01 abq nsc tie
neigh all 0.01 nas equ 123 c
prnt se +*
""", files={"xg_inp_neighq.inp": neigh_deck("quad")})

    # set enquiries and intersections on all entity types
    case("post_sete_seti", """
read blk.fbd
elty all he8
mesh all
seta s1 s s1
comp s1 d
seta s2 s s2
comp s2 d
seta b1 b b1
comp b1 d
seta both se s1 s2
seta lin l l1 l2 l3
seta lin2 l l1
seta pt p p1 p2
seta sh0 n 1 2 3
sete s1 n min
sete s1 e max
sete s1 p strict
sete lin2 l min
sete lin l max
sete s1 s min
sete b1 b strict
sete both se min
sete pt p max
sete s1 c min
sete s1 sh min
sete s1 L min
sete s1 S max
seti i1 n s1 b1
seti i2 e s1 b1
seti i3 p s1 b1
seti i4 l lin lin2
seti i5 s s1 b1
seti i6 b b1 all
seti i7 se both all
seti i8 c s1 b1
seti i9 L s1 b1
seti i10 S s1 b1
seti i11 sh s1 b1
seti i12 f s1 b1
seti i13 r s1 b1
prnt se i*
plot p all
plus l all
plus s all
plus b all
plus n s1
plus e s2
plus f s2
prnt ve
""", inputs=["blk.fbd"])

    case("post_enq_points", """
read blk.fbd
seta ref p p7
enq all near set ref 0.01 i
prnt se near
enq all ax cyl x 0. 0. 0.01 a
enq all ay cyl y 1.4142 _ 0.01 a
enq all az cyl z _ 1. 0.01 a
enq all c1 cx 1. 90. _ 0.01 a
enq all c2 cy _ _ 1. 0.01 a
enq all c3 cz 2.2361 26.565 0. 0.01 a
prnt se a*
prnt se c*
elty all he8
mesh all
seta refn n 1
enq all nn set refn 0.6 a
enq all np set ref 0.6 a
seta nodes n all
enq nodes zz rec 1. _ _ 0.01 a
enq nodes cn cy 1. 0. _ 0.3 a
prnt se nn
prnt se np
prnt se zz
prnt se cn
""", inputs=["blk.fbd"])

    case("post_map_volu_all_ds", """
read cant.frd
ds 2 e 1
pnt q1 0.1 0.1 1.
pnt q2 0.9 0.1 1.
pnt q3 0.9 0.9 1.
pnt q4 0.1 0.9 1.
pnt q5 0.1 0.1 6.
pnt q6 0.9 0.1 6.
pnt q7 0.9 0.9 6.
pnt q8 0.1 0.9 6.
line m1 q1 q2 2
line m2 q2 q3 2
line m3 q3 q4 2
line m4 q4 q1 2
line m5 q5 q6 2
line m6 q6 q7 2
line m7 q7 q8 2
line m8 q8 q5 2
line m9 q1 q5 6
line m10 q2 q6 6
line m11 q3 q7 6
line m12 q4 q8 6
gsur g1 + BLEND + m1 + m2 + m3 + m4
gsur g2 + BLEND + m5 + m6 + m7 + m8
body bb g1 g2
seta part b bb
comp part do
elty part he8
mesh part
seta slave n part
seta master e all
setr master e part
comp master do
map slave master volu ds
ds 1 e 1
ds 2 e 1
enq slave hi2 rec 0.5 0.5 3.5 0.3 h
send slave frd ds1
send slave frd ds2
""", inputs=["cant.frd"])
