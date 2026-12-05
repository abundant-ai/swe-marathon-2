#!/usr/bin/env python3
"""Writes the dynamics-group decks and cases.jsonl (run from this folder: python3 gen.py).

Base models: beam.inc (cantilever C3D20R beam 1 x 1.5 x 8, clamped set CN7 at z=0,
tip centre node 100) and seg.inc (30 degree C3D20 disk segment, axis x, sets Nleft,
Nright, Nfix, Ndummy).
"""
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
CASES = []

MAT = """*MATERIAL,NAME=EL
*ELASTIC
210000.,.3
*DENSITY
7.8E-9
*SOLID SECTION,MATERIAL=EL,ELSET=EALL
"""
BEAM = "*INCLUDE,INPUT=beam.inc\n"
CLAMP = "*BOUNDARY\nCN7,1,3\n"
TIP = "*NSET,NSET=TIP\n5,6,7,8,21,22,23,24,25,26,27,28,29,30,\n31,32,98,99,100,101,102\n" \
      "*NSET,NSET=N1\n100\n*NSET,NSET=MID\n40,55,70,85,116,117,118\n"

SEGMAT = """*MATERIAL,NAME=EL
*ELASTIC
210000.,.3
*DENSITY
7.8E-9
*SOLID SECTION,ELSET=Eall,MATERIAL=EL
"""
SEG = "*INCLUDE,INPUT=seg.inc\n"
SEGTIE = """*SURFACE,NAME=left,TYPE=NODE
Nleft
*SURFACE,NAME=right,TYPE=NODE
Nright
*TIE,CYCLIC SYMMETRY,POSITION TOLERANCE=1.,NAME=T1
left,right
"""
SEGOUT = "*NSET,NSET=NOUT\n1,5,13\n"


def case(cid, deck, extra=(), steps=None, files=None):
    """Write deck text to <cid>.inp and register the case."""
    (HERE / f"{cid}.inp").write_text(deck)
    inputs = [f"{cid}.inp"] + list(extra)
    if files:
        for name, text in files.items():
            (HERE / name).write_text(text)
            inputs.append(name)
    row = {"id": cid, "family": "dynamics", "inputs": inputs}
    if steps:
        row["steps"] = steps
    CASES.append(row)


def beam(body, head="", bc=CLAMP, mat=MAT):
    return "*HEADING\ndynamics group case\n" + BEAM + TIP + bc + mat + head + body


def seg(body, csm="*CYCLIC SYMMETRY MODEL,N=12,NGRAPH=1\n0.,0.,0.,1.,0.,0.\n", head="",
        bc="*BOUNDARY\nNfix,1,3\n", mat=SEGMAT):
    return "*HEADING\ndynamics group case\n" + SEG + mat + SEGOUT + SEGTIE + csm + bc + head + body


B = ["beam.inc"]
S = ["seg.inc"]
FREQ = "*STEP\n*FREQUENCY,STORAGE=YES\n10\n*END STEP\n"
FREQ6 = "*STEP\n*FREQUENCY,STORAGE=YES\n6\n*END STEP\n"

# ---------------------------------------------------------------- *FREQUENCY
case("f_dyn_freq_range", beam("""*STEP
*FREQUENCY
8,20000.,120000.
*NODE PRINT,NSET=N1
U
*EL PRINT,ELSET=EALL,TOTALS=ONLY
ELSE
*NODE FILE
U
*END STEP
"""), B)
case("f_dyn_freq_free", beam("""*STEP
*FREQUENCY
10,,,
*NODE FILE
U
*END STEP
""", bc=""), B)
case("f_dyn_freq_sms", beam("""*STEP
*FREQUENCY,ALPHA=-0.2
6,,,1.e-7
*NODE PRINT,NSET=N1
U
*END STEP
"""), B)
case("f_dyn_freq_matstor", beam("""*STEP
*FREQUENCY,SOLVER=MATRIXSTORAGE
*END STEP
"""), B)
case("f_dyn_freq_matstor_local", beam("""*NSET,NSET=NALL,GENERATE
1,261
*TRANSFORM,NSET=NALL,TYPE=C
0.,0.,0.,0.,0.,1.
*STEP
*FREQUENCY,SOLVER=MATRIXSTORAGE,GLOBAL=NO
*END STEP
""", bc=""), B)
case("f_dyn_freq_matstor_trglobal", beam("""*NSET,NSET=NALL,GENERATE
1,261
*TRANSFORM,NSET=NALL,TYPE=R
0.,1.,0.,-1.,0.,0.
*STEP
*FREQUENCY,SOLVER=MATRIXSTORAGE,GLOBAL=YES
*END STEP
"""), B)
case("f_dyn_freq_matstor_cyc_inactive", seg("""*STEP
*FREQUENCY,SOLVER=MATRIXSTORAGE,CYCMPC=INACTIVE
*END STEP
"""), S)
case("f_dyn_freq_matstor_cyc_active", seg("""*STEP
*FREQUENCY,SOLVER=MATRIXSTORAGE,CYCMPC=ACTIVE
*SELECT CYCLIC SYMMETRY MODES,NMIN=1,NMAX=1
*END STEP
"""), S)

