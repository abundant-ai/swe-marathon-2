#!/usr/bin/env python3
"""Generate the small CFD decks of the `cfd` feature group and append their cases.

    python3 gen.py            # writes decks/*.inp and cases_gen.jsonl next to this file

Meshes are structured boxes (one element layer in z unless nz>1) split into
F3D8 hexahedra, F3D6 wedges (two per hex) or F3D4 tetrahedra (Kuhn split,
six per hex, conforming).  Everything is deterministic.
"""
import itertools, json
from pathlib import Path

HERE = Path(__file__).resolve().parent
DECKS = HERE / "decks"

# ccx face numbering (node positions, 1-based) per element type
FACES = {
    "8": [(1, 2, 3, 4), (5, 6, 7, 8), (1, 2, 6, 5), (2, 3, 7, 6), (3, 4, 8, 7), (4, 1, 5, 8)],
    "6": [(1, 2, 3), (4, 5, 6), (1, 2, 5, 4), (2, 3, 6, 5), (3, 1, 4, 6)],
    "4": [(1, 2, 3), (1, 2, 4), (2, 3, 4), (1, 3, 4)],
}


class Mesh:
    def __init__(self, etype="F3D8", nx=12, ny=6, nz=1, L=3.0, H=1.0, T=0.2, warp=None):
        self.etype = etype
        self.nx, self.ny, self.nz = nx, ny, nz
        self.L, self.H, self.T = L, H, T
        self.nodes = {}
        nid = lambda i, j, k: 1 + i + (nx + 1) * j + (nx + 1) * (ny + 1) * k
        self.nid = nid
        for k in range(nz + 1):
            for j in range(ny + 1):
                for i in range(nx + 1):
                    x, y, z = L * i / nx, H * j / ny, T * k / nz
                    if warp:
                        x, y, z = warp(x, y, z)
                    self.nodes[nid(i, j, k)] = (x, y, z)
        self.elems = []  # list of (type, node tuple)
        for k in range(nz):
            for j in range(ny):
                for i in range(nx):
                    c = {(a, b, d): nid(i + a, j + b, k + d) for a in (0, 1) for b in (0, 1) for d in (0, 1)}
                    et = etype
                    if etype == "MIXED":  # wedges in the upstream half, hexes downstream
                        et = "F3D6" if i < nx // 2 else "F3D8"
                    if et in ("F3D8", "C3D8", "F3D8R"):
                        self.elems.append((et, (c[0, 0, 0], c[1, 0, 0], c[1, 1, 0], c[0, 1, 0],
                                                c[0, 0, 1], c[1, 0, 1], c[1, 1, 1], c[0, 1, 1])))
                    elif et == "F3D6":
                        for tri in (((0, 0), (1, 0), (1, 1)), ((0, 0), (1, 1), (0, 1))):
                            self.elems.append((et, tuple(c[a, b, 0] for a, b in tri) + tuple(c[a, b, 1] for a, b in tri)))
                    elif et == "F3D4":
                        for perm in itertools.permutations(range(3)):
                            p = [0, 0, 0]
                            verts = [tuple(p)]
                            for ax in perm:
                                p[ax] = 1
                                verts.append(tuple(p))
                            t = [c[v] for v in verts]
                            if self._vol(t) < 0:
                                t[1], t[2] = t[2], t[1]
                            self.elems.append((et, tuple(t)))
                    else:
                        raise ValueError(etype)

    def _vol(self, t):
        a, b, c, d = (self.nodes[n] for n in t)
        u = [b[i] - a[i] for i in range(3)]
        v = [c[i] - a[i] for i in range(3)]
        w = [d[i] - a[i] for i in range(3)]
        return (u[0] * (v[1] * w[2] - v[2] * w[1]) - u[1] * (v[0] * w[2] - v[2] * w[0])
                + u[2] * (v[0] * w[1] - v[1] * w[0]))

    def nset(self, pred):
        return [n for n, (x, y, z) in sorted(self.nodes.items()) if pred(x, y, z)]

    def faces(self, pred):
        """element faces whose nodes all satisfy pred: [(elem, 'S<k>')]"""
        out = []
        for e, (et, con) in enumerate(self.elems, 1):
            for f, loc in enumerate(FACES[str(len(con))], 1):
                if all(pred(*self.nodes[con[p - 1]]) for p in loc):
                    out.append((e, f"S{f}"))
        return out

    def text(self, eset="Eall"):
        s = ["*NODE, NSET=Nall"]
        s += [f"{n},{x:.8g},{y:.8g},{z:.8g}" for n, (x, y, z) in sorted(self.nodes.items())]
        last = None
        for e, (et, con) in enumerate(self.elems, 1):
            if et != last:
                s.append(f"*ELEMENT, TYPE={et}, ELSET={eset}")
                last = et
            s.append(f"{e}," + ",".join(map(str, con)))
        return "\n".join(s)


def nset_text(name, nodes):
    s = [f"*NSET,NSET={name}"]
    for i in range(0, len(nodes), 12):
        s.append(",".join(map(str, nodes[i:i + 12])) + ",")
    return "\n".join(s)


def surf_text(name, faces):
    return "\n".join([f"*SURFACE,NAME={name},TYPE=ELEMENT"] + [f"{e},{f}" for e, f in faces])


