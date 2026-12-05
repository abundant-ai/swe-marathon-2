#!/usr/bin/env python3
"""Generate the contact/constraint feature decks and cases.jsonl.

    python3 gen.py            (writes decks/*.inp and cases.jsonl next to this file)

Every deck is self-contained. Case ids: f_con_<name>; deck file decks/<id>.inp.
"""
import json, os, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from mesh import Mesh, block, block2d, nset_text, elset_text, surf_text, nsurf_text  # noqa: E402
import math

DECKS = HERE / "decks"
CASES = []

STEEL = """*MATERIAL,NAME=STEEL
*ELASTIC
210000.,0.3
*DENSITY
7.85E-9
*EXPANSION
1.2E-5
*CONDUCTIVITY
50.
*SPECIFIC HEAT
4.6E8
"""


def add(name, text, extra=None, steps=None):
    cid = "f_con_" + name
    # output requests appended after the last step belong inside it
    k = text.rfind("*END STEP\n")
    if k >= 0 and text[k + 10:].strip() and "*STEP" not in text[k + 10:]:
        text = text[:k] + text[k + 10:] + "*END STEP\n"
    DECKS.mkdir(exist_ok=True)
    (DECKS / (cid + ".inp")).write_text(text)
    c = {"id": cid, "family": "contact", "inputs": ["decks/%s.inp" % cid] + (extra or [])}
    if steps:
        c["steps"] = steps
    CASES.append(c)


# ---------------------------------------------------------------------------
# two blocks: master (bottom) and slave (top), quarter model or half model
# ---------------------------------------------------------------------------
def twoblocks(et_m="C3D8", et_s="C3D8", nm=(4, 4, 2), ns=(3, 3, 2), gap=0.0, sym="xy",
              slave_w=0.6, master_w=1.0, tilt=0.0, curved=0.0, sec2=False):
    m = Mesh()
    A = block(m, 0, master_w, 0, master_w, 0, 0.5, *nm, etype=et_m, elset="EMAST")

    def xf(x, y, z):
        # optional tilt (rotation of the slave about the y axis would break the
        # symmetry planes; tilt raises the slave bottom linearly in x instead) and curvature
        dz = tilt * x + curved * (x * x + y * y)
        if z < 0.5 + gap + 1e-9:
            return x, y, z + dz
        return x, y, z + dz * (1.0 - (z - 0.5 - gap) / 0.5)
    B = block(m, 0, slave_w, 0, slave_w, 0.5 + gap, 1.0 + gap, *ns, etype=et_s,
              elset="ESLAV", xfun=xf if (tilt or curved) else None)
    t = "*HEADING\nTwo blocks in contact\n" + m.text()
    t += "*ELSET,ELSET=EALL\nEMAST,ESLAV\n"
    t += nset_text("NBOT", A["nodes"]["zmin"])
    t += nset_text("NTOP", B["nodes"]["zmax"])
    t += nset_text("NSLAVE", B["nodes"]["zmin"])
    t += nset_text("NMTOP", A["nodes"]["zmax"])
    if "x" in sym:
        t += nset_text("NSYMX", A["nodes"]["xmin"] + B["nodes"]["xmin"])
    if "y" in sym:
        t += nset_text("NSYMY", A["nodes"]["ymin"] + B["nodes"]["ymin"])
    t += surf_text("SMAST", A["faces"]["S2"])
    t += surf_text("SSLAV", B["faces"]["S1"])
    t += nsurf_text("SSLAVN", B["nodes"]["zmin"])
    t += surf_text("STOP", B["faces"]["S2"])
    t += STEEL
    if sec2:
        t += "*MATERIAL,NAME=ALU\n*ELASTIC\n70000.,0.33\n*DENSITY\n2.7E-9\n*EXPANSION\n2.3E-5\n*CONDUCTIVITY\n200.\n*SPECIFIC HEAT\n9.E8\n"
        t += "*SOLID SECTION,ELSET=EMAST,MATERIAL=STEEL\n*SOLID SECTION,ELSET=ESLAV,MATERIAL=ALU\n"
    else:
        t += "*SOLID SECTION,ELSET=EALL,MATERIAL=STEEL\n"
    bc = "*BOUNDARY\nNBOT,3,3\n"
    if "x" in sym:
        bc += "NSYMX,1,1\n"
    if "y" in sym:
        bc += "NSYMY,2,2\n"
    return t, bc, A, B


def contact_deck(name, ctype="NODE TO SURFACE", pair_opts="", behavior="LINEAR\n1.E7,1.,", friction=None,
                 extra_inter="", slave="SSLAV", steps=None, et_m="C3D8", et_s="C3D8", gap=0.0,
                 sym="xy", top="disp", dz=-0.002, model_extra="", fix_top_xy=False, **kw):
    t, bc, A, B = twoblocks(et_m, et_s, gap=gap, sym=sym, **kw)
    t += bc
    if sym == "":
        t += "NBOT,1,2\n"
    if fix_top_xy:
        t += "NTOP,1,2\n"
    t += "*CONTACT PAIR,INTERACTION=SI1,TYPE=%s%s\n%s,SMAST\n" % (ctype, pair_opts, slave)
    t += "*SURFACE INTERACTION,NAME=SI1\n"
    if behavior is not None:
        b, data = behavior.split("\n", 1)
        t += "*SURFACE BEHAVIOR,PRESSURE-OVERCLOSURE=%s\n%s\n" % (b, data) if data else \
            "*SURFACE BEHAVIOR,PRESSURE-OVERCLOSURE=%s\n" % b
    if friction is not None:
        t += "*FRICTION\n%s\n" % friction
    t += extra_inter
    t += model_extra
    if steps is None:
        load = ("*BOUNDARY\nNTOP,3,3,%g\n" % dz) if top == "disp" else ("*DLOAD\nSTOP_EL,P2,%g\n" % top)
        steps = ["*STEP,NLGEOM\n*STATIC\n0.25,1.\n%s" % load + OUT + "*END STEP\n"]
    for s in steps:
        t += s
    add(name, t)


OUT = """*NODE PRINT,NSET=NTOP,TOTALS=ONLY
RF
*NODE PRINT,NSET=NSLAVE
U
*EL PRINT,ELSET=ESLAV
S
*CONTACT PRINT
CSTR,CDIS
*NODE FILE
U
*EL FILE
S
*CONTACT FILE
CDIS,CSTR
"""
OUT_NTS = OUT.replace("CSTR,CDIS\n", "CSTR,CDIS,CELS,CNUM\n")
OUT_F2F = OUT.replace("CSTR,CDIS\n", "CSTR,CDIS\n*CONTACT PRINT,SLAVE=SSLAV,MASTER=SMAST\nCF,CFN,CFS\n")


def press_step(dz, out=OUT, inc="0.25,1.,1.E-5,1.", extra="", head="*STEP,NLGEOM\n*STATIC\n"):
    return head + inc + "\n*BOUNDARY\nNTOP,3,3,%g\n" % dz + extra + out + "*END STEP\n"


def slide_step(dz, dx, out=OUT, inc="0.1,1.,1.E-5,0.2", extra=""):
    return ("*STEP,NLGEOM,INC=200\n*STATIC\n%s\n*BOUNDARY\nNTOP,3,3,%g\nNTOP,1,1,%g\n" % (inc, dz, dx)
            + extra + out + "*END STEP\n")