# ---------------------------------------------------------------- *BUCKLE
BUCKLOAD = "*CLOAD\nTIP,3,-100.\n"
case("f_dyn_buckle_basic", beam("""*STEP
*BUCKLE
3
""" + BUCKLOAD + """*NODE FILE
U
*EL PRINT,ELSET=EALL
S
*END STEP
"""), B)
case("f_dyn_buckle_params", beam("""*STEP
*BUCKLE
2,0.001,16,500
*CLOAD
TIP,3,-50.
TIP,1,2.
*NODE PRINT,NSET=N1
U
*END STEP
"""), B)
case("f_dyn_buckle_preload", beam("""*STEP
*STATIC
*CLOAD
TIP,3,-200.
*NODE PRINT,NSET=N1
U
*END STEP
*STEP,PERTURBATION
*BUCKLE
2
*CLOAD
TIP,3,-100.
*NODE PRINT,NSET=N1
U
*END STEP
"""), B)
case("f_dyn_buckle_matstor", beam("""*STEP
*BUCKLE,SOLVER=MATRIXSTORAGE
1
""" + BUCKLOAD + "*END STEP\n"), B)
case("f_dyn_buckle_tension_err", beam("""*STEP
*BUCKLE,SOLVER=TAUCS
1
*CLOAD
TIP,3,100.
*END STEP
"""), B)

