#!/usr/bin/env python3
"""Generate the solid heat-transfer decks of the `thermal` feature group (th_*.inp).

SI units (m, s, W, kg, degC unless a deck sets ABSOLUTE ZERO=0).
Run: python3 gen_th.py
"""
from pathlib import Path

HERE = Path(__file__).resolve().parent
DECKS = []


def block(nx, ny, nz, lx, ly, lz, x0=0., y0=0., z0=0., n0=0, e0=0, etype="C3D8",
          eset="EALL", nset="NALL", tag=""):
    """Structured C3D8 brick. Node id n0+1+i+(nx+1)*(j+(ny+1)*k). Writes element sets
    <tag>XMIN.. (elements touching that side) and node sets N<tag>XMIN.."""
    def nid(i, j, k):
        return n0 + 1 + i + (nx + 1) * (j + (ny + 1) * k)
    out = [f"*NODE,NSET={nset}"]
    for k in range(nz + 1):
        for j in range(ny + 1):
            for i in range(nx + 1):
                out.append(f"{nid(i, j, k)},{x0 + lx * i / nx:.6g},{y0 + ly * j / ny:.6g},"
                           f"{z0 + lz * k / nz:.6g}")
    out.append(f"*ELEMENT,TYPE={etype},ELSET={eset}")
    sides = {s: [] for s in ("XMIN", "XMAX", "YMIN", "YMAX", "ZMIN", "ZMAX")}
    e = e0
    for k in range(nz):
        for j in range(ny):
            for i in range(nx):
                e += 1
                c = [nid(i, j, k), nid(i + 1, j, k), nid(i + 1, j + 1, k), nid(i, j + 1, k),
                     nid(i, j, k + 1), nid(i + 1, j, k + 1), nid(i + 1, j + 1, k + 1),
                     nid(i, j + 1, k + 1)]
                out.append(f"{e}," + ",".join(map(str, c)))
                if i == 0: sides["XMIN"].append(e)
                if i == nx - 1: sides["XMAX"].append(e)
                if j == 0: sides["YMIN"].append(e)
                if j == ny - 1: sides["YMAX"].append(e)
                if k == 0: sides["ZMIN"].append(e)
                if k == nz - 1: sides["ZMAX"].append(e)
    for s, els in sides.items():
        out.append(f"*ELSET,ELSET={tag}{s}")
        out += [",".join(map(str, els[m:m + 12])) for m in range(0, len(els), 12)]
    nsides = {"XMIN": lambda i, j, k: i == 0, "XMAX": lambda i, j, k: i == nx,
              "YMIN": lambda i, j, k: j == 0, "YMAX": lambda i, j, k: j == ny,
              "ZMIN": lambda i, j, k: k == 0, "ZMAX": lambda i, j, k: k == nz}
    for s, f in nsides.items():
        ids = [nid(i, j, k) for k in range(nz + 1) for j in range(ny + 1)
               for i in range(nx + 1) if f(i, j, k)]
        out.append(f"*NSET,NSET=N{tag}{s}")
        out += [",".join(map(str, ids[m:m + 12])) for m in range(0, len(ids), 12)]
    return "\n".join(out) + "\n"


# brick face numbers for the side sets
FACE = {"ZMIN": 1, "ZMAX": 2, "YMIN": 3, "XMAX": 4, "YMAX": 5, "XMIN": 6}

STEEL = """*MATERIAL,NAME=STEEL
*CONDUCTIVITY
50.,0.
45.,500.
*SPECIFIC HEAT
450.,0.
550.,500.
*DENSITY
7800.
*ELASTIC
210.E9,0.3
*EXPANSION,ZERO=20.
12.E-6
"""
PHYS = "*PHYSICAL CONSTANTS,ABSOLUTE ZERO=-273.15,STEFAN BOLTZMANN=5.669E-8\n"


def deck(name, title, body):
    (HERE / f"{name}.inp").write_text(f"**\n** {title}\n**\n*HEADING\n{title}\n{body}")
    DECKS.append(name)


BAR = block(6, 2, 2, 0.12, 0.02, 0.02)
OUT = """*NODE PRINT,NSET=NXMAX
NT
*NODE PRINT,NSET=NXMIN,TOTALS=YES
RFL
*NODE FILE
NT,RFL
*EL FILE
HFL
"""