def dflux_text(faces, val=0.0):
    return "\n".join(["*DFLUX"] + [f"{e},{f},{val}" for e, f in faces])


eps = 1e-9


def channel_sets(m, turb=False):
    """Nin (x=0), Nout (x=L), Nwall (y=0,H), Nbot (y=0), Ntop (y=H), surfaces Sbot/Stop/Sout"""
    L, H = m.L, m.H
    s = [nset_text("Nin", m.nset(lambda x, y, z: abs(x) < eps)),
         nset_text("Nout", m.nset(lambda x, y, z: abs(x - L) < eps)),
         nset_text("Nwall", m.nset(lambda x, y, z: abs(y) < eps or abs(y - H) < eps)),
         nset_text("Nbot", m.nset(lambda x, y, z: abs(y) < eps)),
         nset_text("Ntop", m.nset(lambda x, y, z: abs(y - H) < eps)),
         nset_text("Nmid", m.nset(lambda x, y, z: abs(x - L / 2) < 0.5 * L / m.nx and abs(z) < eps)),
         surf_text("Sbot", m.faces(lambda x, y, z: abs(y) < eps)),
         surf_text("Stop", m.faces(lambda x, y, z: abs(y - H) < eps)),
         surf_text("Sout", m.faces(lambda x, y, z: abs(x - L) < eps)),
         ]
    if turb:
        s.append(nset_text("SOLIDSURFACE", m.nset(lambda x, y, z: abs(y) < eps or abs(y - H) < eps)))
        s.append(nset_text("FREESTREAMSURFACE", m.nset(lambda x, y, z: abs(x) < eps and eps < y < H - eps)))
    return "\n".join(s)


WATER = """*MATERIAL,NAME=WATER
*DENSITY
1.
*FLUID CONSTANTS
1.,{mu}
*CONDUCTIVITY
{k}
*SOLID SECTION,ELSET=Eall,MATERIAL=WATER"""

AIR = """*MATERIAL,NAME=AIR
*FLUID CONSTANTS
1.,{mu},1.
*CONDUCTIVITY
{k}
*SPECIFIC GAS CONSTANT
0.285714286
*SOLID SECTION,ELSET=Eall,MATERIAL=AIR
*PHYSICAL CONSTANTS,ABSOLUTE ZERO=0."""


def ics(u=0.0, p=1.0, t=None):
    s = ["*INITIAL CONDITIONS,TYPE=FLUID VELOCITY", f"Nall,1,{u}", "Nall,2,0.", "Nall,3,0.",
         "*INITIAL CONDITIONS,TYPE=PRESSURE", f"Nall,{p}"]
    if t is not None:
        s += ["*INITIAL CONDITIONS,TYPE=TEMPERATURE", f"Nall,{t}"]
    return "\n".join(s)


CASES = []


def write(name, text, inputs=None, comment=""):
    DECKS.mkdir(exist_ok=True)
    (DECKS / f"{name}.inp").write_text(text.strip() + "\n")
    cid = f"f_cfd_{name}"
    CASES.append({"id": cid, "family": "cfd", "inputs": [f"decks/{name}.inp"],
                  "steps": [{"job": name}], "comment": comment})


def head(title):
    return "**\n** " + "\n** ".join(title.strip().split("\n")) + "\n**"


# ---------------------------------------------------------------- incompressible
INC_OUT = """*NODE FILE,FREQUENCYF={fr}
VF,PSF,TSF,PTF,TTF,DTF
*EL FILE,FREQUENCYF={fr}
SF,SVF,HFLF
*NODE PRINT,NSET=Nmid,FREQUENCYF={fr}
VF,PSF,TSF,PTF,TTF
*EL PRINT,ELSET=Eall,FREQUENCYF={fr}
SVF,HFLF
*SECTION PRINT,SURFACE=Sbot,NAME=SP1,FREQUENCYF={fr}
DRAG,FLUX
*SECTION PRINT,SURFACE=Stop,NAME=SP2,FREQUENCYF={fr}
DRAG,FLUX"""


INC_OUT_NOEL = """*NODE FILE,FREQUENCYF={fr}
VF,PSF,TSF,PTF,TTF,DTF
*NODE PRINT,NSET=Nmid,FREQUENCYF={fr}
VF,PSF,TSF,PTF,TTF
*SECTION PRINT,SURFACE=Sbot,NAME=SP1,FREQUENCYF={fr}
DRAG,FLUX"""


def inc_channel(et, name, nx, ny, incf, title, out=INC_OUT, mu=0.05, k=0.05, cfd="*CFD,STEADY STATE",
                extra_model="", extra_step="", mat=None, bc=None, t0=0.0):
    m = Mesh(et, nx=nx, ny=ny)
    bc = bc or ["Nall,3,3,0.", "Nin,1,1,1.", "Nin,2,2,0.", "Nin,11,11,0.", "Nout,8,8,1.",
                "Nwall,1,2,0.", "Nbot,11,11,1.", "Ntop,11,11,0."]
    d = [head(title), m.text(), channel_sets(m), mat or WATER.format(mu=mu, k=k), ics(0.0, 1.0, t0),
         extra_model, f"*STEP,INCF={incf}", cfd, "*BOUNDARY", *bc, extra_step,
         out.format(fr=incf), "*END STEP"]
    write(name, "\n".join(x for x in d if x), comment=title.split("\n")[0])
    return m