def gen_contact():
    # ---- node-to-surface penalty contact ----
    contact_deck("nts_linear", "NODE TO SURFACE", behavior="LINEAR\n1.E7,1.,10.",
                 steps=[press_step(-0.002, OUT_NTS)])
    contact_deck("nts_linear_default", "NODE TO SURFACE", behavior="LINEAR\n",
                 steps=[press_step(-0.002, OUT_NTS)])
    contact_deck("nts_smallsliding", "NODE TO SURFACE", ",SMALL SLIDING", behavior="LINEAR\n5.E6,0.1",
                 steps=[press_step(-0.002, OUT_NTS)])
    contact_deck("nts_nodal_slave", "NODE TO SURFACE", behavior="LINEAR\n1.E7,1.", slave="SSLAVN",
                 steps=[press_step(-0.002, OUT_NTS)])
    contact_deck("nts_exponential_gap", "NODE TO SURFACE", behavior="EXPONENTIAL\n1.E-3,10.", gap=0.0005,
                 steps=[press_step(-0.003, OUT_NTS)])
    contact_deck("nts_tabular", "NODE TO SURFACE",
                 behavior="TABULAR\n0.,0.\n100.,1.E-5\n1000.,5.E-5\n20000.,1.E-3",
                 steps=[press_step(-0.002, OUT_NTS)])
    contact_deck("nts_hard", "NODE TO SURFACE", behavior="HARD\n", steps=[press_step(-0.002, OUT_NTS)])
    contact_deck("nts_adjust_value", "NODE TO SURFACE", ",ADJUST=0.001", behavior="LINEAR\n1.E7,1.",
                 gap=0.0004, steps=[press_step(-0.001, OUT_NTS)])
    contact_deck("nts_adjust_nset", "NODE TO SURFACE", ",ADJUST=NSLAVE", behavior="LINEAR\n1.E7,1.",
                 gap=0.0004, steps=[press_step(-0.001, OUT_NTS)])
    contact_deck("nts_friction_slide", "NODE TO SURFACE", behavior="LINEAR\n1.E7,1.", friction="0.2,1.E5",
                 sym="y", steps=[press_step(-0.002, OUT_NTS), slide_step(-0.002, 0.01, OUT_NTS)])
    contact_deck("nts_curved_punch", "NODE TO SURFACE", behavior="EXPONENTIAL\n2.E-4,50.", curved=0.01,
                 friction="0.1,2.E5", sym="xy", ns=(4, 4, 2), steps=[press_step(-0.004, OUT_NTS, inc="0.1,1.,1.E-5,0.2")])
    # ---- face-to-face penalty contact ----
    contact_deck("sts_linear", "SURFACE TO SURFACE", behavior="LINEAR\n1.E6",
                 steps=[press_step(-0.002, OUT_F2F)])
    contact_deck("sts_exponential", "SURFACE TO SURFACE", behavior="EXPONENTIAL\n1.E-3,10.", gap=0.0003,
                 steps=[press_step(-0.003, OUT_F2F)])
    contact_deck("sts_tabular", "SURFACE TO SURFACE",
                 behavior="TABULAR\n0.,0.\n200.,2.E-5\n2000.,1.E-4\n50000.,2.E-3",
                 steps=[press_step(-0.002, OUT_F2F)])
    contact_deck("sts_tied", "SURFACE TO SURFACE", behavior="TIED\n1.E6", friction="0.3,1.E6",
                 gap=0.0001, sym="y", steps=[press_step(0.002, OUT_F2F), slide_step(0.0, 0.003, OUT_F2F)])
    contact_deck("sts_hard_quad", "SURFACE TO SURFACE", behavior="HARD\n", et_m="C3D20R", et_s="C3D20",
                 nm=(3, 3, 1), ns=(2, 2, 1), steps=[press_step(-0.002, OUT_F2F)])
    contact_deck("sts_friction_slide", "SURFACE TO SURFACE", behavior="LINEAR\n1.E6", friction="0.25,1.E5",
                 sym="y", steps=[press_step(-0.002, OUT_F2F), slide_step(-0.002, 0.02, OUT_F2F)])
    contact_deck("sts_smallsliding_warn", "SURFACE TO SURFACE", ",SMALL SLIDING", behavior="LINEAR\n1.E6",
                 steps=[press_step(-0.002, OUT_F2F)])
    contact_deck("sts_clearance", "SURFACE TO SURFACE", behavior="LINEAR\n1.E6",
                 model_extra="*CLEARANCE,MASTER=SMAST,SLAVE=SSLAV,VALUE=0.0005\n",
                 steps=[press_step(-0.003, OUT_F2F)])
    contact_deck("sts_tilted_c3d8i", "SURFACE TO SURFACE", behavior="LINEAR\n2.E6", et_m="C3D8I",
                 et_s="C3D8I", tilt=0.002, friction="0.15,1.E5", steps=[press_step(-0.003, OUT_F2F, inc="0.2,1.,1.E-5,0.5")])
    # ---- mortar contact ----
    OUT_M = OUT
    contact_deck("mortar_hard", "MORTAR", behavior=None, steps=[press_step(-0.002, OUT_M)])
    contact_deck("mortar_linear", "MORTAR", behavior="LINEAR\n1.E8", steps=[press_step(-0.002, OUT_M)])
    contact_deck("mortar_exponential", "MORTAR", behavior="EXPONENTIAL\n1.E-2,0.1",
                 steps=[press_step(-0.002, OUT_M)])
    contact_deck("mortar_friction_slide", "MORTAR", behavior="LINEAR\n1.E6", friction="0.2,1.E5", sym="y",
                 steps=[press_step(-0.002, OUT_M), slide_step(-0.002, 0.01, OUT_M)])
    contact_deck("mortar_hard_friction_xy", "MORTAR", behavior=None, friction="0.3,1.E5", sym="xy",
                 steps=[press_step(-0.002, OUT_M)])
    contact_deck("mortar_quad", "MORTAR", behavior="LINEAR\n1.E6", et_m="C3D20", et_s="C3D20",
                 nm=(3, 3, 1), ns=(2, 2, 1), steps=[press_step(-0.002, OUT_M)])
    contact_deck("mortar_tied", "MORTAR", behavior="TIED\n1.E6", friction="0.3,1.E6", sym="y",
                 steps=[press_step(0.001, OUT_M), slide_step(0.0, 0.002, OUT_M)])
    contact_deck("mortar_clearance", "MORTAR", behavior=None,
                 model_extra="*CLEARANCE,MASTER=SMAST,SLAVE=SSLAV,VALUE=0.0005\n",
                 steps=[press_step(-0.003, OUT_M)])
    contact_deck("mortar_nosym_topxy", "MORTAR", behavior=None, sym="", fix_top_xy=True,
                 steps=[press_step(-0.002, OUT_M)])
    contact_deck("mortar_curved_two_mat", "MORTAR", behavior="LINEAR\n1.E6", friction="0.1,1.E5",
                 curved=0.01, sec2=True, ns=(4, 4, 2), steps=[press_step(-0.004, OUT_M, inc="0.1,1.,1.E-5,0.2")])


# ---------------------------------------------------------------------------
# thermal contact, dynamics, step-level changes, input errors
# ---------------------------------------------------------------------------
OUT_TH = """*NODE PRINT,NSET=NSLAVE
U,NT
*NODE PRINT,NSET=NTOP,TOTALS=ONLY
RF,RFL
*CONTACT PRINT
CSTR,CDIS
*NODE FILE
U,NT
*CONTACT FILE
CDIS,CSTR
"""


def thermal_deck(name, ctype, behavior, gapcon, friction=None, heatgen=None, proc="coupled",
                 dz=-0.002, dx=0.0, et="C3D8", sym="xy", pair_opts="", ttop=200.):
    t, bc, A, B = twoblocks(et, et, sym=sym)
    t += bc
    t += "*CONTACT PAIR,INTERACTION=SI1,TYPE=%s%s\nSSLAV,SMAST\n" % (ctype, pair_opts)
    t += "*SURFACE INTERACTION,NAME=SI1\n"
    b, data = behavior.split("\n", 1)
    t += "*SURFACE BEHAVIOR,PRESSURE-OVERCLOSURE=%s\n%s\n" % (b, data) if data else \
        "*SURFACE BEHAVIOR,PRESSURE-OVERCLOSURE=%s\n" % b
    if friction:
        t += "*FRICTION\n%s\n" % friction
    t += "*GAP CONDUCTANCE\n%s\n" % gapcon
    if heatgen:
        t += "*GAP HEAT GENERATION\n%s\n" % heatgen
    t += "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,20.\n"
    if proc == "coupled":
        t += "*STEP,NLGEOM,INC=200\n*COUPLED TEMPERATURE-DISPLACEMENT\n0.1,1.,1.E-5,0.25\n"
    elif proc == "steady":
        t += "*STEP,NLGEOM,INC=200\n*COUPLED TEMPERATURE-DISPLACEMENT,STEADY STATE\n0.25,1.,1.E-5,0.5\n"
    elif proc == "uncoupled":
        t += "*STEP,NLGEOM,INC=200\n*UNCOUPLED TEMPERATURE-DISPLACEMENT\n0.1,1.,1.E-5,0.25\n"
    t += "*BOUNDARY\nNBOT,11,11,20.\nNTOP,11,11,%g\nNTOP,3,3,%g\n" % (ttop, dz)
    if dx:
        t += "NTOP,1,1,%g\n" % dx
    t += OUT_TH + "*END STEP\n"
    add(name, t)


def heat_only_deck(name, ctype, behavior, gapcon, gap=0.0):
    """pure *HEAT TRANSFER across a contact pair (contact springs from the initial geometry)"""
    t, bc, A, B = twoblocks("C3D8", "C3D8", gap=gap, sym="")
    t = t.replace("*ELASTIC\n210000.,0.3\n", "*ELASTIC\n210000.,0.3\n")
    t += "*CONTACT PAIR,INTERACTION=SI1,TYPE=%s\nSSLAV,SMAST\n" % ctype
    t += "*SURFACE INTERACTION,NAME=SI1\n"
    b, data = behavior.split("\n", 1)
    t += "*SURFACE BEHAVIOR,PRESSURE-OVERCLOSURE=%s\n%s\n" % (b, data) if data else \
        "*SURFACE BEHAVIOR,PRESSURE-OVERCLOSURE=%s\n" % b
    t += "*GAP CONDUCTANCE\n%s\n" % gapcon
    t += "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,0.\n"
    t += "*STEP\n*HEAT TRANSFER,STEADY STATE\n*BOUNDARY\nNBOT,11,11,0.\nNTOP,11,11,100.\n"
    t += "*NODE PRINT,NSET=NSLAVE\nNT\n*NODE PRINT,NSET=NTOP,TOTALS=ONLY\nRFL\n*NODE FILE\nNT\n*END STEP\n"
    add(name, t)