# ---------------------------------------------------------------- *FILM
deck("th_film_amplitudes", "transient film with sink and film amplitudes and time delays",
     BAR + STEEL + """*SOLID SECTION,ELSET=EALL,MATERIAL=STEEL
*INITIAL CONDITIONS,TYPE=TEMPERATURE
NALL,20.
*AMPLITUDE,NAME=ASINK
0.,1.,5.,3.,20.,3.
*AMPLITUDE,NAME=AH
0.,0.5,10.,2.
*STEP,INC=1000
*HEAT TRANSFER,DELTMX=25.
1.,20.,0.01,4.
*BOUNDARY
NXMIN,11,11,20.
*FILM,AMPLITUDE=ASINK,TIME DELAY=2.,FILM AMPLITUDE=AH,FILM TIME DELAY=1.
XMAX,F4,100.,250.
*FILM
YMAX,F5,20.,15.
""" + OUT + """*END STEP
*STEP,INC=1000
*HEAT TRANSFER,DIRECT
2.,10.
*FILM,OP=NEW
ZMAX,F2,300.,40.
""" + OUT + "*END STEP\n")

deck("th_film_element_nu", "film on single elements and sets, nonuniform user film, replace",
     BAR + STEEL + """*SOLID SECTION,ELSET=EALL,MATERIAL=STEEL
*STEP
*HEAT TRANSFER,STEADY STATE
*BOUNDARY
NXMIN,11,11,200.
*FILM
ZMAX,F2,20.,30.
1,F1,50.,10.
2,F1,50.,10.
*FILM
XMAX,F4NUEND
""" + OUT + """*END STEP
*STEP
*HEAT TRANSFER,STEADY STATE
*FILM
1,F1,80.,100.
""" + OUT + "*END STEP\n")

# ---------------------------------------------------------------- *RADIATE
deck("th_radiate_amplitudes", "transient radiation with sink/emissivity amplitudes, ENVNODE",
     BAR + "*NODE,NSET=NENV\n999,1.,1.,1.\n" + STEEL + PHYS + """*SOLID SECTION,ELSET=EALL,MATERIAL=STEEL
*INITIAL CONDITIONS,TYPE=TEMPERATURE
NALL,800.
999,20.
*AMPLITUDE,NAME=ASINK
0.,0.2,10.,1.
*AMPLITUDE,NAME=AEPS
0.,1.,10.,0.5
*AMPLITUDE,NAME=AENV
0.,20.,10.,400.
*STEP,INC=1000
*HEAT TRANSFER
0.5,10.,0.01,1.
*BOUNDARY,AMPLITUDE=AENV
999,11,11,1.
*RADIATE,AMPLITUDE=ASINK,TIME DELAY=1.,RADIATION AMPLITUDE=AEPS,RADIATION TIME DELAY=0.5
XMAX,R4,100.,0.8
*RADIATE,ENVNODE
YMAX,R5,999,0.6
ZMAX,R2NU
""" + OUT + """*END STEP
*STEP,INC=1000
*HEAT TRANSFER
0.5,5.,0.01,1.
*RADIATE,OP=NEW
YMIN,R3,20.,0.9
""" + OUT + "*END STEP\n")

# two facing plates exchanging cavity radiation
PLATES = (block(3, 3, 1, 0.1, 0.1, 0.01, tag="A", eset="EA")
          + block(3, 3, 1, 0.1, 0.1, 0.01, z0=0.05, n0=1000, e0=100, tag="B", eset="EB")
          + "*ELSET,ELSET=EALL\nEA,EB\n")