inc_channel("F3D8", "inc_hex_outputs", 12, 6, 400,
            "Laminar incompressible thermal channel flow (F3D8)\n"
            "all incompressible node/element/print/section outputs")
inc_channel("F3D6", "inc_wedge_outputs", 10, 5, 400,
            "Laminar incompressible thermal channel flow (F3D6 wedges)\n"
            "node/print/section outputs (element outputs crash the gold on pure F3D6 meshes)",
            out=INC_OUT_NOEL)
inc_channel("F3D4", "inc_tet_outputs", 8, 4, 300,
            "Laminar incompressible thermal channel flow (F3D4 tetrahedra)\n"
            "all incompressible node/element/print/section outputs")
inc_channel("MIXED", "inc_mixed_outputs", 12, 6, 400,
            "Laminar incompressible thermal channel flow, mixed F3D6/F3D8 mesh\n"
            "all incompressible node/element/print/section outputs")

# temperature dependent viscosity, conductivity and specific heat
inc_channel("F3D8", "inc_tdep_material", 12, 6, 600,
            "Incompressible heated channel with temperature dependent\n"
            "viscosity, specific heat and conductivity (table interpolation)",
            mat="""*MATERIAL,NAME=WATER
*DENSITY
1.
*FLUID CONSTANTS
1.,0.08,300.
1.2,0.04,305.
1.5,0.02,310.
*CONDUCTIVITY
0.03,300.
0.06,310.
*SOLID SECTION,ELSET=Eall,MATERIAL=WATER
*PHYSICAL CONSTANTS,ABSOLUTE ZERO=0.""", t0=300.,
            bc=["Nall,3,3,0.", "Nin,1,1,1.", "Nin,2,2,0.", "Nin,11,11,300.", "Nout,8,8,1.",
                "Nwall,1,2,0.", "Nbot,11,11,310.", "Ntop,11,11,300."])

# transient with amplitude on the inlet velocity, two steps, TIME RESET
m = Mesh("F3D8", nx=10, ny=5)
write("inc_transient_amp", "\n".join([
    head("Transient incompressible channel start-up: inlet velocity ramped\n"
         "by an amplitude; second step continues with TIME RESET"),
    m.text(), channel_sets(m), WATER.format(mu=0.05, k=0.05), ics(0.0, 1.0, 0.0),
    "*AMPLITUDE,NAME=RAMP", "0.,0.,0.5,1.,2.,1.",
    "*STEP,INCF=2000", "*CFD", "0.5,0.5",
    "*BOUNDARY,AMPLITUDE=RAMP", "Nin,1,1,1.",
    "*BOUNDARY", "Nall,3,3,0.", "Nin,2,2,0.", "Nin,11,11,0.", "Nout,8,8,1.",
    "Nwall,1,2,0.", "Nbot,11,11,1.", "Ntop,11,11,0.",
    "*NODE FILE,FREQUENCYF=50", "VF,PSF,TSF",
    "*NODE PRINT,NSET=Nmid,FREQUENCYF=50", "VF,PSF",
    "*END STEP",
    "*STEP,INCF=2000", "*CFD,TIME RESET", "0.3,0.3",
    "*NODE PRINT,NSET=Nmid,FREQUENCYF=100", "VF,PSF,TSF",
    "*END STEP"]), comment="transient CFD with amplitude, TIME RESET")

# transient: TOTAL TIME AT START + amplitude in total time
m = Mesh("F3D8", nx=10, ny=5)
write("inc_transient_totaltime", "\n".join([
    head("Transient incompressible channel: TOTAL TIME AT START with an amplitude\n"
         "defined in total time (TIME=TOTAL TIME) on the inlet velocity and a\n"
         "step-time amplitude on the wall temperature"),
    m.text(), channel_sets(m), WATER.format(mu=0.05, k=0.05), ics(0.0, 1.0, 0.0),
    "*AMPLITUDE,NAME=TOT,TIME=TOTAL TIME", "1.,0.,1.2,0.5,1.4,1.",
    "*AMPLITUDE,NAME=WT", "0.,0.,0.3,1.",
    "*STEP,INCF=3000", "*CFD,TOTAL TIME AT START=1.", "0.6,0.6",
    "*BOUNDARY,AMPLITUDE=TOT", "Nin,1,1,1.",
    "*BOUNDARY,AMPLITUDE=WT", "Nbot,11,11,1.",
    "*BOUNDARY", "Nall,3,3,0.", "Nin,2,2,0.", "Nin,11,11,0.", "Nout,8,8,1.",
    "Nwall,1,2,0.", "Ntop,11,11,0.",
    "*NODE FILE,FREQUENCYF=100", "VF,PSF,TSF,DTF",
    "*NODE PRINT,NSET=Nmid,FREQUENCYF=100", "VF,TSF",
    "*END STEP"]), comment="transient CFD, TOTAL TIME AT START, total-time and user amplitudes")

