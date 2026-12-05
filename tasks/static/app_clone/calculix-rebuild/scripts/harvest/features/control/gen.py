#!/usr/bin/env python3
"""Generate the control-group decks (decks/*.inp etc.) and cases.jsonl.

    python3 gen.py

Each case function returns either a deck string (single ccx job named after the
case id) or a dict {"files": {name: text}, "steps": [...], "inputs": [...]}.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from meshlib import ALU, STEEL, Grid2, Grid3, Mesh, elset, fmt, nset  # noqa: E402

PREFIX = "f_ctl_"
CASES = []


def case(fn):
    CASES.append(fn)
    return fn


def head(title):
    # a heading line must not start with '*' (it would be read as a keyword)
    return "*HEADING\nTest: %s\n" % title


def bar(etype="C3D8", nx=6, ny=2, nz=2, L=60.0, W=10.0, H=10.0, tets=False):
    m = Mesh()
    g = Grid3(m, nx, ny, nz, L, W, H)
    ids = g.tets(etype) if tets else g.hexes(etype)
    return m, g, ids


def cantilever_common(g, load_node=True):
    s = nset("FIX", g.face_nodes(0, 0)) + nset("TIP", g.face_nodes(0, 1))
    return s


# =============================================================== element types
@case
def c3d10t_static_freq():
    m, g, ids = bar("C3D10T", nx=4, ny=1, nz=1, L=40., W=10., H=10., tets=True)
    tip = g.face_nodes(0, 1)
    return (head("C3D10T cantilever: static tip load, then frequency") + m.node_block()
            + m.elem_block({"C3D10T": "EALL"}) + cantilever_common(g)
            + STEEL + "*SOLID SECTION,ELSET=EALL,MATERIAL=STEEL\n"
            + "*BOUNDARY\nFIX,1,3\n"
            + "*STEP\n*STATIC\n*CLOAD\nTIP,3,%s\n" % fmt(-1000. / len(tip))
            + "*NODE PRINT,NSET=TIP\nU\n*NODE PRINT,NSET=FIX,TOTALS=ONLY\nRF\n"
            + "*EL PRINT,ELSET=EALL,TOTALS=ONLY\nEVOL\n"
            + "*NODE FILE\nU\n*EL FILE\nS,E\n*END STEP\n"
            + "*STEP\n*FREQUENCY\n4\n*NODE FILE\nU\n*END STEP\n")


def plane_blocks(types, L=40., W=10., nx=4, ny=2, gap=20.):
    """One disconnected plane block per element type, stacked in y."""
    m = Mesh()
    blocks = []
    n0 = 1
    for k, t in enumerate(types):
        y0 = k * (W + gap)
        g = Grid2(m, nx, ny, L, W, y0=y0, n0=n0)
        ids = g.tris(t) if t[-1] in "36" else g.quads(t)
        blocks.append((t, g, ids))
        n0 = g.maxid() + 1
    return m, blocks


@case
def cps_family_cantilever():
    types = ["CPS3", "CPS4", "CPS4R", "CPS6", "CPS8", "CPS8R"]
    m, blocks = plane_blocks(types)
    s = head("plane stress cantilevers, every CPS type, edge pressure + gravity") + m.node_block()
    s += m.elem_block()
    s += elset("EALL", [e for _, _, ids in blocks for e in ids])
    fix, tips = [], []
    for t, g, ids in blocks:
        fix += g.edge_nodes(0, 0)
        tips.append(("TIP" + t, g.edge_nodes(0, 1)))
        # top edge: find elements of top row; use surface by element face
    s += nset("FIX", fix)
    for n, ids in tips:
        s += nset(n, ids)
    s += STEEL + "*SOLID SECTION,ELSET=EALL,MATERIAL=STEEL\n2.\n"
    # top-row elements: last nx (quads) or last 2*nx (tris) in each block; face 3 (quad) / 2 (tri)
    surf = "*SURFACE,NAME=STOP,TYPE=ELEMENT\n"
    for t, g, ids in blocks:
        if t[-1] in "36":
            # second triangle of each top-row cell has edge 3-1 ... use tri (0,2,3): face 2 is 2-3 = top
            for e in ids[-2 * g.nx:][1::2]:
                surf += "%d,S2\n" % e
        else:
            for e in ids[-g.nx:]:
                surf += "%d,S3\n" % e
    s += surf
    s += "*BOUNDARY\nFIX,1,2\n*STEP\n*STATIC\n*DLOAD\n"
    for t, g, ids in blocks:
        if t[-1] in "36":
            for e in ids[-2 * g.nx:][1::2]:
                s += "%d,P2,1.5\n" % e
        else:
            for e in ids[-g.nx:]:
                s += "%d,P3,1.5\n" % e
    s += "EALL,GRAV,9810.,0.,-1.,0.\n"
    for n, _ in tips:
        s += "*NODE PRINT,NSET=%s\nU\n" % n
    s += "*NODE PRINT,NSET=FIX,TOTALS=YES\nRF\n*EL PRINT,ELSET=EALL,TOTALS=YES\nEVOL,EMAS\n"
    s += "*NODE FILE\nU,RF\n*EL FILE\nS,E\n*END STEP\n"
    return s


@case
def cpe_family_thermal():
    types = ["CPE3", "CPE4", "CPE4R", "CPE6", "CPE8", "CPE8R"]
    m, blocks = plane_blocks(types, L=20., W=10., nx=2, ny=2)
    s = head("plane strain strips, every CPE type, heated with fixed left edge") + m.node_block()
    s += m.elem_block() + elset("EALL", [e for _, _, ids in blocks for e in ids])
    fix, bot, right = [], [], []
    for t, g, ids in blocks:
        fix += g.edge_nodes(0, 0)
        bot.append(g.node_at(0, 0))
        right += g.edge_nodes(0, 1)
    s += nset("FIX", fix) + nset("BOT", bot) + nset("RIGHT", right)
    s += ALU + "*SOLID SECTION,ELSET=EALL,MATERIAL=ALU\n1.\n"
    s += "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,20.\n"
    s += "*BOUNDARY\nFIX,1,1\nBOT,2,2\n*STEP\n*STATIC\n*TEMPERATURE\nNALL,120.\n"
    s += "*NODE PRINT,NSET=RIGHT\nU\n*EL PRINT,ELSET=EALL\nS,ME\n*NODE FILE\nU,NT\n*EL FILE\nS,E,ME,THE\n*END STEP\n"
    return s


def axi_deck(types, title, extra_load):
    m, blocks = plane_blocks(types, L=10., W=5., nx=4, ny=2, gap=10.)
    # radial coordinate x from 10 to 20
    for i, (x, y, z) in list(m.nodes.items()):
        m.nodes[i] = (x + 10., y, z)
    s = head(title) + m.node_block() + m.elem_block()
    s += elset("EALL", [e for _, _, ids in blocks for e in ids])
    bot, inner, outer = [], [], []
    for t, g, ids in blocks:
        bot += g.edge_nodes(1, 0) + g.edge_nodes(1, 1)
        inner += g.edge_nodes(0, 0)
        outer += g.edge_nodes(0, 1)
    s += nset("AXFIX", bot) + nset("INNER", inner) + nset("OUTER", outer)
    s += STEEL + "*SOLID SECTION,ELSET=EALL,MATERIAL=STEEL\n"
    s += "*BOUNDARY\nAXFIX,2,2\n*STEP\n*STATIC\n*DLOAD\n"
    for t, g, ids in blocks:
        # inner-radius faces: left column of elements, face 4 (quad 4-1) / tri face 3 (3-1)
        if t[-1] in "36":
            for j in range(g.ny):
                s += "%d,P3,100.\n" % ids[2 * g.nx * j + 1]
        else:
            for j in range(g.ny):
                s += "%d,P4,100.\n" % ids[g.nx * j]
    s += extra_load
    s += "*NODE PRINT,NSET=INNER\nU\n*NODE PRINT,NSET=OUTER\nU\n*NODE PRINT,NSET=AXFIX,TOTALS=ONLY\nRF\n"
    s += "*EL PRINT,ELSET=EALL,TOTALS=ONLY\nEVOL,EMAS\n*NODE FILE\nU\n*EL FILE\nS\n*END STEP\n"
    return s


@case
def cax_linear_pressure():
    return axi_deck(["CAX3", "CAX4", "CAX4R"], "axisymmetric thick rings CAX3/CAX4/CAX4R, internal pressure", "")


@case
def cax_quadratic_centrif():
    return axi_deck(["CAX6", "CAX8", "CAX8R"],
                    "axisymmetric thick rings CAX6/CAX8/CAX8R, internal pressure + spin",
                    "EALL,CENTRIF,1.E5,0.,0.,0.,0.,1.,0.\n")


def plate_blocks(types, L=20., W=20., n=4, gap=10.):
    m = Mesh()
    blocks = []
    n0 = 1
    for k, t in enumerate(types):
        x0 = k * (L + gap)
        g = Grid2(m, n, n, L, W, x0=x0, n0=n0)
        ids = g.tris(t) if t[-1] in "36" else g.quads(t)
        blocks.append((t, g, ids))
        n0 = g.maxid() + 1
    return m, blocks


@case
def membrane_family_tension():
    types = ["M3D3", "M3D4", "M3D4R", "M3D6", "M3D8", "M3D8R"]
    m, blocks = plate_blocks(types, n=2)
    s = head("membranes of every M3D type, in-plane tension, *MEMBRANE SECTION") + m.node_block()
    s += m.elem_block() + elset("EALL", [e for _, _, ids in blocks for e in ids])
    left, right, corner = [], [], []
    for t, g, ids in blocks:
        left += g.edge_nodes(0, 0)
        right.append(("R" + t, g.edge_nodes(0, 1)))
        corner.append(g.node_at(0, 0))
    s += nset("LEFT", left) + nset("CORNER", corner) + nset("NOUT", [i for _, r in right for i in r])
    for n, r in right:
        s += nset(n, r)
    s += STEEL + "*MEMBRANE SECTION,ELSET=EALL,MATERIAL=STEEL\n0.5\n"
    s += "*BOUNDARY\nLEFT,1,1\nNALL,3,3\nCORNER,2,2\n*STEP\n*STATIC\n*CLOAD\n"
    for n, r in right:
        for i in r:
            s += "%d,1,%s\n" % (i, fmt(100. / len(r)))
    s += "*NODE PRINT,NSET=NOUT\nU\n*EL PRINT,ELSET=EALL,TOTALS=ONLY\nEVOL\n*NODE FILE,OUTPUT=3D\nU\n*EL FILE\nS\n*END STEP\n"
    return s


# dropped: gold fails (segfault without prestress, cutbacks with prestress)
def membrane_pressure_nlgeom():
    m = Mesh()
    g = Grid2(m, 4, 4, 40., 40.)
    ids = g.quads("M3D8R")
    s = head("square M3D8R membrane, clamped edges, NLGEOM inflation by pressure") + m.node_block()
    s += m.elem_block({"M3D8R": "EALL"})
    edge = g.edge_nodes(0, 0) + g.edge_nodes(0, 1) + g.edge_nodes(1, 0) + g.edge_nodes(1, 1)
    s += nset("EDGE", edge) + nset("MID", [g.node_at(4, 4)])
    s += "*MATERIAL,NAME=RUB\n*ELASTIC\n10.,0.45\n"
    s += "*MEMBRANE SECTION,ELSET=EALL,MATERIAL=RUB\n0.2\n"
    s += "*BOUNDARY\nEDGE,3,3\n%s,1,2\n" % g.node_at(0, 0)
    s += "*STEP,NLGEOM,INC=200\n*STATIC\n0.25,1.\n*BOUNDARY\n"
    for i in edge:
        x, y, z = m.nodes[i]
        s += "%d,1,1,%s\n%d,2,2,%s\n" % (i, fmt(0.05 * (x - 20.)), i, fmt(0.05 * (y - 20.)))
    s += "*NODE PRINT,NSET=MID\nU\n*END STEP\n"
    s += "*STEP,NLGEOM,INC=200\n*STATIC\n0.1,1.\n*DLOAD\nEALL,P,0.0001\n"
    s += "*NODE PRINT,NSET=MID\nU\n*NODE FILE\nU\n*EL FILE\nS,E\n*END STEP\n"
    return s


@case
def shell_family_pressure():
    types = ["S3", "S4", "S4R", "S6", "S8", "S8R"]
    m, blocks = plate_blocks(types, n=4)
    s = head("simply supported square plates of every shell type under pressure") + m.node_block()
    s += m.elem_block() + elset("EALL", [e for _, _, ids in blocks for e in ids])
    edge, mids = [], []
    for t, g, ids in blocks:
        edge += g.edge_nodes(0, 0) + g.edge_nodes(0, 1) + g.edge_nodes(1, 0) + g.edge_nodes(1, 1)
        mids.append(g.node_at(4, 4))
    s += nset("EDGE", edge) + nset("MID", mids) + nset("C0", [b[1].node_at(0, 0) for b in blocks])
    s += STEEL + "*SHELL SECTION,ELSET=EALL,MATERIAL=STEEL\n1.\n"
    s += "*BOUNDARY\nEDGE,3,3\nC0,1,2\n*STEP\n*STATIC\n*DLOAD\nEALL,P,0.01\n"
    s += "*NODE PRINT,NSET=MID\nU\n*EL PRINT,ELSET=EALL,TOTALS=ONLY\nEVOL\n"
    s += "*NODE FILE,OUTPUT=2D\nU\n*EL FILE,OUTPUT=2D\nS\n*END STEP\n"
    return s


@case
def shell_composite_s8r_s6():
    m, blocks = plate_blocks(["S8R", "S6"], L=40., W=10., n=4)
    s = head("composite S8R and S6 cantilever strips, 3 layers, 2 materials, ply orientations")
    s += m.node_block() + m.elem_block()
    fix, tip = [], []
    for t, g, ids in blocks:
        fix += g.edge_nodes(0, 0)
        tip += g.edge_nodes(0, 1)
    s += nset("FIX", fix) + nset("TIP", tip)
    s += "*MATERIAL,NAME=PLY\n*ELASTIC,TYPE=ENGINEERING CONSTANTS\n"
    s += "140000.,10000.,10000.,0.3,0.3,0.3,5000.,5000.,\n3500.,0.\n*DENSITY\n1.6E-9\n"
    s += "*MATERIAL,NAME=CORE\n*ELASTIC\n500.,0.3\n"
    s += "*ORIENTATION,NAME=OR0\n1.,0.,0.,0.,1.,0.\n*ORIENTATION,NAME=OR90\n0.,1.,0.,-1.,0.,0.\n"
    s += "*SHELL SECTION,ELSET=ES8R,COMPOSITE\n0.2,,PLY,OR0\n1.0,,CORE\n0.2,,PLY,OR90\n"
    s += "*SHELL SECTION,ELSET=ES6,COMPOSITE,ORIENTATION=OR0\n0.2,,PLY\n1.0,,CORE\n0.2,,PLY,OR90\n"
    s += "*BOUNDARY\nFIX,1,6\n*STEP\n*STATIC\n*CLOAD\n"
    for i in tip:
        s += "%d,3,%s\n" % (i, fmt(-1. / len(tip) * 2))
    s += "*NODE PRINT,NSET=TIP\nU\n*NODE FILE\nU\n*EL FILE\nS\n*END STEP\n"
    return s


@case
def shell_offset_nodal_thickness_normal():
    m = Mesh()
    g = Grid2(m, 6, 2, 60., 20.)
    ids = g.quads("S8R")
    s = head("S8R strip with OFFSET, tapered *NODAL THICKNESS and user *NORMAL") + m.node_block()
    s += m.elem_block({"S8R": "EALL"})
    s += nset("FIX", g.edge_nodes(0, 0)) + nset("TIP", g.edge_nodes(0, 1))
    s += STEEL + "*SHELL SECTION,ELSET=EALL,MATERIAL=STEEL,OFFSET=0.5,NODAL THICKNESS\n1.\n"
    s += "*NODAL THICKNESS\n"
    for i in sorted(m.nodes):
        x = m.nodes[i][0]
        s += "%d,%s\n" % (i, fmt(3. - 2. * x / 60.))
    # normals tilted slightly in the first element row
    s += "*NORMAL\n"
    for e, conn in m.elems["S8R"][:2]:
        for nd in conn[:4]:
            s += "%d,%d,0.,0.05,1.\n" % (e, nd)
    s += "*BOUNDARY\nFIX,1,6\n*STEP\n*STATIC\n*CLOAD\n"
    for i in g.edge_nodes(0, 1):
        s += "%d,3,-2.\n" % i
    s += "*NODE PRINT,NSET=TIP\nU\n*NODE FILE,OUTPUT=3D\nU\n*EL FILE\nS\n*END STEP\n"
    return s


@case
def shell_edge_load_ednor():
    m, blocks = plate_blocks(["S4", "S3", "S8R", "S6"], L=20., W=20., n=2)
    s = head("in-plane edge normal loads EDNOR1..4 on quad and triangular shells") + m.node_block()
    s += m.elem_block() + elset("EALL", [e for _, _, ids in blocks for e in ids])
    left, cor, right = [], [], []
    for t, g, ids in blocks:
        left += g.edge_nodes(0, 0)
        cor.append(g.node_at(0, 0))
        right += g.edge_nodes(0, 1)
    s += nset("LEFT", left) + nset("COR", cor) + nset("RIGHT", right)
    s += STEEL + "*SHELL SECTION,ELSET=EALL,MATERIAL=STEEL\n1.\n"
    s += "*BOUNDARY\nLEFT,1,1\nCOR,2,2\nNALL,3,3\n*STEP\n*STATIC\n*DLOAD\n"
    for t, g, ids in blocks:
        if t[-1] in "36":
            # right column: first tri of each cell (0,1,2) edge 2 (2-3) is the x=max edge
            for j in range(g.ny):
                s += "%d,EDNOR2,-5.\n" % ids[2 * g.nx * j + 2 * (g.nx - 1)]
            # top row: second tri (0,2,3), edge 2 (2-3) is top
            for i in range(g.nx):
                s += "%d,EDNOR2,2.\n" % ids[2 * g.nx * (g.ny - 1) + 2 * i + 1]
        else:
            for j in range(g.ny):
                s += "%d,EDNOR2,-5.\n" % ids[g.nx * j + g.nx - 1]
            for i in range(g.nx):
                s += "%d,EDNOR3,2.\n" % ids[g.nx * (g.ny - 1) + i]
            for i in range(g.nx):
                s += "%d,EDNOR1,2.\n" % ids[i]
    s += "*NODE PRINT,NSET=RIGHT\nU\n*NODE PRINT,NSET=LEFT,TOTALS=ONLY\nRF\n*EL FILE\nS\n*NODE FILE\nU\n*END STEP\n"
    return s


def beam_line(m, etype, n, L, x0=0., y0=0., z0=0., n0=1, direction=(1, 0, 0)):
    nn = n * (2 if etype in ("B32", "B32R") else 1) + 1
    ids = []
    for k in range(nn):
        t = L * k / (nn - 1)
        m.nodes[n0 + k] = (x0 + t * direction[0], y0 + t * direction[1], z0 + t * direction[2])
    els = []
    for e in range(n):
        if etype in ("B32", "B32R"):
            conn = [n0 + 2 * e, n0 + 2 * e + 1, n0 + 2 * e + 2]
        else:
            conn = [n0 + e, n0 + e + 1]
        els.append(m.add_elem(etype, conn))
    return list(range(n0, n0 + nn)), els


@case
def beam_rect_circ_offsets():
    m = Mesh()
    sec = [("B31", "RECT", "10.,5."), ("B31R", "RECT", "10.,5."), ("B32", "CIRC", "8.,6."),
           ("B32R", "CIRC", "8.,8."), ("B32", "RECT", "8.,8."), ("B32R", "RECT", "10.,5.")]
    s = head("cantilever beams B31/B31R/B32/B32R with RECT and CIRC sections, offsets, orientations")
    body, ends, roots = "", [], []
    n0 = 1
    elsets = []
    for k, (t, sc, dims) in enumerate(sec):
        nodes, els = beam_line(m, t, 4, 100., z0=30. * k, n0=n0)
        n0 = nodes[-1] + 10
        roots.append(nodes[0])
        ends.append(nodes[-1])
        elsets.append(("B%d" % k, els, sc, dims))
    s += m.node_block() + m.elem_block()
    s += nset("ROOT", roots) + nset("ENDS", ends)
    for n, els, sc, dims in elsets:
        s += "*ELSET,ELSET=%s,GENERATE\n%d,%d,1\n" % (n, els[0], els[-1])
    s += STEEL
    s += "*ORIENTATION,NAME=ORB\n1.,0.,0.,0.,1.,0.\n"
    offs = ["", ",OFFSET1=0.5", ",OFFSET2=-0.5", ",ORIENTATION=ORB", ",OFFSET1=0.2,OFFSET2=0.3", ""]
    for (n, els, sc, dims), o in zip(elsets, offs):
        s += "*BEAM SECTION,ELSET=%s,MATERIAL=STEEL,SECTION=%s%s\n%s\n0.,1.,0.\n" % (n, sc, o, dims)
    s += "*BOUNDARY\nROOT,1,6\n*STEP\n*STATIC\n*CLOAD\nENDS,2,-10.\nENDS,3,5.\nENDS,4,100.\n"
    s += "*NODE PRINT,NSET=ENDS\nU\n*NODE PRINT,NSET=ROOT,TOTALS=YES\nRF\n"
    s += "*NODE FILE,OUTPUT=2D\nU\n*EL FILE\nS\n*END STEP\n"
    s += "*STEP\n*STATIC\n*CLOAD,OP=NEW\nENDS,1,500.\n*NODE FILE\nU\n*EL FILE,SECTION FORCES\nS\n*END STEP\n"
    return s


@case
def beam_pipe_box_general():
    m = Mesh()
    s = head("B32R beams with PIPE and BOX via *BEAM SECTION and *BEAM GENERAL SECTION; frequency")
    defs = [("BEAM SECTION", "PIPE", "5.,1."), ("BEAM GENERAL SECTION", "PIPE", "5.,0.5"),
            ("BEAM SECTION", "BOX", "10.,6.,1.,1.,1.,1."),
            ("BEAM GENERAL SECTION", "BOX", "10.,6.,1.,0.5,1.,0.5"),
            ("BEAM SECTION", "BOX", "10.,6.,1.,0.,1.,1.")]
    n0 = 1
    roots, ends, sets = [], [], []
    for k, d in enumerate(defs):
        nodes, els = beam_line(m, "B32R", 5, 100., y0=40. * k, n0=n0)
        n0 = nodes[-1] + 10
        roots.append(nodes[0]); ends.append(nodes[-1]); sets.append(els)
    s += m.node_block() + m.elem_block()
    s += nset("ROOT", roots) + nset("ENDS", ends)
    for k, els in enumerate(sets):
        s += "*ELSET,ELSET=B%d,GENERATE\n%d,%d\n" % (k, els[0], els[-1])
    s += STEEL
    for k, (kw, sc, dims) in enumerate(defs):
        s += "*%s,ELSET=B%d,MATERIAL=STEEL,SECTION=%s\n%s\n0.,0.,1.\n" % (kw, k, sc, dims)
    s += "*BOUNDARY\nROOT,1,6\n*STEP\n*STATIC\n*CLOAD\nENDS,2,-10.\nENDS,4,50.\n"
    s += "*NODE PRINT,NSET=ENDS\nU\n*EL PRINT,ELSET=B0\nS\n*NODE FILE\nU\n*EL FILE\nS\n*END STEP\n"
    s += "*STEP\n*FREQUENCY\n6\n*NODE FILE\nU\n*END STEP\n"
    return s


@case
def beam_b21_frame():
    m = Mesh()
    s = head("B21 2D beam portal frame in the x-y plane, lateral and gravity load")
    # columns and girder
    pts = {1: (0., 0.), 2: (0., 50.), 3: (0., 100.), 4: (50., 100.), 5: (100., 100.), 6: (100., 50.), 7: (100., 0.)}
    for i, (x, y) in pts.items():
        m.nodes[i] = (x, y, 0.)
    for a in range(1, 7):
        m.add_elem("B21", [a, a + 1])
    s += m.node_block() + m.elem_block({"B21": "EALL"})
    s += STEEL + "*BEAM SECTION,ELSET=EALL,MATERIAL=STEEL,SECTION=RECT\n10.,10.\n0.,0.,1.\n"
    s += "*BOUNDARY\n1,1,6\n7,1,6\n*STEP\n*STATIC\n*CLOAD\n3,1,1000.\n4,2,-500.\n"
    s += "*DLOAD\nEALL,GRAV,9810.,0.,-1.,0.\n"
    s += "*NODE PRINT,NSET=NALL\nU\n*NODE PRINT,NSET=NALL,TOTALS=ONLY\nRF\n*NODE FILE\nU\n*EL FILE\nS\n*END STEP\n"
    return s


@case
def u1_beam_general_static_freq():
    m = Mesh()
    nodes, els = beam_line(m, "U1", 8, 100.)
    s = head("U1 user Timoshenko beam, GENERAL section, rotated principal axis; static then frequency")
    s += "*USER ELEMENT,TYPE=U1,INTEGRATION POINTS=2,MAXDOF=6,NODES=2\n"
    s += m.node_block() + m.elem_block({"U1": "EALL"})
    s += STEEL + "*BEAM SECTION,ELSET=EALL,MATERIAL=STEEL,SECTION=GENERAL\n"
    s += "50.,416.6667,0.,104.1667,0.8333\n0.,0.7071068,-0.7071068\n"
    s += "*BOUNDARY\n1,1,6\n*STEP\n*STATIC\n*CLOAD\n%d,2,-10.\n%d,3,5.\n%d,4,20.\n" % ((nodes[-1],) * 3)
    s += "*NODE PRINT,NSET=NALL\nU\n*EL PRINT,ELSET=EALL\nS\n*END STEP\n"
    s += "*STEP\n*FREQUENCY\n5\n*NODE PRINT,NSET=NALL\nU\n*END STEP\n"
    return s


@case
def us45_user_shell_plate():
    m = Mesh()
    g = Grid2(m, 4, 4, 40., 40.)
    ids = g.quads("US45")
    s = head("US45 4-node user flat shell, clamped square plate under nodal loads")
    s += m.node_block()
    s += "*USER ELEMENT,TYPE=US45,NODES=4,INTEGRATION POINTS=12,MAXDOF=6\n"
    s += m.elem_block({"US45": "EALL"})
    edge = g.edge_nodes(0, 0)
    s += nset("FIX", edge) + nset("TIP", g.edge_nodes(0, 1))
    s += STEEL + "*USER SECTION,ELSET=EALL,MATERIAL=STEEL,CONSTANTS=1\n1.0\n"
    s += "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,0.\n"
    s += "*BOUNDARY\nFIX,1,6\n*STEP\n*STATIC\n*CLOAD\nTIP,3,-1.\nTIP,1,5.\n*TEMPERATURE\nNALL,50.\n"
    s += "*NODE PRINT,NSET=TIP\nU\n*NODE PRINT,NSET=FIX,TOTALS=ONLY\nRF\n*EL PRINT,ELSET=EALL\nS\n"
    s += "*NODE FILE\nU\n*EL FILE\nS,E,SMID,SPOS,SNEG\n*END STEP\n"
    s += "*STEP\n*FREQUENCY\n4\n*NODE FILE\nU\n*END STEP\n"
    return s


@case
def spring1_mass_frequency():
    m = Mesh()
    nodes, els = beam_line(m, "B31", 6, 120.)
    s = head("cantilever beam with SPRING1 support springs and MASS elements at the tip; frequency")
    tip = nodes[-1]
    m.add_elem("SPRING1", [tip], 101)
    m.add_elem("SPRING1", [nodes[3]], 102)
    m.add_elem("MASS", [tip], 201)
    m.add_elem("MASS", [nodes[3]], 202)
    s += m.node_block() + m.elem_block({"B31": "EB", "SPRING1": "ESP", "MASS": "EM"})
    s += elset("ESP2", [102])
    s += STEEL + "*BEAM SECTION,ELSET=EB,MATERIAL=STEEL,SECTION=RECT\n6.,6.\n0.,0.,1.\n"
    s += "*SPRING,ELSET=ESP\n2\n50.\n*ORIENTATION,NAME=OS\n1.,0.,0.,0.,0.7071068,0.7071068\n"
    s += "*MASS,ELSET=EM\n0.01\n"
    s += "*BOUNDARY\n1,1,6\n*STEP\n*STATIC\n*CLOAD\n%d,2,-10.\n*NODE PRINT,NSET=NALL\nU\n*EL PRINT,ELSET=EM,TOTALS=YES\nEMAS\n*END STEP\n" % tip
    s += "*STEP\n*FREQUENCY\n5\n*NODE PRINT,NSET=NALL\nU\n*END STEP\n"
    return s


@case
def springa_nonlinear_temperature():
    m = Mesh()
    for i in range(1, 6):
        m.nodes[i] = (10. * (i - 1), 0., 0.)
    for i in range(1, 5):
        m.add_elem("SPRINGA", [i, i + 1])
    s = head("chain of nonlinear SPRINGA springs with temperature-dependent force-elongation curves")
    s += m.node_block() + m.elem_block({"SPRINGA": "EALL"})
    s += elset("EHOT", [3, 4])
    s += elset("ECOLD", [1, 2])
    s += "*SPRING,ELSET=ECOLD,NONLINEAR\n\n-100.,-2.,0.\n0.,0.,0.\n10.,1.,0.\n100.,2.,0.\n150.,5.,0.\n-100.,-2.,100.\n0.,0.,100.\n5.,1.,100.\n25.,2.,100.\n50.,5.,100.\n"
    s += "*SPRING,ELSET=EHOT\n\n40.\n20.,,0.\n"
    s += "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,50.\n"
    s += "*BOUNDARY\n1,1,3\n2,2,3\n3,2,3\n4,2,3\n5,2,3\n"
    s += "*STEP,NLGEOM,INC=100\n*STATIC\n0.1,1.\n*CLOAD\n5,1,30.\n"
    s += "*NODE PRINT,NSET=NALL\nU\n*EL PRINT,ELSET=EALL\nS,E\n*END STEP\n"
    return s


@case
def spring2_dof_coupling():
    m = Mesh()
    for i, x in enumerate([0., 10., 0., 10.], 1):
        m.nodes[i] = (x, 0. if i < 3 else 10., 0.)
    m.add_elem("SPRING2", [1, 2], 1)
    m.add_elem("SPRING2", [3, 4], 2)
    m.add_elem("SPRING2", [2, 4], 3)
    s = head("SPRING2 elements coupling different degrees of freedom, with orientation")
    s += m.node_block() + m.elem_block({"SPRING2": "EALL"})
    s += elset("E1", [1, 2]) + elset("E3", [3])
    s += "*ORIENTATION,NAME=OR1\n0.7071068,0.7071068,0.,-0.7071068,0.7071068,0.\n"
    s += "*SPRING,ELSET=E1\n1,2\n100.\n*SPRING,ELSET=E3,ORIENTATION=OR1\n1,1\n50.\n"
    s += "*BOUNDARY\n1,1,3\n3,1,3\n2,3,3\n4,3,3\n2,1,1\n4,1,1\n"
    s += "*STEP\n*STATIC\n*CLOAD\n2,2,10.\n4,2,-5.\n*NODE PRINT,NSET=NALL\nU,RF\n*EL PRINT,ELSET=EALL\nS,E\n*END STEP\n"
    return s


@case
def dashpot_mass_oscillator():
    m = Mesh()
    m.nodes[1] = (0., 0., 0.)
    m.nodes[2] = (10., 0., 0.)
    m.add_elem("SPRINGA", [1, 2], 1)
    m.add_elem("DASHPOTA", [1, 2], 2)
    m.add_elem("MASS", [2], 3)
    s = head("single-dof damped oscillator: SPRINGA + DASHPOTA + MASS, implicit *DYNAMIC with amplitude")
    s += m.node_block() + m.elem_block({"SPRINGA": "ES", "DASHPOTA": "ED", "MASS": "EM"})
    s += "*SPRING,ELSET=ES\n\n100.\n*DASHPOT,ELSET=ED\n\n0.5\n*MASS,ELSET=EM\n1.\n"
    s += "*AMPLITUDE,NAME=PULSE\n0.,0.,0.2,1.,0.4,0.,10.,0.\n"
    s += "*BOUNDARY\n1,1,3\n2,2,3\n"
    s += "*STEP,INC=1000\n*DYNAMIC,DIRECT\n0.02,2.\n*CLOAD,AMPLITUDE=PULSE\n2,1,10.\n"
    s += "*NODE PRINT,NSET=NALL,FREQUENCY=10\nU,V\n*EL PRINT,ELSET=EM,FREQUENCY=10\nELKE\n*END STEP\n"
    return s


@case
def gapuni_closing():
    m = Mesh()
    g1 = Grid3(m, 4, 1, 1, 40., 5., 5.)
    g1.hexes("C3D8")
    g2 = Grid3(m, 4, 1, 1, 40., 5., 5., z0=6., n0=g1.maxid() + 1)
    g2.hexes("C3D8")
    # gaps between tip nodes of upper beam bottom and lower beam top
    gid = 1001
    top1 = [n for n in g1.face_nodes(2, 1)]
    bot2 = [n for n in g2.face_nodes(2, 0)]
    pairs = []
    for a in top1:
        xa = m.nodes[a]
        for b in bot2:
            xb = m.nodes[b]
            if abs(xa[0] - xb[0]) < 1e-9 and abs(xa[1] - xb[1]) < 1e-9 and xa[0] > 20.:
                pairs.append((b, a))
    for b, a in pairs:
        m.add_elem("GAPUNI", [b, a], gid); gid += 1
    s = head("two cantilevers separated by 1.0, GAPUNI elements close under load; then unload")
    s += m.node_block() + m.elem_block({"C3D8": "EALL", "GAPUNI": "EGAP"})
    fix = g1.face_nodes(0, 0) + g2.face_nodes(0, 0)
    s += nset("FIX", fix) + nset("TIP2", g2.face_nodes(0, 1)) + nset("TIP1", g1.face_nodes(0, 1))
    s += STEEL + "*SOLID SECTION,ELSET=EALL,MATERIAL=STEEL\n*SOLID SECTION,ELSET=EGAP,MATERIAL=STEEL\n"
    s += "*GAP,ELSET=EGAP\n1.,0.,0.,-1.,,1.E7\n"
    s += "*BOUNDARY\nFIX,1,3\n*STEP,NLGEOM,INC=100\n*STATIC\n0.1,1.\n*CLOAD\n"
    for n in g2.face_nodes(0, 1):
        s += "%d,3,-25.\n" % n
    s += "*NODE PRINT,NSET=TIP1\nU\n*NODE PRINT,NSET=TIP2\nU\n*EL PRINT,ELSET=EGAP\nS,E\n*END STEP\n"
    s += "*STEP,NLGEOM,INC=100\n*STATIC\n0.1,1.\n*CLOAD,OP=NEW\n*NODE PRINT,NSET=TIP2\nU\n*END STEP\n"
    return s




# ============================================================ step-level keywords
def bar_model(etype="C3D8", nx=6, ny=2, nz=2, L=60., W=10., H=10., mat=STEEL, matname="STEEL",
              x0=0., title=None, section=True):
    """Cantilever bar text: nodes, elements EALL, sets FIX/TIP/TIPC, surfaces STIP/STOP/SBOT."""
    m = Mesh()
    g = Grid3(m, nx, ny, nz, L, W, H, x0=x0)
    ids = g.hexes(etype)
    s = (head(title) if title else "") + m.node_block() + m.elem_block({etype: "EALL"})
    s += nset("FIX", g.face_nodes(0, 0)) + nset("TIP", g.face_nodes(0, 1))
    s += nset("TIPC", [g.node_at(2 * nx, ny, nz)])

    def eid(i, j, k):
        return 1 + i + nx * (j + ny * k)
    s += "*SURFACE,NAME=STIP,TYPE=ELEMENT\n" + "".join(
        "%d,S4\n" % eid(nx - 1, j, k) for k in range(nz) for j in range(ny))
    s += "*SURFACE,NAME=STOP,TYPE=ELEMENT\n" + "".join(
        "%d,S2\n" % eid(i, j, nz - 1) for j in range(ny) for i in range(nx))
    s += "*SURFACE,NAME=SBOT,TYPE=ELEMENT\n" + "".join(
        "%d,S1\n" % eid(i, j, 0) for j in range(ny) for i in range(nx))
    s += "*SURFACE,NAME=SMID,TYPE=ELEMENT\n" + "".join(
        "%d,S4\n" % eid(nx // 2 - 1, j, k) for k in range(nz) for j in range(ny))
    if mat:
        s += mat
    if section:
        s += "*SOLID SECTION,ELSET=EALL,MATERIAL=%s\n" % matname
    return s, m, g, ids


PLASTIC = STEEL + "*PLASTIC\n250.,0.\n300.,0.02\n350.,0.1\n"


@case
def amplitude_total_time_shift_delay():
    s, m, g, ids = bar_model(title="amplitudes: TIME=TOTAL TIME, SHIFTX/SHIFTY, TIME DELAY over three steps")
    s += "*AMPLITUDE,NAME=ATOT,TIME=TOTAL TIME\n0.,0.,1.,1.,2.,0.5,3.,2.\n"
    s += "*AMPLITUDE,NAME=ASH,SHIFTX=0.5,SHIFTY=0.25\n-0.5,-0.25,0.,0.25,0.5,0.75\n"
    s += "*AMPLITUDE,NAME=ALOC\n0.,0.,0.5,1.,1.,0.\n"
    s += "*BOUNDARY\nFIX,1,3\n"
    s += "*STEP,NLGEOM\n*STATIC,DIRECT\n0.25,1.\n*CLOAD,AMPLITUDE=ATOT\nTIPC,3,-200.\n"
    s += "*CLOAD,AMPLITUDE=ASH\nTIPC,2,50.\n"
    s += "*NODE PRINT,NSET=TIPC\nU,RF\n*END STEP\n"
    s += "*STEP,NLGEOM\n*STATIC,DIRECT\n0.25,1.\n*CLOAD,AMPLITUDE=ALOC,TIME DELAY=0.25\nTIPC,1,100.\n"
    s += "*NODE PRINT,NSET=TIPC\nU\n*END STEP\n"
    s += "*STEP,NLGEOM\n*STATIC,DIRECT\n0.5,1.\n*NODE PRINT,NSET=TIPC\nU\n*NODE FILE\nU\n*END STEP\n"
    return s


@case
def amplitude_user_quadratic():
    s, m, g, ids = bar_model(title="user amplitude (uamplitude.f QUADRATIC) on a dynamic tip load")
    s += "*AMPLITUDE,NAME=QUADRATIC,USER\n*BOUNDARY\nFIX,1,3\n"
    s += "*STEP\n*DYNAMIC,DIRECT\n1.E-5,1.E-4\n*CLOAD,AMPLITUDE=QUADRATIC\nTIPC,3,-1.E10\n"
    s += "*NODE PRINT,NSET=TIPC\nU,V,A\n*END STEP\n"
    return s


@case
def time_points_generate_total():
    s, m, g, ids = bar_model(mat=PLASTIC, title="*TIME POINTS (GENERATE and TIME=TOTAL TIME) driving output of a plastic bar")
    s += "*TIME POINTS,NAME=TP1,GENERATE\n0.,1.,0.2\n"
    s += "*TIME POINTS,NAME=TP2,TIME=TOTAL TIME\n1.3,1.55\n1.8\n"
    s += "*BOUNDARY\nFIX,1,3\n"
    s += "*STEP,INC=200\n*STATIC\n0.1,1.\n*BOUNDARY\nTIP,1,1,0.3\n"
    s += "*NODE PRINT,NSET=TIPC,TIME POINTS=TP1\nU,RF\n*EL PRINT,ELSET=EALL,TIME POINTS=TP1,TOTALS=ONLY\nELSE\n"
    s += "*NODE FILE,TIME POINTS=TP1\nU\n*EL FILE\nS,PEEQ\n*END STEP\n"
    s += "*STEP,INC=200\n*STATIC\n0.1,1.\n*BOUNDARY\nTIP,1,1,0.0\n"
    s += "*NODE PRINT,NSET=TIPC,TIME POINTS=TP2\nU\n*EL PRINT,ELSET=EALL,TIME POINTS=TP2\nPEEQ\n*NODE FILE\nU\n*END STEP\n"
    return s


@case
def controls_time_incrementation_field_reset():
    s, m, g, ids = bar_model(mat=PLASTIC, title="*CONTROLS TIME INCREMENTATION, FIELD and RESET on a plastic bar")
    s += "*BOUNDARY\nFIX,1,3\n"
    s += "*STEP,INC=300\n*STATIC\n0.5,1.\n"
    s += "*CONTROLS,PARAMETERS=TIME INCREMENTATION\n3,6,7,10,5,3,,4,,\n0.3,0.4,0.7,0.8,,,1.3,\n"
    s += "*CONTROLS,PARAMETERS=FIELD\n0.001,0.005,,,0.01,1.E-6,1.E-4,1.E-9\n"
    s += "*BOUNDARY\nTIP,1,1,0.4\n*NODE PRINT,NSET=TIPC\nU\n*NODE PRINT,NSET=FIX,TOTALS=ONLY\nRF\n*END STEP\n"
    s += "*STEP,INC=300\n*STATIC\n0.5,1.\n*CONTROLS,RESET\n*BOUNDARY\nTIP,1,1,0.\n"
    s += "*NODE PRINT,NSET=TIPC\nU\n*EL FILE\nS,PEEQ\n*NODE FILE\nU\n*END STEP\n"
    return s


def two_blocks_contact(title):
    m = Mesh()
    g1 = Grid3(m, 3, 3, 1, 30., 30., 10.)
    g1.hexes("C3D8")
    g2 = Grid3(m, 2, 2, 1, 20., 20., 10., x0=5., y0=5., z0=10., n0=g1.maxid() + 1)
    e2 = g2.hexes("C3D8")
    s = head(title) + m.node_block()
    s += "*ELEMENT,TYPE=C3D8,ELSET=ELOW\n" + "".join(
        "%d,%s\n" % (e, ",".join(map(str, c))) for e, c in m.elems["C3D8"][:9])
    s += "*ELEMENT,TYPE=C3D8,ELSET=EUP\n" + "".join(
        "%d,%s\n" % (e, ",".join(map(str, c))) for e, c in m.elems["C3D8"][9:])
    s += "*ELSET,ELSET=EALL\nELOW,EUP\n"
    s += nset("BASE", g1.face_nodes(2, 0)) + nset("TOP", g2.face_nodes(2, 1))
    s += "*SURFACE,NAME=SLOWTOP,TYPE=ELEMENT\n" + "".join("%d,S2\n" % e for e in range(1, 10))
    s += "*SURFACE,NAME=SUPBOT,TYPE=ELEMENT\n" + "".join("%d,S1\n" % e for e in e2)
    s += STEEL + "*SOLID SECTION,ELSET=EALL,MATERIAL=STEEL\n"
    return s


@case
def controls_contact_linesearch_misc():
    s = two_blocks_contact("face-to-face penalty contact with *CONTROLS CONTACT, LINE SEARCH, NETWORK, CFD")
    s += "*SURFACE INTERACTION,NAME=SI\n*SURFACE BEHAVIOR,PRESSURE-OVERCLOSURE=LINEAR\n1.E6,0.,\n"
    s += "*FRICTION\n0.2,5.E4\n"
    s += "*CONTACT PAIR,INTERACTION=SI,TYPE=SURFACE TO SURFACE\nSUPBOT,SLOWTOP\n"
    s += "*BOUNDARY\nBASE,1,3\nTOP,1,2\n"
    s += "*STEP,INC=100\n*STATIC\n0.25,1.\n"
    s += "*CONTROLS,PARAMETERS=CONTACT\n0.002,0.2,50,40\n"
    s += "*CONTROLS,PARAMETERS=LINE SEARCH\n,1.2,0.3,,\n"
    s += "*CONTROLS,PARAMETERS=NETWORK\n1.E-6,1.E-6,1.E-6,1.E-6,1.E-6,1.E-6,1.E-6\n1.E19,1.E19,1.E19,1.E19,1.E19,1.E19,1.E19\n"
    s += "*CONTROLS,PARAMETERS=CFD\n30,1,2,1\n"
    s += "*BOUNDARY\nTOP,3,3,-0.01\n*NODE PRINT,NSET=TOP,TOTALS=ONLY\nRF\n"
    s += "*NODE FILE\nU\n*EL FILE\nS\n*CONTACT FILE\nCDIS,CSTR\n*END STEP\n"
    s += "*STEP,INC=100\n*STATIC\n0.5,1.\n*BOUNDARY\nTOP,3,3,-0.02\nTOP,1,1,0.002\n"
    s += "*NODE PRINT,NSET=TOP,TOTALS=ONLY\nRF\n*END STEP\n"
    return s


@case
def step_amplitude_step_perturbation():
    s, m, g, ids = bar_model(title="*STEP AMPLITUDE=STEP/RAMP, preloaded *STATIC then PERTURBATION frequency and buckle")
    s += "*BOUNDARY\nFIX,1,3\n"
    s += "*STEP,AMPLITUDE=STEP,NLGEOM,INC=20\n*STATIC,DIRECT\n0.5,1.\n*CLOAD\n"
    for n in g.face_nodes(0, 1):
        s += "%d,1,%s\n" % (n, fmt(-2.E4 / len(g.face_nodes(0, 1))))
    s += "*NODE PRINT,NSET=TIPC\nU\n*END STEP\n"
    s += "*STEP,PERTURBATION\n*FREQUENCY\n4\n*NODE FILE\nU\n*END STEP\n"
    s += "*STEP,AMPLITUDE=RAMP,NLGEOM,INC=20\n*STATIC,DIRECT\n0.5,1.\n*CLOAD\nTIPC,3,-100.\n*NODE PRINT,NSET=TIPC\nU\n*END STEP\n"
    s += "*STEP,PERTURBATION\n*BUCKLE\n2\n*CLOAD,OP=NEW\nTIPC,1,-1000.\n*NODE FILE\nU\n*END STEP\n"
    return s


@case
def static_direct_time_reset_total_time():
    s, m, g, ids = bar_model(title="*STATIC DIRECT, TIME RESET and TOTAL TIME AT START with a total-time amplitude")
    s += "*AMPLITUDE,NAME=AT,TIME=TOTAL TIME\n0.,0.,5.,1.,10.,0.5,20.,1.\n"
    s += "*BOUNDARY\nFIX,1,3\n"
    s += "*STEP,INC=50,NLGEOM\n*STATIC,DIRECT,TOTAL TIME AT START=4.\n0.25,1.\n*BOUNDARY,AMPLITUDE=AT\nTIP,1,1,0.3\n"
    s += "*NODE PRINT,NSET=TIPC\nU,RF\n*EL PRINT,ELSET=EALL,TOTALS=ONLY\nELSE\n*END STEP\n"
    s += "*STEP,INC=50\n*STATIC,DIRECT,TIME RESET\n0.5,2.\n*NODE PRINT,NSET=TIPC\nU,RF\n*END STEP\n"
    s += "*STEP,INC=50\n*STATIC,DIRECT\n1.,2.\n*NODE PRINT,NSET=TIPC\nU,RF\n*END STEP\n"
    return s


def solver_case(solver, title):
    s, m, g, ids = bar_model("C3D20R", nx=8, ny=2, nz=2, L=80., title=title)
    s += "*BOUNDARY\nFIX,1,3\n*STEP\n*STATIC,SOLVER=%s\n*CLOAD\nTIPC,3,-100.\nTIPC,2,50.\n" % solver
    s += "*NODE PRINT,NSET=TIP\nU\n*NODE PRINT,NSET=FIX,TOTALS=ONLY\nRF\n*NODE FILE\nU\n*EL FILE\nS\n*END STEP\n"
    return s


@case
def solver_iterative_scaling():
    return solver_case("ITERATIVE SCALING", "C3D20R cantilever solved with SOLVER=ITERATIVE SCALING")


@case
def solver_iterative_cholesky():
    return solver_case("ITERATIVE CHOLESKY", "C3D20R cantilever solved with SOLVER=ITERATIVE CHOLESKY")


@case
def solver_unavailable_pardiso():
    return solver_case("PARDISO", "SOLVER=PARDISO requested though not compiled in: fallback")


@case
def restart_write_read_step():
    s1, m, g, ids = bar_model(mat=PLASTIC, title="restart writing part: three plastic steps, FREQUENCY=1")
    s1 += "*BOUNDARY\nFIX,1,3\n"
    for k, u in enumerate([0.2, 0.4, 0.1]):
        s1 += "*STEP,INC=100\n*STATIC\n0.5,1.\n"
        if k == 0:
            s1 += "*RESTART,WRITE,FREQUENCY=1\n"
        s1 += "*BOUNDARY\nTIP,1,1,%s\n*NODE PRINT,NSET=TIPC\nU,RF\n*END STEP\n" % u
    r = ("*RESTART,READ,STEP=2\n** restart reading part: continue from step 2, unload\n"
         "*STEP,INC=100\n*STATIC\n0.5,1.\n*BOUNDARY\nTIP,1,1,0.\n"
         "*NODE PRINT,NSET=TIPC\nU,RF\n*EL PRINT,ELSET=EALL\nPEEQ\n*NODE FILE\nU\n*EL FILE\nS,PEEQ\n*END STEP\n")
    a, b = PREFIX + "restart_w", PREFIX + "restart_write_read_step"
    return {"files": {a + ".inp": s1, b + ".inp": r},
            "steps": [{"job": a}, {"copy": [a + ".rout", b + ".rin"]}, {"job": b}]}


@case
def restart_overlay_frequency2():
    s1, m, g, ids = bar_model(title="restart writing with OVERLAY and FREQUENCY=2, then a frequency step after reading")
    s1 += "*BOUNDARY\nFIX,1,3\n"
    for k, f in enumerate([-100., -200., -300., -400.]):
        s1 += "*STEP\n*STATIC\n"
        if k == 0:
            s1 += "*RESTART,WRITE,FREQUENCY=2,OVERLAY\n"
        s1 += "*CLOAD\nTIPC,3,%s\n*NODE PRINT,NSET=TIPC\nU\n*END STEP\n" % fmt(f)
    r = ("*RESTART,READ\n*STEP\n*STATIC\n*CLOAD\nTIPC,2,100.\n*NODE PRINT,NSET=TIPC\nU\n*END STEP\n"
         "*STEP\n*FREQUENCY\n3\n*NODE FILE\nU\n*END STEP\n")
    a, b = PREFIX + "restart_ow", PREFIX + "restart_overlay_frequency2"
    return {"files": {a + ".inp": s1, b + ".inp": r},
            "steps": [{"job": a}, {"copy": [a + ".rout", b + ".rin"]}, {"job": b}]}


def global_bar_job(name, extra_steps=None, thermal=False):
    s, m, g, ids = bar_model(title="global model for submodel cases")
    if thermal:
        s += "*MATERIAL,NAME=STEEL\n" if False else ""
        s = s.replace("*EXPANSION\n1.2E-5\n", "*EXPANSION\n1.2E-5\n*CONDUCTIVITY\n50.\n")
        s += "*BOUNDARY\nFIX,11,11,20.\nTIP,11,11,220.\n*STEP\n*HEAT TRANSFER,STEADY STATE\n"
        s += "*NODE FILE\nNT\n*END STEP\n"
    else:
        s += "*BOUNDARY\nFIX,1,3\n*STEP\n*STATIC\n*CLOAD\n"
        tip = g.face_nodes(0, 1)
        for n in tip:
            s += "%d,3,%s\n%d,1,%s\n" % (n, fmt(-600. / len(tip)), n, fmt(900. / len(tip)))
        s += "*NODE FILE\nU\n*EL FILE\nS\n*END STEP\n"
        s += "*STEP\n*STATIC\n*CLOAD,OP=NEW\nTIPC,2,300.\n*NODE FILE\nU\n*EL FILE\nS\n*END STEP\n"
    return s


def sub_mesh():
    """Fine C3D20 submodel of the root region x in [0,20] of the global bar."""
    m = Mesh()
    g = Grid3(m, 4, 3, 3, 20., 10., 10.)
    ids = g.hexes("C3D20")
    s = m.node_block() + m.elem_block({"C3D20": "EALL"})
    s += nset("FIX", g.face_nodes(0, 0)) + nset("CUT", g.face_nodes(0, 1))
    s += nset("CUTC", [g.node_at(8, 6, 6)])
    nx, ny, nz = 4, 3, 3
    s += "*SURFACE,NAME=SCUT,TYPE=ELEMENT\n" + "".join(
        "%d,S4\n" % (1 + nx - 1 + nx * (j + ny * k)) for k in range(nz) for j in range(ny))
    s += "*ELSET,ELSET=SCUTE\n" + "".join(
        "%d,\n" % (1 + nx - 1 + nx * (j + ny * k)) for k in range(nz) for j in range(ny))
    s += STEEL + "*SOLID SECTION,ELSET=EALL,MATERIAL=STEEL\n"
    return s, m, g


@case
def submodel_node_displacements():
    gl = PREFIX + "subn_global"
    s, m, g = sub_mesh()
    d = head("submodel TYPE=NODE: cut-face displacements interpolated from two global steps") + s
    d += "*ELSET,ELSET=GLOB\n1,2,7,8,13,14,19,20\n"
    d += "*SUBMODEL,TYPE=NODE,INPUT=%s.frd,GLOBAL ELSET=GLOB\nCUT\n" % gl
    d += "*BOUNDARY\nFIX,1,3\n*STEP\n*STATIC\n*BOUNDARY,SUBMODEL,STEP=1\nCUT,1,3\n"
    d += "*NODE PRINT,NSET=CUTC\nU\n*NODE PRINT,NSET=FIX,TOTALS=ONLY\nRF\n*NODE FILE\nU\n*EL FILE\nS\n*END STEP\n"
    d += "*STEP\n*STATIC\n*BOUNDARY,SUBMODEL,STEP=2\nCUT,1,3\n*NODE PRINT,NSET=CUTC\nU\n*NODE FILE\nU\n*END STEP\n"
    me = PREFIX + "submodel_node_displacements"
    return {"files": {gl + ".inp": global_bar_job(gl), me + ".inp": d},
            "steps": [{"job": gl}, {"job": me}]}


@case
def submodel_surface_stresses():
    gl = PREFIX + "subs_global"
    s, m, g = sub_mesh()
    d = head("submodel TYPE=SURFACE: section stresses on the cut face via *DSLOAD,SUBMODEL") + s
    d += "*SUBMODEL,TYPE=SURFACE,INPUT=%s.frd\nSCUT\n" % gl
    d += "*BOUNDARY\nFIX,1,3\n*STEP\n*STATIC\n*DSLOAD,SUBMODEL,STEP=1\nSCUTE,P4\n"
    d += "*NODE PRINT,NSET=CUTC\nU\n*NODE PRINT,NSET=FIX,TOTALS=ONLY\nRF\n*NODE FILE\nU\n*EL FILE\nS\n*END STEP\n"
    me = PREFIX + "submodel_surface_stresses"
    return {"files": {gl + ".inp": global_bar_job(gl), me + ".inp": d},
            "steps": [{"job": gl}, {"job": me}]}


@case
def submodel_temperature_mapping():
    gl = PREFIX + "subt_global"
    s, m, g = sub_mesh()
    d = head("submodel temperatures: *TEMPERATURE,SUBMODEL maps a global heat-transfer field") + s
    d += "*SUBMODEL,TYPE=NODE,INPUT=%s.frd\nNALL\n" % gl
    d += "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,20.\n"
    d += "*BOUNDARY\nFIX,1,3\n*STEP\n*STATIC\n*TEMPERATURE,SUBMODEL,STEP=1\nNALL\n"
    d += "*NODE PRINT,NSET=CUT\nU,NT\n*NODE FILE\nU,NT\n*EL FILE\nS\n*END STEP\n"
    me = PREFIX + "submodel_temperature_mapping"
    return {"files": {gl + ".inp": global_bar_job(gl, thermal=True), me + ".inp": d},
            "steps": [{"job": gl}, {"job": me}]}


@case
def change_solid_section_steps():
    s, m, g, ids = bar_model(title="*CHANGE SOLID SECTION swaps material of half the bar between steps")
    s += ALU + "*MATERIAL,NAME=SOFT\n*ELASTIC\n1000.,0.3\n"
    s += elset("EROOT", [e for e in ids if (e - 1) % 6 < 3])
    s += "*BOUNDARY\nFIX,1,3\n*STEP\n*STATIC\n*CLOAD\nTIPC,3,-100.\n*NODE PRINT,NSET=TIPC\nU\n*END STEP\n"
    s += "*STEP\n*STATIC\n*CHANGE SOLID SECTION,ELSET=EROOT,MATERIAL=ALU\n*NODE PRINT,NSET=TIPC\nU\n*END STEP\n"
    s += "*STEP\n*STATIC\n*CHANGE SOLID SECTION,ELSET=EROOT,MATERIAL=SOFT\n*NODE PRINT,NSET=TIPC\nU\n*EL FILE\nS\n*NODE FILE\nU\n*END STEP\n"
    return s


@case
def model_change_remove_add():
    s, m, g, ids = bar_model(mat=STEEL, title="*MODEL CHANGE: remove half the bar, re-add STRAIN FREE and WITH STRAIN")
    s += elset("EOUT", [e for e in ids if (e - 1) % 6 >= 4])
    s += elset("EOUT1", [e for e in ids if (e - 1) % 6 == 4])
    s += elset("EOUT2", [e for e in ids if (e - 1) % 6 == 5])
    s += nset("MIDN", [g.node_at(8, 2, 4)])
    s += "*BOUNDARY\nFIX,1,3\n"
    s += "*STEP,NLGEOM\n*STATIC\n0.5,1.\n*MODEL CHANGE,TYPE=ELEMENT,REMOVE\nEOUT\n*CLOAD\nMIDN,3,-100.\n"
    s += "*NODE PRINT,NSET=MIDN\nU\n*NODE PRINT,NSET=TIPC\nU\n*END STEP\n"
    s += "*STEP,NLGEOM\n*STATIC\n0.5,1.\n*MODEL CHANGE,TYPE=ELEMENT,ADD=STRAIN FREE\nEOUT1\n"
    s += "*MODEL CHANGE,TYPE=ELEMENT,ADD=WITH STRAIN\nEOUT2\n"
    s += "*NODE PRINT,NSET=TIPC\nU\n*EL PRINT,ELSET=EOUT\nS\n*END STEP\n"
    s += "*STEP,NLGEOM\n*STATIC\n0.5,1.\n*MODEL CHANGE,TYPE=ELEMENT,MECHSTRAINTORESIDUAL\n*CLOAD,OP=NEW\nTIPC,3,-50.\n"
    s += "*NODE PRINT,NSET=TIPC\nU\n*NODE FILE\nU\n*EL FILE\nS,E\n*END STEP\n"
    return s


@case
def output_whole_element_vars():
    s, m, g, ids = bar_model(mat=PLASTIC, title="whole-element and integration-point print variables in a dynamic plastic bar")
    s += elset("E1", [1, 2, 3])
    s += "*BOUNDARY\nFIX,1,3\n"
    s += "*STEP,INC=100\n*DYNAMIC\n1.E-5,1.E-4\n*CLOAD\nTIPC,3,-5000.\nTIPC,1,8000.\n"
    s += "*EL PRINT,ELSET=E1\nS,E,ME,PEEQ,ENER,COORD\n"
    s += "*EL PRINT,ELSET=EALL,TOTALS=YES\nELSE,ELKE,EVOL,EMAS\n"
    s += "*NODE PRINT,NSET=TIP,TOTALS=YES,FREQUENCY=2\nU,V,A,RF\n"
    s += "*NODE FILE,FREQUENCY=5\nU,V,A,RF\n*EL FILE\nS,E,ME,PEEQ,ENER\n*END STEP\n"
    return s


@case
def output_frd_nset_global_transform():
    s, m, g, ids = bar_model(title="*NODE/*ELEMENT OUTPUT, *OUTPUT, NSET-limited frd, GLOBAL=NO/YES with *TRANSFORM")
    s += "*TRANSFORM,NSET=TIP,TYPE=C\n0.,5.,5.,1.,5.,5.\n"
    s += "*ORIENTATION,NAME=OR1\n0.,1.,0.,-1.,0.,0.\n"
    s = s.replace("*SOLID SECTION,ELSET=EALL,MATERIAL=STEEL\n", "*SOLID SECTION,ELSET=EALL,MATERIAL=STEEL,ORIENTATION=OR1\n")
    s += "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,20.\n*BOUNDARY\nFIX,1,3\n*STEP\n*STATIC\n*CLOAD\nTIP,2,10.\n*TEMPERATURE\nNALL,50.\n"
    s += "*NODE PRINT,NSET=TIP,GLOBAL=NO\nU,RF\n*NODE PRINT,NSET=TIP,GLOBAL=YES\nU\n"
    s += "*EL PRINT,ELSET=EALL,GLOBAL=NO\nS\n*EL PRINT,ELSET=EALL,GLOBAL=YES\nE\n"
    s += "*OUTPUT,FREQUENCY=1\n*NODE OUTPUT,NSET=TIP,GLOBAL=NO\nU,RF,NT\n*ELEMENT OUTPUT,GLOBAL=YES\nS,E,ME,THE,ZZS,ENER\n*END STEP\n"
    s += "*STEP\n*STATIC\n*CLOAD,OP=NEW\nTIP,3,10.\n*NODE FILE,GLOBAL=YES\nU\n*EL FILE,GLOBAL=NO\nS,NOE,ERR\n*END STEP\n"
    return s


@case
def section_print_sof_som():
    s, m, g, ids = bar_model("C3D20R", nx=6, ny=2, nz=2, title="*SECTION PRINT SOF/SOM/SOAREA on two cross sections")
    s += "*BOUNDARY\nFIX,1,3\n*STEP\n*STATIC\n*CLOAD\nTIPC,3,-100.\nTIPC,2,40.\nTIPC,1,500.\n"
    s += "*SECTION PRINT,SURFACE=STIP,NAME=SP1\nSOF,SOM\n*SECTION PRINT,SURFACE=SMID,NAME=SP2\nSOAREA\n"
    s += "*NODE PRINT,NSET=FIX,TOTALS=ONLY\nRF\n*END STEP\n"
    s += "*STEP,NLGEOM\n*STATIC\n0.5,1.\n*SECTION PRINT,SURFACE=SMID,NAME=SP3,FREQUENCYF=1\nSOF\n*END STEP\n"
    return s


@case
def include_heading_split_deck():
    s, m, g, ids = bar_model(title="model split across *INCLUDE files")
    me = PREFIX + "include_heading_split_deck"
    nodes = m.node_block()
    elems = m.elem_block({"C3D8": "EALL"})
    rest = s.replace(nodes, "").replace(elems, "").replace("*HEADING\nTest: model split across *INCLUDE files\n", "")
    main = ("*HEADING\nmodel split across *INCLUDE files (quoted and unquoted names)\n"
            "*INCLUDE,INPUT=ctl_inc_nodes.msh\n*INCLUDE,INPUT=\"ctl_inc_elems.msh\"\n"
            "*INCLUDE,INPUT=ctl_inc_sets.nam\n*BOUNDARY\nFIX,1,3\n*STEP\n*STATIC\n"
            "*INCLUDE,INPUT=ctl_inc_load.inc\n*NODE PRINT,NSET=TIPC\nU\n*NODE FILE\nU\n*END STEP\n")
    load = "** load include\n*CLOAD\nTIPC,3,-100.\n*DLOAD\nEALL,GRAV,9810.,0.,0.,-1.\n"
    return {"files": {me + ".inp": main, "ctl_inc_nodes.msh": nodes, "ctl_inc_elems.msh": elems,
                      "ctl_inc_sets.nam": rest, "ctl_inc_load.inc": load}}


@case
def dload_face_labels_body():
    m = Mesh()
    g = Grid3(m, 2, 2, 2, 20., 20., 20.)
    ids = g.hexes("C3D8")
    s = head("*DLOAD labels P1..P6 on cube faces, BX/BY/BZ body forces, GRAV, CENTRIF, NEWTON")
    s += m.node_block() + m.elem_block({"C3D8": "EALL"})
    s += nset("N0", [g.node_at(0, 0, 0)]) + nset("NX", [g.node_at(4, 0, 0)]) + nset("NY", [g.node_at(0, 4, 0)])
    s += nset("NC", [g.node_at(4, 4, 4)])
    s += STEEL + "*SOLID SECTION,ELSET=EALL,MATERIAL=STEEL\n"
    s += "*PHYSICAL CONSTANTS,NEWTON GRAVITY=6.67E-17\n"
    s += "*BOUNDARY\nN0,1,3\nNX,2,3\nNY,3,3\n"
    s += "*STEP\n*STATIC\n*DLOAD\n1,P1,10.\n5,P2,-5.\n1,P3,3.\n2,P4,4.\n4,P5,2.\n3,P6,1.\n"
    s += "EALL,BX,0.1\nEALL,BY,-0.2\nEALL,BZ,0.05\n"
    s += "*NODE PRINT,NSET=NALL\nU\n*NODE PRINT,NSET=NALL,TOTALS=ONLY\nRF\n*EL FILE\nS\n*END STEP\n"
    s += "*STEP\n*STATIC\n*DLOAD,OP=NEW\nEALL,GRAV,9810.,0.6,0.,-0.8\nEALL,CENTRIF,1.E6,10.,10.,0.,0.,0.,1.\n"
    s += "*NODE PRINT,NSET=NC\nU\n*NODE PRINT,NSET=NALL,TOTALS=ONLY\nRF\n*END STEP\n"
    s += "*STEP,NLGEOM\n*STATIC\n*DLOAD,OP=NEW\nEALL,NEWTON\n*NODE PRINT,NSET=NC\nU\n*END STEP\n"
    return s


@case
def op_new_loads_amplitudes():
    s, m, g, ids = bar_model(title="OP=NEW/OP=MOD for *CLOAD, *BOUNDARY, *DLOAD across steps, with amplitudes")
    s += "*AMPLITUDE,NAME=UP\n0.,0.,1.,1.\n*AMPLITUDE,NAME=HALF\n0.,0.5,1.,0.5\n"
    s += "*BOUNDARY\nFIX,1,3\n"
    s += "*STEP\n*STATIC\n*CLOAD,AMPLITUDE=UP\nTIPC,3,-100.\n*DLOAD,AMPLITUDE=HALF\nSTOP,P,1.\n"
    s += "*BOUNDARY\nTIPC,2,2,0.01\n*NODE PRINT,NSET=TIPC\nU,RF\n*END STEP\n"
    s += "*STEP\n*STATIC\n*CLOAD,OP=NEW\nTIPC,1,1000.\n*BOUNDARY,OP=NEW\nFIX,1,3\n*NODE PRINT,NSET=TIPC\nU,RF\n*END STEP\n"
    s += "*STEP\n*STATIC\n*DLOAD,OP=NEW\nSBOT,P,2.\n*CLOAD,OP=MOD\nTIPC,2,10.\n*NODE PRINT,NSET=TIPC\nU,RF\n*END STEP\n"
    s += "*STEP\n*STATIC\n*DLOAD,OP=NEW\n*CLOAD,OP=NEW\n*BOUNDARY,OP=MOD\nTIPC,3,3,0.05\n*NODE PRINT,NSET=TIPC\nU,RF\n*END STEP\n"
    return s


@case
def temperature_amplitude_initial():
    s, m, g, ids = bar_model(mat=PLASTIC, title="*TEMPERATURE with amplitude and OP=NEW, *INITIAL CONDITIONS, thermal plasticity")
    s += "*AMPLITUDE,NAME=HEAT\n0.,0.,0.5,1.,1.,0.5\n"
    s += "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,20.\n"
    s += "*BOUNDARY\nFIX,1,3\nTIP,1,1\n"
    s += "*STEP,INC=100\n*STATIC\n0.1,1.\n*TEMPERATURE,AMPLITUDE=HEAT\nNALL,400.\nTIP,600.\n"
    s += "*NODE PRINT,NSET=TIPC\nU,NT,RF\n*EL PRINT,ELSET=EALL,TOTALS=ONLY\nEVOL\n*EL FILE\nS,PEEQ,ME,E,THE\n*NODE FILE\nNT,U\n*END STEP\n"
    s += "*STEP,INC=100\n*STATIC\n0.25,1.\n*TEMPERATURE,OP=NEW\nNALL,20.\n*NODE PRINT,NSET=TIPC\nU,NT\n*END STEP\n"
    return s


@case
def distribution_orientation_aniso():
    s, m, g, ids = bar_model(mat=None, section=False,
                             title="*DISTRIBUTION of local orientations per element, orthotropic material")
    s += "*MATERIAL,NAME=ORTHO\n*ELASTIC,TYPE=ORTHO\n100000.,30000.,20000.,30000.,25000.,15000.,8000.,7000.,\n6000.,0.\n"
    s += "*DISTRIBUTION,NAME=DIST,LOCATION=ELEMENT,TABLE=DISTTAB\n,1.,0.,0.,0.,1.,0.\n"
    for e in ids:
        a = 0.15 * ((e - 1) % 6)
        s += "%d,%s,%s,0.,%s,%s,0.\n" % (e, fmt(round(__import__('math').cos(a), 6)), fmt(round(__import__('math').sin(a), 6)),
                                          fmt(round(-__import__('math').sin(a), 6)), fmt(round(__import__('math').cos(a), 6)))
    s += "*ORIENTATION,NAME=ORD,SYSTEM=RECTANGULAR\nDIST\n"
    s += "*SOLID SECTION,ELSET=EALL,MATERIAL=ORTHO,ORIENTATION=ORD\n"
    s += "*BOUNDARY\nFIX,1,3\n*STEP\n*STATIC\n*CLOAD\nTIPC,3,-100.\nTIPC,2,100.\n"
    s += "*NODE PRINT,NSET=TIPC\nU\n*EL PRINT,ELSET=EALL\nS\n*EL FILE\nS\n*END STEP\n"
    return s


@case
def surface_node_tie_and_transform_rect():
    m = Mesh()
    g1 = Grid3(m, 2, 2, 2, 20., 10., 10.)
    g1.hexes("C3D8")
    g2 = Grid3(m, 3, 3, 3, 20., 10., 10., x0=20., n0=g1.maxid() + 1)
    e2 = g2.hexes("C3D8")
    s = head("*SURFACE,TYPE=NODE slave tied to an element-face master; rectangular *TRANSFORM loads")
    s += m.node_block() + m.elem_block({"C3D8": "EALL"})
    s += nset("FIX", g1.face_nodes(0, 0)) + nset("SLN", g2.face_nodes(0, 0)) + nset("END", g2.face_nodes(0, 1))
    s += "*SURFACE,NAME=SSLAVE,TYPE=NODE\nSLN\n"
    s += "*SURFACE,NAME=SMASTER\n" + "".join("%d,S4\n" % (2 + 2 * (j + 2 * k)) for k in range(2) for j in range(2))
    s += "*TIE,NAME=T1,POSITION TOLERANCE=0.01\nSSLAVE,SMASTER\n"
    s += "*TRANSFORM,NSET=END,TYPE=R\n0.,0.7071068,0.7071068,0.,-0.7071068,0.7071068\n"
    s += STEEL + "*SOLID SECTION,ELSET=EALL,MATERIAL=STEEL\n"
    s += "*BOUNDARY\nFIX,1,3\n*STEP\n*STATIC\n*CLOAD\nEND,2,-5.\n*BOUNDARY\nEND,1,1,0.001\n"
    s += "*NODE PRINT,NSET=END\nU,RF\n*NODE PRINT,NSET=END,GLOBAL=YES\nU\n*NODE PRINT,NSET=FIX,TOTALS=ONLY\nRF\n"
    s += "*NODE FILE\nU\n*EL FILE\nS\n*END STEP\n"
    return s


# ============================================== generated sets, binary frd, mesh tools
@case
def generated_sets_springs_mass_gap():
    m = Mesh()
    nodes, els = beam_line(m, "B31", 10, 100.)
    for k, n in enumerate(nodes[1:], 0):
        m.add_elem("SPRING1", [n], 101 + k)
    for k, n in enumerate(nodes[1:], 0):
        m.add_elem("MASS", [n], 201 + k)
    # gap from every second beam node to a fixed ground node above it
    for k, n in enumerate(nodes[2::2]):
        x = m.nodes[n][0]
        m.nodes[1001 + k] = (x, 0., -0.5)
        m.add_elem("GAPUNI", [n, 1001 + k], 301 + k)
    s = head("beam on springs, masses and gaps, all sets defined with GENERATE; nodal thickness on generated nset")
    s += m.node_block() + m.elem_block({"B31": "EB", "SPRING1": "ES", "MASS": "EM", "GAPUNI": "EG"})
    s += "*NSET,NSET=NB,GENERATE\n1,11,1\n*NSET,NSET=NG,GENERATE\n1001,1005\n"
    s += "*ELSET,ELSET=EBG,GENERATE\n1,10,1\n*ELSET,ELSET=ESG,GENERATE\n101,110,1\n"
    s += "*ELSET,ELSET=EMG,GENERATE\n201,210,1\n*ELSET,ELSET=EGG,GENERATE\n301,305,1\n"
    s += STEEL + "*BEAM SECTION,ELSET=EBG,MATERIAL=STEEL,SECTION=RECT,NODAL THICKNESS\n5.,5.\n0.,1.,0.\n"
    s += "*NODAL THICKNESS\nNB,6.,4.\n1,8.,5.\n"
    s += "*NORMAL\n1,1,0.,0.,1.\n1,2,0.,0.1,1.\n2,2,0.,-0.1,1.\n"
    s += "*SPRING,ELSET=ESG\n2\n5.\n*MASS,ELSET=EMG\n0.002\n"
    s += "*SOLID SECTION,ELSET=EGG,MATERIAL=STEEL\n*GAP,ELSET=EGG\n0.2,0.,0.,-1.\n"
    s += "*BOUNDARY\n1,1,6\nNG,1,3\n"
    s += "*STEP,NLGEOM,INC=100\n*STATIC\n0.2,1.\n*DLOAD\nEBG,P2,-0.5\n*CLOAD\n11,2,-3.\n"
    s += "*NODE PRINT,NSET=NB\nU\n*EL PRINT,ELSET=EGG\nS\n*EL PRINT,ELSET=EMG,TOTALS=ONLY\nEMAS\n*END STEP\n"
    s += "*STEP,PERTURBATION\n*FREQUENCY\n4\n*NODE FILE\nU\n*END STEP\n"
    return s


@case
def generated_sets_section_keywords():
    s, m, g, ids = bar_model(mat=STEEL + ALU, section=False,
                             title="solid/change-solid sections, distributions and model change on GENERATE element sets")
    s += "*ELSET,ELSET=EA,GENERATE\n1,24,2\n*ELSET,ELSET=EB,GENERATE\n2,24,2\n"
    s += "*NSET,NSET=NTIP2,GENERATE\n%d,%d,1\n" % (min(g.face_nodes(0, 1)), min(g.face_nodes(0, 1)))
    s += "*ORIENTATION,NAME=OZ,SYSTEM=CYLINDRICAL\n0.,5.,5.,1.,5.,5.\n"
    s += "*SOLID SECTION,ELSET=EA,MATERIAL=STEEL,ORIENTATION=OZ\n*SOLID SECTION,ELSET=EB,MATERIAL=ALU\n"
    s += "*TRANSFORM,NSET=NTIP2\n0.,1.,0.,0.,0.,1.\n"
    s += "*BOUNDARY\nFIX,1,3\n*STEP\n*STATIC\n*CLOAD\nTIPC,3,-100.\nNTIP2,1,10.\n*NODE PRINT,NSET=TIPC\nU\n*END STEP\n"
    s += "*STEP\n*STATIC\n*CHANGE SOLID SECTION,ELSET=EB,MATERIAL=STEEL,ORIENTATION=OZ\n*NODE PRINT,NSET=TIPC\nU\n*END STEP\n"
    s += "*STEP\n*STATIC\n*MODEL CHANGE,TYPE=ELEMENT,REMOVE\nEB\n*NODE PRINT,NSET=TIPC\nU\n*EL FILE\nS\n*NODE FILE\nU\n*END STEP\n"
    return s


def global_binary_job(double):
    s, m, g, ids = bar_model(title="global model with binary %s frd output" % ("double" if double else "float"))
    s += "*BOUNDARY\nFIX,1,3\n*STEP\n*STATIC\n*CLOAD\n"
    tip = g.face_nodes(0, 1)
    for n in tip:
        s += "%d,3,%s\n%d,2,%s\n" % (n, fmt(-600. / len(tip)), n, fmt(300. / len(tip)))
    dbl = ",DOUBLE" if double else ""
    s += "*NODE OUTPUT%s\nU\n*ELEMENT OUTPUT%s\nS\n*END STEP\n" % (dbl, dbl)
    return s


@case
def submodel_binary_float_global():
    gl = PREFIX + "subbf_global"
    s, m, g = sub_mesh()
    d = head("submodel TYPE=NODE driven by a global frd written in binary float format") + s
    d += "*SUBMODEL,TYPE=NODE,INPUT=%s.frd\nCUT,FIX\n" % gl
    d += "*STEP\n*STATIC\n*BOUNDARY,SUBMODEL,STEP=1\nCUT,1,3\nFIX,1,3\n"
    d += "*NODE PRINT,NSET=CUTC\nU\n*NODE PRINT,NSET=FIX,TOTALS=ONLY\nRF\n*NODE FILE\nU\n*EL FILE\nS\n*END STEP\n"
    me = PREFIX + "submodel_binary_float_global"
    return {"files": {gl + ".inp": global_binary_job(False), me + ".inp": d},
            "steps": [{"job": gl}, {"job": me}]}


@case
def submodel_binary_double_surface():
    gl = PREFIX + "subbd_global"
    s, m, g = sub_mesh()
    d = head("submodel TYPE=SURFACE driven by a global frd written in binary double format") + s
    d += "*SUBMODEL,TYPE=SURFACE,INPUT=%s.frd\nSCUT\n" % gl
    d += "*BOUNDARY\nFIX,1,3\n*STEP\n*STATIC\n*DSLOAD,SUBMODEL,STEP=1\nSCUTE,P4\n"
    d += "*NODE PRINT,NSET=CUTC\nU\n*NODE OUTPUT\nU\n*ELEMENT OUTPUT\nS\n*END STEP\n"
    me = PREFIX + "submodel_binary_double_surface"
    return {"files": {gl + ".inp": global_binary_job(True), me + ".inp": d},
            "steps": [{"job": gl}, {"job": me}]}


def tet_bar_text(etype, title, nx=6, ny=2, nz=2, perturb=False):
    m, g, ids = bar(etype, nx=nx, ny=ny, nz=nz, L=60., W=10., H=10., tets=True)
    if perturb:  # move interior vertex nodes a little (deterministic)
        import math
        for i, (x, y, z) in list(m.nodes.items()):
            if 0 < x < 60 and 0 < y < 10 and 0 < z < 10:
                m.nodes[i] = (x + round(0.8 * math.sin(i), 4), y + round(0.6 * math.cos(i), 4), z)
    s = head(title) + m.node_block() + m.elem_block({etype: "EALL"})
    s += nset("FIX", g.face_nodes(0, 0)) + nset("TIPC", [g.node_at(2 * nx, 2 * ny, 2 * nz)])
    s += STEEL + "*SOLID SECTION,ELSET=EALL,MATERIAL=STEEL\n"
    return s, m, g, ids


@case
def refine_mesh_strain_elset():
    s, m, g, ids = tet_bar_text("C3D10", "*REFINE MESH on the root half of a C3D10 bar, total-strain criterion")
    s += elset("EROOT", [e for e in ids if m.nodes[m.elems["C3D10"][e - 1][1][0]][0] < 20.])
    s += "*BOUNDARY\nFIX,1,3\n*STEP\n*STATIC\n*CLOAD\nTIPC,3,-200.\n"
    s += "*NODE FILE\nU\n*EL FILE\nS,E\n*REFINE MESH,LIMIT=2.E-4,ELSET=EROOT\nE\n*END STEP\n"
    s += "*STEP\n*STATIC\n*CLOAD,OP=NEW\nTIPC,2,100.\n*NODE PRINT,NSET=TIPC\nU\n*END STEP\n"
    return s


@case
def refine_mesh_c3d4_energy():
    s, m, g, ids = tet_bar_text("C3D4", "*REFINE MESH of a linear C3D4 bar using the energy density criterion", nx=4, ny=1, nz=1)
    s += "*BOUNDARY\nFIX,1,3\n*STEP\n*STATIC\n*CLOAD\nTIPC,3,-100.\n"
    s += "*NODE FILE\nU\n*EL FILE\nS,ENER\n*REFINE MESH,LIMIT=0.005\nENER\n*END STEP\n"
    return s


@case
def refine_mesh_smoothing_only():
    s, m, g, ids = tet_bar_text("C3D10", "*REFINE MESH,SMOOTHING ONLY on a perturbed C3D10 mesh", nx=4, ny=2, nz=2,
                                perturb=True)
    s += "*BOUNDARY\nFIX,1,3\n*STEP\n*STATIC\n*CLOAD\nTIPC,3,-100.\n"
    s += "*NODE FILE\nU\n*EL FILE\nS\n*REFINE MESH,SMOOTHING ONLY\n*END STEP\n"
    return s


def crack_meshes():
    """Uncracked C3D20 block (global) and the crack deck (block + S3 crack triangulation)."""
    m = Mesh()
    g = Grid3(m, 4, 4, 4, 40., 40., 40.)
    g.hexes("C3D20")
    blk = m.node_block() + m.elem_block({"C3D20": "EVOL"})
    blk += nset("BOT", g.face_nodes(2, 0)) + nset("TOPN", g.face_nodes(2, 1))
    blk += nset("C0", [g.node_at(0, 0, 0)]) + nset("C1", [g.node_at(8, 0, 0)])
    mat = ("*MATERIAL,NAME=ST\n*ELASTIC\n210000.,0.3\n*EXPANSION,ZERO=20.\n1.2E-5\n")
    glob = head("uncracked block in tension for the crack propagation case") + blk + mat
    glob += "*SOLID SECTION,ELSET=EVOL,MATERIAL=ST\n*BOUNDARY\nBOT,3,3\nC0,1,2\nC1,2,2\n"
    glob += "*STEP\n*STATIC\n*DLOAD\n" + "".join(
        "%d,P2,-100.\n" % (1 + i + 4 * (j + 4 * 3)) for j in range(4) for i in range(4))
    glob += "*NODE FILE\nU\n*EL FILE\nS\n*END STEP\n"
    # embedded square crack in the plane z=20, x,y in [12,28], triangulated 4x4
    cm = Mesh(n0=5001)
    cg = Grid2(cm, 4, 4, 16., 16., x0=12., y0=12., n0=5001, place=lambda x, y: (x, y, 20.))
    tri_ids = []
    for j in range(cg.ny):
        for i in range(cg.nx):
            I, J = 2 * i, 2 * j
            c = [cg.nid(I, J), cg.nid(I + 2, J), cg.nid(I + 2, J + 2), cg.nid(I, J + 2)]
            tri_ids.append(cm.add_elem("S3", [c[0], c[1], c[2]], 9001 + len(tri_ids)))
            tri_ids.append(cm.add_elem("S3", [c[0], c[2], c[3]], 9001 + len(tri_ids)))
    crack = cm.node_block("NCRACK").replace("*NODE,NSET=NCRACK", "*NODE,NSET=NCRACK")
    crack += cm.elem_block({"S3": "ESHELL"})
    return glob, crack, blk, mat


@case
def crack_propagation_embedded_square():
    glob, crack, blk, mat = crack_meshes()
    gl = PREFIX + "crack_global"
    me = PREFIX + "crack_propagation_embedded_square"
    d = head("crack propagation of an embedded square crack, LENGTH=CUMULATIVE, frd from an uncracked run")
    d += crack + mat
    d += "*MATERIAL,NAME=CRACK\n*USER MATERIAL,CONSTANTS=8\n1.E-4,772.86,3.1,10.,177.09,10.,3162.,.5\n0.\n"
    d += "*SHELL SECTION,ELSET=ESHELL,MATERIAL=ST\n.01\n"
    d += "*STEP,INC=1\n*CRACK PROPAGATION,INPUT=%s.frd,MATERIAL=CRACK,LENGTH=CUMULATIVE\n0.5,10.\n" % gl
    d += "*NODE FILE\nKEQ\n*END STEP\n"
    return {"files": {gl + ".inp": glob, me + ".inp": d}, "steps": [{"job": gl}, {"job": me}]}


# dropped: with INC=1 the result is identical to the CUMULATIVE case
def crack_propagation_intersection():
    glob, crack, blk, mat = crack_meshes()
    gl = PREFIX + "crackint_global"
    me = PREFIX + "crack_propagation_intersection"
    d = head("crack propagation, LENGTH=INTERSECTION, block mesh included in the crack deck")
    d += crack + mat
    d += "*MATERIAL,NAME=CRACK\n*USER MATERIAL,CONSTANTS=8\n1.E-4,772.86,3.1,10.,177.09,10.,3162.,.5\n0.\n"
    d += "*SHELL SECTION,ELSET=ESHELL,MATERIAL=ST\n.01\n"
    d += "*STEP,INC=1\n*CRACK PROPAGATION,INPUT=%s.frd,MATERIAL=CRACK,LENGTH=INTERSECTION\n1.0,5.\n" % gl
    d += "*NODE FILE\nKEQ\n*END STEP\n"
    return {"files": {gl + ".inp": glob, me + ".inp": d}, "steps": [{"job": gl}, {"job": me}]}


@case
def step_inc_limit_exceeded():
    s, m, g, ids = bar_model(mat=PLASTIC, title="*STEP,INC=3 too small for the requested DIRECT increments: error")
    s += "*BOUNDARY\nFIX,1,3\n*STEP,INC=3\n*STATIC,DIRECT\n0.1,1.\n*BOUNDARY\nTIP,1,1,0.1\n"
    s += "*NODE PRINT,NSET=TIPC\nU\n*END STEP\n"
    return s


# ============================================ wedges, binary output, composites 3D
@case
def wedge_c3d6_c3d15_static_freq():
    m = Mesh()
    g1 = Grid3(m, 4, 1, 1, 40., 10., 10.)
    g1.wedges("C3D6")
    g2 = Grid3(m, 4, 1, 1, 40., 10., 10., y0=20., n0=g1.maxid() + 1)
    g2.wedges("C3D15")
    s = head("wedge cantilevers C3D6 and C3D15: pressure on wedge faces, frequency")
    s += m.node_block() + m.elem_block()
    s += "*ELSET,ELSET=EALL\nEC3D6,EC3D15\n"
    s += nset("FIX", g1.face_nodes(0, 0) + g2.face_nodes(0, 0))
    s += nset("TIPS", [g1.node_at(8, 2, 2), g2.node_at(8, 2, 2)])
    s += STEEL + "*SOLID SECTION,ELSET=EALL,MATERIAL=STEEL\n"
    # top faces: face 2 (4-5-6) of every wedge in the top layer
    s += "*BOUNDARY\nFIX,1,3\n*STEP\n*STATIC\n*DLOAD\n"
    for e, c in m.elems["C3D6"]:
        s += "%d,P2,1.\n" % e
    for e, c in m.elems["C3D15"]:
        s += "%d,P2,1.\n" % e
    s += "%d,P3,0.5\n%d,P3,0.5\n" % (m.elems["C3D6"][0][0], m.elems["C3D15"][0][0])
    s += "*NODE PRINT,NSET=TIPS\nU\n*EL PRINT,ELSET=EALL,TOTALS=ONLY\nEVOL\n*NODE FILE\nU\n*EL FILE\nS,E\n*END STEP\n"
    s += "*STEP\n*FREQUENCY\n4\n*NODE FILE\nU\n*END STEP\n"
    return s


def to_binary(deck, double=False):
    d = ",DOUBLE" if double else ""
    out = []
    for l in deck.split("\n"):
        if l.startswith("*NODE FILE"):
            l = "*NODE OUTPUT" + d + l[len("*NODE FILE"):]
        elif l.startswith("*EL FILE"):
            l = "*ELEMENT OUTPUT" + d + l[len("*EL FILE"):]
        out.append(l)
    return "\n".join(out)


def binary_variant(fn, title, double=False):
    r = fn()
    r = to_binary(r, double)
    i = r.index("\n", r.index("*HEADING") + 9)
    return r[:r.index("*HEADING")] + "*HEADING\nTest: " + title + r[i:]


@case
def binary_output_plane_family():
    return binary_variant(cps_family_cantilever, "binary frd (*NODE/*ELEMENT OUTPUT) of every CPS element type")


@case
def binary_output_shells_2d():
    return binary_variant(shell_family_pressure, "binary frd, OUTPUT=2D, every shell type", double=True)


@case
def binary_output_beams_wedges_tets():
    return binary_variant(beam_pipe_box_general, "binary frd of expanded B32R beams")


@case
def binary_output_wedges():
    return binary_variant(wedge_c3d6_c3d15_static_freq, "binary double frd of C3D6/C3D15 wedges", double=True)


@case
def binary_output_tets_axi():
    a = binary_variant(c3d10t_static_freq, "binary frd of C3D10T tetrahedra")
    return a


@case
def binary_output_axisymmetric():
    return binary_variant(cax_quadratic_centrif, "binary frd of CAX6/CAX8/CAX8R rings", double=False)


@case
def composite_output_3d_layers():
    m, blocks = plate_blocks(["S8R", "S6"], L=40., W=10., n=4)
    s = head("composite S8R/S6 strips with OUTPUT=3D frd, GLOBAL=NO element output, layer stresses")
    s += m.node_block() + m.elem_block()
    s += "*ELSET,ELSET=EALL\nES8R,ES6\n"
    fix, tip = [], []
    for t, g, ids in blocks:
        fix += g.edge_nodes(0, 0)
        tip += g.edge_nodes(0, 1)
    s += nset("FIX", fix) + nset("TIP", tip)
    s += "*MATERIAL,NAME=PLY\n*ELASTIC,TYPE=ENGINEERING CONSTANTS\n"
    s += "140000.,10000.,10000.,0.3,0.3,0.3,5000.,5000.,\n3500.,0.\n*EXPANSION,TYPE=ORTHO\n-1.E-6,3.E-5,3.E-5\n"
    s += "*ORIENTATION,NAME=OR45\n0.7071068,0.7071068,0.,-0.7071068,0.7071068,0.\n"
    s += "*ORIENTATION,NAME=ORM45\n0.7071068,-0.7071068,0.,0.7071068,0.7071068,0.\n"
    s += "*SHELL SECTION,ELSET=EALL,COMPOSITE,OFFSET=0.2\n0.25,,PLY,OR45\n0.25,,PLY,ORM45\n0.25,,PLY,ORM45\n0.25,,PLY,OR45\n"
    s += "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,20.\n"
    s += "*BOUNDARY\nFIX,1,6\n*STEP\n*STATIC\n*CLOAD\n"
    for i in tip:
        s += "%d,3,%s\n%d,1,%s\n" % (i, fmt(-0.5 / len(tip) * 2), i, fmt(20. / len(tip)))
    s += "*TEMPERATURE\nNALL,80.\n"
    s += "*NODE PRINT,NSET=TIP\nU\n*EL PRINT,ELSET=ES6,GLOBAL=NO\nS\n*EL PRINT,ELSET=ES8R,GLOBAL=YES\nE\n"
    s += "*NODE FILE,OUTPUT=3D\nU\n*EL FILE,GLOBAL=NO\nS,E,ME\n*END STEP\n"
    return s


@case
def step_misc_parameters_heat():
    s, m, g, ids = bar_model(title="*STEP INC/INCF/SHOCK SMOOTHING/THERMAL NETWORK on a transient heat-transfer bar")
    s = s.replace("*EXPANSION\n1.2E-5\n", "*EXPANSION\n1.2E-5\n*CONDUCTIVITY\n50.\n*SPECIFIC HEAT\n4.6E8\n")
    s += "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,20.\n"
    s += "*AMPLITUDE,NAME=HOT\n0.,0.,5.,1.\n"
    s += "*STEP,INC=40,INCF=200,SHOCK SMOOTHING=0.5,THERMAL NETWORK\n*HEAT TRANSFER\n0.5,5.\n"
    s += "*BOUNDARY,AMPLITUDE=HOT\nTIP,11,11,300.\n*BOUNDARY\nFIX,11,11,20.\n"
    s += "*NODE PRINT,NSET=TIPC,FREQUENCY=2\nNT,RFL\n*NODE PRINT,NSET=FIX,TOTALS=ONLY\nRFL\n"
    s += "*EL PRINT,ELSET=EALL,FREQUENCY=5\nHFL\n*NODE FILE\nNT\n*EL FILE\nHFL\n*END STEP\n"
    s += "*STEP,INC=40\n*HEAT TRANSFER,STEADY STATE\n*NODE PRINT,NSET=TIPC\nNT\n*EL FILE\nHFL,HER\n*END STEP\n"
    return s


@case
def contact_output_last_iterations():
    s = two_blocks_contact("contact output: CONTACT ELEMENTS, LAST ITERATIONS, *CONTACT OUTPUT binary")
    s += "*SURFACE INTERACTION,NAME=SI\n*SURFACE BEHAVIOR,PRESSURE-OVERCLOSURE=EXPONENTIAL\n0.01,10.\n"
    s += "*CONTACT PAIR,INTERACTION=SI,TYPE=NODE TO SURFACE\nSUPBOT,SLOWTOP\n"
    s += "*BOUNDARY\nBASE,1,3\nTOP,1,2\n"
    s += "*STEP,INC=100\n*STATIC\n0.25,1.\n*BOUNDARY\nTOP,3,3,-0.01\n"
    s += "*NODE PRINT,NSET=TOP,TOTALS=ONLY\nRF\n*NODE FILE,CONTACT ELEMENTS,LAST ITERATIONS\nU\n*EL FILE\nS\n"
    s += "*CONTACT OUTPUT\nCDIS,CSTR\n*END STEP\n"
    return s


# ================================================================== error decks
def small_cube(etype="C3D8"):
    m = Mesh()
    g = Grid3(m, 1, 1, 1, 10., 10., 10.)
    g.hexes(etype)
    return m.node_block() + m.elem_block({etype: "EALL"}) + nset("FIX", g.face_nodes(0, 0)) + nset("TIP", g.face_nodes(0, 1))


def err(title, model, step="*STEP\n*STATIC\n*CLOAD\nTIP,1,1.\n*NODE PRINT,NSET=TIP\nU\n*END STEP\n", mat=True):
    s = head(title) + model
    if mat:
        s += STEEL + "*SOLID SECTION,ELSET=EALL,MATERIAL=STEEL\n*BOUNDARY\nFIX,1,3\n"
    return s + step


@case
def err_beam_linear_circular():
    m = Mesh()
    nodes, els = beam_line(m, "B31", 3, 30.)
    s = head("error: linear B31 beam with a CIRC section (quadratic beams required)")
    s += m.node_block() + m.elem_block({"B31": "EALL"}) + STEEL
    s += "*BEAM SECTION,ELSET=EALL,MATERIAL=STEEL,SECTION=CIRC\n4.,4.\n0.,1.,0.\n"
    s += "*BOUNDARY\n1,1,6\n*STEP\n*STATIC\n*CLOAD\n4,2,1.\n*NODE PRINT,NSET=NALL\nU\n*END STEP\n"
    return s


@case
def err_nset_generate_malformed():
    return err("error: *NSET,GENERATE with a non-integer bound and a missing increment",
               small_cube() + "*NSET,NSET=NG,GENERATE\n1,x8,1\n*ELSET,ELSET=EG,GENERATE\n1\n")


@case
def err_elset_generate_reversed():
    return err("*ELSET,GENERATE with start > end and a zero increment",
               small_cube() + "*ELSET,ELSET=EG,GENERATE\n5,1,1\n*NSET,NSET=NG,GENERATE\n1,8,0\n",
               step="*STEP\n*STATIC\n*CLOAD\nTIP,1,1.\n*NODE PRINT,NSET=NG\nU\n*EL PRINT,ELSET=EG\nS\n*END STEP\n")


@case
def err_unknown_generation_keywords():
    return err("ABAQUS generation keywords *NGEN, *NFILL, *ELGEN are not supported",
               small_cube() + "*NGEN,NSET=LINE\n1,2,1\n*NFILL\nA,B,4,1\n*ELGEN,ELSET=EX\n1,4,1,1\n")


@case
def err_include_missing_file():
    return err("error: *INCLUDE of a file that does not exist",
               small_cube() + "*INCLUDE,INPUT=ctl_does_not_exist.inc\n")


@case
def err_amplitude_and_time_points_names():
    return err("error: *AMPLITUDE and *TIME POINTS without NAME, unknown amplitude reference",
               small_cube() + "*AMPLITUDE\n0.,0.,1.,1.\n*TIME POINTS,GENERATE\n0.,1.,0.5\n",
               step="*STEP\n*STATIC\n*CLOAD,AMPLITUDE=NOTDEFINED\nTIP,1,1.\n*END STEP\n")


@case
def err_model_change_add_and_remove():
    return err("error: *MODEL CHANGE with both ADD and REMOVE, and no TYPE",
               small_cube(),
               step="*STEP\n*STATIC\n*MODEL CHANGE,TYPE=ELEMENT,ADD,REMOVE\nEALL\n*MODEL CHANGE,REMOVE\nEALL\n*END STEP\n")


@case
def err_change_solid_section_bad():
    return err("error: *CHANGE SOLID SECTION with unknown material, orientation and element set",
               small_cube(),
               step="*STEP\n*STATIC\n*CHANGE SOLID SECTION,ELSET=EALL,MATERIAL=NOPE\n"
                    "*CHANGE SOLID SECTION,ELSET=NOSET,MATERIAL=STEEL,ORIENTATION=NOOR\n*END STEP\n")


@case
def err_controls_contact_out_of_range():
    return err("error: *CONTROLS CONTACT with alea > 1 and kscalemax < 1; unknown PARAMETERS value",
               small_cube(),
               step="*STEP\n*STATIC\n*CONTROLS,PARAMETERS=CONTACT\n-1.,1.5,0,0\n"
                    "*CONTROLS,PARAMETERS=MATERIAL RAMPING\n0.5,1.,-1.\n*CONTROLS,PARAMETERS=BOGUS\n*END STEP\n")


@case
def err_restart_read_without_file():
    return "*RESTART,READ,STEP=1\n** no .rin file is provided for this job\n*STEP\n*STATIC\n*END STEP\n"


@case
def err_submodel_missing_global():
    s, m, g = sub_mesh()
    d = head("error: *SUBMODEL whose global frd file is missing; DSLOAD without SURFACE submodel") + s
    d += "*SUBMODEL,TYPE=NODE,INPUT=ctl_no_global.frd\nCUT\n"
    d += "*BOUNDARY\nFIX,1,3\n*STEP\n*STATIC\n*BOUNDARY,SUBMODEL,STEP=1\nCUT,1,3\n*NODE PRINT,NSET=CUTC\nU\n*END STEP\n"
    return d


@case
def err_section_and_mass_definitions():
    m = Mesh()
    m.nodes[1] = (0., 0., 0.)
    m.nodes[2] = (1., 0., 0.)
    m.add_elem("MASS", [2], 1)
    m.add_elem("SPRINGA", [1, 2], 2)
    m.add_elem("GAPUNI", [1, 2], 3)
    s = head("error: *MASS, *SPRING, *GAP, *NODAL THICKNESS, *NORMAL, *TRANSFORM, *DISTRIBUTION with bad references")
    s += m.node_block() + m.elem_block({"MASS": "EM", "SPRINGA": "ES", "GAPUNI": "EG"})
    s += "*MASS,ELSET=NOSET\n1.\n*MASS\n1.\n*SPRING,ELSET=NOSET\n\n1.\n*GAP,ELSET=NOSET\n0.1,1.,0.,0.\n"
    s += "*NODAL THICKNESS\nNOSET,1.\n*NORMAL\n99,1,0.,0.,1.\n*TRANSFORM,NSET=NOSET\n1.,0.,0.,0.,1.,0.\n"
    s += "*TRANSFORM,TYPE=X,NSET=NALL\n1.,0.,0.,0.,1.,0.\n*DISTRIBUTION,NAME=D1\n,1.,0.,0.,0.,1.,0.\n99,1.,0.,0.,0.,1.,0.\n"
    s += "*STEP\n*STATIC\n*END STEP\n"
    return s


@case
def err_dload_newton_without_constant():
    return err("error: *DLOAD NEWTON without *PHYSICAL CONSTANTS, unknown load label",
               small_cube(),
               step="*STEP,NLGEOM\n*STATIC\n*DLOAD\nEALL,NEWTON\nEALL,PX,1.\n*END STEP\n")


# ============================================================ write everything
def main():
    out = os.path.join(HERE, "decks")
    os.makedirs(out, exist_ok=True)
    lines = []
    only = set(sys.argv[1:])
    for fn in CASES:
        cid = PREFIX + fn.__name__
        if only and cid not in only and fn.__name__ not in only:
            continue
        r = fn()
        if isinstance(r, str):
            r = {"files": {cid + ".inp": r}}
        for name, text in r["files"].items():
            with open(os.path.join(out, name), "w") as f:
                f.write(text)
        rec = {"id": cid, "family": "control", "inputs": ["decks/" + n for n in r.get("inputs", r["files"])]}
        if "steps" in r:
            rec["steps"] = r["steps"]
        lines.append(json.dumps(rec))
    with open(os.path.join(HERE, "cases.jsonl" if not only else "cases_sel.jsonl"), "w") as f:
        f.write("\n".join(lines) + "\n")
    print(len(lines), "cases")


if __name__ == "__main__":
    main()