def dyn_deck(name, ctype, behavior, damping, friction=None, et="C3D8", gap=0.0, sym="xy",
             proc="*DYNAMIC\n1.E-5,2.E-4,1.E-9,1.E-5", dz=-0.002, dx=0.0, v0=None):
    """implicit dynamics: the top of the slave block is driven down along a ramp (or, with v0,
    the free slave block flies onto the master)"""
    t, bc, A, B = twoblocks(et, et, gap=gap, sym=sym)
    t += bc
    if sym == "":
        t += "NBOT,1,2\n"
    t += "*CONTACT PAIR,INTERACTION=SI1,TYPE=%s\nSSLAV,SMAST\n" % ctype
    t += "*SURFACE INTERACTION,NAME=SI1\n"
    b, data = behavior.split("\n", 1)
    t += "*SURFACE BEHAVIOR,PRESSURE-OVERCLOSURE=%s\n%s\n" % (b, data) if data else \
        "*SURFACE BEHAVIOR,PRESSURE-OVERCLOSURE=%s\n" % b
    if friction:
        t += "*FRICTION\n%s\n" % friction
    if damping:
        t += damping
    t += "*AMPLITUDE,NAME=RAMP\n0.,0.,2.E-4,1.\n"
    if v0 is not None:
        t += "*INITIAL CONDITIONS,TYPE=VELOCITY\n"
        for n in sorted(B["nodes"]["all"]):
            t += "%d,3,%g\n" % (n, v0)
    t += "*STEP,NLGEOM,INC=5000\n" + proc + "\n"
    if v0 is None:
        t += "*BOUNDARY,AMPLITUDE=RAMP\nNTOP,3,3,%g\n" % dz
        if dx:
            t += "NTOP,1,1,%g\n" % dx
    t += ("*NODE PRINT,NSET=NTOP,FREQUENCY=5\nU\n*NODE PRINT,NSET=NTOP,TOTALS=ONLY,FREQUENCY=5\nRF\n"
          "*CONTACT PRINT,FREQUENCY=5\nCSTR\n*NODE FILE,FREQUENCY=5\nU,V\n*END STEP\n")
    add(name, t)


def gen_contact2():
    # thermal contact
    thermal_deck("th_sts_gapcon_table", "SURFACE TO SURFACE", "LINEAR\n1.E6",
                 "1.E-2,0.,20.\n5.E-2,100.,20.\n2.E-1,1000.,20.\n2.E-2,0.,300.\n1.E-1,100.,300.\n4.E-1,1000.,300.",
                 proc="steady")
    thermal_deck("th_sts_gapcon_transient", "SURFACE TO SURFACE", "LINEAR\n1.E6",
                 "1.E-2,0.,20.\n5.E-2,100.,20.\n2.E-1,1000.,20.\n2.E-2,0.,300.\n1.E-1,100.,300.\n4.E-1,1000.,300.",
                 ttop=40.)
    thermal_deck("th_nts_gapcon_tabular", "NODE TO SURFACE",
                 "TABULAR\n0.,0.\n100.,1.E-5\n1000.,5.E-5\n20000.,1.E-3", "5.E-2,,", proc="steady")
    thermal_deck("th_nts_exp_gapcon", "NODE TO SURFACE", "EXPONENTIAL\n1.E-3,10.",
                 "1.E-2,0.,20.\n1.E-1,500.,20.", proc="steady")
    thermal_deck("th_sts_frictional_heating", "SURFACE TO SURFACE", "LINEAR\n1.E6", "1.E-1,,",
                 friction="0.3,1.E5", heatgen="0.9,0.5,-1.", sym="y", dx=0.02)
    thermal_deck("th_sts_heatgen_velocity", "SURFACE TO SURFACE", "LINEAR\n1.E6", "1.E-1,,",
                 friction="0.3,1.E5", heatgen="0.8,0.3,1000.", sym="y", dx=0.005, proc="uncoupled")
    thermal_deck("th_sts_tied", "SURFACE TO SURFACE", "TIED\n1.E6", "2.E-1,,", friction="0.3,1.E6",
                 dz=0.001)
    heat_only_deck("ht_nts_gapcon", "NODE TO SURFACE", "LINEAR\n1.E7,1.", "1.E-1,,")
    heat_only_deck("ht_sts_tied_gapcon", "SURFACE TO SURFACE", "TIED\n1.E6", "5.E-2,0.,0.\n5.E-2,0.,100.",
                   gap=0.001)
    # implicit dynamics with contact damping
    D = "*DYNAMIC\n2.E-6,4.E-5"
    dyn_deck("dyn_sts_damping_tangent", "SURFACE TO SURFACE", "LINEAR\n1.E6",
             "*CONTACT DAMPING,TANGENT FRACTION=0.5\n1.E-2\n", friction="0.2,1.E5", gap=0.0005, v0=-200.,
             proc=D)
    dyn_deck("dyn_sts_damping", "SURFACE TO SURFACE", "LINEAR\n1.E6", "*CONTACT DAMPING\n5.E-3\n",
             gap=0.0005, v0=-200., proc=D)
    dyn_deck("dyn_massless_explicit", "MASSLESS", "LINEAR\n1.E7,1.", None, sym="", gap=0.0001, v0=-100.,
             proc="*DYNAMIC,EXPLICIT\n2.E-8,4.E-6")

    # step-level changes of the interaction
    base_steps = [press_step(-0.001, OUT_F2F)]
    contact_deck("change_surface_behavior", "SURFACE TO SURFACE", behavior="LINEAR\n1.E6",
                 steps=base_steps + ["*STEP,NLGEOM\n*STATIC\n0.5,1.\n*CHANGE SURFACE BEHAVIOR,INTERACTION=SI1\n"
                                     "*SURFACE BEHAVIOR,PRESSURE-OVERCLOSURE=LINEAR\n1.E5\n"
                                     "*BOUNDARY\nNTOP,3,3,-0.002\n" + OUT_F2F + "*END STEP\n"])
    contact_deck("change_friction", "NODE TO SURFACE", behavior="LINEAR\n1.E7,1.", friction="0.1,1.E5",
                 sym="y", steps=[press_step(-0.002, OUT_NTS), slide_step(-0.002, 0.005, OUT_NTS),
                                 "*STEP,NLGEOM,INC=200\n*STATIC\n0.1,1.,1.E-5,0.2\n*CHANGE FRICTION,INTERACTION=SI1\n"
                                 "*FRICTION\n0.5,1.E5\n*BOUNDARY\nNTOP,3,3,-0.002\nNTOP,1,1,0.01\n"
                                 + OUT_NTS + "*END STEP\n"])
    contact_deck("change_contact_type_massless", "NODE TO SURFACE", behavior="LINEAR\n1.E7,1.", sym="",
                 fix_top_xy=True,
                 steps=[press_step(-0.001, OUT_NTS + "*EL PRINT,ELSET=ESLAV,TOTALS=ONLY\nELSE\n"),
                        "*STEP,NLGEOM,INC=1000\n*DYNAMIC,EXPLICIT\n2.E-8,2.E-6\n*CHANGE CONTACT TYPE,TO MASSLESS\n"
                        "*BOUNDARY\nNTOP,3,3,-0.0012\n*NODE PRINT,NSET=NTOP,FREQUENCY=20\nU\n"
                        "*NODE PRINT,NSET=NSLAVE,FREQUENCY=50\nU\n*END STEP\n"])
    contact_deck("model_change_pair", "SURFACE TO SURFACE", behavior="LINEAR\n1.E6",
                 steps=["*STEP,NLGEOM\n*STATIC\n*MODEL CHANGE,TYPE=CONTACT PAIR,REMOVE\nSSLAV,SMAST\n"
                        "*BOUNDARY\nNTOP,3,3,-0.001\nNSLAVE,3,3,-0.001\n" + OUT + "*END STEP\n",
                        "*STEP,NLGEOM\n*STATIC\n0.25,1.,1.E-5,1.\n*MODEL CHANGE,TYPE=CONTACT PAIR,ADD\nSSLAV,SMAST\n"
                        "*BOUNDARY,OP=NEW\nNBOT,3,3\nNSYMX,1,1\nNSYMY,2,2\nNTOP,3,3,-0.002\n" + OUT_F2F + "*END STEP\n"])
    contact_deck("contact_output_options", "SURFACE TO SURFACE", behavior="LINEAR\n1.E6", friction="0.2,1.E5",
                 model_extra="*TIME POINTS,NAME=T1\n0.3,0.6\n",
                 steps=["*STEP,NLGEOM\n*STATIC\n0.1,1.,1.E-5,0.2\n*BOUNDARY\nNTOP,3,3,-0.002\n"
                        "*CONTACT OUTPUT,TIME POINTS=T1\nCDIS,CSTR,CELS\n"
                        "*CONTACT PRINT,TOTALS=YES,FREQUENCY=2\nCELS,CNUM\n"
                        "*CONTACT PRINT,SLAVE=SSLAV,MASTER=SMAST\nCF\n*END STEP\n"])
    contact_deck("contact_print_totals_only", "NODE TO SURFACE", behavior="LINEAR\n1.E7,1.",
                 steps=["*STEP,NLGEOM\n*STATIC\n0.5,1.\n*BOUNDARY\nNTOP,3,3,-0.002\n"
                        "*CONTACT PRINT,TOTALS=ONLY\nCELS\n*CONTACT FILE,CONTACT ELEMENTS\nCDIS\n*END STEP\n"])
    # two contact pairs sharing a master, mixed slave definitions
    contact_two_pairs()

    # input errors (the message is the point)
    err = lambda name, **kw: contact_deck("err_" + name, **kw)
    err("behavior_no_overclosure", behavior="BOGUS\n", steps=[press_step(-0.001)])
    err("exp_c0_zero", behavior="EXPONENTIAL\n0.,10.", steps=[press_step(-0.001)])
    err("pair_no_type", ctype="NODE TO SURFACE".replace("NODE TO SURFACE", "X") , steps=[press_step(-0.001)])
    err("pair_unknown_interaction", steps=[press_step(-0.001)],
        model_extra="*CONTACT PAIR,INTERACTION=NOPE,TYPE=NODE TO SURFACE\nSSLAV,SMAST\n")
    err("adjust_missing_nset", pair_opts=",ADJUST=NOSUCHSET", steps=[press_step(-0.001)])