# ---------------------------------------------------------------- *STEADY STATE DYNAMICS
SSDOUT = "*NODE PRINT,NSET=N1\nU\n"
case("f_dyn_ssd_direct_damp", beam(FREQ + """*STEP
*STEADY STATE DYNAMICS
10000.,30000.,6,2.
*MODAL DAMPING
1,2,0.02
3,10,0.05
*CLOAD
100,1,100.
100,2,-50.
""" + SSDOUT + """*EL PRINT,ELSET=EALL,TOTALS=ONLY
ELSE
*END STEP
"""), B)
case("f_dyn_ssd_amp_complex", beam(FREQ + """*AMPLITUDE,NAME=AF
0.,1.,20000.,0.5,40000.,0.2
*STEP
*STEADY STATE DYNAMICS
5000.,40000.,4,1.
*MODAL DAMPING,RAYLEIGH
,,0.,2.e-6
*CLOAD,AMPLITUDE=AF
100,2,100.
*CLOAD,AMPLITUDE=AF,LOAD CASE=2
100,1,30.
""" + SSDOUT + """*NODE FILE,NSET=TIP
U,PU
*EL FILE
S,PHS
*END STEP
"""), B)
case("f_dyn_ssd_structdamp", beam(FREQ + """*STEP
*STEADY STATE DYNAMICS
11000.,15000.,5,3.
*CLOAD
100,1,100.
""" + SSDOUT + "*END STEP\n", mat=MAT.replace("*DENSITY", "*DAMPING,STRUCTURAL=0.03\n*DENSITY")), B)
case("f_dyn_ssd_basemotion_acc", beam(FREQ + """*AMPLITUDE,NAME=A1
0.,1.e5,100000.,1.e5
*STEP
*STEADY STATE DYNAMICS
1000.,90000.,3,2.
*MODAL DAMPING,RAYLEIGH
,,5000.,0.
*BASE MOTION,DOF=1,AMPLITUDE=A1
*NODE PRINT,NSET=TIP
U
*END STEP
"""), B)
case("f_dyn_ssd_basemotion_disp", beam(FREQ + """*AMPLITUDE,NAME=A2
0.,0.01,100000.,0.01
*STEP
*STEADY STATE DYNAMICS
5000.,60000.,3,2.
*MODAL DAMPING
1,10,0.03
*BASE MOTION,DOF=2,AMPLITUDE=A2,TYPE=DISPLACEMENT
""" + SSDOUT + "*END STEP\n"), B)
case("f_dyn_ssd_prescribed_bc", beam(FREQ + """*STEP
*STEADY STATE DYNAMICS,SOLVER=ITERATIVE SCALING
2000.,20000.,3,1.
*MODAL DAMPING,RAYLEIGH
,,1000.,1.e-7
*BOUNDARY
CN7,2,2,0.001
""" + SSDOUT + "*END STEP\n"), B)
case("f_dyn_ssd_nonharmonic", beam(FREQ + """*AMPLITUDE,NAME=SAW
0.,0.,5.e-5,1.,1.e-4,0.
*STEP
*STEADY STATE DYNAMICS,HARMONIC=NO
5000.,20000.,4,1.,15,0.,1.e-4
*MODAL DAMPING,RAYLEIGH
,,5000.,0.
*CLOAD,AMPLITUDE=SAW
100,1,100.
""" + SSDOUT + "*NODE FILE,NSET=TIP\nU\n*END STEP\n"), B)
case("f_dyn_ssd_nonharm_direct", beam(FREQ + """*AMPLITUDE,NAME=SQ
0.,1.,4.9e-5,1.,5.1e-5,-1.,1.e-4,-1.
*STEP
*STEADY STATE DYNAMICS,HARMONIC=NO
10000.,10000.,2,1.,8,0.,1.e-4
*MODAL DAMPING
1,8,0.02
*CLOAD,AMPLITUDE=SQ
100,2,50.
""" + SSDOUT + "*END STEP\n"), B)
case("f_dyn_ssd_toomanydamp", beam(FREQ6 + """*STEP
*STEADY STATE DYNAMICS
12000.,14000.,3,3.
*MODAL DAMPING
1,20,0.02
*DLOAD
32,P2,1.
""" + SSDOUT + "*END STEP\n"), B)
case("f_dyn_ssd_nonharm_bc_err", beam(FREQ + """*AMPLITUDE,NAME=SQ
0.,1.,1.e-4,0.
*STEP
*STEADY STATE DYNAMICS,HARMONIC=NO
10000.,20000.,3,1.,8,0.,1.e-4
*MODAL DAMPING
1,8,0.02
*BOUNDARY,AMPLITUDE=SQ
CN7,1,1,0.001
""" + SSDOUT + "*END STEP\n"), B)
case("f_dyn_ssd_centrif_warn", beam(FREQ + """*STEP
*STEADY STATE DYNAMICS
11000.,15000.,3,3.
*MODAL DAMPING,RAYLEIGH
,,5000.,0.
*CLOAD
100,1,10.
*DLOAD
EALL,CENTRIF,1.e6,0.,0.,0.,1.,0.,0.
""" + SSDOUT + "*END STEP\n"), B)

# ---------------------------------------------------------------- *MODAL DYNAMIC
MDOUT = "*NODE PRINT,NSET=N1,FREQUENCY=5\nU\n"
case("f_dyn_md_deltmx", beam(FREQ + """*AMPLITUDE,NAME=RAMP
0.,0.,2.e-4,1.,1.e-3,1.
*STEP,INC=1000
*MODAL DYNAMIC,DIRECT=NO,DELTMX=0.5
1.e-5,1.e-3,1.e-7,5.e-5
*MODAL DAMPING
1,10,0.02
*CLOAD,AMPLITUDE=RAMP
100,1,100.
""" + MDOUT + "*END STEP\n"), B)
case("f_dyn_md_steady", beam(FREQ + """*STEP,INC=1000
*MODAL DYNAMIC,STEADY STATE
2.e-6,1.e-2
*MODAL DAMPING
1,10,0.1
*CLOAD
100,2,100.
*NODE PRINT,NSET=N1,FREQUENCY=50
U
*END STEP
"""), B)
case("f_dyn_md_basemotion", beam(FREQ + """*AMPLITUDE,NAME=SHAKE
0.,0.,1.e-4,0.01,2.e-4,0.,3.e-4,-0.01,4.e-4,0.
*STEP,INC=1000
*MODAL DYNAMIC
2.e-6,4.e-4
*MODAL DAMPING,RAYLEIGH
,,5000.,0.
*BASE MOTION,DOF=1,AMPLITUDE=SHAKE,TYPE=DISPLACEMENT
*NODE PRINT,NSET=N1,FREQUENCY=20
U
*END STEP
"""), B)
case("f_dyn_md_prescribed", beam(FREQ + """*AMPLITUDE,NAME=PUL
0.,0.,1.e-4,1.,2.e-4,0.
*STEP,INC=1000
*MODAL DYNAMIC
2.e-6,3.e-4
*MODAL DAMPING,RAYLEIGH
,,0.,1.e-7
*BOUNDARY,AMPLITUDE=PUL
CN7,2,2,0.001
*NODE PRINT,NSET=N1,FREQUENCY=10
U
*NODE FILE,NSET=TIP,FREQUENCY=30
U
*END STEP
"""), B)
case("f_dyn_md_prescribed_direct", beam(FREQ + """*AMPLITUDE,NAME=PUL
0.,0.,1.e-4,1.,2.e-4,0.
*STEP,INC=1000
*MODAL DYNAMIC
2.e-6,3.e-4
*MODAL DAMPING
1,10,0.02
*BOUNDARY,AMPLITUDE=PUL
CN7,2,2,0.001
*END STEP
"""), B)
# frequency in a first job, initial velocity in the second (reads the copied .eig)
(HERE / "f_dyn_md_ic_freq.inp").write_text(beam(FREQ))
case("f_dyn_md_initvel", beam("""*NSET,NSET=NALL,GENERATE
1,261
*INITIAL CONDITIONS,TYPE=VELOCITY
NALL,1,100.
*STEP,INC=1000
*MODAL DYNAMIC
2.e-6,2.e-4
*MODAL DAMPING
1,10,0.01
*NODE PRINT,NSET=N1,FREQUENCY=10
U,V
*END STEP
"""), B + ["f_dyn_md_ic_freq.inp"],
     steps=[{"job": "f_dyn_md_ic_freq"}, {"copy": ["f_dyn_md_ic_freq.eig", "f_dyn_md_initvel.eig"]},
            {"job": "f_dyn_md_initvel"}])