def cavity(name, title, vf_step1, vf_step2="", env="-273.15", cav="", steps2=True):
    body = PLATES + STEEL + PHYS + f"""*SOLID SECTION,ELSET=EALL,MATERIAL=STEEL
*INITIAL CONDITIONS,TYPE=TEMPERATURE
NALL,20.
*STEP
*HEAT TRANSFER,STEADY STATE
*BOUNDARY
NAZMIN,11,11,600.
NBZMAX,11,11,20.
{vf_step1}*RADIATE{cav}
AZMAX,R2CR,{env},0.8
BZMIN,R1CR,{env},0.6
*NODE PRINT,NSET=NAZMAX
NT
*NODE PRINT,NSET=NBZMIN
NT
*NODE FILE
NT,RFL
*END STEP
"""
    if steps2:
        body += f"""*STEP
*HEAT TRANSFER,STEADY STATE
*BOUNDARY
NAZMIN,11,11,800.
{vf_step2}*NODE PRINT,NSET=NBZMIN
NT
*NODE FILE
NT
*END STEP
"""
    deck(name, title, body)


cavity("th_cavity_open", "two plates, cavity radiation open to 20 C environment, VF written",
       "*VIEWFACTOR,WRITE\n", "*VIEWFACTOR,NO CHANGE\n", env="20.")
cavity("th_cavity_closed", "two plates, closed cavity (negative absolute sink), named cavity",
       "*VIEWFACTOR,WRITE,OUTPUT=plates.vwf\n", env="-300.", cav=",CAVITY=C1")
cavity("th_cavity_vfread", "cavity radiation with viewfactors read from a previous run",
       "*VIEWFACTOR,READ,INPUT=prev.vwf\n", "", env="20.")
cavity("th_cavity_vfwriteonly", "viewfactors computed and written only (program stops)",
       "*VIEWFACTOR,WRITE ONLY,OUTPUT=only.vwf\n", env="20.", steps2=False)

# ---------------------------------------------------------------- *DFLUX / *CFLUX
deck("th_dflux_variants", "surface and body fluxes: amplitudes, delays, surfaces, OP=NEW",
     BAR + STEEL + """*SOLID SECTION,ELSET=EALL,MATERIAL=STEEL
*SURFACE,NAME=SBOT,TYPE=ELEMENT
ZMIN,S1
*INITIAL CONDITIONS,TYPE=TEMPERATURE
NALL,20.
*AMPLITUDE,NAME=RAMP
0.,0.,5.,1.,10.,1.
*STEP,INC=1000
*HEAT TRANSFER
1.,10.,0.01,2.
*BOUNDARY
NXMIN,11,11,20.
*DFLUX,AMPLITUDE=RAMP,TIME DELAY=1.
XMAX,S4,5.E4
*DFLUX
SBOT,S,1.E4
EALL,BF,2.E5
*DFLUX
SBOT,S,1.E4
""" + OUT + """*END STEP
*STEP,INC=1000
*HEAT TRANSFER,STEADY STATE
*DFLUX,OP=NEW
YMAX,S5,2.E4
""" + OUT + "*END STEP\n")

deck("th_cflux_variants", "concentrated fluxes: OP=NEW, ADD, amplitude, delay, USER",
     BAR + STEEL + """*SOLID SECTION,ELSET=EALL,MATERIAL=STEEL
*INITIAL CONDITIONS,TYPE=TEMPERATURE
NALL,20.
*AMPLITUDE,NAME=PULSE
0.,0.,2.,1.,4.,0.,10.,0.
*STEP,INC=1000
*HEAT TRANSFER,DIRECT
0.5,10.
*BOUNDARY
NXMIN,11,11,20.
*CFLUX
NXMAX,11,5.
*CFLUX,AMPLITUDE=PULSE,TIME DELAY=1.
4,11,50.
*CFLUX
NXMAX,11,5.
""" + OUT + """*END STEP
*STEP,INC=1000
*HEAT TRANSFER,STEADY STATE
*CFLUX,OP=NEW
NXMAX,11,2.
*CFLUX,ADD
NXMAX,11,1.
*CFLUX,USER
NYMAX
""" + OUT + "*END STEP\n")

# ---------------------------------------------------------------- procedures
deck("th_heat_time_options", "steady step with TIME RESET, transient with TOTAL TIME AT START",
     BAR + STEEL + """*SOLID SECTION,ELSET=EALL,MATERIAL=STEEL
*INITIAL CONDITIONS,TYPE=TEMPERATURE
NALL,20.
*AMPLITUDE,NAME=TT,TIME=TOTAL TIME
0.,20.,100.,120.,200.,120.
*STEP
*HEAT TRANSFER,STEADY STATE,TIME RESET
1.,1.
*BOUNDARY
NXMIN,11,11,100.
*NODE PRINT,NSET=NXMAX
NT
*END STEP
*STEP,INC=1000
*HEAT TRANSFER,TOTAL TIME AT START=50.,DELTMX=2.
1.,50.,0.01,10.
*BOUNDARY,AMPLITUDE=TT
NXMIN,11,11,1.
""" + OUT + "*END STEP\n")