def contact_two_pairs():
    m = Mesh()
    A = block(m, 0, 2.0, 0, 1.0, 0, 0.5, 8, 4, 2, etype="C3D8", elset="EMAST")
    B1 = block(m, 0, 0.6, 0, 0.6, 0.5, 1.0, 3, 3, 2, etype="C3D8", elset="ESL1")
    B2 = block(m, 1.2, 1.8, 0, 0.6, 0.5, 1.0, 2, 2, 1, etype="C3D20R", elset="ESL2")
    t = "*HEADING\nTwo punches on one foundation\n" + m.text()
    t += "*ELSET,ELSET=EALL\nEMAST,ESL1,ESL2\n"
    t += nset_text("NBOT", A["nodes"]["zmin"]) + nset_text("NTOP1", B1["nodes"]["zmax"])
    t += nset_text("NTOP2", B2["nodes"]["zmax"])
    t += nset_text("NSYMY", A["nodes"]["ymin"] + B1["nodes"]["ymin"] + B2["nodes"]["ymin"])
    t += nset_text("NSYMX", A["nodes"]["xmin"] + B1["nodes"]["xmin"])
    t += surf_text("SMAST", A["faces"]["S2"]) + surf_text("SS1", B1["faces"]["S1"])
    t += surf_text("SS2", B2["faces"]["S1"])
    t += STEEL + "*SOLID SECTION,ELSET=EALL,MATERIAL=STEEL\n"
    t += "*BOUNDARY\nNBOT,1,3\nNSYMY,2,2\nNSYMX,1,1\nNTOP2,1,1\n"
    t += ("*CONTACT PAIR,INTERACTION=SI1,TYPE=SURFACE TO SURFACE\nSS1,SMAST\n"
          "*CONTACT PAIR,INTERACTION=SI2,TYPE=SURFACE TO SURFACE\nSS2,SMAST\n"
          "*SURFACE INTERACTION,NAME=SI1\n*SURFACE BEHAVIOR,PRESSURE-OVERCLOSURE=LINEAR\n1.E6\n"
          "*SURFACE INTERACTION,NAME=SI2\n*SURFACE BEHAVIOR,PRESSURE-OVERCLOSURE=EXPONENTIAL\n1.E-3,5.\n"
          "*FRICTION\n0.2,1.E5\n")
    t += ("*STEP,NLGEOM\n*STATIC\n0.25,1.,1.E-5,1.\n*BOUNDARY\nNTOP1,3,3,-0.002\nNTOP2,3,3,-0.001\n"
          "*NODE PRINT,NSET=NTOP1,TOTALS=ONLY\nRF\n*NODE PRINT,NSET=NTOP2,TOTALS=ONLY\nRF\n"
          "*CONTACT PRINT,SLAVE=SS1,MASTER=SMAST\nCF,CFN\n*CONTACT PRINT,SLAVE=SS2,MASTER=SMAST\nCFS\n"
          "*CONTACT FILE\nCDIS,CSTR\n*EL FILE\nS\n*END STEP\n")
    add("sts_two_pairs_mixed", t)


# ---------------------------------------------------------------------------
# constraints: rigid bodies, couplings, MPCs, equations on a solid cantilever
# ---------------------------------------------------------------------------
def cant(etype="C3D8", nx=8, ny=2, nz=2, L=4.0):
    m = Mesh()
    b = block(m, 0, L, 0, 1, 0, 1, nx, ny, nz, etype=etype, elset="EALL")
    last = set(b["nodes"]["xmax"])
    xl = L - L / nx - 1e-9
    eend = [e for (et, es, e, con) in m.elems if all(m.nodes[n][0] >= xl for n in con)]
    nend_all = sorted({n for (et, es, e, con) in m.elems if e in eend for n in con})
    ref = m.nn + 1
    rot = m.nn + 2
    t = "*HEADING\nSolid cantilever, %s\n" % etype + m.text()
    t += "*NODE,NSET=NREF\n%d,%g,0.5,0.5\n*NODE,NSET=NROT\n%d,%g,0.,0.\n" % (ref, L + 0.5, rot, L + 1.0)
    t += nset_text("NFIX", b["nodes"]["xmin"]) + nset_text("NEND", b["nodes"]["xmax"])
    t += nset_text("NENDV", nend_all) + elset_text("EEND", eend)
    t += surf_text("SEND", b["faces"]["S4"]) + surf_text("SFIX", b["faces"]["S6"])
    t += surf_text("STOPF", b["faces"]["S2"])
    t += STEEL + "*SOLID SECTION,ELSET=EALL,MATERIAL=STEEL\n*BOUNDARY\nNFIX,1,3\n"
    return t, b, ref, rot, m


OUT_C = """*NODE PRINT,NSET=NREF
U
*NODE PRINT,NSET=NEND
U
*NODE PRINT,NSET=NFIX,TOTALS=ONLY
RF
*SECTION PRINT,SURFACE=SFIX,NAME=SP1
SOF,SOM
*NODE FILE
U
*EL FILE
S
"""


def static(body, nl=False, inc=""):
    return ("*STEP%s\n*STATIC\n%s" % (",NLGEOM" if nl else "", inc + "\n" if inc else "") + body + OUT_C
            + "*END STEP\n")


def mpc_lines(name, nodes):
    """*MPC data: name plus at most 15 entries on the first line, 16 on the following ones"""
    first, rest = nodes[:15], nodes[15:]
    s = name + "," + ",".join(str(n) for n in first)
    while rest:
        s += ",\n" + ",".join(str(n) for n in rest[:16])
        rest = rest[16:]
    return s + "\n"