case("f_dyn_md_dload_amp", beam(FREQ + """*AMPLITUDE,NAME=SINE,DEFINITION=TABULAR
0.,0.,5.e-5,1.,1.e-4,0.,1.5e-4,-1.,2.e-4,0.
*STEP,INC=1000
*MODAL DYNAMIC,SOLVER=SPOOLES
5.e-6,4.e-4
*MODAL DAMPING
1,5,0.05
6,10,0.1
*DLOAD,AMPLITUDE=SINE
32,P2,1.
*NODE PRINT,NSET=N1,FREQUENCY=8
U
*EL PRINT,ELSET=EALL,FREQUENCY=40,TOTALS=ONLY
ELSE
*END STEP
"""), B)
case("f_dyn_md_noeig_err", beam("""*STEP,INC=1000
*MODAL DYNAMIC
1.e-5,1.e-4
*CLOAD
100,1,1.
*END STEP
"""), B)

# ---------------------------------------------------------------- *DYNAMIC (direct integration)
case("f_dyn_dyn_implicit_rayleigh", beam("""*AMPLITUDE,NAME=STEPA
0.,0.,1.e-5,1.,1.e-3,1.
*STEP,INC=1000
*DYNAMIC,ALPHA=-0.3
1.e-5,2.e-4
*CLOAD,AMPLITUDE=STEPA
100,1,100.
*NODE PRINT,NSET=N1
U
*END STEP
""", head="*DAMPING,ALPHA=2000.,BETA=1.e-7\n"), B)
case("f_dyn_dyn_implicit_direct", beam("""*STEP,INC=1000
*DYNAMIC,DIRECT,ALPHA=-0.05
5.e-6,1.e-4
*CLOAD
100,2,100.
*NODE PRINT,NSET=N1,FREQUENCY=4
U,V
*END STEP
"""), B)
case("f_dyn_dyn_explicit_alpha", beam("""*STEP,INC=10000
*DYNAMIC,EXPLICIT,DIRECT
5.e-8,2.e-5
*CLOAD
100,1,100.
*NODE PRINT,NSET=N1,FREQUENCY=100
U
*END STEP
""", head="*DAMPING,ALPHA=5000.,BETA=0.\n"), B)
case("f_dyn_dyn_explicit_beta_err", beam("""*STEP,INC=10000
*DYNAMIC,EXPLICIT
5.e-8,1.e-6
*CLOAD
100,1,100.
*END STEP
""", head="*DAMPING,ALPHA=0.,BETA=1.e-7\n"), B)