deck("th_heat_iterative", "steady heat transfer with the iterative Cholesky solver",
     block(8, 3, 3, 0.16, 0.03, 0.03) + STEEL + """*SOLID SECTION,ELSET=EALL,MATERIAL=STEEL
*STEP
*HEAT TRANSFER,STEADY STATE,SOLVER=ITERATIVE CHOLESKY
*BOUNDARY
NXMIN,11,11,100.
*FILM
XMAX,F4,20.,500.
""" + OUT + """*END STEP
*STEP
*HEAT TRANSFER,STEADY STATE,SOLVER=ITERATIVE SCALING
*BOUNDARY
NXMIN,11,11,300.
""" + OUT + "*END STEP\n")

deck("th_heat_matrixstorage", "heat transfer conductivity/capacity matrix storage",
     block(3, 1, 1, 0.06, 0.02, 0.02) + STEEL + """*SOLID SECTION,ELSET=EALL,MATERIAL=STEEL
*INITIAL CONDITIONS,TYPE=TEMPERATURE
NALL,20.
*STEP
*HEAT TRANSFER,SOLVER=MATRIXSTORAGE
1.,1.
*BOUNDARY
NXMIN,11,11,100.
*END STEP
""")

deck("th_heat_frequency_modal", "thermal eigenmodes with storage, then modal dynamic response",
     block(8, 1, 1, 0.4, 0.05, 0.05) + """*MATERIAL,NAME=AIR
*CONDUCTIVITY
1.
*SPECIFIC HEAT
8.6505E-6
*DENSITY
1.
*SOLID SECTION,ELSET=EALL,MATERIAL=AIR
*STEP
*HEAT TRANSFER,FREQUENCY,STORAGE=YES
5,0.,10000.
*BOUNDARY
NXMIN,11,11,0.
*NODE PRINT,NSET=NXMAX
NT
*NODE FILE
NT
*END STEP
*STEP
*HEAT TRANSFER,MODAL DYNAMIC
1.E-5,1.E-3
*CFLUX
NXMAX,11,1.E-3
*NODE PRINT,NSET=NXMAX
NT
*END STEP
""")

deck("th_coupled_radiation", "coupled temperature-displacement: heating bar with radiation, DELTMX",
     BAR + STEEL + PHYS + """*SOLID SECTION,ELSET=EALL,MATERIAL=STEEL
*INITIAL CONDITIONS,TYPE=TEMPERATURE
NALL,20.
*STEP,INC=1000
*COUPLED TEMPERATURE-DISPLACEMENT,DELTMX=20.,ALPHA=-0.1
1.,30.,0.01,10.
*BOUNDARY
NXMIN,1,3,0.
NXMIN,11,11,20.
*DFLUX
XMAX,S4,1.E5
*RADIATE
YMAX,R5,20.,0.7
*NODE PRINT,NSET=NXMAX
NT,U
*EL PRINT,ELSET=XMAX
S
*NODE FILE
NT,U
*EL FILE
S,HFL
*END STEP
*STEP
*COUPLED TEMPERATURE-DISPLACEMENT,STEADY STATE
1.,1.
*NODE PRINT,NSET=NXMAX
NT,U
*END STEP
""")

deck("th_uncoupled_film", "uncoupled temperature-displacement with film, direct increments",
     BAR + STEEL + """*SOLID SECTION,ELSET=EALL,MATERIAL=STEEL
*INITIAL CONDITIONS,TYPE=TEMPERATURE
NALL,300.
*STEP,INC=1000
*UNCOUPLED TEMPERATURE-DISPLACEMENT,DIRECT
5.,50.
*BOUNDARY
NXMIN,1,3,0.
*FILM
EALL,F2,20.,200.
EALL,F1,20.,200.
*NODE PRINT,NSET=NXMAX
NT,U
*NODE FILE
NT,U
*EL FILE
S
*END STEP
*STEP,INC=1000
*UNCOUPLED TEMPERATURE-DISPLACEMENT,STEADY STATE
1.,1.
*BOUNDARY
NXMIN,11,11,20.
*NODE PRINT,NSET=NXMAX
NT,U
*END STEP
""")