# buoyancy driven cavity: GRAV body force, temperature dependent density
m = Mesh("F3D8", nx=8, ny=8, L=1.0, H=1.0, T=0.125)
write("inc_buoyancy_cavity", "\n".join([
    head("Natural convection in a square cavity: hot left wall, cold right wall,\n"
         "gravity (*DLOAD GRAV) and temperature dependent density"),
    m.text(),
    nset_text("Nwall", m.nset(lambda x, y, z: x < eps or x > 1 - eps or y < eps or y > 1 - eps)),
    nset_text("Nleft", m.nset(lambda x, y, z: x < eps)),
    nset_text("Nright", m.nset(lambda x, y, z: x > 1 - eps)),
    nset_text("Nref", [1]),
    nset_text("Nmid", m.nset(lambda x, y, z: abs(y - 0.5) < eps and z < eps)),
    """*MATERIAL,NAME=WATER
*DENSITY
1.1,0.
0.9,1.
*FLUID CONSTANTS
1.,0.02
*CONDUCTIVITY
0.02
*SOLID SECTION,ELSET=Eall,MATERIAL=WATER""",
    ics(0.0, 0.0, 0.5),
    "*STEP,INCF=1500", "*CFD,STEADY STATE", "*BOUNDARY",
    "Nall,3,3,0.", "Nwall,1,2,0.", "Nleft,11,11,1.", "Nright,11,11,0.", "Nref,8,8,0.",
    "*DLOAD", "Eall,GRAV,1.,0.,-1.,0.",
    "*NODE FILE,FREQUENCYF=1500", "VF,PSF,TSF",
    "*EL FILE,FREQUENCYF=1500", "HFLF",
    "*NODE PRINT,NSET=Nmid,FREQUENCYF=1500", "VF,TSF",
    "*END STEP"]), comment="buoyancy (GRAV) with temperature dependent density")

# heat input through *DFLUX on a wall and *CFLUX at a node
m = Mesh("F3D8", nx=12, ny=6)
write("inc_dflux_cflux", "\n".join([
    head("Incompressible channel heated by a distributed flux (*DFLUX) on the\n"
         "lower wall and a concentrated flux (*CFLUX, dof 11) at an outlet node"),
    m.text(), channel_sets(m), WATER.format(mu=0.05, k=0.05), ics(0.0, 1.0, 0.0),
    "*STEP,INCF=800", "*CFD,STEADY STATE", "*BOUNDARY",
    "Nall,3,3,0.", "Nin,1,1,1.", "Nin,2,2,0.", "Nin,11,11,0.", "Nout,8,8,1.", "Nwall,1,2,0.",
    dflux_text(m.faces(lambda x, y, z: abs(y) < eps), 0.5),
    "*CFLUX", f"{m.nid(12, 3, 0)},11,0.05",
    "*NODE FILE,FREQUENCYF=800", "VF,PSF,TSF,TTF",
    "*EL FILE,FREQUENCYF=800", "HFLF",
    "*NODE PRINT,NSET=Nout,FREQUENCYF=800", "TSF",
    "*SECTION PRINT,SURFACE=Sbot,NAME=SP1,FREQUENCYF=800", "FLUX",
    "*END STEP"]), comment="DFLUX/CFLUX heat input into a fluid")

# rotated output: *TRANSFORM on the nodes, GLOBAL=NO output; *ORIENTATION on the elements
m = Mesh("F3D8", nx=12, ny=6)
write("inc_transform_orient", "\n".join([
    head("Incompressible channel with a rectangular *TRANSFORM (rotated 30 deg) on the\n"
         "inlet nodes (inlet velocity given in local dofs) and an *ORIENTATION on the\n"
         "section; outputs requested in local systems (GLOBAL=NO)"),
    m.text(), channel_sets(m),
    nset_text("Nprint", m.nset(lambda x, y, z: (x < eps or abs(x - m.L / 2) < eps) and z < eps)),
    "*TRANSFORM,NSET=Nin,TYPE=R", "0.8660254,0.5,0.,-0.5,0.8660254,0.",
    "*ORIENTATION,NAME=OR1", "0.8660254,0.5,0.,-0.5,0.8660254,0.",
    """*MATERIAL,NAME=WATER
*DENSITY
1.
*FLUID CONSTANTS
1.,0.05
*CONDUCTIVITY
0.05
*SOLID SECTION,ELSET=Eall,MATERIAL=WATER,ORIENTATION=OR1""",
    ics(0.0, 1.0, 0.0),
    "*STEP,INCF=400", "*CFD,STEADY STATE", "*BOUNDARY",
    "Nall,3,3,0.", "Nin,1,1,0.8660254", "Nin,2,2,-0.5", "Nin,11,11,0.", "Nout,8,8,1.",
    "Nwall,1,2,0.", "Nbot,11,11,1.",
    "*NODE FILE,FREQUENCYF=400,GLOBAL=NO", "VF,PSF,TSF",
    "*EL FILE,FREQUENCYF=400,GLOBAL=NO", "SF,HFLF",
    "*NODE PRINT,NSET=Nprint,FREQUENCYF=400,GLOBAL=NO", "VF",
    "*NODE PRINT,NSET=Nprint,FREQUENCYF=400,GLOBAL=YES", "VF",
    "*EL PRINT,ELSET=Eall,FREQUENCYF=400,GLOBAL=NO", "SVF,HFLF",
    "*END STEP"]), comment="*TRANSFORM/*ORIENTATION with local-system fluid output")