# ---------------------------------------------------------------- *GREEN
case("f_dyn_green_beam", beam("""*STEP
*GREEN
*CLOAD
100,1,1.
100,2,1.
40,3,1.
*NODE PRINT,NSET=N1
U
*EL PRINT,ELSET=EALL,TOTALS=ONLY
ELSE
*END STEP
"""), B)
case("f_dyn_green_storage", beam("""*STEP
*GREEN,STORAGE=YES,SOLVER=ITERATIVE SCALING
*CLOAD,OMEGA0=1.e3
100,1,1.
*NODE PRINT,NSET=TIP
U
*NODE FILE
U
*END STEP
"""), B)

# ---------------------------------------------------------------- substructures
SUBGEN = """*STEP
*SUBSTRUCTURE GENERATE
*RETAINED NODAL DOFS
TIP,1,3
*SUBSTRUCTURE MATRIX OUTPUT,STIFFNESS=YES,OUTPUT FILE=MATRIX,FILE NAME=tipsuper
*END STEP
"""
case("f_dyn_sub_matrix", beam(SUBGEN), B)
case("f_dyn_sub_userdef", beam("""*STEP
*SUBSTRUCTURE GENERATE,SOLVER=SPOOLES
*RETAINED NODAL DOFS,SORTED=NO
100,1,3
40,2
5,1,2
*SUBSTRUCTURE MATRIX OUTPUT,STIFFNESS=YES,OUTPUT FILE=USER DEFINED,FILE NAME=tipuser
*END STEP
"""), B)
tipnodes = []
for line in (HERE / "beam.inc").read_text().split("*ELEMENT")[0].splitlines()[1:]:
    f = line.split(",")
    if len(f) >= 4 and float(f[3]) > 7.99:
        tipnodes.append(line)
(HERE / "f_dyn_sub_gen.inp").write_text(beam(SUBGEN.replace("tipsuper", "tipsuper")))
case("f_dyn_sub_assemble", "*HEADING\nsuperelement of the beam retained at the tip\n*NODE,NSET=TIP\n"
     + "\n".join(tipnodes) + """
*NSET,NSET=N1
100
*MATRIX ASSEMBLE,NAME=TIPS,STIFFNESS FILE=tipsuper.mtx
*STEP
*STATIC
*CLOAD
100,1,10.
100,2,10.
*NODE PRINT,NSET=TIP
U
*NODE PRINT,NSET=N1,TOTALS=ONLY
RF
*END STEP
""", B + ["f_dyn_sub_gen.inp"],
     steps=[{"job": "f_dyn_sub_gen"}, {"job": "f_dyn_sub_assemble"}])
case("f_dyn_sub_assemble_noname_err", "*HEADING\nmissing name\n*NODE\n1,0.,0.,0.\n"
     "*MATRIX ASSEMBLE,STIFFNESS FILE=x.mtx\n*STEP\n*STATIC\n*END STEP\n")
# ---------------------------------------------------------------- complex frequency
ROT = "*DLOAD\nEALL,CENTRIF,1.e9,0.,0.,0.,0.,1.,0.\n"
case("f_dyn_cf_coriolis_preload", beam("""*STEP,NLGEOM
*STATIC
0.5,1.
""" + ROT + """*NODE PRINT,NSET=N1
U
*END STEP
*STEP,PERTURBATION
*FREQUENCY,STORAGE=YES
8
*END STEP
*STEP,PERTURBATION
*COMPLEX FREQUENCY,CORIOLIS
6
*NODE FILE
U
*END STEP
"""), B)
case("f_dyn_cf_coriolis_noperturb", beam(FREQ + """*STEP
*COMPLEX FREQUENCY,CORIOLIS,STORAGE=YES
8
""" + ROT.replace("1.e9", "4.e8") + """*NODE PRINT,NSET=N1
U
*END STEP
"""), B)
case("f_dyn_cf_perturb_mismatch_err", beam(FREQ + """*STEP,PERTURBATION
*COMPLEX FREQUENCY,CORIOLIS
4
""" + ROT + "*END STEP\n"), B)
case("f_dyn_cf_noparam_err", beam(FREQ + """*STEP
*COMPLEX FREQUENCY
4
*END STEP
"""), B)
GEN = "".join(f"{i},{j},({v})\n" for i, j, v in [
    (1, 1, "1.e6,2.e5"), (2, 2, "-5.e5,1.e5"), (1, 2, "3.e5,0."), (2, 1, "-3.e5,0."),
    (3, 3, "2.e6,-4.e5"), (4, 4, "1.e5,1.e5"), (5, 5, "0.,3.e5"), (6, 6, "8.e5,0.")])