# shells and plane elements
SHELL = """*NODE,NSET=NALL
1,0.,0.,0.
2,0.05,0.,0.
3,0.1,0.,0.
4,0.,0.05,0.
5,0.05,0.05,0.
6,0.1,0.05,0.
*ELEMENT,TYPE=S4,ELSET=EALL
1,1,2,5,4
2,2,3,6,5
*NSET,NSET=NLEFT
1,4
*NSET,NSET=NRIGHT
3,6
"""
deck("th_shell_film_gradient", "shell heat transfer: NEG/POS film labels, initial gradient",
     SHELL + STEEL + """*SHELL SECTION,ELSET=EALL,MATERIAL=STEEL
0.005
*INITIAL CONDITIONS,TYPE=TEMPERATURE
NALL,50.,10.
6,80.,-20.
*STEP,INC=1000
*HEAT TRANSFER
1.,20.,0.01,5.
*BOUNDARY
NLEFT,11,11,100.
*FILM
1,FNEG,20.,50.
2,FPOS,200.,20.
*DFLUX
2,SNEG,1000.
*NODE PRINT,NSET=NALL
NT
*NODE FILE
NT
*END STEP
""")

PLANE = """*NODE,NSET=NALL
1,0.1,0.,0.
2,0.15,0.,0.
3,0.2,0.,0.
4,0.1,0.05,0.
5,0.15,0.05,0.
6,0.2,0.05,0.
*NSET,NSET=NIN
1,4
"""
deck("th_plane_stress_faces", "plane stress heat transfer: edge film, N/P face film",
     PLANE + "*ELEMENT,TYPE=CPS4,ELSET=EALL\n1,1,2,5,4\n2,2,3,6,5\n" + STEEL
     + """*SOLID SECTION,ELSET=EALL,MATERIAL=STEEL
0.01
*STEP
*HEAT TRANSFER,STEADY STATE
*BOUNDARY
NIN,11,11,100.
*FILM
2,F2,20.,100.
1,F1,20.,40.
EALL,FN,30.,10.
EALL,FP,30.,10.
*NODE PRINT,NSET=NALL
NT
*EL PRINT,ELSET=EALL
HFL
*END STEP
""")
deck("th_axisym_radiate_film", "axisymmetric heat transfer with edge radiation and film",
     PLANE + "*ELEMENT,TYPE=CAX4,ELSET=EALL\n1,1,2,5,4\n2,2,3,6,5\n" + STEEL + PHYS
     + """*SOLID SECTION,ELSET=EALL,MATERIAL=STEEL
*STEP
*HEAT TRANSFER,STEADY STATE
*BOUNDARY
NIN,11,11,500.
*RADIATE
2,R2,20.,0.9
*FILM
EALL,F3,20.,25.
*NODE PRINT,NSET=NALL
NT
*EL PRINT,ELSET=EALL
HFL
*END STEP
""")

BEAM = """*NODE,NSET=NALL
1,0.,0.,0.
2,0.05,0.,0.
3,0.1,0.,0.
4,0.15,0.,0.
5,0.2,0.,0.
*ELEMENT,TYPE=B32,ELSET=EALL
1,1,2,3
2,3,4,5
"""
deck("th_beam_faces", "beam heat transfer: film on beam faces 1/2/3/5, initial gradients",
     BEAM + STEEL + """*BEAM SECTION,ELSET=EALL,MATERIAL=STEEL,SECTION=RECT
0.01,0.02
0.,0.,1.
*INITIAL CONDITIONS,TYPE=TEMPERATURE
NALL,20.,5.,2.
5,40.,-5.,3.
*STEP
*HEAT TRANSFER,STEADY STATE
*BOUNDARY
1,11,11,300.
*FILM
1,F1,20.,10.
1,F2,20.,30.
2,F3,20.,20.
2,F5,100.,20.
*NODE PRINT,NSET=NALL
NT
*NODE FILE
NT
*END STEP
""")