def gen_constraints():
    # ---- *RIGID BODY ----
    t, b, ref, rot, m = cant()
    add("rb_nset_ref_rot", t + "*RIGID BODY,NSET=NEND,REF NODE=%d,ROT NODE=%d\n" % (ref, rot)
        + static("*CLOAD\n%d,3,-1000.\n%d,1,500.\n" % (ref, rot), nl=True)
        + "*NODE PRINT,NSET=NROT\nU\n")
    t, b, ref, rot, m = cant("C3D20", 4, 2, 2)
    add("rb_elset_default_nodes", t + "*RIGID BODY,ELSET=EEND\n"
        + static("*DLOAD\n" + "".join("%d,P2,-2.\n" % e for e, f in b["faces"]["S2"]), nl=True, inc="0.25,1."))
    for et in ("C3D10", "C3D4", "C3D6", "C3D15", "C3D8R"):
        t, b, ref, rot, m = cant(et, 6, 2, 2)
        add("rb_elset_%s_rotation" % et.lower(), t + "*RIGID BODY,ELSET=EEND,REF NODE=%d,ROT NODE=%d\n" % (ref, rot)
            + static("*BOUNDARY\n%d,1,1,0.05\n%d,1,3,0.\n%d,2,3,0.\n" % (rot, ref, rot), nl=True, inc="0.5,1.")
            + "*NODE PRINT,NSET=NROT\nU,RF\n")
    t, b, ref, rot, m = cant()
    # rigid body made of a generated node set; reference node inside the body
    n0 = min(b["nodes"]["xmax"])
    add("rb_nset_generate_refnode_member", t + "*NSET,NSET=NRB,GENERATE\n%d,%d,9\n" % (n0, max(b["nodes"]["xmax"]))
        + "*RIGID BODY,NSET=NRB,REF NODE=%d\n" % max(b["nodes"]["xmax"])
        + static("*CLOAD\n%d,2,200.\n" % max(b["nodes"]["xmax"]), nl=True))
    add("warn_rb_no_set", t + "*RIGID BODY,REF NODE=%d\n" % ref + static("*CLOAD\n%d,3,-1.\n" % ref))
    add("warn_rb_undefined_set", t + "*RIGID BODY,NSET=NOPE,REF NODE=%d\n" % ref + static("*CLOAD\n%d,3,-1.\n" % ref))
    # two rigid bodies, one loaded by the other through the beam
    t, b, ref, rot, m = cant()
    add("rb_two_bodies_large_rotation", t.replace("*BOUNDARY\nNFIX,1,3\n", "")
        + "*NODE,NSET=NREF0\n%d,-0.5,0.5,0.5\n*NODE,NSET=NROT0\n%d,-1.,0.,0.\n" % (m.nn + 3, m.nn + 4)
        + "*RIGID BODY,NSET=NFIX,REF NODE=%d,ROT NODE=%d\n" % (m.nn + 3, m.nn + 4)
        + "*RIGID BODY,NSET=NEND,REF NODE=%d,ROT NODE=%d\n" % (ref, rot)
        + "*BOUNDARY\n%d,1,3\n%d,1,3\n" % (m.nn + 3, m.nn + 4)
        + static("*BOUNDARY\n%d,3,3,0.3\n%d,1,1,0.2\n" % (ref, rot), nl=True, inc="0.1,1.,1.E-5,0.25")
        + "*NODE PRINT,NSET=NROT\nU,RF\n")

    # ---- *COUPLING, *KINEMATIC ----
    t, b, ref, rot, m = cant()
    add("kin_all_dofs_force_moment", t + "*COUPLING,REF NODE=%d,SURFACE=SEND,CONSTRAINT NAME=C1\n*KINEMATIC\n1,3\n" % ref
        + static("*CLOAD\n%d,2,100.\n%d,3,-300.\n%d,4,50.\n" % (ref, ref, ref)))
    add("kin_cyl_torsion", t + "*ORIENTATION,NAME=OCYL,SYSTEM=CYLINDRICAL\n0.,0.5,0.5,1.,0.5,0.5\n"
        "*COUPLING,REF NODE=%d,SURFACE=SEND,CONSTRAINT NAME=C1,ORIENTATION=OCYL\n*KINEMATIC\n2\n" % ref
        + static("*BOUNDARY\n%d,4,4,0.01\n" % ref))
    add("kin_rect_orient_partial", t + "*ORIENTATION,NAME=OR1\n0.,1.,0.,0.,0.,1.\n"
        "*COUPLING,REF NODE=%d,SURFACE=SEND,CONSTRAINT NAME=C1,ORIENTATION=OR1\n*KINEMATIC\n1\n3\n" % ref
        + static("*CLOAD\n%d,3,-400.\n%d,1,100.\n" % (ref, ref)))
    add("kin_refnode_nset_nlgeom", t + "*COUPLING,REF NODE=NREF,SURFACE=SEND,CONSTRAINT NAME=C1\n*KINEMATIC\n1,3\n"
        + static("*BOUNDARY\n%d,3,3,-0.2\n%d,5,5,0.\n" % (ref, ref), nl=True))
    for et in ("C3D20", "C3D10", "C3D4", "C3D6", "C3D15"):
        t, b, ref, rot, m = cant(et, 4, 1, 1)
        add("kin_surface_%s" % et.lower(), t + "*COUPLING,REF NODE=%d,SURFACE=SEND,CONSTRAINT NAME=C1\n*KINEMATIC\n1,3\n" % ref
            + static("*CLOAD\n%d,3,-100.\n%d,4,20.\n" % (ref, ref)))
        add("dist_surface_%s" % et.lower(), t + "*COUPLING,REF NODE=%d,SURFACE=SEND,CONSTRAINT NAME=C1\n*DISTRIBUTING\n1,6\n" % ref
            + static("*CLOAD\n%d,3,-100.\n%d,4,20.\n%d,5,10.\n" % (ref, ref, ref)))
    # ---- *COUPLING, *DISTRIBUTING ----
    t, b, ref, rot, m = cant()
    add("dist_force_moment", t + "*COUPLING,REF NODE=%d,SURFACE=SEND,CONSTRAINT NAME=D1\n*DISTRIBUTING\n1,6\n" % ref
        + static("*CLOAD\n%d,1,1000.\n%d,2,50.\n%d,3,-200.\n%d,4,30.\n%d,5,40.\n%d,6,-20.\n" % ((ref,) * 6)))
    add("dist_forces_only", t + "*COUPLING,REF NODE=%d,SURFACE=SEND,CONSTRAINT NAME=D1\n*DISTRIBUTING\n1,3\n" % ref
        + static("*CLOAD\n%d,3,-200.\n" % ref))
    add("dist_orientation_moment", t + "*ORIENTATION,NAME=OR1,SYSTEM=RECTANGULAR\n0.,1.,0.,0.,0.,1.\n"
        "*COUPLING,REF NODE=%d,SURFACE=SEND,CONSTRAINT NAME=D1,ORIENTATION=OR1\n*DISTRIBUTING\n4,4\n" % ref
        + static("*CLOAD\n%d,4,25.\n%d,1,-100.\n" % (ref, ref)))
    add("err_kinematic_without_coupling", t + "*KINEMATIC\n1,3\n" + static("*CLOAD\n%d,3,-200.\n" % ref))
    # ---- *DISTRIBUTING COUPLING ----
    nodes = b["nodes"]["xmax"]
    add("distcoup_weights", t + "*ELEMENT,TYPE=DCOUP3D,ELSET=EDC\n%d,%d\n" % (m.ne + 1, ref)
        + "*DISTRIBUTING COUPLING,ELSET=EDC\n" + "".join("%d,%g\n" % (n, 1.0 + 0.5 * (i % 3)) for i, n in enumerate(nodes))
        + static("*CLOAD\n%d,3,-300.\n%d,2,100.\n" % (ref, ref)))
    add("distcoup_nset_displacement", t + "*ELEMENT,TYPE=DCOUP3D,ELSET=EDC\n%d,%d\n" % (m.ne + 1, ref)
        + "*DISTRIBUTING COUPLING,ELSET=EDC\nNEND,1.\n"
        + static("*BOUNDARY\n%d,3,3,-0.05\n" % ref) + "*NODE PRINT,NSET=NREF\nRF\n")

    # ---- *MPC ----
    t, b, ref, rot, m = cant()
    ends = sorted(b["nodes"]["xmax"], key=lambda n: (m.nodes[n][2], m.nodes[n][1]))
    # plane-defining nodes first: three corners of the end face
    pl = [ends[0], ends[2], ends[6]] + [n for n in ends if n not in (ends[0], ends[2], ends[6])]
    add("mpc_plane_nset", t + nset_text("NPL", pl, keep_order=True) + "*MPC\nPLANE,NPL\n"
        + static("*CLOAD\n%d,3,-100.\n%d,1,50.\n" % (ends[0], ends[-1]), nl=True))
    add("mpc_plane_list", t + "*MPC\nPLANE," + ",".join(str(n) for n in pl[:9]) + "\n"
        + static("*CLOAD\n%d,1,80.\n" % ends[4], nl=True))
    mids = sorted(b["nodes"]["xmax"], key=lambda n: (m.nodes[n][1], m.nodes[n][2]))
    line = [n for n in b["nodes"]["all"] if abs(m.nodes[n][1] - 0.5) < 1e-9 and abs(m.nodes[n][2] - 0.5) < 1e-9]
    line = sorted(line, key=lambda n: m.nodes[n][0])
    add("mpc_straight", t + "*MPC\nSTRAIGHT," + ",".join(str(n) for n in line[1:] + []) + "\n"
        + static("*CLOAD\n%d,3,-200.\n" % line[-1], nl=True))
    add("mpc_beam", t + "*MPC\nBEAM,%d,%d\n" % (ends[0], ends[-1])
        + static("*BOUNDARY\n%d,3,3,0.2\n" % ends[0], nl=True, inc="0.25,1."))
    add("mpc_meanrot_boundary", t + "*NODE,NSET=NMR\n%d,1.,0.,0.\n" % (m.nn + 3)
        + "*MPC\n" + mpc_lines("MEANROT", [n for n in ends for _ in range(3)] + [m.nn + 3])
        + static("*BOUNDARY\n%d,1,1,0.02\n" % (m.nn + 3)) + "*NODE PRINT,NSET=NMR\nU,RF\n")
    add("mpc_meanrot_torque", t + "*NODE,NSET=NMR\n%d,0.,0.,1.\n" % (m.nn + 3)
        + "*MPC\n" + mpc_lines("MEANROT", [n for n in ends for _ in range(3)] + [m.nn + 3])
        + static("*CLOAD\n%d,1,300.\n" % (m.nn + 3), nl=True) + "*NODE PRINT,NSET=NMR\nU\n")
    tipc = ends[len(ends) // 2]
    d0 = line[1]
    dd = (m.nodes[tipc][0] - m.nodes[d0][0]) + 0.02
    add("mpc_dist_limit", t + "*NODE,NSET=NDIST\n%d,%g,0.,0.\n" % (m.nn + 3, dd)
        + "*MPC\nDIST,%d,%d,%d,%d,%d,%d,%d\n" % (d0, d0, d0, tipc, tipc, tipc, m.nn + 3)
        + static("*BOUNDARY\n%d,1,1,0.\n*CLOAD\n%d,1,20000.\n" % (m.nn + 3, tipc), nl=True, inc="0.1,1.,1.E-5,0.2")
        + "*NODE PRINT,NSET=NDIST\nRF\n")
    add("err_mpc_unknown_type", t + "*MPC\nWOBBLE,%d,%d\n" % (ends[0], ends[1]) + static("*CLOAD\n%d,3,-1.\n" % ends[0]))

    # ---- *EQUATION ----
    t, b, ref, rot, m = cant()
    eq = "*EQUATION\n"
    for n in ends:
        eq += "2\n%d,3,1.,%d,3,-1.\n" % (n, ref)
    add("equation_list_terms", t + eq + "*EQUATION\n3\n%d,2,1.,%d,2,-0.5,%d,2,-0.5\n" % (ends[1], ends[0], ends[2])
        + static("*CLOAD\n%d,3,-500.\n" % ref) + "*NODE PRINT,NSET=NREF\nRF\n".replace("RF", "U"))
    add("equation_nset_dependent", t + nset_text("NDEP", [n for n in ends if n != ends[0]])
        + "*EQUATION\n2\nNDEP,1,1.,%d,1,-1.\n" % ends[0]
        + "*EQUATION\n5\n%d,3,1.,%d,3,-0.25,%d,3,-0.25,%d,3,-0.25,\n%d,3,-0.25\n" % (ref, ends[0], ends[2], ends[6], ends[8])
        + static("*CLOAD\n%d,1,300.\n%d,3,-100.\n" % (ends[0], ends[4])))
    add("equation_remove_step2", t + eq
        + static("*CLOAD\n%d,3,-500.\n" % ref)
        + "*STEP\n*STATIC\n*EQUATION,REMOVE\n%d,3,3\n%d,1,3\n" % (ends[0], ends[1])
        + "*CLOAD,OP=NEW\n%d,3,-500.\n" % ref + OUT_C + "*END STEP\n")
    add("equation_remove_all_step2", t + eq
        + static("*CLOAD\n%d,3,-500.\n" % ref)
        + "*STEP\n*STATIC\n*EQUATION,REMOVE ALL\n*BOUNDARY\n%d,1,3\n*CLOAD,OP=NEW\n%d,3,-100.\n" % (ref, ends[4])
        + OUT_C + "*END STEP\n")
    add("err_equation_bad_dof", t + "*EQUATION\n2\n%d,9,1.,%d,3,-1.\n" % (ends[0], ref) + static("*CLOAD\n%d,3,-5.\n" % ref))
    # temperature equation in heat transfer
    th = t.replace("*BOUNDARY\nNFIX,1,3\n", "")
    add("equation_temperature_dof", th + "*EQUATION\n2\n%d,11,1.,%d,11,-1.\n" % (ends[0], ends[-1])
        + "*EQUATION\n2\n%d,11,1.,%d,11,-1.\n" % (ends[2], ends[6])
        + "*STEP\n*HEAT TRANSFER,STEADY STATE\n*BOUNDARY\nNFIX,11,11,100.\n*CFLUX\n%d,11,-50.\n" % ends[4]
        + "*NODE PRINT,NSET=NEND\nNT\n*NODE PRINT,NSET=NFIX,TOTALS=ONLY\nRFL\n*END STEP\n")


def gen_ties():
    def stack(et_lo, et_up, n_lo=(3, 3, 1), n_up=(4, 4, 2), gap=0.0, upw=1.0):
        m = Mesh()
        A = block(m, 0, 1, 0, 1, 0, 0.5, *n_lo, etype=et_lo, elset="ELO")
        B = block(m, 0, upw, 0, upw, 0.5 + gap, 1.0 + gap, *n_up, etype=et_up, elset="EUP")
        t = "*HEADING\nTwo tied blocks\n" + m.text() + "*ELSET,ELSET=EALL\nELO,EUP\n"
        t += nset_text("NBOT", A["nodes"]["zmin"]) + nset_text("NTOP", B["nodes"]["zmax"])
        t += nset_text("NIF", B["nodes"]["zmin"])
        t += surf_text("SLO", A["faces"]["S2"]) + surf_text("SUP", B["faces"]["S1"])
        t += nsurf_text("SUPN", B["nodes"]["zmin"]) + surf_text("STOP", B["faces"]["S2"])
        t += STEEL + "*SOLID SECTION,ELSET=EALL,MATERIAL=STEEL\n"
        return t, A, B, m
    OUT_T = ("*NODE PRINT,NSET=NIF\nU\n*NODE PRINT,NSET=NBOT,TOTALS=ONLY\nRF\n*EL PRINT,ELSET=EUP\nS\n"
             "*NODE FILE\nU\n*EL FILE\nS\n")
    shear = ("*STEP\n*STATIC\n*BOUNDARY\nNBOT,1,3\nNTOP,1,1,0.002\nNTOP,2,2,0.001\nNTOP,3,3,-0.001\n"
             + OUT_T + "*END STEP\n")
    t, A, B, m = stack("C3D20", "C3D8")
    add("tie_c3d20_master_c3d8_slave", t + "*TIE,NAME=T1\nSUP,SLO\n" + shear)
    t, A, B, m = stack("C3D8", "C3D20R", n_lo=(5, 5, 1), n_up=(2, 2, 1))
    add("tie_quadratic_slave", t + "*TIE,NAME=T1\nSUP,SLO\n" + shear)
    t, A, B, m = stack("C3D8", "C3D8", n_up=(4, 4, 2))
    add("tie_nodal_slave", t + "*TIE,NAME=T1\nSUPN,SLO\n" + shear)
    t, A, B, m = stack("C3D8", "C3D8", gap=0.002)
    add("tie_adjust_no_tolerance", t + "*TIE,NAME=T1,POSITION TOLERANCE=0.01,ADJUST=NO\nSUP,SLO\n" + shear)
    add("tie_adjust_default_gap", t + "*TIE,NAME=T1,POSITION TOLERANCE=0.01\nSUP,SLO\n" + shear)
    t, A, B, m = stack("C3D8", "C3D8", gap=0.05)
    add("tie_out_of_tolerance", t + "*TIE,NAME=T1,POSITION TOLERANCE=0.01\nSUP,SLO\n" + shear,
        )
    t, A, B, m = stack("C3D8", "C3D10", n_up=(3, 3, 2))
    add("tie_tet_slave", t + "*TIE,NAME=T1\nSUP,SLO\n" + shear)
    t, A, B, m = stack("C3D10", "C3D8", n_lo=(2, 2, 1), n_up=(3, 3, 2))
    add("tie_tet_master", t + "*TIE,NAME=T1\nSUP,SLO\n" + shear)
    t, A, B, m = stack("C3D15", "C3D6", n_lo=(2, 2, 1), n_up=(3, 3, 2))
    add("tie_wedges", t + "*TIE,NAME=T1\nSUP,SLO\n" + shear)
    t, A, B, m = stack("C3D4", "C3D20", n_lo=(3, 3, 2), n_up=(2, 2, 1), upw=0.8)
    add("tie_partial_overlap", t + "*TIE,NAME=T1\nSUP,SLO\n" + shear)
    t, A, B, m = stack("C3D8", "C3D8")
    add("tie_heat_transfer", t + "*TIE,NAME=T1\nSUP,SLO\n"
        + "*STEP\n*HEAT TRANSFER,STEADY STATE\n*BOUNDARY\nNBOT,11,11,0.\nNTOP,11,11,100.\n"
        "*NODE PRINT,NSET=NIF\nNT\n*NODE PRINT,NSET=NTOP,TOTALS=ONLY\nRFL\n*END STEP\n")
    add("tie_frequency", t + "*TIE,NAME=T1\nSUP,SLO\n*BOUNDARY\nNBOT,1,3\n"
        + "*STEP\n*FREQUENCY\n6\n*NODE FILE\nU\n*END STEP\n")
    add("tie_coupled_thermal", t + "*TIE,NAME=T1\nSUP,SLO\n*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,20.\n"
        + "*STEP\n*COUPLED TEMPERATURE-DISPLACEMENT,STEADY STATE\n*BOUNDARY\nNBOT,1,3\nNBOT,11,11,20.\nNTOP,11,11,120.\n"
        "*NODE PRINT,NSET=NIF\nU,NT\n*END STEP\n")
    add("err_tie_missing_surface", t + "*TIE,NAME=T1\nSUP,NOSUCH\n" + shear)
    add("err_tie_no_name", t + "*TIE\nSUP,SLO\n" + shear)
    add("warn_tie_two_lines", t + "*TIE,NAME=T1\nSUP,SLO\nSUPN,SLO\n" + shear)


def gen_springs():
    """block on springs, gap elements, dashpots"""
    m = Mesh()
    B = block(m, 0, 1, 0, 1, 0.1, 0.6, 2, 2, 2, etype="C3D8", elset="EB")
    base = "*HEADING\nBlock on discrete supports\n" + m.text()
    bot = sorted(B["nodes"]["zmin"])
    gnd = []
    gt = "*NODE,NSET=NGND\n"
    for n in bot:
        x, y, z = m.nodes[n]
        gid = 1000 + n
        gnd.append(gid)
        gt += "%d,%g,%g,0.\n" % (gid, x, y)
    base += gt + nset_text("NBOTB", bot) + nset_text("NTOPB", B["nodes"]["zmax"]) + surf_text("STOPB", B["faces"]["S2"])
    base += STEEL + "*SOLID SECTION,ELSET=EB,MATERIAL=STEEL\n"
    OUT_S = ("*NODE PRINT,NSET=NBOTB\nU\n*NODE PRINT,NSET=NGND,TOTALS=ONLY\nRF\n*EL PRINT,ELSET=ESP\nS,E\n"
             "*NODE FILE\nU\n")

    def elems(typ, nodes2=True, start=500):
        s = "*ELEMENT,TYPE=%s,ELSET=ESP\n" % typ
        for i, (n, g) in enumerate(zip(bot, gnd)):
            s += ("%d,%d,%d\n" % (start + i, g, n)) if nodes2 else ("%d,%d\n" % (start + i, n))
        return s
    load = "*STEP,NLGEOM\n*STATIC\n0.25,1.\n*DLOAD\n" + "".join("%d,P2,%g\n" % (e, 20.) for e, f in B["faces"]["S2"])
    lat = "*CLOAD\n%d,1,5.\n" % B["nodes"]["zmax"][0]
    push = "*STEP,NLGEOM\n*STATIC\n0.25,1.\n*BOUNDARY\nNTOPB,3,3,-0.004\n"
    # GAPUNI
    add("gapuni_clearance", base + elems("GAPUNI") + "*GAP,ELSET=ESP\n0.002,0.,0.,1.\n"
        + "*BOUNDARY\nNGND,1,3\nNBOTB,1,2\n"
        + push + OUT_S.replace("*EL PRINT,ELSET=ESP\nS,E\n", "") + "*END STEP\n")
    add("gapuni_stiffness_tension", base + elems("GAPUNI") + "*GAP,ELSET=ESP\n-0.001,0.,0.,1.,,1.E5,1.E-3\n"
        + "*BOUNDARY\nNGND,1,3\nNBOTB,1,2\n" + push.replace("-0.004", "0.002") + OUT_S.replace("*EL PRINT,ELSET=ESP\nS,E\n", "")
        + "*END STEP\n")
    add("gapuni_inclined", base + elems("GAPUNI") + "*GAP,ELSET=ESP\n0.0,0.6,0.,0.8\n"
        + "*BOUNDARY\nNGND,1,3\nNBOTB,2,2\n" + push + "NTOPB,1,1,0.001\n" + OUT_S.replace("*EL PRINT,ELSET=ESP\nS,E\n", "") + "*END STEP\n")
    # SPRINGA linear / nonlinear with temperature
    add("springa_linear", base + elems("SPRINGA") + "*SPRING,ELSET=ESP\n\n1.E4\n"
        + "*BOUNDARY\nNGND,1,3\nNBOTB,1,2\n" + load + OUT_S + "*END STEP\n")
    add("springa_nonlinear_temperature", base + elems("SPRINGA")
        + "*SPRING,ELSET=ESP,NONLINEAR\n-100.,-0.01,20.\n0.,0.,20.\n100.,0.01,20.\n"
        "-50.,-0.01,200.\n0.,0.,200.\n50.,0.01,200.\n"
        + "*BOUNDARY\nNGND,1,3\nNBOTB,1,2\n*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,20.\nNGND,20.\n"
        + load.replace("P2,20", "P2,40") + "*TEMPERATURE\nNALL,110.\nNGND,110.\n" + OUT_S + "*END STEP\n")
    add("spring1_dofs", base + elems("SPRING1", nodes2=False) + "*SPRING,ELSET=ESP\n3\n2.E4\n"
        + "*ELEMENT,TYPE=SPRING1,ELSET=ESPX\n600,%d\n601,%d\n*SPRING,ELSET=ESPX\n1\n5.E3\n" % (bot[0], bot[-1])
        + "*BOUNDARY\nNBOTB,2,2\n" + load + lat + OUT_S + "*END STEP\n")
    add("spring2_orientation", base + elems("SPRING2") + "*ORIENTATION,NAME=OR1\n1.,1.,0.,-1.,1.,0.\n"
        + "*SPRING,ELSET=ESP,ORIENTATION=OR1\n3,3\n3.E4\n"
        + "*ELEMENT,TYPE=SPRING2,ELSET=ESPX\n600,%d,%d\n*SPRING,ELSET=ESPX,ORIENTATION=OR1\n1,1\n1.E4\n" % (gnd[0], bot[0])
        + "*ELEMENT,TYPE=SPRING2,ELSET=ESPY\n601,%d,%d\n*SPRING,ELSET=ESPY\n2,2\n1.E4\n" % (gnd[-1], bot[-1])
        + "*BOUNDARY\nNGND,1,3\n%d,2,2\n" % bot[1] + load + lat + OUT_S + "*END STEP\n")
    add("spring1_nonlinear", base + elems("SPRING1", nodes2=False)
        + "*SPRING,ELSET=ESP,NONLINEAR\n3\n-500.,-0.02\n-100.,-0.001\n0.,0.\n100.,0.001\n"
        + "*BOUNDARY\nNBOTB,1,2\n" + load + OUT_S + "*END STEP\n")
    # dashpots in a transient
    add("dashpota_generated_sets_temperature", base + elems("SPRINGA").replace("ELSET=ESP", "ELSET=ESPX")
        + "*ELSET,ELSET=ESP,GENERATE\n500,%d,1\n" % (500 + len(bot) - 1)
        + "*SPRING,ELSET=ESP\n\n1.E4,,20.\n2.E4,,200.\n"
        + elems("DASHPOTA", start=700).replace("ELSET=ESP", "ELSET=EDPX")
        + "*ELSET,ELSET=EDP,GENERATE\n700,%d,1\n" % (700 + len(bot) - 1)
        + "*DASHPOT,ELSET=EDP\n\n5.,,20.\n10.,,200.\n"
        + "*BOUNDARY\nNGND,1,3\nNBOTB,1,2\n*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,20.\nNGND,20.\n"
        + "*STEP\n*DYNAMIC\n1.E-4,1.E-2\n*TEMPERATURE\nNALL,110.\nNGND,110.\n*DLOAD\n"
        + "".join("%d,P2,%g\n" % (e, 20.) for e, f in B["faces"]["S2"])
        + "*NODE PRINT,NSET=NBOTB,FREQUENCY=10\nU,V\n*END STEP\n")
    add("dashpota_dynamic", base + elems("SPRINGA") + "*SPRING,ELSET=ESP\n\n1.E4\n"
        + elems("DASHPOTA", start=700).replace("ELSET=ESP", "ELSET=EDP") + "*DASHPOT,ELSET=EDP\n\n5.\n"
        + "*BOUNDARY\nNGND,1,3\nNBOTB,1,2\n*STEP\n*DYNAMIC\n1.E-4,1.E-2\n*DLOAD\n"
        + "".join("%d,P2,%g\n" % (e, 20.) for e, f in B["faces"]["S2"])
        + "*NODE PRINT,NSET=NBOTB,FREQUENCY=10\nU,V\n*END STEP\n")


# ---------------------------------------------------------------------------
# round 2: 2-D contact, element variety, cyclic ties, small option variants
# ---------------------------------------------------------------------------
def contact2d(name, et, ctype, behavior, friction=None, axi=False, gap=0.0, dy=-0.002, steps=None):
    m = Mesh()
    r0 = 0.2 if axi else 0.0
    A = block2d(m, r0, r0 + 2.0, 0, 1.0, 8, 4, etype=et, elset="EMAST")
    B = block2d(m, r0, r0 + 0.6, 1.0 + gap, 1.5 + gap, 4, 3, etype=et, elset="ESLAV")
    t = "*HEADING\n2-D punch, %s\n" % et + m.text() + "*ELSET,ELSET=EALL\nEMAST,ESLAV\n"
    t += nset_text("NBOT", A["nodes"]["ymin"]) + nset_text("NTOP", B["nodes"]["ymax"])
    t += nset_text("NSLAVE", B["nodes"]["ymin"])
    t += nset_text("NSYM", A["nodes"]["xmin"] + B["nodes"]["xmin"])
    t += surf_text("SMAST", A["faces"]["ymax"]) + surf_text("SSLAV", B["faces"]["ymin"])
    t += STEEL + "*SOLID SECTION,ELSET=EALL,MATERIAL=STEEL\n%s\n" % ("" if axi else "1.")
    t += "*BOUNDARY\nNBOT,2,2\n%s" % ("NBOT,1,1\n" if axi else "NSYM,1,1\n")
    if axi:
        t += "NTOP,1,1\n"
    t += "*CONTACT PAIR,INTERACTION=SI1,TYPE=%s\nSSLAV,SMAST\n*SURFACE INTERACTION,NAME=SI1\n" % ctype
    if behavior:
        b, data = behavior.split("\n", 1)
        t += "*SURFACE BEHAVIOR,PRESSURE-OVERCLOSURE=%s\n%s\n" % (b, data) if data else \
            "*SURFACE BEHAVIOR,PRESSURE-OVERCLOSURE=%s\n" % b
    if friction:
        t += "*FRICTION\n%s\n" % friction
    if steps is None:
        steps = ["*STEP,NLGEOM\n*STATIC\n0.25,1.,1.E-5,1.\n*BOUNDARY\nNTOP,2,2,%g\n" % dy + OUT + "*END STEP\n"]
    add(name, t + "".join(steps))


def ring_sector(et="C3D8", nr=3, nt=4, nz=2, ang=30.0, skew=0.0):
    m = Mesh()

    def f(r, th, z):
        r2 = r + skew * math.sin(math.pi * (r - 1.0)) * th / ang
        a = math.radians(th)
        return (r2 * math.cos(a), r2 * math.sin(a), z)
    b = block(m, 1.0, 2.0, 0.0, ang, 0.0, 0.5, nr, nt, nz, etype=et, elset="EALL", xfun=f)
    t = "*HEADING\nRing sector of %g degrees\n" % ang + m.text()
    # the dependent (left) side carries no SPC: its z-motion follows the right side
    t += nset_text("NBOT", [n for n in b["nodes"]["zmin"] if n not in set(b["nodes"]["ymin"])])
    t += nset_text("NLEFT", b["nodes"]["ymin"])
    t += nset_text("NRIGHT", b["nodes"]["ymax"]) + nset_text("NOUT", b["nodes"]["xmax"])
    t += surf_text("SLEFT", b["faces"]["S3"]) + surf_text("SRIGHT", b["faces"]["S5"])
    t += nsurf_text("SLEFTN", b["nodes"]["ymin"]) + nsurf_text("SRIGHTN", b["nodes"]["ymax"])
    t += STEEL + "*SOLID SECTION,ELSET=EALL,MATERIAL=STEEL\n*BOUNDARY\nNBOT,3,3\n"
    return t, b, m


def gen_round2():
    # 2-D contact
    contact2d("pe_nts_friction", "CPE4", "NODE TO SURFACE", "LINEAR\n1.E7,1.", friction="0.2,1.E5")
    contact2d("pe8_sts", "CPE8", "SURFACE TO SURFACE", "LINEAR\n1.E6")
    contact2d("ps_sts_exponential", "CPS4", "SURFACE TO SURFACE", "EXPONENTIAL\n1.E-3,10.", gap=0.0002)
    contact2d("cax8_sts_tabular", "CAX8R", "SURFACE TO SURFACE",
              "TABULAR\n0.,0.\n100.,1.E-5\n1000.,5.E-5\n20000.,1.E-3", axi=True)
    # contact on tetrahedra and wedges
    contact_deck("sts_tet10_master", "SURFACE TO SURFACE", behavior="LINEAR\n1.E6", et_m="C3D10", et_s="C3D8",
                 nm=(3, 3, 1), steps=[press_step(-0.002, OUT_F2F)])
    contact_deck("nts_tet4", "NODE TO SURFACE", behavior="LINEAR\n1.E7,1.", et_m="C3D4", et_s="C3D4",
                 nm=(3, 3, 1), ns=(2, 2, 1), steps=[press_step(-0.002, OUT_NTS)])
    contact_deck("sts_wedge15_master_wedge6_slave", "SURFACE TO SURFACE", behavior="LINEAR\n1.E6", et_m="C3D15",
                 et_s="C3D6", nm=(3, 3, 1), steps=[press_step(-0.002, OUT_F2F)])
    contact_deck("nts_wedge_master_friction", "NODE TO SURFACE", behavior="LINEAR\n1.E7,1.", friction="0.2,1.E5",
                 sym="y", et_m="C3D6", et_s="C3D8", steps=[press_step(-0.002, OUT_NTS), slide_step(-0.002, 0.005, OUT_NTS)])
    contact_deck("mortar_tet10_master", "MORTAR", behavior=None, et_m="C3D10", et_s="C3D20", nm=(3, 3, 1), ns=(2, 2, 1),
                 steps=[press_step(-0.002)])
    contact_deck("mortar_wedge_master", "MORTAR", behavior=None, et_m="C3D6", et_s="C3D8",
                 steps=[press_step(-0.002)])
    contact_deck("sts_c3d20_slave_tet_master_friction", "SURFACE TO SURFACE", behavior="LINEAR\n1.E6",
                 friction="0.2,1.E5", sym="y", et_m="C3D4", et_s="C3D20R", nm=(3, 3, 1), ns=(2, 2, 1),
                 steps=[press_step(-0.002, OUT_F2F), slide_step(-0.002, 0.005, OUT_F2F)])
    # option variants
    contact_deck("sts_tabular_temperature", "SURFACE TO SURFACE",
                 behavior="TABULAR\n0.,0.,20.\n200.,2.E-5,20.\n2000.,1.E-4,20.\n50000.,2.E-3,20.\n"
                          "0.,0.,300.\n100.,2.E-5,300.\n1000.,1.E-4,300.\n25000.,2.E-3,300.",
                 model_extra="*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,150.\n", steps=[press_step(-0.002, OUT_F2F)])
    contact_deck("nts_linear_zero_k", "NODE TO SURFACE", behavior="LINEAR\n0.,0.,0.", steps=[press_step(-0.002, OUT_NTS)])
    contact_deck("mortar_friction_default_stick", "MORTAR", behavior=None, friction="0.3", sym="y",
                 steps=[press_step(-0.002), slide_step(-0.002, 0.005)])
    # cyclic symmetry ties
    t, b, m = ring_sector()
    cyc = "*TIE,NAME=T1,CYCLIC SYMMETRY\nSLEFT,SRIGHT\n*CYCLIC SYMMETRY MODEL,N=12,TIE=T1\n0.,0.,0.,0.,0.,1.\n"
    cent = "*DLOAD\nEALL,CENTRIF,1.E8,0.,0.,0.,0.,0.,1.\n"
    outc = "*NODE PRINT,NSET=NOUT\nU\n*NODE FILE\nU\n*EL FILE\nS\n"
    add("cyc_static_centrif", t + cyc + "*STEP\n*STATIC\n" + cent + outc + "*END STEP\n")
    add("cyc_frequency_nodal_diameters", t + cyc.replace("N=12,", "N=12,NGRAPH=2,")
        + "*STEP\n*FREQUENCY\n3\n*SELECT CYCLIC SYMMETRY MODES,NMIN=0,NMAX=3\n*NODE FILE\nU\n*END STEP\n")
    add("cyc_nodal_surfaces", t + cyc.replace("SLEFT,SRIGHT", "SLEFTN,SRIGHTN")
        + "*STEP\n*STATIC\n" + cent + outc + "*END STEP\n")
    t, b, m = ring_sector(skew=0.04)
    add("cyc_nonmatching_tolerance", t + cyc.replace("CYCLIC SYMMETRY\n", "CYCLIC SYMMETRY,POSITION TOLERANCE=0.1\n")
        + "*STEP\n*STATIC\n" + cent + outc + "*END STEP\n")
    add("cyc_nonmatching_frequency", t + cyc + "*STEP\n*FREQUENCY\n2\n*SELECT CYCLIC SYMMETRY MODES,NMIN=1,NMAX=2\n"
        "*NODE FILE\nU\n*END STEP\n")
    t, b, m = ring_sector("C3D20R", nr=2, nt=2, nz=1)
    add("cyc_quadratic_check_no", t + cyc.replace("N=12,", "N=13,CHECK=NO,NPHYS=12,")
        + "*STEP\n*FREQUENCY\n2\n*SELECT CYCLIC SYMMETRY MODES,NMIN=0,NMAX=1\n*NODE FILE\nU\n*END STEP\n")
    t, b, m = ring_sector()
    add("err_cyc_wrong_sector_count", t + cyc.replace("N=12,", "N=10,") + "*STEP\n*STATIC\n" + cent + outc + "*END STEP\n")
    # small keyword variants on the cantilever
    t, b, ref, rot, m = cant()
    ends = sorted(b["nodes"]["xmax"], key=lambda n: (m.nodes[n][2], m.nodes[n][1]))
    add("mpc_beam_nset", t + nset_text("NBM", [ends[0], ends[-1]]) + "*MPC\nBEAM,NBM\n"
        + static("*BOUNDARY\n%d,3,3,0.2\n" % ends[0], nl=True, inc="0.25,1."))
    eend = sorted(e for (et_, es, e, con) in m.elems if all(m.nodes[n][0] >= 3.5 - 1e-9 for n in con))
    add("rb_elset_generate", t + "*ELSET,ELSET=ERB,GENERATE\n%d,%d,8\n" % (eend[0], eend[-1])
        + "*RIGID BODY,ELSET=ERB,REF NODE=%d,ROT NODE=%d\n" % (ref, rot)
        + static("*CLOAD\n%d,2,300.\n%d,3,100.\n" % (ref, rot), nl=True, inc="0.5,1."))


def gen_round3():
    # cyclic symmetry on tetrahedral and wedge sectors
    cyc = "*TIE,NAME=T1,CYCLIC SYMMETRY\nSLEFT,SRIGHT\n*CYCLIC SYMMETRY MODEL,N=12,NPHYS=12,TIE=T1\n0.,0.,0.,0.,0.,1.\n"
    cent = "*DLOAD\nEALL,CENTRIF,1.E8,0.,0.,0.,0.,0.,1.\n"
    outc = "*NODE PRINT,NSET=NOUT\nU\n*NODE FILE\nU\n"
    for et in ("C3D10", "C3D15", "C3D6"):
        t, b, m = ring_sector(et, nr=2, nt=3, nz=1)
        add("cyc_static_%s" % et.lower(), t + cyc + "*STEP\n*STATIC\n" + cent + outc + "*END STEP\n")
    # ties: linear wedge master, nodal slave surface from a generated node set
    def stack2(et_lo, et_up, n_lo, n_up):
        m = Mesh()
        A = block(m, 0, 1, 0, 1, 0, 0.5, *n_lo, etype=et_lo, elset="ELO")
        B = block(m, 0, 1, 0, 1, 0.5, 1.0, *n_up, etype=et_up, elset="EUP")
        t = "*HEADING\nTwo tied blocks\n" + m.text() + "*ELSET,ELSET=EALL\nELO,EUP\n"
        t += nset_text("NBOT", A["nodes"]["zmin"]) + nset_text("NTOP", B["nodes"]["zmax"])
        t += nset_text("NIF", B["nodes"]["zmin"]) + surf_text("SLO", A["faces"]["S2"]) + surf_text("SUP", B["faces"]["S1"])
        t += STEEL + "*SOLID SECTION,ELSET=EALL,MATERIAL=STEEL\n"
        return t, A, B, m
    shear = ("*STEP\n*STATIC\n*BOUNDARY\nNBOT,1,3\nNTOP,1,1,0.002\nNTOP,3,3,-0.001\n*NODE PRINT,NSET=NIF\nU\n"
             "*NODE FILE\nU\n*EL FILE\nS\n*END STEP\n")
    t, A, B, m = stack2("C3D6", "C3D8", (3, 3, 1), (4, 4, 1))
    add("tie_wedge6_master", t + "*TIE,NAME=T1\nSUP,SLO\n" + shear)
    t, A, B, m = stack2("C3D8", "C3D8", (3, 3, 1), (4, 4, 1))
    nif = sorted(B["nodes"]["zmin"])
    add("tie_nodal_slave_generated_set", t + "*NSET,NSET=NSG,GENERATE\n%d,%d,1\n" % (nif[0], nif[-1])
        + "*SURFACE,NAME=SNG,TYPE=NODE\nNSG\n*TIE,NAME=T1\nSNG,SLO\n" + shear)
    # nonlinear MPCs under large rotation (the dependent term of the MPC switches)
    t, b, ref, rot, m = cant(nx=8, ny=2, nz=2)
    tipline = sorted([n for n in b["nodes"]["xmax"] if abs(m.nodes[n][2] - 0.5) < 1e-9], key=lambda n: m.nodes[n][1])
    ends = sorted(b["nodes"]["xmax"], key=lambda n: (m.nodes[n][2], m.nodes[n][1]))
    pl = [ends[0], ends[2], ends[6]] + [n for n in ends if n not in (ends[0], ends[2], ends[6])]
    mid = tipline[1]
    big = "*BOUNDARY\n%d,2,2,2.5\n%d,1,1,-1.\n" % (mid, mid)
    add("mpc_straight_large_rotation", t + "*MPC\nSTRAIGHT," + ",".join(str(n) for n in tipline) + "\n"
        + static(big, nl=True, inc="0.05,1.,1.E-5,0.1"))
    add("mpc_plane_large_rotation", t + "*MPC\nPLANE," + ",".join(str(n) for n in pl) + "\n"
        + static("*BOUNDARY\n%d,2,2,2.5\n%d,1,1,-1.\n" % (pl[1], pl[1]), nl=True, inc="0.05,1.,1.E-5,0.1"))


def main():
    gen_contact()
    gen_contact2()
    gen_constraints()
    gen_ties()
    gen_springs()
    gen_round2()
    gen_round3()
    with open(HERE / "cases.jsonl", "w") as f:
        for c in CASES:
            f.write(json.dumps(c) + "\n")
    print(len(CASES), "cases")


if __name__ == "__main__":
    main()