case("f_dyn_cf_flutter_genforce", beam(FREQ6 + """*STEP
*COMPLEX FREQUENCY,FLUTTER
6
*NODE PRINT,NSET=N1
U
*END STEP
"""), B, files={"f_dyn_cf_flutter_genforce_genforce": GEN})
FORCE = ""
for m in range(6):
    if m:
        FORCE += "**\n"
    FORCE += f"100,{100.*(m+1)},{20.*m},{-50.},{10.},0.,0.\n40,0.,0.,{30.*m},{-5.},1.,0.5\n"
case("f_dyn_cf_flutter_force", beam(FREQ6 + """*STEP
*COMPLEX FREQUENCY,FLUTTER
6
*NODE FILE
U
*END STEP
"""), B, files={"f_dyn_cf_flutter_force_force": FORCE})
case("f_dyn_cf_flutter_nofile_err", beam(FREQ6 + """*STEP
*COMPLEX FREQUENCY,FLUTTER
6
*END STEP
"""), B)

# ---------------------------------------------------------------- cyclic symmetry
case("f_dyn_cyc_freq_nd_range", seg("""*STEP
*FREQUENCY
4
*SELECT CYCLIC SYMMETRY MODES,NMIN=0,NMAX=3
*NODE PRINT,NSET=NOUT
U
*END STEP
"""), S)
case("f_dyn_cyc_freq_default_nd", seg("""*STEP
*FREQUENCY
2
*SELECT CYCLIC SYMMETRY MODES
*END STEP
""", csm="*CYCLIC SYMMETRY MODEL,N=12,NGRAPH=12\n0.,0.,0.,1.,0.,0.\n"), S)
case("f_dyn_cyc_oversample", seg("""*STEP
*FREQUENCY
3
*SELECT CYCLIC SYMMETRY MODES,NMIN=1,NMAX=2
*NODE FILE
U
*END STEP
""", csm="*CYCLIC SYMMETRY MODEL,N=24,NPHYS=12,NGRAPH=2,CHECK=NO,TIE=T1\n0.,0.,0.,1.,0.,0.\n"), S)
case("f_dyn_cyc_fractional_n", seg("""*STEP
*FREQUENCY
3
*SELECT CYCLIC SYMMETRY MODES,NMIN=1,NMAX=1
*END STEP
""", csm="*CYCLIC SYMMETRY MODEL,N=12.5,CHECK=NO\n0.,0.,0.,1.,0.,0.\n"), S)
case("f_dyn_cyc_ngraph_elset", seg("""*ELSET,ELSET=ESUB,GENERATE
1,40
*STEP
*FREQUENCY
2
*SELECT CYCLIC SYMMETRY MODES,NMIN=3,NMAX=3
*NODE FILE
U
*EL FILE
S
*END STEP
""", csm="*CYCLIC SYMMETRY MODEL,N=12,NGRAPH=3,ELSET=Eall,FOO=1\n0.,0.,0.,1.,0.,0.\n"), S)
case("f_dyn_cyc_ngraph_warn", seg("""*STEP
*FREQUENCY
2
*SELECT CYCLIC SYMMETRY MODES,NMIN=2,NMAX=2
*END STEP
""", csm="*CYCLIC SYMMETRY MODEL,N=12,NGRAPH=20\n0.,0.,0.,1.,0.,0.\n"), S)
case("f_dyn_cyc_wrongn_err", seg(FREQ, csm="*CYCLIC SYMMETRY MODEL,N=10\n0.,0.,0.,1.,0.,0.\n"), S)
case("f_dyn_cyc_non_err", seg(FREQ, csm="*CYCLIC SYMMETRY MODEL,NGRAPH=2\n0.,0.,0.,1.,0.,0.\n"), S)
case("f_dyn_cyc_ssd", seg("""*STEP
*FREQUENCY,STORAGE=YES
4
*SELECT CYCLIC SYMMETRY MODES,NMIN=0,NMAX=3
*END STEP
*STEP
*STEADY STATE DYNAMICS
1.e4,1.e6,3,2.
*MODAL DAMPING
1,40,0.02
*DLOAD,SECTOR=1
25,P6,100.
*DLOAD,SECTOR=3
37,P6,50.
*NODE PRINT,NSET=NOUT
U
*END STEP
""", csm="*CYCLIC SYMMETRY MODEL,N=12,NGRAPH=3\n0.,0.,0.,1.,0.,0.\n"), S)
case("f_dyn_cyc_ssd_struct", seg("""*STEP
*FREQUENCY,STORAGE=YES
3
*SELECT CYCLIC SYMMETRY MODES,NMIN=2,NMAX=2
*END STEP
*STEP
*STEADY STATE DYNAMICS
1.e5,1.e6,3,2.
*DLOAD
25,P6,100.
*NODE PRINT,NSET=NOUT
U
*END STEP
""", mat=SEGMAT.replace("*DENSITY", "*DAMPING,STRUCTURAL=0.02\n*DENSITY")), S)
case("f_dyn_cyc_md", seg("""*AMPLITUDE,NAME=PUL
0.,0.,2.e-6,1.,4.e-6,0.,1.e-5,0.
*STEP
*FREQUENCY,STORAGE=YES
4
*SELECT CYCLIC SYMMETRY MODES,NMIN=0,NMAX=2
*END STEP
*STEP,INC=1000
*MODAL DYNAMIC
5.e-7,1.e-5
*MODAL DAMPING
1,40,0.05
*DLOAD,SECTOR=2,AMPLITUDE=PUL
25,P6,100.
*NODE PRINT,NSET=NOUT,FREQUENCY=4
U
*END STEP
""", csm="*CYCLIC SYMMETRY MODEL,N=12,NGRAPH=2\n0.,0.,0.,1.,0.,0.\n"), S)
case("f_dyn_cyc_green", seg("""*STEP
*GREEN
*CLOAD
1,1,1.
1,2,1.
*SELECT CYCLIC SYMMETRY MODES,NMIN=0,NMAX=0
*NODE PRINT,NSET=NOUT
U
*END STEP
"""), S)
case("f_dyn_cyc_flutter", seg("""*STEP
*FREQUENCY,STORAGE=YES
4
*SELECT CYCLIC SYMMETRY MODES,NMIN=2,NMAX=2
*END STEP
*STEP
*COMPLEX FREQUENCY,FLUTTER
4
*NODE PRINT,NSET=NOUT
U
*END STEP
"""), S, files={"f_dyn_cyc_flutter_genforce": "".join(
    f"{i},{i},({1.e9*i},{2.e8*(-1)**i})\n" for i in range(1, 5)) + "1,2,(1.e8,0.)\n2,1,(-1.e8,0.)\n"})