# incompressible turbulence models
for tm in ["K-EPSILON", "K-OMEGA", "BSL", "SST"]:
    m = Mesh("F3D8", nx=12, ny=8)
    tag = tm.lower().replace("-", "")
    write(f"inc_turb_{tag}", "\n".join([
        head(f"Incompressible turbulent channel flow, TURBULENCE MODEL={tm}\n"
             "solid walls in SOLIDSURFACE, inlet in FREESTREAM SURFACE"),
        m.text(), channel_sets(m, turb=True), WATER.format(mu=0.002, k=0.002), ics(1.0, 1.0, 0.0),
        "*VALUES AT INFINITY", "0.,1.,1.,1.,1.",
        "*STEP,INCF=300", f"*CFD,STEADY STATE,TURBULENCE MODEL={tm}", "*BOUNDARY",
        "Nall,3,3,0.", "Nin,1,1,1.", "Nin,2,2,0.", "Nin,11,11,0.", "Nout,8,8,1.",
        "SOLIDSURFACE,1,2,0.", "SOLIDSURFACE,11,11,0.",
        "*NODE FILE,FREQUENCYF=300", "VF,PSF,TURB",
        "*EL FILE,FREQUENCYF=300", "SF,SVF",
        "*NODE PRINT,NSET=Nmid,FREQUENCYF=300", "VF,TURB",
        "*END STEP"]), comment=f"incompressible turbulence model {tm}")

# SST with user-supplied initial turbulence values
m = Mesh("F3D8", nx=12, ny=8)
write("inc_turb_sst_ic", "\n".join([
    head("Incompressible SST channel flow with *INITIAL CONDITIONS,TYPE=TURBULENCE"),
    m.text(), channel_sets(m, turb=True), WATER.format(mu=0.002, k=0.002), ics(1.0, 1.0, 0.0),
    "*INITIAL CONDITIONS,TYPE=TURBULENCE", "Nall,0.01,10.", "1,0.02,12.",
    "*VALUES AT INFINITY", "0.,1.,1.,1.,1.",
    "*STEP,INCF=300", "*CFD,STEADY STATE,TURBULENCE MODEL=SST", "*BOUNDARY",
    "Nall,3,3,0.", "Nin,1,1,1.", "Nin,2,2,0.", "Nin,11,11,0.", "Nout,8,8,1.",
    "SOLIDSURFACE,1,2,0.",
    "*NODE FILE,FREQUENCYF=300", "VF,PSF,TURB",
    "*NODE PRINT,NSET=Nmid,FREQUENCYF=300", "TURB",
    "*END STEP"]), comment="SST with initial turbulence values")

# F3D8R: reduced integration (constant element fields)
inc_channel("F3D8R", "inc_hex8r_outputs", 12, 6, 400,
            "Laminar incompressible thermal channel flow with reduced-integration F3D8R\n"
            "all incompressible node/element/print/section outputs")

# *CFD without a time line (defaults, warning) and accepted FVM-only parameters
m = Mesh("F3D8", nx=10, ny=5)
write("inc_transient_defaults", "\n".join([
    head("Transient incompressible channel; *CFD without data line (defaults 1.,1.)\n"
         "and an explicit TURBULENCE MODEL=NONE"),
    m.text(), channel_sets(m), WATER.format(mu=0.2, k=0.2), ics(0.0, 1.0, 0.0),
    "*STEP,INCF=500", "*CFD,TURBULENCE MODEL=NONE",
    "*BOUNDARY", "Nall,3,3,0.", "Nin,1,1,1.", "Nin,2,2,0.", "Nin,11,11,0.", "Nout,8,8,1.",
    "Nwall,1,2,0.", "Nbot,11,11,1.",
    "*NODE FILE,FREQUENCYF=100", "VF,PSF,TSF",
    "*NODE PRINT,NSET=Nmid,FREQUENCYF=100", "VF,TSF",
    "*END STEP"]), comment="*CFD defaults and accepted parameters")


def gen_sets(m):
    """SOLIDSURFACE / FREESTREAM SURFACE defined with GENERATE (ranges in ialset)"""
    nx, ny = m.nx, m.ny
    top0 = m.nid(0, ny, 0)
    s = ["*NSET,NSET=SOLIDSURFACE,GENERATE", f"{m.nid(0, 0, 0)},{m.nid(nx, 0, 0)},1",
         f"{m.nid(0, 0, 1)},{m.nid(nx, 0, 1)},1", f"{top0},{m.nid(nx, ny, 0)},1",
         f"{m.nid(0, ny, 1)},{m.nid(nx, ny, 1)},1",
         "*NSET,NSET=FREESTREAM SURFACE,GENERATE", f"{m.nid(0, 1, 0)},{m.nid(0, ny - 1, 0)},{nx + 1}",
         f"{m.nid(0, 1, 1)},{m.nid(0, ny - 1, 1)},{nx + 1}"]
    return "\n".join(s)