# ------------------------------------------------- gap conductance / gap heat generation
TWO = (block(2, 2, 1, 0.02, 0.02, 0.01, tag="L", eset="EL")
       + block(2, 2, 1, 0.02, 0.02, 0.01, z0=0.01, n0=100, e0=50, tag="U", eset="EU")
       + "*ELSET,ELSET=EALL\nEL,EU\n")
deck("th_gap_conductance_table", "contact gap conductance depending on pressure and temperature",
     TWO + STEEL + """*SOLID SECTION,ELSET=EALL,MATERIAL=STEEL
*SURFACE,NAME=SLAVE,TYPE=NODE
NUZMIN
*SURFACE,NAME=MASTER
LZMAX,S2
*CONTACT PAIR,INTERACTION=SI1,TYPE=NODE TO SURFACE
SLAVE,MASTER
*SURFACE INTERACTION,NAME=SI1
*SURFACE BEHAVIOR,PRESSURE-OVERCLOSURE=LINEAR
1.E12,1.,
*GAP CONDUCTANCE
1.E3,0.,20.
5.E3,1.E6,20.
2.E4,1.E8,20.
5.E2,0.,400.
2.E3,1.E6,400.
1.E4,1.E8,400.
*INITIAL CONDITIONS,TYPE=TEMPERATURE
NALL,20.
*STEP
*HEAT TRANSFER,STEADY STATE
*BOUNDARY
NLZMIN,11,11,20.
NUZMAX,11,11,300.
*NODE PRINT,NSET=NUZMIN
NT
*NODE PRINT,NSET=NLZMAX
NT
*NODE FILE
NT
*END STEP
*STEP
*HEAT TRANSFER,STEADY STATE
*BOUNDARY
NLZMIN,11,11,400.
NUZMAX,11,11,700.
*NODE PRINT,NSET=NUZMIN
NT
*NODE PRINT,NSET=NLZMAX
NT
*END STEP
""")
deck("th_gap_heat_generation", "frictional heating in a sliding contact (gap heat generation)",
     TWO + STEEL.replace("*EXPANSION,ZERO=20.\n12.E-6\n", "") + """*SOLID SECTION,ELSET=EALL,MATERIAL=STEEL
*SURFACE,NAME=SLAVE
UZMIN,S1
*SURFACE,NAME=MASTER
LZMAX,S2
*CONTACT PAIR,INTERACTION=SI1,TYPE=SURFACE TO SURFACE
SLAVE,MASTER
*SURFACE INTERACTION,NAME=SI1
*SURFACE BEHAVIOR,PRESSURE-OVERCLOSURE=LINEAR
1.E12,1.,
*FRICTION
0.3,1.E11
*GAP CONDUCTANCE
1.E4,,20.
*GAP HEAT GENERATION
0.8,0.4,2.
*INITIAL CONDITIONS,TYPE=TEMPERATURE
NALL,20.
*STEP,INC=100
*COUPLED TEMPERATURE-DISPLACEMENT
0.1,1.,1.E-3,0.2
*BOUNDARY
NLZMIN,1,3,0.
NUZMAX,2,2,0.
NUZMAX,3,3,-1.E-6
NUZMAX,1,1,1.E-4
NLZMIN,11,11,20.
*NODE PRINT,NSET=NUZMIN
NT
*NODE PRINT,NSET=NLZMAX
NT
*NODE FILE
NT,U
*END STEP
""")

# plane strain strip, loads by element number and by generated element sets
STRIP = "*NODE,NSET=NALL\n" + "".join(f"{i + 1},{0.02 * i:.4g},0.,0.\n{i + 11},{0.02 * i:.4g},0.02,0.\n"
                                      for i in range(5)) + \
    "*ELEMENT,TYPE=CPE4,ELSET=EALL\n" + "".join(f"{i + 1},{i + 1},{i + 2},{i + 12},{i + 11}\n"
                                                for i in range(4)) + \
    "*ELSET,ELSET=ELEFT,GENERATE\n1,2,1\n*ELSET,ELSET=ERIGHT,GENERATE\n3,4\n" \
    "*NSET,NSET=NTOP,GENERATE\n11,15,1\n*NSET,NSET=NLEFT\n1,11\n"