case("f_dyn_cyc_coriolis_err", seg("""*STEP
*FREQUENCY,STORAGE=YES
2
*SELECT CYCLIC SYMMETRY MODES,NMIN=1,NMAX=1
*END STEP
*STEP
*COMPLEX FREQUENCY,CORIOLIS
2
*DLOAD
Eall,CENTRIF,1.e6,0.,0.,0.,1.,0.,0.
*END STEP
"""), S)
case("f_dyn_cyc_ssd_bc_err", seg("""*STEP
*FREQUENCY,STORAGE=YES
2
*SELECT CYCLIC SYMMETRY MODES,NMIN=1,NMAX=1
*END STEP
*STEP
*STEADY STATE DYNAMICS
1.e4,1.e6,2,1.
*BOUNDARY
Nfix,1,1,0.001
*END STEP
"""), S)


# ---------------------------------------------------------------- second batch
case("f_dyn_ssd_freefree_rayleigh", beam("""*STEP
*FREQUENCY,STORAGE=YES
10
*END STEP
*STEP
*STEADY STATE DYNAMICS
8000.,16000.,3,2.
*MODAL DAMPING,RAYLEIGH
,,1000.,1.e-7
*CLOAD
100,1,10.
5,1,-10.
""" + SSDOUT + "*END STEP\n", bc=""), B)
case("f_dyn_md_gravity_cholesky", beam(FREQ + """*STEP,INC=1000
*MODAL DYNAMIC,SOLVER=ITERATIVE CHOLESKY
5.e-6,2.e-4
*MODAL DAMPING
1,10,0.03
*DLOAD
EALL,GRAV,9810.,1.,0.,0.
*CLOAD
100,1,20.
*NODE PRINT,NSET=N1,FREQUENCY=10
U
*END STEP
"""), B)
case("f_dyn_md_unknownsolver_bm", beam(FREQ + """*AMPLITUDE,NAME=ACC
0.,0.,5.e-5,1.e5,1.e-4,0.
*STEP,INC=1000
*MODAL DYNAMIC,SOLVER=FOO
5.e-6,2.e-4
*MODAL DAMPING
1,10,0.03
*BASE MOTION,DOF=3,AMPLITUDE=ACC,TYPE=DISPLACEMENT
*NODE PRINT,NSET=N1,FREQUENCY=10
U
*END STEP
"""), B)
case("f_dyn_md_variable_bc_err", beam(FREQ + """*AMPLITUDE,NAME=PUL
0.,0.,1.e-4,1.,2.e-4,0.
*STEP,INC=1000
*MODAL DYNAMIC,DIRECT=NO,DELTMX=1.
1.e-5,3.e-4
*MODAL DAMPING,RAYLEIGH
,,0.,1.e-7
*BOUNDARY,AMPLITUDE=PUL
CN7,1,1,0.001
*END STEP
"""), B)
case("f_dyn_dyn_alpha_clamp", beam("""*STEP,INC=1000
*DYNAMIC,ALPHA=-0.5
2.e-5,1.e-4,1.e-7,1.e-5
*CLOAD
100,1,100.
*NODE PRINT,NSET=N1
U
*END STEP
*STEP,INC=1000
*DYNAMIC,ALPHA=0.2,DIRECT
1.e-5,1.e-4
*CLOAD
100,1,0.
*NODE PRINT,NSET=N1
U
*END STEP
"""), B)
case("f_dyn_cf_perturb_mismatch2_err", beam("""*STEP,NLGEOM
*STATIC
1.,1.
""" + ROT + """*END STEP
*STEP,PERTURBATION
*FREQUENCY,STORAGE=YES
6
*END STEP
*STEP
*COMPLEX FREQUENCY,CORIOLIS
4
*END STEP
"""), B)
case("f_dyn_cyc_flutter_elset", seg("""*STEP
*FREQUENCY,STORAGE=YES
6
*SELECT CYCLIC SYMMETRY MODES,NMIN=1,NMAX=1
*END STEP
*STEP
*COMPLEX FREQUENCY,FLUTTER
6
*NODE FILE
U
*END STEP
""", csm="*CYCLIC SYMMETRY MODEL,N=12,NGRAPH=2,ELSET=Eall\n0.,0.,0.,1.,0.,0.\n"), S,
     files={"f_dyn_cyc_flutter_elset_genforce": "".join(
         f"{i},{i},({5.e10*i},{-3.e9*i})\n" for i in range(1, 7)) + "2,3,(2.e9,1.e9)\n3,2,(-2.e9,1.e9)\n"})