m = Mesh("F3D8", nx=12, ny=8)
write("inc_turb_kepsilon_generate", "\n".join([
    head("Incompressible K-EPSILON channel flow; SOLIDSURFACE and FREESTREAM SURFACE\n"
         "node sets defined with GENERATE; turbulence initial conditions on a generated set"),
    m.text(), channel_sets(m), gen_sets(m), WATER.format(mu=0.002, k=0.002), ics(1.0, 1.0, 0.0),
    "*NSET,NSET=Ngen,GENERATE", f"1,{len(m.nodes)},1",
    "*INITIAL CONDITIONS,TYPE=TURBULENCE", "Ngen,0.005,5.",
    "*VALUES AT INFINITY", "0.,1.,1.,1.,1.",
    "*STEP,INCF=300", "*CFD,STEADY STATE,TURBULENCE MODEL=K-EPSILON", "*BOUNDARY",
    "Nall,3,3,0.", "Nin,1,1,1.", "Nin,2,2,0.", "Nin,11,11,0.", "Nout,8,8,1.",
    "SOLIDSURFACE,1,2,0.",
    "*NODE FILE,FREQUENCYF=300", "VF,PSF,TURB",
    "*NSET,NSET=Nline,GENERATE", f"{m.nid(6, 0, 0)},{m.nid(6, 8, 0)},{m.nx + 1}",
    "*ELSET,ELSET=Eline,GENERATE", "6,90,12",
    "*NODE PRINT,NSET=Nline,FREQUENCYF=300", "VF,TURB",
    "*EL PRINT,ELSET=Eline,FREQUENCYF=300", "SVF",
    "*END STEP"]), comment="K-EPSILON with GENERATE node sets")

for et, nx, ny, tag in [("F3D4", 8, 6, "tet"), ("MIXED", 12, 8, "mixed")]:
    m = Mesh(et, nx=nx, ny=ny)
    write(f"inc_turb_bsl_{tag}", "\n".join([
        head(f"Incompressible BSL turbulent channel flow on a {et} mesh;\n"
             "only SOLIDSURFACE defined (warning for the missing FREESTREAM SURFACE)"),
        m.text(), channel_sets(m),
        nset_text("SOLIDSURFACE", m.nset(lambda x, y, z: abs(y) < eps or abs(y - m.H) < eps)),
        WATER.format(mu=0.002, k=0.002), ics(1.0, 1.0, 0.0),
        "*VALUES AT INFINITY", "0.,1.,1.,1.,1.",
        "*STEP,INCF=300", "*CFD,STEADY STATE,TURBULENCE MODEL=BSL", "*BOUNDARY",
        "Nall,3,3,0.", "Nin,1,1,1.", "Nin,2,2,0.", "Nin,11,11,0.", "Nout,8,8,1.",
        "SOLIDSURFACE,1,2,0.",
        "*NODE FILE,FREQUENCYF=300", "VF,PSF,TURB",
        "*NODE PRINT,NSET=Nmid,FREQUENCYF=300", "VF,TURB",
        "*END STEP"]), comment=f"BSL on {et}")

# ---------------------------------------------------------------- compressible
COMP_OUT = """*NODE FILE,FREQUENCYF={fr}
VF,PSF,TSF,PTF,TTF,MACH,CP,DTF
*EL FILE,FREQUENCYF={fr}
SF,SVF,HFLF
*NODE PRINT,NSET=Nmid,FREQUENCYF={fr}
VF,PSF,TSF,PTF,TTF,MACH,CP
*EL PRINT,ELSET=Eall,FREQUENCYF={fr}
SVF,HFLF
*SECTION PRINT,SURFACE=Sbot,NAME=SP1,FREQUENCYF={fr}
DRAG,FLUX"""
COMP_OUT_NOEL = """*NODE FILE,FREQUENCYF={fr}
VF,PSF,TSF,PTF,TTF,MACH,CP,DTF
*NODE PRINT,NSET=Nmid,FREQUENCYF={fr}
VF,PSF,TSF,PTF,TTF,MACH,CP
*SECTION PRINT,SURFACE=Sbot,NAME=SP1,FREQUENCYF={fr}
DRAG,FLUX"""


def comp_channel(et, name, nx, ny, incf, title, out=COMP_OUT, mu=0.01, k=0.01, u=0.3, shock=0.01,
                 cfd="*CFD,STEADY STATE,COMPRESSIBLE", warp=None, bc=None, extra_model="", extra_step="",
                 turb=False, cfdline=""):
    m = Mesh(et, nx=nx, ny=ny, warp=warp)
    bc = bc or ["Nall,3,3,0.", f"Nin,1,1,{u}", "Nin,2,2,0.", "Nin,11,11,1.", "Nout,8,8,1.",
                "Nwall,1,2,0."]
    d = [head(title), m.text(), channel_sets(m, turb=turb), AIR.format(mu=mu, k=k), ics(u, 1.0, 1.0),
         f"*VALUES AT INFINITY\n1.,{u},1.,3.5,1.", extra_model,
         f"*STEP,INCF={incf},SHOCK SMOOTHING={shock}", cfd, cfdline, "*BOUNDARY", *bc,
         dflux_text(m.faces(lambda x, y, z: abs(y) < eps or abs(y - m.H) < eps), 0.0),
         extra_step, out.format(fr=incf), "*END STEP"]
    write(name, "\n".join(x for x in d if x), comment=title.split("\n")[0])
    return m


comp_channel("F3D8", "comp_hex_outputs", 12, 6, 600,
             "Compressible viscous subsonic channel flow (F3D8), adiabatic walls\n"
             "all compressible outputs incl. MACH, CP, total pressure/temperature")
comp_channel("F3D4", "comp_tet_outputs", 8, 4, 400,
             "Compressible viscous subsonic channel flow (F3D4)\n"
             "all compressible outputs incl. MACH, CP, total pressure/temperature")
comp_channel("F3D6", "comp_wedge_outputs", 10, 5, 400,
             "Compressible viscous subsonic channel flow (F3D6)\n"
             "node/print/section outputs", out=COMP_OUT_NOEL)
