#!/usr/bin/env python3
"""Generate the sensitivity/optimization feature decks and cases.jsonl.

    python3 gen.py            # writes decks/*.inp and cases.jsonl next to this file

Meshes are built here (structured boxes, plates and an annular sector) so every
element family supported by the sensitivity code can be exercised: C3D8, C3D8R,
C3D8I, C3D20, C3D20R, C3D4, C3D10, C3D6, C3D15 and the expanded 2D families
(CPS/CPE/CAX/S).
"""
import json, math
from pathlib import Path

HERE = Path(__file__).resolve().parent
DECKS = HERE / "decks"
PFX = "f_sens_"

# ----------------------------------------------------------------- meshes


class Mesh:
    def __init__(self):
        self.nodes = {}      # id -> (x, y, z)
        self.elems = []      # (etype, [nodes])
        self.etype = None
        self.ref = None      # reference coordinates used for set selection
        self.extra = {}      # free (unconnected) nodes, e.g. a packaging envelope

    def used_nodes(self):
        s = set()
        for _, c in self.elems:
            s.update(c)
        return sorted(s)

    def nset(self, pred):
        ref = self.ref or self.nodes
        return [n for n in self.used_nodes() if pred(*ref[n])]

    def write_nodes(self):
        out = ["*NODE,NSET=Nall"]
        for n in self.used_nodes():
            x, y, z = self.nodes[n]
            out.append(f"{n},{x:.6g},{y:.6g},{z:.6g}")
        for n, (x, y, z) in sorted(self.extra.items()):
            out.append(f"{n},{x:.6g},{y:.6g},{z:.6g}")
        return out

    def write_elems(self, elset="Eall"):
        out, cur = [], None
        for i, (t, c) in enumerate(self.elems, 1):
            if t != cur:
                out.append(f"*ELEMENT,TYPE={t},ELSET={elset}")
                cur = t
            line = [str(i)] + [str(n) for n in c]
            # max 16 entries per line
            first, rest = line[:16], line[16:]
            out.append(",".join(first) + ("," if rest else ""))
            if rest:
                out.append(",".join(rest))
        return out


def fmt_set(name, ids, kind="NSET"):
    out = [f"*{kind},{kind}={name}"]
    for i in range(0, len(ids), 10):
        out.append(",".join(str(n) for n in ids[i:i + 10]) + ",")
    return out


def _vol(p):
    a = [p[1][k] - p[0][k] for k in range(3)]
    b = [p[2][k] - p[0][k] for k in range(3)]
    c = [p[3][k] - p[0][k] for k in range(3)]
    return (a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0])
            + a[2] * (b[0] * c[1] - b[1] * c[0]))


HEX = [(0, 0, 0), (2, 0, 0), (2, 2, 0), (0, 2, 0), (0, 0, 2), (2, 0, 2), (2, 2, 2), (0, 2, 2)]
HEX20E = [(0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4), (0, 4), (1, 5), (2, 6), (3, 7)]
WEDGES = [(0, 1, 2, 4, 5, 6), (0, 2, 3, 4, 6, 7)]
WED15E = [(0, 1), (1, 2), (2, 0), (3, 4), (4, 5), (5, 3), (0, 3), (1, 4), (2, 5)]
KUHN = [(1, 2), (2, 3), (3, 7), (7, 4), (4, 5), (5, 1)]
TET10E = [(0, 1), (1, 2), (2, 0), (0, 3), (1, 3), (2, 3)]