case("f_dyn_cyc_selmodes_warn", seg("""*STEP
*FREQUENCY
2
*SELECT CYCLIC SYMMETRY MODES,NMIN=-1,NMAX=1,BAR=2
*END STEP
""", csm="*CYCLIC SYMMETRY MODEL,N=12,NGRAPH=0\n0.,0.,0.,1.,0.,0.\n"), S)
case("f_dyn_cyc_selmodes_err", seg("""*STEP
*FREQUENCY
2
*SELECT CYCLIC SYMMETRY MODES,NMIN=4,NMAX=2
*END STEP
"""), S)
case("f_dyn_cyc_md_nodefile", seg("""*STEP
*FREQUENCY,STORAGE=YES
3
*SELECT CYCLIC SYMMETRY MODES,NMIN=1,NMAX=4
*END STEP
*STEP,INC=1000
*MODAL DYNAMIC,DIRECT=NO,DELTMX=50.
2.e-7,8.e-6,1.e-9,1.e-6
*MODAL DAMPING,RAYLEIGH
,,1.e4,0.
*CLOAD,SECTOR=1
1,1,10.
*NODE PRINT,NSET=NOUT,FREQUENCY=5
U
*NODE FILE,NSET=NOUT,FREQUENCY=10
U
*END STEP
""", csm="*CYCLIC SYMMETRY MODEL,N=12,NGRAPH=12\n0.,0.,0.,1.,0.,0.\n"), S)
case("f_dyn_cyc_ssd_nonharm", seg("""*AMPLITUDE,NAME=SQ
0.,1.,4.9e-6,1.,5.1e-6,0.,1.e-5,0.
*STEP
*FREQUENCY,STORAGE=YES
3
*SELECT CYCLIC SYMMETRY MODES,NMIN=0,NMAX=2
*END STEP
*STEP
*STEADY STATE DYNAMICS,HARMONIC=NO
1.e5,1.e5,2,1.,10,0.,1.e-5
*MODAL DAMPING,RAYLEIGH
,,5000.,0.
*DLOAD,SECTOR=1,AMPLITUDE=SQ
25,P6,100.
*NODE PRINT,NSET=NOUT
U
*END STEP
"""), S)

with open(HERE / "cases.jsonl", "w") as f:
    for c in CASES:
        f.write(json.dumps(c) + "\n")
print(len(CASES), "cases")