comp_channel("MIXED", "comp_mixed_outputs", 12, 6, 400,
             "Compressible viscous subsonic channel flow, mixed F3D6/F3D8 mesh\n"
             "all compressible outputs")
# inviscid flow over a circular-arc bump, slip walls
bump = lambda x, y, z: (x, y + (1 - y) * 0.08 * max(0.0, 1 - ((x - 1.5) / 0.5) ** 2), z)
comp_channel("F3D8", "comp_inviscid_bump", 18, 6, 800,
             "Inviscid compressible flow over a 8 % bump (Euler, slip walls)", mu=0.0, k=0.0, u=0.5,
             shock=0.05, warp=bump,
             bc=["Nall,3,3,0.", "Nin,1,1,0.5", "Nin,2,2,0.", "Nin,11,11,1.", "Nout,8,8,1.",
                 "Nwall,2,2,0."])
# supersonic inflow: everything prescribed at the inlet, nothing at the outlet
ramp = lambda x, y, z: (x, y + (1 - y) * (0.15 * max(0.0, min(x - 1.0, 1.0))), z)
comp_channel("F3D8", "comp_supersonic_ramp", 18, 8, 600,
             "Supersonic (M=2) inviscid flow over a compression ramp, shock smoothing", mu=0.0, k=0.0,
             u=1.265, shock=0.2, warp=ramp,
             bc=["Nall,3,3,0.", "Nin,1,1,1.265", "Nin,2,2,0.", "Nin,8,8,1.", "Nin,11,11,1.",
                 "Nwall,2,2,0."])
# compressible transient
comp_channel("F3D8", "comp_transient", 10, 5, 4000,
             "Compressible channel, time accurate (no STEADY STATE), pressure pulse at the outlet",
             cfd="*CFD,COMPRESSIBLE", cfdline="0.5,0.5", out="""*NODE FILE,FREQUENCYF=200
VF,PSF,TSF,MACH
*NODE PRINT,NSET=Nmid,FREQUENCYF=200
PSF,MACH""", extra_model="*AMPLITUDE,NAME=PULSE\n0.,1.,0.2,1.05,0.5,1.",
             bc=["Nall,3,3,0.", "Nin,1,1,0.3", "Nin,2,2,0.", "Nin,11,11,1.",
                 "Nwall,1,2,0.", "*BOUNDARY,AMPLITUDE=PULSE", "Nout,8,8,1."])
# compressible turbulent
for tm in ["SST", "K-OMEGA"]:
    tag = tm.lower().replace("-", "")
    comp_channel("F3D8", f"comp_turb_{tag}", 12, 8, 400,
                 f"Compressible turbulent channel flow, TURBULENCE MODEL={tm}", mu=0.001, k=0.001,
                 cfd=f"*CFD,STEADY STATE,COMPRESSIBLE,TURBULENCE MODEL={tm}", turb=True,
                 bc=["Nall,3,3,0.", "Nin,1,1,0.3", "Nin,2,2,0.", "Nin,11,11,1.", "Nout,8,8,1.",
                     "SOLIDSURFACE,1,2,0."],
                 out="""*NODE FILE,FREQUENCYF={fr}
VF,PSF,TSF,MACH,TURB
*EL FILE,FREQUENCYF={fr}
SF
*NODE PRINT,NSET=Nmid,FREQUENCYF={fr}
VF,TURB,MACH""")

# ---------------------------------------------------------------- shallow water
def shallow(name, title, grav=True, out=True, et="F3D8", p_out=0.5, p0=0.0):
    warp = lambda x, y, z: (x, y, (z - 1.0) * (1.0 + 0.02 * x))
    m = Mesh(et, nx=20, ny=2, L=10.0, H=1.0, T=1.0, warp=warp)
    d = [head(title), m.text(), channel_sets(m),
         nset_text("Nline", m.nset(lambda x, y, z: abs(y - 0.5) < eps and abs(z) < eps)),
         """*MATERIAL,NAME=WATER
*CONDUCTIVITY
0.
*FLUID CONSTANTS
4217.,0.,293.
*SOLID SECTION,ELSET=Eall,MATERIAL=WATER
*PHYSICAL CONSTANTS,ABSOLUTE ZERO=0.""", ics(1.0, p0, 293.),
         "*STEP,INCF=600,SHOCK SMOOTHING=0.1", "*CFD,STEADY STATE,SHALLOW WATER", "1.,1.,,,5.",
         "*BOUNDARY", "Nall,3,3,0.", "Nin,1,1,1.", "Nin,2,2,0.", "Nin,11,11,293.", f"Nout,8,8,{p_out}",
         "Nwall,2,2,0."]
    if grav:
        d += ["*DLOAD", "Eall,GRAV,9.81,0.,0.,-1."]
    if out:
        d += ["*NODE FILE,FREQUENCYF=600", "VF,PSF,DEPF", "*NODE PRINT,NSET=Nline,FREQUENCYF=600",
              "VF,DEPF,PSF"]
    d += ["*END STEP"]
    write(name, "\n".join(d), comment=title.split("\n")[0])


shallow("shallow_channel", "Shallow water flow in a sloped channel (CBS, SHALLOW WATER)\n"
        "fluid depth output DEPF in frd and dat")