deck("th_plane_strain_loads", "plane strain strip: film/radiate/dflux/cflux by number and generated sets",
     STRIP + STEEL + PHYS + """*SOLID SECTION,ELSET=EALL,MATERIAL=STEEL
1.
*INITIAL CONDITIONS,TYPE=TEMPERATURE
NALL,20.
3,50.
*AMPLITUDE,NAME=A1
0.,1.,1.,2.
*STEP
*HEAT TRANSFER,STEADY STATE
*BOUNDARY
NLEFT,11,11,300.
*FILM
ELEFT,F1,20.,15.
4,F2,10.,40.
3,F3,30.,25.
ERIGHT,F3,40.,5.
*RADIATE
ELEFT,R3,20.,0.5
4,R4,20.,0.9
2,R1,25.,0.4
*DFLUX
ERIGHT,S1,1000.
1,S3,500.
4,S4,200.
*CFLUX
NTOP,11,0.5
*NODE PRINT,NSET=NALL
NT
*EL PRINT,ELSET=EALL
HFL
*END STEP
*STEP
*HEAT TRANSFER,STEADY STATE
*FILM,OP=NEW
EALL,F3,20.,10.
*FILM,OP=NEW
EALL,F1,20.,10.
*RADIATE,OP=NEW
ERIGHT,R2,20.,0.3
*RADIATE,OP=NEW
ELEFT,R2,20.,0.3
*DFLUX,OP=NEW
ELEFT,S3,100.
*DFLUX,OP=NEW
ERIGHT,S3,100.
*CFLUX,OP=NEW
NTOP,11,0.1
*CFLUX,OP=NEW,USER,AMPLITUDE=A1
11
*NODE PRINT,NSET=NALL
NT
*END STEP
""")

# forced convection: a gas pipe network cooling a bar (FILM FxFC and FxFCNU)
NETBAR = block(6, 1, 1, 0.24, 0.02, 0.02, n0=100, e0=100) + """*NODE,NSET=NNET
1,0.,0.03,0.01
2,0.,0.03,0.01
3,0.04,0.03,0.01
4,0.08,0.03,0.01
5,0.12,0.03,0.01
6,0.16,0.03,0.01
7,0.20,0.03,0.01
8,0.24,0.03,0.01
9,0.24,0.03,0.01
*ELEMENT,TYPE=D,ELSET=EIO
1,0,1,2
5,8,9,0
*ELEMENT,TYPE=D,ELSET=EPIPE
2,2,3,4
3,4,5,6
4,6,7,8
*MATERIAL,NAME=GAS
*CONDUCTIVITY
0.026
*FLUID CONSTANTS
1005.,1.8E-5,0.
1010.,2.3E-5,200.
*SPECIFIC GAS CONSTANT
287.
*FLUID SECTION,ELSET=EPIPE,TYPE=GAS PIPE FANNO ADIABATIC,MATERIAL=GAS
3.1416E-4,0.02,0.08,0.,1.
*FLUID SECTION,ELSET=EIO,TYPE=INOUT,MATERIAL=GAS
"""
deck("th_forced_convection_gaspipe", "bar cooled by a gas-pipe network: FxFC with h and FxFCNU (user film)",
     NETBAR + STEEL + PHYS + """*SOLID SECTION,ELSET=EALL,MATERIAL=STEEL
*INITIAL CONDITIONS,TYPE=TEMPERATURE
NALL,20.
NNET,20.
*INITIAL CONDITIONS,TYPE=TOTAL PRESSURE
4,1.15E5
6,1.1E5
*STEP,INC=200
*HEAT TRANSFER,STEADY STATE
*BOUNDARY
2,0,0,20.
2,2,2,1.2E5
8,2,2,1.0E5
NXMIN,11,11,400.
*FILM
101,F5FC,4,150.
102,F5FC,4,150.
103,F5FC,6,150.
104,F5FC,6,150.
105,F5FCNU,8
106,F5FCNU,8
*CFLUX
4,11,20.
*NODE PRINT,NSET=NNET
U,NT
*NODE PRINT,NSET=NXMAX
NT
*NODE FILE
NT,MF,PT,TT
*END STEP
""")