def box(etype, nx, ny, nz, L=(10., 2., 1.), mapping=None):
    """Structured brick of `etype` elements. mapping(x,y,z)->(x,y,z) bends it."""
    m = Mesh()
    NX, NY, NZ = 2 * nx + 1, 2 * ny + 1, 2 * nz + 1

    def nid(i, j, k):
        return 1 + i + NX * (j + NY * k)

    for k in range(NZ):
        for j in range(NY):
            for i in range(NX):
                x, y, z = i * L[0] / (2 * nx), j * L[1] / (2 * ny), k * L[2] / (2 * nz)
                if mapping:
                    x, y, z = mapping(x, y, z)
                m.nodes[nid(i, j, k)] = (x, y, z)

    def mid(a, b):
        return tuple((a[q] + b[q]) // 2 for q in range(3))

    for k in range(nz):
        for j in range(ny):
            for i in range(nx):
                c = [(2 * i + a, 2 * j + b, 2 * k + d) for a, b, d in HEX]
                if etype.startswith("C3D8") or etype in ("C3D20", "C3D20R"):
                    conn = [nid(*p) for p in c]
                    if etype in ("C3D20", "C3D20R"):
                        conn += [nid(*mid(c[a], c[b])) for a, b in HEX20E]
                    m.elems.append((etype, conn))
                elif etype in ("C3D6", "C3D15"):
                    for w in WEDGES:
                        cw = [c[q] for q in w]
                        conn = [nid(*p) for p in cw]
                        if etype == "C3D15":
                            conn += [nid(*mid(cw[a], cw[b])) for a, b in WED15E]
                        m.elems.append((etype, conn))
                elif etype in ("C3D4", "C3D10"):
                    for a, b in KUHN:
                        ct = [c[0], c[a], c[b], c[6]]
                        if _vol([m.nodes[nid(*p)] for p in ct]) < 0:
                            ct = [c[0], c[b], c[a], c[6]]
                        conn = [nid(*p) for p in ct]
                        if etype == "C3D10":
                            conn += [nid(*mid(ct[p], ct[q])) for p, q in TET10E]
                        m.elems.append((etype, conn))
                else:
                    raise ValueError(etype)
    m.etype = etype
    return m


def plate(etype, nx, ny, L=(10., 2.)):
    """2D mesh in the xy plane: quads (4/8 nodes) or triangles (3/6 nodes)."""
    m = Mesh()
    NX = 2 * nx + 1

    def nid(i, j):
        return 1 + i + NX * j

    for j in range(2 * ny + 1):
        for i in range(NX):
            m.nodes[nid(i, j)] = (i * L[0] / (2 * nx), j * L[1] / (2 * ny), 0.)
    quad = etype[-1] in "48" or etype.endswith("8R") or etype.endswith("4R")
    nn = int("".join(ch for ch in etype if ch.isdigit())[-1])
    for j in range(ny):
        for i in range(nx):
            c = [(2 * i, 2 * j), (2 * i + 2, 2 * j), (2 * i + 2, 2 * j + 2), (2 * i, 2 * j + 2)]
            mid = lambda a, b: ((a[0] + b[0]) // 2, (a[1] + b[1]) // 2)
            if nn in (4, 8):
                conn = [nid(*p) for p in c]
                if nn == 8:
                    conn += [nid(*mid(c[q], c[(q + 1) % 4])) for q in range(4)]
                m.elems.append((etype, conn))
            else:
                for t in ((0, 1, 2), (0, 2, 3)):
                    ct = [c[q] for q in t]
                    conn = [nid(*p) for p in ct]
                    if nn == 6:
                        conn += [nid(*mid(ct[q], ct[(q + 1) % 3])) for q in range(3)]
                    m.elems.append((etype, conn))
    m.etype = etype
    return m


def sector(etype, nr, nt, nz, r=(5., 10.), deg=30., h=2.):
    def mp(x, y, z):
        rr = r[0] + x
        th = math.radians(y)
        return (rr * math.cos(th), rr * math.sin(th), z)
    return box(etype, nr, nt, nz, L=(r[1] - r[0], deg, h), mapping=mp)


# ----------------------------------------------------------------- deck pieces

STEEL = ["*MATERIAL,NAME=EL", "*ELASTIC", "210000.,.3", "*DENSITY", "7.8E-9",
         "*EXPANSION", "1.2E-5"]
ORTHO = ["*MATERIAL,NAME=EL", "*ELASTIC,TYPE=ORTHOTROPIC",
         "500000.,157200.,400000.,157200.,157200.,300000.,126200.,126200.,", "126200.,294.",
         "*DENSITY", "7.8E-9"]
PLAST = ["*MATERIAL,NAME=EL", "*ELASTIC", "210000.,.3", "*DENSITY", "7.8E-9",
         "*PLASTIC", "200.,0.", "260.,0.05", "300.,0.2"]


def beam_model(m, mat=STEEL, section=None, extra=(), design="DESIGN", dvtype="COORDINATE",
               fix=None):
    """Cantilever: x=0 clamped, sets Nfix, Nend (x=Lx), Ntop (y=Ly), Nbot (y=0),
    Nfront (z=Lz) and the design-node set DESIGN (top surface, x>0)."""
    ref = m.ref or m.nodes
    xs = [p[0] for p in ref.values()]
    ys = [p[1] for p in ref.values()]
    zs = [p[2] for p in ref.values()]
    lx, ly, lz = max(xs), max(ys), max(zs)
    eps = 1e-6
    L = ["*HEADING", f"sensitivity feature deck, {m.etype} cantilever"]
    L += m.write_nodes() + m.write_elems()
    L += fmt_set("Nfix", m.nset(lambda x, y, z: x < eps))
    L += fmt_set("Nend", m.nset(lambda x, y, z: x > lx - eps))
    L += fmt_set("Ntop", m.nset(lambda x, y, z: y > ly - eps))
    L += fmt_set("Nbot", m.nset(lambda x, y, z: y < eps))
    L += fmt_set("DESIGN", m.nset(lambda x, y, z: y > ly - eps and x > eps))
    L += fmt_set("DESIGNB", m.nset(lambda x, y, z: y < eps and x > eps))
    L += fmt_set("Ehalf", list(range(1, len(m.elems) // 2 + 1)), "ELSET")
    L += fix if fix is not None else ["*BOUNDARY", "Nfix,1,3"]
    L += list(mat)
    L += section or ["*SOLID SECTION,ELSET=Eall,MATERIAL=EL"]
    L += list(extra)
    if dvtype == "COORDINATE":
        L += ["*DESIGN VARIABLES,TYPE=COORDINATE", design]
    elif dvtype == "ORIENTATION":
        L += ["*DESIGN VARIABLES,TYPE=ORIENTATION"]
    return L


def end_load(m, comp=2, total=-10.):
    lx = max(p[0] for p in m.nodes.values())
    n = m.nset(lambda x, y, z: x > lx - 1e-6)
    return ["*CLOAD"] + [f"{k},{comp},{total / len(n):.6g}" for k in n]


def static_step(m, nlgeom=False, inc=None, load=None, extra=()):
    L = ["*STEP" + (",NLGEOM,INC=100" if nlgeom else ""), "*STATIC"]
    if inc:
        L.append(inc)
    L += load if load is not None else end_load(m)
    L += list(extra)
    L += ["*NODE FILE", "U", "*EL FILE", "S,E", "*END STEP"]
    return L


def freq_step(n=4, extra=(), perturb=False):
    return (["*STEP" + (",PERTURBATION" if perturb else ""), "*FREQUENCY,STORAGE=YES", str(n)]
            + list(extra) + ["*NODE FILE", "U", "*END STEP"])


def sens_step(responses, filt=None, param="", nlgeom=False, out="SEN"):
    """responses: list of (name or None, [lines])."""
    L = ["*STEP" + (",NLGEOM" if nlgeom else ""), "*SENSITIVITY" + param]
    for name, lines in responses:
        L.append("*DESIGN RESPONSE" + (f",NAME={name}" if name else ""))
        L += lines
    if filt:
        L += filt
    L += ["*NODE FILE", out, "*END STEP"]
    return L


def fd_step(obj, cons=(), geo=(), method=None, size="0.1", target=None, pre=()):
    L = ["*STEP"] + list(pre) + ["*FEASIBLE DIRECTION" + (f",METHOD={method}" if method else ""), size,
         "*OBJECTIVE" + (f",TARGET={target}" if target else ""), obj]
    if cons:
        L += ["*CONSTRAINT"] + list(cons)
    if geo:
        L += ["*GEOMETRIC CONSTRAINT"] + list(geo)
    L += ["*NODE FILE", "SEN", "*END STEP"]
    return L


# ----------------------------------------------------------------- cases

CASES = []
# Dropped after recording on the gold (see NOTES.md): gold segfaults, NaN results, solver failure.
DROP = {"cyc_c3d20r_eig_explicit", "st_c3d8_springs", "pl_s8r_composite", "rd_cps8", "nl_c3d8_peeq", "st_c3d4_disp_defaultfilter"}


def add(name, lines, comment, steps=None, inputs=None):
    cid = PFX + name
    if name in DROP:
        return cid
    DECKS.mkdir(exist_ok=True)
    head = ["**", f"** {cid}: {comment}", "**"]
    (DECKS / f"{cid}.inp").write_text("\n".join(head + lines) + "\n")
    c = {"id": cid, "family": "sensitivity", "inputs": inputs or [f"decks/{cid}.inp"]}
    if steps:
        c["steps"] = steps
    CASES.append(c)
    return cid


def build():
    # ---- static, design variables = coordinates, all element families ----------
    m = box("C3D8", 10, 3, 2)
    add("st_c3d8_allresp",
        beam_model(m) + static_step(m) + sens_step([
            ("MASS_R", ["MASS,Eall"]),
            ("MASSH_R", ["MASS,Ehalf"]),
            ("ENER_R", ["STRAIN ENERGY,Eall"]),
            ("DISP_R", ["ALL-DISP,Nend"]),
            ("XDISP_R", ["X-DISP,Ntop"]),
            ("YDISP_R", ["Y-DISP,Nend"]),
            ("ZDISP_R", ["Z-DISP,Nend"])]),
        "C3D8, every displacement/mass/energy design response, no filter")

    m = box("C3D20R", 6, 2, 1)
    add("st_c3d20r_stress_bw",
        beam_model(m) + static_step(m) + sens_step([
            ("MISES_R", ["MISESSTRESS,DESIGN,10.,150."]),
            ("PS1_R", ["PS1STRESS,DESIGN,10.,150."]),
            ("PS3_R", ["PS3STRESS,DESIGNB,10.,-150."])],
            filt=["*FILTER,TYPE=EXPLICIT,BOUNDARY WEIGHTING=YES", "3.,2."]),
        "C3D20R, KS stress responses, explicit filter with boundary weighting distance")

    m = box("C3D10", 6, 2, 1)
    add("st_c3d10_ener_implicit",
        beam_model(m) + static_step(m) + sens_step([
            ("ENER_R", ["STRAIN ENERGY,Eall"]),
            ("MASS_R", ["MASS,Eall"])],
            filt=["*FILTER,TYPE=IMPLICIT,DIRECTION WEIGHTING=YES,EDGE PRESERVATION=YES", "2."]),
        "C3D10, strain energy and mass, implicit filter with direction weighting")

    m = box("C3D4", 8, 2, 1)
    add("st_c3d4_disp_defaultfilter",
        beam_model(m) + static_step(m) + sens_step([
            ("DISP_R", ["ALL-DISP,Nend"]),
            ("MASS_R", ["MASS,Ehalf"]),
            ("MISES_R", ["MISESSTRESS,DESIGN,10.,150."])],
            filt=["*FILTER", "2."]),
        "C3D4, displacement, partial mass and stress, *FILTER without TYPE (default implicit warning)")

    m = box("C3D6", 8, 2, 1)
    add("st_c3d6_disp_bwdefault",
        beam_model(m) + static_step(m) + sens_step([
            ("DISP_R", ["ALL-DISP"]),
            ("YDISP_R", ["Y-DISP,Nend"])],
            filt=["*FILTER,TYPE=IMPLICIT,BOUNDARY WEIGHTING=YES", "2."]),
        "C3D6 wedges, displacement responses, implicit filter, boundary weighting without distance")

    m = box("C3D15", 5, 2, 1)
    add("st_c3d15_mises_explicit",
        beam_model(m) + static_step(m) + sens_step([
            ("MISES_R", ["MISESSTRESS,DESIGN,10.,80."]),
            ("ENER_R", ["STRAIN ENERGY,Eall"])],
            filt=["*FILTER,TYPE=EXPLICIT,DIRECTION WEIGHTING=YES", "2.5"]),
        "C3D15 wedges, von Mises KS response and strain energy, explicit filter")

    m = box("C3D8I", 10, 3, 2)
    add("st_c3d8i_ener_mises",
        beam_model(m) + static_step(m) + sens_step([
            ("ENER_R", ["STRAIN ENERGY"]),
            ("MISES_R", ["MISESSTRESS,DESIGN,10.,150."])]),
        "C3D8I incompatible modes, strain energy and von Mises response")

    m = box("C3D8R", 10, 3, 2)
    add("st_c3d8r_mass_disp",
        beam_model(m) + static_step(m) + sens_step([
            ("MASS_R", ["MASS"]),
            ("DISP_R", ["ALL-DISP,Ntop"])],
            filt=["*FILTER,TYPE=EXPLICIT,EDGE PRESERVATION=YES", "2."]),
        "C3D8R reduced integration, mass and displacement, explicit filter with edge preservation")

    m = box("C3D20", 5, 2, 1)
    add("st_c3d20_thermal_grav",
        beam_model(m, extra=["*INITIAL CONDITIONS,TYPE=TEMPERATURE", "Nall,0."])
        + static_step(m, load=end_load(m, 2, -200.),
                      extra=["*DLOAD", "Eall,GRAV,9810.,0.,-1.,0.",
                             "*TEMPERATURE", "Nall,50."])
        + sens_step([
            ("ENER_R", ["STRAIN ENERGY,Eall"]),
            ("DISP_R", ["ALL-DISP,Nend"])]),
        "C3D20 with gravity and thermal load, strain energy and displacement sensitivities")

    m = box("C3D20R", 5, 2, 1)
    add("st_c3d20r_ortho_coord",
        beam_model(m, mat=ORTHO,
                   section=["*ORIENTATION,NAME=OR1", "1.,1.,0.,-1.,1.,0.",
                            "*SOLID SECTION,ELSET=Eall,MATERIAL=EL,ORIENTATION=OR1"])
        + static_step(m) + sens_step([
            ("ENER_R", ["STRAIN ENERGY"]),
            ("MISES_R", ["MISESSTRESS,DESIGN,10.,60."])],
            filt=["*FILTER,TYPE=IMPLICIT", "2."]),
        "C3D20R rotated orthotropic material, coordinate sensitivities")

    # ---- distributed loads, springs ---------------------------------------
    def top_faces(m, face):
        ly = max(p[1] for p in m.nodes.values())
        out = []
        for i, (t, c) in enumerate(m.elems, 1):
            ys = [m.nodes[n][1] for n in c]
            if face == "P4" and t in ("C3D6", "C3D15"):
                # wedge face 4 = nodes 2-3-6-5
                if all(abs(m.nodes[c[q]][1] - ly) < 1e-6 for q in (1, 2, 4, 5)):
                    out.append(i)
            elif sum(abs(y - ly) < 1e-6 for y in ys[:8]) >= 4:
                out.append(i)
        return out

    centrif = "Eall,CENTRIF,1.E6,0.,0.,0.,0.,1.,0."
    m = box("C3D8", 10, 3, 2)
    add("st_c3d8_pressure_centrif",
        beam_model(m) + fmt_set("Etop", top_faces(m, "P5"), "ELSET")
        + static_step(m, load=["*DLOAD", "Etop,P5,0.5", centrif])
        + sens_step([
            ("ENER_R", ["STRAIN ENERGY"]),
            ("DISP_R", ["ALL-DISP,Nend"]),
            ("MISES_R", ["MISESSTRESS,DESIGN,10.,150."])]),
        "C3D8, pressure on the design face plus centrifugal load, coordinate sensitivities")

    m = box("C3D20R", 6, 2, 1)
    add("st_c3d20r_pressure",
        beam_model(m) + fmt_set("Etop", top_faces(m, "P5"), "ELSET")
        + static_step(m, load=["*DLOAD", "Etop,P5,0.5"])
        + sens_step([
            ("ENER_R", ["STRAIN ENERGY"]),
            ("XDISP_R", ["X-DISP,Nend"]),
            ("MISES_R", ["MISESSTRESS,DESIGN,10.,150."])],
            filt=["*FILTER,TYPE=IMPLICIT", "2."]),
        "C3D20R, pressure on the design face, follower-load sensitivity terms")

    m = box("C3D6", 8, 2, 1)
    add("st_c3d6_pressure",
        beam_model(m) + fmt_set("Etop", top_faces(m, "P4"), "ELSET")
        + static_step(m, load=["*DLOAD", "Etop,P4,0.5"])
        + sens_step([
            ("MISES_R", ["MISESSTRESS,DESIGN,10.,150."]),
            ("MASS_R", ["MASS"])]),
        "C3D6 wedges, pressure on face 4, stress and mass sensitivities")

    m = box("C3D15", 5, 2, 1)
    add("st_c3d15_pressure",
        beam_model(m) + fmt_set("Etop", top_faces(m, "P4"), "ELSET")
        + static_step(m, load=["*DLOAD", "Etop,P4,0.5", centrif])
        + sens_step([
            ("ENER_R", ["STRAIN ENERGY"]),
            ("DISP_R", ["ALL-DISP"])]),
        "C3D15 wedges, pressure on face 4 and centrifugal load")

    m = box("C3D8", 10, 3, 2)
    lx = 10.
    tip = m.nset(lambda x, y, z: x > lx - 1e-6 and y > 1.99)
    m.extra = {9001 + i: (10., 3., m.nodes[n][2]) for i, n in enumerate(tip)}
    springs = ["*ELEMENT,TYPE=SPRINGA,ELSET=Espring"] + [
        f"{len(m.elems) + 1 + i},{n},{9001 + i}" for i, n in enumerate(tip)]
    add("st_c3d8_springs",
        beam_model(m, extra=springs + ["*SPRING,ELSET=Espring", "", "500.",
                                       "*BOUNDARY", "9001,1,3", "9002,1,3", "9003,1,3"])
        + static_step(m) + sens_step([
            ("ENER_R", ["STRAIN ENERGY"]),
            ("DISP_R", ["ALL-DISP,Nend"])]),
        "C3D8 beam supported by SPRINGA elements at the tip, coordinate sensitivities")

    m = box("C3D8", 10, 3, 2)
    add("nl_perturbation_static",
        beam_model(m) + static_step(m, nlgeom=True, inc="0.5,1.", load=end_load(m, 1, 300.))
        + ["*STEP,PERTURBATION", "*STATIC"] + end_load(m) + ["*NODE FILE", "U", "*END STEP"]
        + sens_step([
            ("ENER_R", ["STRAIN ENERGY"]),
            ("DISP_R", ["ALL-DISP,Nend"])]),
        "tension NLGEOM preload, linear perturbation static step, then sensitivity")

    m = box("C3D20R", 5, 2, 1)
    add("fr_c3d20r_centrif_prestress",
        beam_model(m) + static_step(m, load=["*DLOAD", centrif])
        + freq_step(3, perturb=True)
        + sens_step([("FREQ_R", ["EIGENFREQUENCY"])],
                    filt=["*FILTER,TYPE=IMPLICIT", "2."]),
        "C3D20R centrifugal prestress, perturbation frequency, eigenfrequency sensitivity")

    m = box("C3D20R", 5, 2, 1)
    add("nl_c3d20r_peeq",
        beam_model(m, mat=PLAST)
        + static_step(m, nlgeom=True, inc="0.25,1.", load=end_load(m, 2, -16.))
        + sens_step([
            ("PEEQ_R", ["EQUIVALENT PLASTIC STRAIN,DESIGN,10.,0.002"]),
            ("MISES_R", ["MISESSTRESS,DESIGN,10.,250."])], nlgeom=True,
            filt=["*FILTER,TYPE=IMPLICIT", "2."]),
        "C3D20R elastoplastic cantilever, plastic strain and stress KS responses")

    # ---- nonlinear geometry ----------------------------------------------------
    m = box("C3D8", 10, 3, 2)
    add("nl_c3d8_static",
        beam_model(m) + static_step(m, nlgeom=True, inc="0.25,1.", load=end_load(m, 2, -1000.))
        + sens_step([
            ("ENER_R", ["STRAIN ENERGY"]),
            ("DISP_R", ["ALL-DISP,Nend"]),
            ("MISES_R", ["MISESSTRESS,DESIGN,10.,15000."])], nlgeom=True),
        "C3D8 geometrically nonlinear static then NLGEOM sensitivity")

    m = box("C3D10", 6, 2, 1)
    add("nl_c3d10_static",
        beam_model(m) + static_step(m, nlgeom=True, inc="0.5,1.", load=end_load(m, 2, -1000.))
        + sens_step([
            ("MASS_R", ["MASS"]),
            ("DISP_R", ["Y-DISP,Nend"])], nlgeom=True,
            filt=["*FILTER,TYPE=EXPLICIT", "2."]),
        "C3D10 geometrically nonlinear static then NLGEOM sensitivity with explicit filter")

    m = box("C3D8", 10, 3, 2)
    add("nl_c3d8_peeq",
        beam_model(m, mat=PLAST)
        + static_step(m, nlgeom=True, inc="0.2,1.", load=end_load(m, 2, -16.))
        + sens_step([
            ("PEEQ_R", ["EQUIVALENT PLASTIC STRAIN,Nall,10.,0.002"])], nlgeom=True),
        "C3D8 elastoplastic cantilever, equivalent plastic strain KS response")

    # ---- frequency, coordinates ----------------------------------------------------
    m = box("C3D20R", 6, 2, 1)
    add("fr_c3d20r_eig_implicit",
        beam_model(m) + freq_step(4) + sens_step(
            [("FREQ_R", ["EIGENFREQUENCY"])],
            filt=["*FILTER,TYPE=IMPLICIT,EDGE PRESERVATION=YES", "2."]),
        "C3D20R eigenfrequency sensitivity, implicit filter")

    m = box("C3D10", 6, 2, 1)
    add("fr_c3d10_eig_explicit",
        beam_model(m) + freq_step(3) + sens_step(
            [("FREQ_R", ["EIGENFREQUENCY"])],
            filt=["*FILTER,TYPE=EXPLICIT,BOUNDARY WEIGHTING=YES", "2.,1."]),
        "C3D10 eigenfrequency sensitivity, explicit filter with boundary weighting")

    m = box("C3D8", 10, 3, 2)
    add("fr_c3d8_prestress",
        beam_model(m) + static_step(m, nlgeom=True, load=end_load(m, 1, -300.))
        + freq_step(4, perturb=True)
        + sens_step([("FREQ_R", ["EIGENFREQUENCY"])], nlgeom=True),
        "C3D8 compressive NLGEOM prestress, perturbation frequency, NLGEOM eigenfrequency sensitivity")

    m = box("C3D15", 5, 2, 1)
    add("fr_c3d15_modalstress",
        beam_model(m) + freq_step(3) + sens_step(
            [("MSTR_R", ["MODALSTRESS,Nall,10.,5.e7"])],
            filt=["*FILTER,TYPE=EXPLICIT", "2."]),
        "C3D15 modal von Mises stress KS response after a frequency step")

    m = box("C3D6", 8, 2, 1)
    add("fr_c3d6_eig",
        beam_model(m) + freq_step(5) + sens_step([("FREQ_R", ["EIGENFREQUENCY"])]),
        "C3D6 eigenfrequency sensitivity without filter")

    # ---- cyclic symmetry, frequency ------------------------------------------------
    def cyc_model(m, dvtype="COORDINATE", mat=STEEL, section=None):
        eps = 1e-6
        rin = min(math.hypot(*p[:2]) for p in m.nodes.values())
        L = ["*HEADING", f"sensitivity feature deck, {m.etype} 30 degree disk sector"]
        L += m.write_nodes() + m.write_elems()
        L += fmt_set("Nleft", m.nset(lambda x, y, z: abs(y) < eps))
        L += fmt_set("Nright", m.nset(lambda x, y, z: abs(y - x * math.tan(math.radians(30))) < 1e-4 and y > eps))
        L += fmt_set("Nhub", m.nset(lambda x, y, z: math.hypot(x, y) < rin + eps
                                    and not (abs(y - x * math.tan(math.radians(30))) < 1e-4 and y > eps)))
        L += fmt_set("DESIGN", m.nset(lambda x, y, z: z > max(q[2] for q in m.nodes.values()) - eps
                                      and math.hypot(x, y) > rin + eps))
        L += ["*SURFACE,NAME=Sleft,TYPE=NODE", "Nleft", "*SURFACE,NAME=Sright,TYPE=NODE", "Nright",
              "*TIE,NAME=T1,CYCLIC SYMMETRY,POSITION TOLERANCE=0.01", "Sright,Sleft",
              "*CYCLIC SYMMETRY MODEL,N=12,NGRAPH=1", "0.,0.,0.,0.,0.,1.",
              "*BOUNDARY", "Nhub,1,3"]
        L += list(mat) + (section or ["*SOLID SECTION,ELSET=Eall,MATERIAL=EL"])
        if dvtype == "COORDINATE":
            L += ["*DESIGN VARIABLES,TYPE=COORDINATE", "DESIGN"]
        else:
            L += ["*DESIGN VARIABLES,TYPE=ORIENTATION"]
        return L

    m = sector("C3D8", 4, 4, 2)
    add("cyc_c3d8_eig_coord",
        cyc_model(m) + freq_step(3, extra=["*SELECT CYCLIC SYMMETRY MODES,NMIN=0,NMAX=2"])
        + sens_step([("FREQ_R", ["EIGENFREQUENCY"])],
                    filt=["*FILTER,TYPE=IMPLICIT", "3."]),
        "C3D8 cyclic disk sector, nodal diameters 0-2, eigenfrequency coordinate sensitivity")

    m = sector("C3D20R", 3, 3, 1)
    add("cyc_c3d20r_eig_explicit",
        cyc_model(m) + freq_step(2, extra=["*SELECT CYCLIC SYMMETRY MODES,NMIN=1,NMAX=1"])
        + sens_step([("FREQ_R", ["EIGENFREQUENCY"])],
                    filt=["*FILTER,TYPE=EXPLICIT,EDGE PRESERVATION=YES", "3."]),
        "C3D20R cyclic disk sector, nodal diameter 1, eigenfrequency coordinate sensitivity")

    m = sector("C3D10", 3, 3, 1)
    add("cyc_c3d10_eig_coord",
        cyc_model(m) + freq_step(2, extra=["*SELECT CYCLIC SYMMETRY MODES,NMIN=2,NMAX=3"])
        + sens_step([("FREQ_R", ["EIGENFREQUENCY"])]),
        "C3D10 cyclic disk sector, nodal diameters 2-3, eigenfrequency coordinate sensitivity")

    m = sector("C3D15", 3, 3, 1)
    add("cyc_c3d15_eig_coord",
        cyc_model(m) + freq_step(2, extra=["*SELECT CYCLIC SYMMETRY MODES,NMIN=1,NMAX=1"])
        + sens_step([("FREQ_R", ["EIGENFREQUENCY"])],
                    filt=["*FILTER,TYPE=EXPLICIT", "3."]),
        "C3D15 cyclic disk sector, nodal diameter 1, eigenfrequency coordinate sensitivity")

    m = sector("C3D8", 4, 4, 2)
    add("cyc_c3d8_eig_orien",
        cyc_model(m, dvtype="ORIENTATION", mat=ORTHO,
                  section=["*ORIENTATION,NAME=OR1,SYSTEM=CYLINDRICAL", "0.,0.,0.,0.,0.,1.",
                           "*SOLID SECTION,ELSET=Eall,MATERIAL=EL,ORIENTATION=OR1"])
        + freq_step(2, extra=["*SELECT CYCLIC SYMMETRY MODES,NMIN=2,NMAX=2"])
        + sens_step([(None, ["EIGENFREQUENCY"])]),
        "C3D8 orthotropic cyclic sector, eigenfrequency orientation sensitivity")

    # ---- orientation design variables -------------------------------------------
    def two_orient(m):
        half = len(m.elems) // 2
        return ["*ELSET,ELSET=E1,GENERATE", f"1,{half}", "*ELSET,ELSET=E2,GENERATE",
                f"{half + 1},{len(m.elems)}",
                "*ORIENTATION,NAME=OR1", "1.,0.,0.,0.,1.,0.",
                "*ORIENTATION,NAME=OR2", "0.8660254,0.5,0.,-0.5,0.8660254,0.",
                "*SOLID SECTION,ELSET=E1,MATERIAL=EL,ORIENTATION=OR1",
                "*SOLID SECTION,ELSET=E2,MATERIAL=EL,ORIENTATION=OR2"]

    m = box("C3D20R", 5, 2, 1)
    add("or_c3d20r_static_all",
        beam_model(m, mat=ORTHO, section=two_orient(m), dvtype="ORIENTATION")
        + static_step(m) + sens_step([(None, ["ALL-DISP", "MISESSTRESS"])]),
        "C3D20R two orientations, orientation sensitivity of displacements and von Mises stress")

    m = box("C3D10", 6, 2, 1)
    add("or_c3d10_freq",
        beam_model(m, mat=ORTHO, section=two_orient(m), dvtype="ORIENTATION")
        + freq_step(3) + sens_step([(None, ["EIGENFREQUENCY"])]),
        "C3D10 two orientations, eigenfrequency/eigenmode orientation sensitivity")

    m = box("C3D8", 8, 2, 2)
    add("or_c3d8_nlgeom",
        beam_model(m, mat=ORTHO, section=two_orient(m), dvtype="ORIENTATION")
        + static_step(m, nlgeom=True, inc="0.5,1.", load=end_load(m, 2, -1000.))
        + sens_step([(None, ["ALL-DISP", "MISESSTRESS"])], nlgeom=True),
        "C3D8 two orientations after NLGEOM static, NLGEOM orientation sensitivity")

    m = box("C3D20", 4, 2, 1)
    add("or_c3d20_green",
        beam_model(m, mat=ORTHO, section=two_orient(m), dvtype="ORIENTATION")
        + ["*STEP", "*GREEN,STORAGE=YES", "*CLOAD",
           f"{m.nset(lambda x, y, z: x > 9.99 and y > 1.99)[0]},2,1.",
           f"{m.nset(lambda x, y, z: x > 9.99 and y > 1.99)[0]},3,1."]
        + ["*NODE FILE", "U", "*END STEP"]
        + sens_step([(None, ["GREEN"])]),
        "C3D20 two orientations, *GREEN step with two unit loads, Green function orientation sensitivity")

    # ---- 2D element families (expanded) --------------------------------------
    def plate_model(m, section, dv=True, fixdofs="1,2"):
        eps = 1e-6
        lx = max(p[0] for p in m.nodes.values())
        ly = max(p[1] for p in m.nodes.values())
        L = ["*HEADING", f"sensitivity feature deck, {m.etype} plate"]
        L += m.write_nodes() + m.write_elems()
        L += fmt_set("Nfix", m.nset(lambda x, y, z: x < eps))
        L += fmt_set("Nend", m.nset(lambda x, y, z: x > lx - eps))
        L += fmt_set("DESIGN", m.nset(lambda x, y, z: y > ly - eps and x > eps))
        L += ["*BOUNDARY", f"Nfix,{fixdofs}"] + STEEL + section
        if dv:
            L += ["*DESIGN VARIABLES,TYPE=COORDINATE", "DESIGN"]
        return L

    m = plate("CPS8", 8, 2)
    add("pl_cps8_static",
        plate_model(m, ["*SOLID SECTION,ELSET=Eall,MATERIAL=EL", "0.5"])
        + static_step(m) + sens_step([
            ("ENER_R", ["STRAIN ENERGY"]),
            ("MASS_R", ["MASS"]),
            ("DISP_R", ["ALL-DISP,Nend"])],
            filt=["*FILTER,TYPE=EXPLICIT", "2."]),
        "CPS8 plane stress plate (expanded), coordinate sensitivities, explicit filter")

    m = plate("CPE4", 10, 3)
    add("pl_cpe4_mises",
        plate_model(m, ["*SOLID SECTION,ELSET=Eall,MATERIAL=EL", "1."])
        + static_step(m) + sens_step([
            ("MISES_R", ["MISESSTRESS,DESIGN,10.,150."])],
            filt=["*FILTER,TYPE=IMPLICIT", "2."]),
        "CPE4 plane strain plate (expanded), von Mises KS sensitivity, implicit filter")

    m = plate("CPS6", 6, 2)
    add("pl_cps6_freq",
        plate_model(m, ["*SOLID SECTION,ELSET=Eall,MATERIAL=EL", "0.5"])
        + freq_step(3) + sens_step([("FREQ_R", ["EIGENFREQUENCY"])]),
        "CPS6 plane stress triangles (expanded), eigenfrequency coordinate sensitivity")

    m = plate("S8R", 8, 2)
    add("pl_s8r_static",
        plate_model(m, ["*SHELL SECTION,ELSET=Eall,MATERIAL=EL", "0.2"], fixdofs="1,6")
        + static_step(m, load=end_load(m, 3, -10.)) + sens_step([
            ("ENER_R", ["STRAIN ENERGY"]),
            ("DISP_R", ["Z-DISP,Nend"])]),
        "S8R shell plate (expanded), bending load, strain energy and z-displacement sensitivity")

    m = plate("S8R", 8, 2)
    add("pl_s8r_composite",
        plate_model(m, ["*SHELL SECTION,ELSET=Eall,COMPOSITE", "0.1,,EL", "0.1,,EL"], fixdofs="1,6")
        + static_step(m, load=end_load(m, 3, -10.)) + sens_step([
            ("ENER_R", ["STRAIN ENERGY"]),
            ("DISP_R", ["ALL-DISP,Nend"])]),
        "S8R composite shell (two layers), coordinate sensitivities")

    # ---- WRITE then READ of raw sensitivities -----------------------------------
    m = box("C3D8", 10, 3, 2)
    base = beam_model(m) + static_step(m)
    resp = [("ENER_R", ["STRAIN ENERGY"]), ("DISP_R", ["ALL-DISP,Nend"])]
    w = add("rw_write", base + sens_step(resp, param=",WRITE",
                                         filt=["*FILTER,TYPE=EXPLICIT", "2."]),
            "raw sensitivities written to the .sen file (WRITE)")
    CASES.pop()
    r = PFX + "rw_read"
    (DECKS / f"{r}.inp").write_text("\n".join(
        ["**", f"** {r}: raw sensitivities read back from the .sen file (READ), other filter", "**"]
        + base + sens_step(resp, param=",READ",
                           filt=["*FILTER,TYPE=IMPLICIT,DIRECTION WEIGHTING=YES", "3."])) + "\n")
    CASES.append({"id": r, "family": "sensitivity",
                  "inputs": [f"decks/{w}.inp", f"decks/{r}.inp"],
                  "steps": [{"job": w}, {"copy": [f"{w}.sen0", f"{r}.sen0"]},
                            {"copy": [f"{w}.sen1", f"{r}.sen1"]}, {"job": r}]})
    CASES.append({"id": w, "family": "sensitivity", "inputs": [f"decks/{w}.inp"]})

    # ---- feasible direction ------------------------------------------------------
    m = box("C3D8", 10, 3, 2)
    sens3 = sens_step([
        ("ENER_R", ["STRAIN ENERGY"]),
        ("MASS_R", ["MASS"]),
        ("DISP_R", ["ALL-DISP,Nend"])],
        filt=["*FILTER,TYPE=IMPLICIT", "2."])
    add("fd_gd_constraints",
        beam_model(m) + static_step(m) + sens3
        + fd_step("ENER_R", cons=["MASS_R,LE,1.05,", "DISP_R,LE,1.1"], size="0.05"),
        "gradient descent (default) feasible direction, mass and displacement LE constraints")

    add("fd_gp_max_ge",
        beam_model(m) + static_step(m) + sens3
        + fd_step("DISP_R", cons=["MASS_R,GE,1.,"],
                  method="GRADIENT PROJECTION", target="MAX", size="0.2"),
        "gradient projection, TARGET=MAX, GE mass constraint active")

    # current mesh = initial mesh with the top face moved by +-0.04 (an optimization
    # iteration); *INITIAL MESH gives the original coordinates for MAXGROWTH/MAXSHRINKAGE
    m0 = box("C3D8", 10, 3, 2)
    mg = box("C3D8", 10, 3, 2, mapping=lambda x, y, z: (
        x, y + (y / 2.) ** 2 * 0.04 * math.sin(2 * math.pi * x / 10.), z))
    mg.ref = m0.nodes
    mg.extra = {9000 + i: (i * 1.0, 2.4, 0.5) for i in range(11)}
    inimesh = ["*INITIAL MESH"] + [f"{n},{m0.nodes[n][0]:.6g},{m0.nodes[n][1]:.6g},{m0.nodes[n][2]:.6g}"
                                   for n in m0.used_nodes()]
    add("fd_geo_growth_shrink",
        beam_model(mg, extra=["*NSET,NSET=Nenv,GENERATE", "9000,9010"]) + static_step(mg) + sens3[:2] + sens3[2:]
        + fd_step("ENER_R", cons=["MASS_R,LE,1.,"],
                  geo=["MAXGROWTH,DESIGN,0.03", "MAXSHRINKAGE,DESIGN,0.03",
                       "PACKAGING,DESIGN,Nenv"],
                  method="GRADIENT PROJECTION", pre=inimesh),
        "modified mesh vs *INITIAL MESH: MAXGROWTH, MAXSHRINKAGE and PACKAGING, gradient projection")

    mb = box("C3D8", 10, 3, 2)
    # packaging envelope: free nodes 0.4 above the top face
    mb.extra = {9000 + i: (i * 1.0, 2.4, 0.5) for i in range(11)}
    add("fd_geo_member_packaging",
        beam_model(mb, design="DESIGNTB", extra=["*NSET,NSET=DESIGNTB", "DESIGN,DESIGNB",
                                                  "*NSET,NSET=Nenv,GENERATE", "9000,9010"])
        + static_step(mb) + sens_step([
            ("ENER_R", ["STRAIN ENERGY"]),
            ("MASS_R", ["MASS"])],
            filt=["*FILTER,TYPE=IMPLICIT", "2."])
        + fd_step("MASS_R", cons=["ENER_R,LE,1.2,"],
                  geo=["MAXMEMBERSIZE,DESIGN,DESIGNB,2.2", "MINMEMBERSIZE,DESIGN,DESIGNB,1.8"]),
        "geometric constraints MAXMEMBERSIZE and MINMEMBERSIZE, gradient descent barrier")

    m = box("C3D10", 6, 2, 1)
    add("fd_explicit_transition",
        beam_model(m) + static_step(m) + sens_step([
            ("MISES_R", ["MISESSTRESS,DESIGN,10.,150."]),
            ("MASS_R", ["MASS"])],
            filt=["*FILTER,TYPE=EXPLICIT,BOUNDARY WEIGHTING=YES,EDGE PRESERVATION=YES", "2.,1."])
        + fd_step("MISES_R", cons=["MASS_R,LE,1.02,"], method="GRADIENT DESCENT", size="0.02"),
        "C3D10 explicit filter with boundary weighting, stress objective, gradient descent")

    m = box("C3D20R", 6, 2, 1)
    add("fd_freq_objective",
        beam_model(m) + freq_step(2) + sens_step(
            [("FREQ_R", ["EIGENFREQUENCY"])], filt=["*FILTER,TYPE=IMPLICIT", "2."])
        + fd_step("FREQ_R", target="MAX",
                  method="GRADIENT PROJECTION"),
        "eigenfrequency objective (maximize), gradient projection without constraints")

    # ---- robust design / random fields --------------------------------------
    def robust(m, acc, corr, tol, param=",TYPE=NORMAL"):
        return ["*STEP", "*ROBUST DESIGN,RANDOM FIELD ONLY", acc, "*CORRELATION LENGTH", corr,
                "*GEOMETRIC TOLERANCES" + param] + tol + ["*END STEP"]

    m = box("C3D20", 6, 2, 1)
    add("rd_c3d20_constrained",
        beam_model(m, dvtype=None) + robust(m, "0.95", "3.", ["DESIGN,0.,0.1"],
                                             ",TYPE=NORMAL,CONSTRAINED"),
        "C3D20 random fields, constrained tolerances on the top face")

    m = box("C3D8", 10, 3, 2)
    add("rd_c3d8_free",
        beam_model(m, dvtype=None) + robust(m, "0.9", "5.", ["DESIGN,0.05,0.2", "DESIGNB,0.,0.1"]),
        "C3D8 random fields on top and bottom faces, mean offset, long correlation length")

    m = box("C3D10", 6, 2, 1)
    add("rd_c3d10_short_corr",
        beam_model(m, dvtype=None) + robust(m, "0.9", "2.", ["DESIGN,0.,0.05"]),
        "C3D10 random fields with a short correlation length (many vectors)")

    m = plate("CPS8", 8, 2)
    add("rd_cps8",
        plate_model(m, ["*SOLID SECTION,ELSET=Eall,MATERIAL=EL", "0.5"])
        + robust(m, "0.95", "3.", ["DESIGN,0.,0.1"], ",TYPE=NORMAL,CONSTRAINED"),
        "CPS8 plate (expanded) random fields, constrained")

    # ---- input errors ----------------------------------------------------------------
    m = box("C3D8", 4, 1, 1)
    bm = beam_model(m) + static_step(m)
    add("err_read_write",
        bm + sens_step([("ENER_R", ["STRAIN ENERGY"])], param=",READ,WRITE"),
        "error: READ and WRITE are mutually exclusive")
    add("err_objective_in_sens",
        bm + ["*STEP", "*SENSITIVITY", "*DESIGN RESPONSE,NAME=ENER_R", "STRAIN ENERGY",
              "*OBJECTIVE", "ENER_R", "*END STEP"],
        "error: *OBJECTIVE outside a *FEASIBLE DIRECTION step")
    add("err_filter_in_static",
        beam_model(m) + ["*STEP", "*STATIC"] + end_load(m) + ["*FILTER", "2.", "*END STEP"],
        "error: *FILTER outside a *SENSITIVITY step")
    add("err_geo_type",
        bm + sens_step([("ENER_R", ["STRAIN ENERGY"])])
        + fd_step("ENER_R", geo=["MAXWIDTH,DESIGN,0.1"]),
        "error: unknown *GEOMETRIC CONSTRAINT type")
    add("err_dv_notype",
        beam_model(m, dvtype=None) + ["*DESIGN VARIABLES", "DESIGN"] + static_step(m),
        "error: *DESIGN VARIABLES without TYPE")
    add("err_eig_nofreq",
        bm + sens_step([("FREQ_R", ["EIGENFREQUENCY"])]),
        "error: EIGENFREQUENCY response without a preceding *FREQUENCY step")
    add("err_constraint_unknown",
        bm + sens_step([("ENER_R", ["STRAIN ENERGY"])])
        + fd_step("ENER_R", cons=["NOSUCH_R,LE,1.,"]),
        "error: *CONSTRAINT names an undefined design response")
    add("err_robust_reliability",
        beam_model(m, dvtype=None) + robust(m, "1.5", "3.", ["DESIGN,0.,0.1"]),
        "error: *ROBUST DESIGN accuracy outside (0,1)")

    with open(HERE / "cases.jsonl", "w") as f:
        for c in CASES:
            f.write(json.dumps(c) + "\n")
    print(len(CASES), "cases")


if __name__ == "__main__":
    build()