shallow("shallow_channel_wedge", "Shallow water flow in a sloped channel on F3D6 wedges", et="F3D6")
shallow("shallow_channel_tet", "Shallow water flow in a sloped channel on F3D4 tetrahedra", et="F3D4")

# ---------------------------------------------------------------- input errors
def err_case(name, title, model_mat, icsx, cfd, bc, extra_model="", extra_step="", turb=False, et="F3D8"):
    m = Mesh(et, nx=6, ny=3)
    d = [head(title), m.text(), channel_sets(m, turb=turb), model_mat, icsx, extra_model,
         "*STEP,INCF=50", cfd, "*BOUNDARY", *bc, extra_step,
         "*NODE FILE,FREQUENCYF=50", "VF,PSF", "*END STEP"]
    write(name, "\n".join(x for x in d if x), comment=title.split("\n")[0])


BC_COMP = ["Nall,3,3,0.", "Nin,1,1,0.3", "Nin,2,2,0.", "Nin,11,11,1.", "Nout,8,8,1.", "Nwall,1,2,0."]
BC_INC = ["Nall,3,3,0.", "Nin,1,1,1.", "Nin,2,2,0.", "Nout,8,8,1.", "Nwall,1,2,0."]
err_case("err_comp_no_temperature", "Error: compressible *CFD without initial temperatures",
         AIR.format(mu=0.01, k=0.01), ics(0.3, 1.0), "*CFD,STEADY STATE,COMPRESSIBLE", BC_COMP[:3] + BC_COMP[4:])
err_case("err_comp_no_gas_constant", "Error: compressible fluid without *SPECIFIC GAS CONSTANT",
         AIR.format(mu=0.01, k=0.01).replace("*SPECIFIC GAS CONSTANT\n0.285714286\n", ""),
         ics(0.3, 1.0, 1.0), "*CFD,STEADY STATE,COMPRESSIBLE", BC_COMP)
err_case("err_comp_negative_pressure", "Error: compressible fluid with a negative initial pressure",
         AIR.format(mu=0.01, k=0.01), ics(0.3, -1.0, 1.0), "*CFD,STEADY STATE,COMPRESSIBLE", BC_COMP)
err_case("err_comp_absolute_zero", "Error: compressible fluid at absolute zero\n"
         "(initial temperature equals the ABSOLUTE ZERO of *PHYSICAL CONSTANTS)",
         AIR.format(mu=0.01, k=0.01), ics(0.3, 1.0, 0.0), "*CFD,STEADY STATE,COMPRESSIBLE",
         ["Nall,3,3,0.", "Nin,1,1,0.3", "Nin,2,2,0.", "Nout,8,8,1.", "Nwall,1,2,0."])
err_case("err_turb_no_sets", "Error: turbulent *CFD without SOLIDSURFACE and FREESTREAM SURFACE sets",
         WATER.format(mu=0.002, k=0.002), ics(1.0, 1.0), "*CFD,STEADY STATE,TURBULENCE MODEL=SST", BC_INC,
         extra_model="*VALUES AT INFINITY\n0.,1.,1.,1.,1.")
err_case("err_turb_no_length", "Error: turbulent *CFD without a domain length (*VALUES AT INFINITY)",
         WATER.format(mu=0.002, k=0.002), ics(1.0, 1.0), "*CFD,STEADY STATE,TURBULENCE MODEL=K-OMEGA",
         ["Nall,3,3,0.", "Nin,1,1,1.", "Nin,2,2,0.", "Nout,8,8,1.", "SOLIDSURFACE,1,2,0."], turb=True)
err_case("warn_cfd_params", "Warnings: unknown parameters on *CFD, *SPECIFIC GAS CONSTANT and *VALUES AT\n"
         "INFINITY, TURB output without turbulence model; the calculation itself runs",
         WATER.format(mu=0.05, k=0.05).replace("*SOLID SECTION", "*SPECIFIC GAS CONSTANT,FOO\n0.3\n*SOLID SECTION"),
         ics(0.0, 1.0), "*CFD,STEADY STATE,BOGUS", BC_INC,
         extra_model="*VALUES AT INFINITY,BAR\n0.,1.,1.,1.,1.",
         extra_step="*NODE PRINT,NSET=Nout,FREQUENCYF=50\nVF,TURB")
shallow("err_shallow_no_gravity", "Error: shallow water calculation without a gravity load", grav=False)
shallow("err_shallow_low_pressure", "Error: shallow water calculation with an initial 'pressure'\n"
        "so low that the fluid height becomes negative", p0=-20., p_out=-20.)
err_case("err_cards_in_step", "Errors: *VALUES AT INFINITY, *FLUID CONSTANTS and *SPECIFIC GAS\n"
         "CONSTANT placed inside a step",
         WATER.format(mu=0.05, k=0.05), ics(0.0, 1.0), "*CFD,STEADY STATE", BC_INC,
         extra_step="*VALUES AT INFINITY\n0.,1.,1.,1.,1.\n*FLUID CONSTANTS\n1.,0.1\n"
                    "*SPECIFIC GAS CONSTANT\n0.3")

# ---------------------------------------------------------------- end of cases
if __name__ == "__main__":
    with open(HERE / "cases_gen.jsonl", "w") as f:
        for c in CASES:
            f.write(json.dumps(c) + "\n")
    print(len(CASES), "cases")