# CFD duct with *MASS FLOW faces
CFD = block(4, 2, 1, 4., 1., 0.25, etype="F3D8")
deck("th_mass_flow_cfd", "incompressible CFD duct with *MASS FLOW (zero mass flux) faces",
     CFD + """*MATERIAL,NAME=FLUID
*DENSITY
1.
*FLUID CONSTANTS
1.,0.05
*CONDUCTIVITY
1.
*SOLID SECTION,ELSET=EALL,MATERIAL=FLUID
*SURFACE,NAME=SWALL,TYPE=ELEMENT
YMAX,S5
*INITIAL CONDITIONS,TYPE=PRESSURE
NALL,0.
*INITIAL CONDITIONS,TYPE=FLUID VELOCITY
NALL,1,0.
NALL,2,0.
NALL,3,0.
*INITIAL CONDITIONS,TYPE=TEMPERATURE
NALL,1.
*STEP,INCF=20
*CFD,STEADY STATE
*BOUNDARY
NALL,3,3,0.
NXMIN,1,1,1.
NXMIN,2,2,0.
NYMIN,1,2,0.
NYMAX,1,2,0.
NXMAX,8,8,0.
*MASS FLOW
YMIN,M3,0.
SWALL,M,0.
*NODE PRINT,NSET=NXMAX,FREQUENCYF=20
VF,PSF
*NODE FILE,FREQUENCYF=20
VF,PSF
*END STEP
""")

# electromagnetic material keywords on a small conductor: see x_ decks for induction

# ------------------------------------------------------------------ error cases
deck("th_err_cflux_amp", "error: two concentrated fluxes with different amplitudes in one node",
     BAR + STEEL + """*SOLID SECTION,ELSET=EALL,MATERIAL=STEEL
*INITIAL CONDITIONS,TYPE=TEMPERATURE
NALL,20.
*AMPLITUDE,NAME=PULSE
0.,0.,2.,1.
*STEP
*HEAT TRANSFER
1.,2.
*CFLUX
NXMAX,11,5.
*CFLUX,AMPLITUDE=PULSE
7,11,50.
*END STEP
""")

def err(name, title, model_extra, step_body, physc=True):
    deck(name, title, BAR + STEEL + (PHYS if physc else "") + "*SOLID SECTION,ELSET=EALL,MATERIAL=STEEL\n"
         + "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,20.\n" + model_extra
         + "*STEP\n*HEAT TRANSFER\n1.,2.\n*BOUNDARY\nNXMIN,11,11,100.\n" + step_body
         + "*NODE PRINT,NSET=NXMAX\nNT\n*END STEP\n")


err("th_err_film_nostep", "error: *FILM in the model definition", "*FILM\nXMAX,F4,20.,10.\n", "")
err("th_err_film_amplitude", "error: *FILM with a nonexistent amplitude", "",
    "*FILM,AMPLITUDE=NOSUCH\nXMAX,F4,20.,10.\n")
err("th_err_film_delay", "error: *FILM TIME DELAY without AMPLITUDE", "",
    "*FILM,TIME DELAY=1.\nXMAX,F4,20.,10.\n")
err("th_err_radiate_nophys", "error: *RADIATE without *PHYSICAL CONSTANTS", "",
    "*RADIATE\nXMAX,R4,20.,0.5\n", physc=False)
err("th_err_dflux_set", "error: *DFLUX on an undefined element set", "",
    "*DFLUX\nNOSUCH,S4,100.\n")
err("th_err_cflux_dof", "error: *CFLUX on a degree of freedom other than 11", "",
    "*CFLUX\nNXMAX,12,10.\n")
err("th_err_viewfactor_nochange", "error: *VIEWFACTOR,NO CHANGE in the first step", "",
    "*VIEWFACTOR,NO CHANGE\n*RADIATE\nXMAX,R4CR,20.,0.5\n")
err("th_err_massflow_structure", "error: *MASS FLOW on structural (non-fluid) elements", "",
    "*MASS FLOW\nXMAX,M4,0.\n")


if __name__ == "__main__":
    print(len(DECKS), "thermal decks")
