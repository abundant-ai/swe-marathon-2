#!/usr/bin/env python3
"""Generate the materials feature cases: decks/<id>.inp and cases.jsonl.

Run from this folder:  python3 gen.py
Every deck is self-contained (mesh written inline by mesh.box).
"""
import json
from pathlib import Path

from mesh import box

HERE = Path(__file__).resolve().parent
DECKS = HERE / "decks"
CASES = []


def add(cid, text, inputs=None, steps=None):
    cid = "f_mat_" + cid
    DECKS.mkdir(exist_ok=True)
    (DECKS / f"{cid}.inp").write_text(text)
    c = {"id": cid, "family": "materials", "inputs": [f"decks/{cid}.inp"] + (inputs or [])}
    if steps:
        c["steps"] = steps
    CASES.append(c)


def hdr(title):
    return f"**\n** materials feature case: {title}\n**\n*HEADING\n{title.lstrip('*')}\n"


# ------------------------------------------------------------------ helpers
SYM = "*BOUNDARY\nX0,1,1\nY0,2,2\nZ0,3,3\n"      # uniaxial (symmetry) supports
CLAMP = "*BOUNDARY\nX0,1,3\n"                    # cantilever


def tempfield(coords, f):
    """*TEMPERATURE lines with T=f(x,y,z) per node."""
    return "".join(f"{n},{f(x, y, z):.6g}\n" for n, x, y, z in coords)


def inittemp(coords, f):
    return "*INITIAL CONDITIONS,TYPE=TEMPERATURE\n" + tempfield(coords, f)


def prints(nset="XL", nodes="U,RF", elset="EALL", el="S,E", nfile="U", efile="S,E"):
    s = ""
    if nodes:
        s += f"*NODE PRINT,NSET={nset}\n{nodes}\n"
    if el:
        s += f"*EL PRINT,ELSET={elset}\n{el}\n"
    if nfile:
        s += f"*NODE FILE\n{nfile}\n"
    if efile:
        s += f"*EL FILE\n{efile}\n"
    return s


def step(body, params="", proc="*STATIC", procline=""):
    s = f"*STEP{params}\n{proc}\n"
    if procline:
        s += procline + "\n"
    return s + body + "*END STEP\n"


def section(mat, orient=None, elset="EALL"):
    s = f"*SOLID SECTION,ELSET={elset},MATERIAL={mat}"
    if orient:
        s += f",ORIENTATION={orient}"
    return s + "\n"


# ORTHO constants (D1111,D1122,D2222,D1133,D2233,D3333,D1212,D1313,D2323)
ORTHO = [500000., 157200., 400000., 157200., 157200., 300000., 126200., 116200., 106200.]


def ortho_line(c, t=None):
    v = [f"{x:.6g}" for x in c]
    s = ",".join(v[:8]) + ",\n" + v[8]
    if t is not None:
        s += f",{t:.6g}"
    return s + "\n"


def aniso_lines(scale=1.0, t=None):
    d = {"1111": 300000, "1122": 110000, "2222": 320000, "1133": 105000, "2233": 115000,
         "3333": 350000, "1112": 8000, "2212": -6000, "3312": 4000, "1212": 95000,
         "1113": 5000, "2213": 3000, "3313": -7000, "1213": 2000, "1313": 90000,
         "1123": -3000, "2223": 6000, "3323": 4500, "1223": 1500, "1323": -1000, "2323": 85000}
    order = ["1111", "1122", "2222", "1133", "2233", "3333", "1112", "2212", "3312", "1212",
             "1113", "2213", "3313", "1213", "1313", "1123", "2223", "3323", "1223", "1323", "2323"]
    v = [f"{d[k] * scale:.6g}" for k in order]
    if t is not None:
        v.append(f"{t:.6g}")
    return ",".join(v[:8]) + ",\n" + ",".join(v[8:16]) + ",\n" + ",".join(v[16:]) + "\n"


# =================================================================== ELASTIC
def elastic_cases():
    # isotropic, temperature dependent, generated node set for *INITIAL CONDITIONS,
    # nonuniform temperature field, expansion with ZERO
    m, co, ne = box(6, 1, 1, 60., 10., 10., "C3D20R")
    d = hdr("isotropic temperature-dependent elasticity, thermal stress in a cantilever")
    d += m + "*NSET,NSET=NGEN,GENERATE\n1,%d,1\n" % len(co)
    d += "*MATERIAL,NAME=STEEL\n*ELASTIC,TYPE=ISO\n210000.,.30,20.\n200000.,.31,200.\n180000.,.32,400.\n190000.,.305,300.\n"
    d += "*EXPANSION,ZERO=20.\n1.2E-5,20.\n1.4E-5,400.\n"
    d += section("STEEL") + CLAMP
    d += "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNGEN,20.\n"
    d += step("*CLOAD\nNLLL,3,-500.\n*TEMPERATURE\n" + tempfield(co, lambda x, y, z: 20 + 5 * x + 3 * z)
              + prints(nset="XL", nodes="U,NT", el="S,E,ME", efile="S,E,ME"))
    add("elastic_iso_temp_thermal", d)

    # orthotropic, temperature table, rotated rectangular orientation, ORTHO expansion
    m, co, ne = box(4, 2, 2, 20., 10., 10., "C3D20R")
    d = hdr("orthotropic temperature-dependent elasticity with rotated rectangular orientation and orthotropic expansion")
    d += m + "*MATERIAL,NAME=ORT\n*ELASTIC,TYPE=ORTHO\n" + ortho_line(ORTHO, 0.) + ortho_line([0.8 * x for x in ORTHO], 500.)
    d += "*EXPANSION,TYPE=ORTHO,ZERO=0.\n1.0E-5,2.0E-5,3.0E-5,0.\n1.5E-5,2.5E-5,3.5E-5,500.\n"
    d += "*ORIENTATION,NAME=OR1,SYSTEM=RECTANGULAR\n1.,1.,0.,-1.,1.,0.\n1,15.\n"
    d += section("ORT", "OR1") + SYM + "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,0.\n"
    d += step("*BOUNDARY\nXL,1,1,0.02\n*TEMPERATURE\nNALL,250.\n" + prints(el="S,E,ME", efile="S,E"))
    d += step("*EL PRINT,ELSET=EALL,GLOBAL=NO\nS,E\n*EL FILE,GLOBAL=NO\nS\n")
    add("elastic_ortho_rect_orient_temp", d)

    # engineering constants with cylindrical orientation, torsion of a square bar about x
    m, co, ne = box(6, 2, 2, 30., 6., 6., "C3D20R")
    d = hdr("engineering constants with a cylindrical orientation, bar under torsion and tension")
    d += m
    d += "*NODE\n9001,30.,3.,3.\n9002,30.,3.,3.\n*NSET,NSET=REF\n9001,9002\n"
    d += "*MATERIAL,NAME=COMP\n*ELASTIC,TYPE=ENGINEERING CONSTANTS\n140000.,10000.,10000.,.28,.28,.4,5000.,5000.,\n3600.,0.\n"
    d += "100000.,8000.,8000.,.3,.3,.42,4000.,4000.,\n3000.,100.\n"
    d += "*ORIENTATION,NAME=CYL,SYSTEM=CYLINDRICAL\n0.,3.,3.,30.,3.,3.\n"
    d += section("COMP", "CYL") + CLAMP
    d += "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,50.\n"
    d += "*RIGID BODY,NSET=XL,REF NODE=9001,ROT NODE=9002\n"
    d += step("*BOUNDARY\n9002,1,1,0.01\n*CLOAD\n9001,1,2000.\n" + prints(nset="REF", nodes="U,RF", el="S,E"))
    add("elastic_engconst_cyl_torsion", d)

    # fully anisotropic, two temperatures, ANISO expansion, rotated orientation, static + frequency
    m, co, ne = box(4, 2, 2, 20., 8., 8., "C3D20R")
    d = hdr("fully anisotropic elasticity with temperature table and anisotropic expansion, static and frequency steps")
    d += m + "*MATERIAL,NAME=ANI\n*ELASTIC,TYPE=ANISO\n" + aniso_lines(1.0, 0.) + aniso_lines(0.7, 600.)
    d += "*EXPANSION,TYPE=ANISO\n1.E-5,1.2E-5,1.4E-5,2.E-6,-1.E-6,1.5E-6,0.\n1.5E-5,1.7E-5,1.9E-5,3.E-6,-2.E-6,2.E-6,600.\n"
    d += "*DENSITY\n7.8E-9,0.\n7.5E-9,600.\n"
    d += "*ORIENTATION,NAME=OR2\n0.8,0.6,0.,-0.6,0.8,0.\n1,20.\n"
    d += section("ANI", "OR2") + CLAMP + "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,0.\n"
    d += step("*TEMPERATURE\n" + tempfield(co, lambda x, y, z: 15 * x) + "*CLOAD\nNLLL,2,100.\n" + prints(nodes="U", el="S,E,ME"))
    d += step("*TEMPERATURE\nNALL,300.\n" + "*NODE FILE\nU\n", proc="*FREQUENCY", procline="6")
    add("elastic_aniso_temp_static_freq", d)

    # orthotropic, large rotation (NLGEOM)
    m, co, ne = box(8, 1, 1, 80., 4., 4., "C3D20")
    d = hdr("orthotropic elasticity with orientation under large-deflection cantilever bending (NLGEOM)")
    d += m + "*MATERIAL,NAME=ORT\n*ELASTIC,TYPE=ORTHO\n" + ortho_line(ORTHO)
    d += "*ORIENTATION,NAME=OR1\n1.,0.,0.,0.,1.,0.\n2,30.\n"
    d += section("ORT", "OR1") + CLAMP
    d += step("*CLOAD\nNLLL,3,60.\n" + prints(nset="NLLL", el="S,E"), params=",NLGEOM,INC=100", procline="0.1,1.")
    add("elastic_ortho_nlgeom_bending", d)

    # free thermal expansion, ISO table without ZERO, C3D8 & C3D8I in one model
    m, co, ne = box(4, 2, 1, 40., 10., 5., "C3D8I")
    d = hdr("isotropic expansion table: bar heated with a linear gradient, symmetric supports")
    d += m + "*MATERIAL,NAME=AL\n*ELASTIC\n70000.,.33\n*EXPANSION,TYPE=ISO\n2.2E-5,0.\n2.4E-5,100.\n2.8E-5,300.\n"
    d += section("AL") + "*BOUNDARY\nN000,1,3\nX0,1,1\nZ0,3,3\n"
    d += "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,0.\n"
    d += step("*TEMPERATURE\n" + tempfield(co, lambda x, y, z: 7.5 * x + 4 * y) + prints(nset="NALL", nodes="U", el="S,E,ME", efile="S"))
    add("expansion_iso_table_gradient", d)


# ================================================================= PLASTIC
def plastic_cases():
    # isotropic hardening, temperature dependent curves, load-unload-reload by displacement
    m, co, ne = box(2, 1, 1, 10., 5., 5., "C3D8")
    d = hdr("isotropic hardening with two temperature curves, tension-unload-compression")
    d += m + "*MATERIAL,NAME=PL\n*ELASTIC\n210000.,.3,20.\n190000.,.3,500.\n"
    d += "*PLASTIC,HARDENING=ISOTROPIC\n400.,0.,20.\n500.,0.02,20.\n560.,0.1,20.\n300.,0.,500.\n360.,0.03,500.\n400.,0.12,500.\n"
    d += section("PL") + SYM + "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,250.\n"
    pr = prints(nset="NLLL", el="S,E,PE,PEEQ", efile="S,PE,PEEQ")
    d += step("*BOUNDARY\nXL,1,1,0.15\n" + pr, procline="0.1,1.")
    d += step("*BOUNDARY\nXL,1,1,0.10\n" + pr, procline="0.25,1.")
    d += step("*BOUNDARY\nXL,1,1,-0.05\n" + pr, procline="0.1,1.")
    add("plastic_iso_temp_cycle", d)

    # kinematic hardening, cyclic amplitude, small strain
    m, co, ne = box(2, 1, 1, 10., 5., 5., "C3D8")
    d = hdr("kinematic hardening under a tension-compression cycle given by an amplitude")
    d += m + "*MATERIAL,NAME=KIN\n*ELASTIC\n200000.,.3\n*PLASTIC,HARDENING=KINEMATIC\n300.,0.\n400.,0.05\n450.,0.2\n"
    d += section("KIN") + SYM + "*AMPLITUDE,NAME=CYC\n0.,0.,1.,1.,2.,-1.,3.,1.\n"
    d += step("*BOUNDARY,AMPLITUDE=CYC\nXL,1,1,0.12\n" + prints(nset="NLLL", el="S,E,PE,PEEQ", efile="S,PE"),
              params=",INC=200", procline="0.1,3.,,0.1")
    add("plastic_kinematic_cyclic", d)

    # combined hardening with cyclic hardening, temperature dependent, NLGEOM
    m, co, ne = box(2, 1, 1, 10., 5., 5., "C3D20R")
    d = hdr("combined hardening with temperature-dependent cyclic hardening, NLGEOM cycle")
    d += m + "*MATERIAL,NAME=COMB\n*ELASTIC\n210000.,.3,0.\n200000.,.3,400.\n"
    d += "*PLASTIC,HARDENING=COMBINED\n300.,0.,0.\n380.,0.04,0.\n420.,0.15,0.\n280.,0.,400.\n340.,0.05,400.\n"
    d += "*CYCLIC HARDENING\n300.,0.,0.\n350.,0.05,0.\n370.,0.2,0.\n280.,0.,400.\n320.,0.08,400.\n"
    d += section("COMB") + SYM + "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,100.\n"
    d += "*AMPLITUDE,NAME=CYC\n0.,0.,1.,1.,2.,-0.6\n"
    d += step("*BOUNDARY,AMPLITUDE=CYC\nXL,1,1,0.3\n" + prints(nset="NLLL", el="S,E,PE,PEEQ", efile="S,PE,PEEQ"),
              params=",NLGEOM,INC=200", procline="0.1,2.,,0.1")
    add("plastic_combined_cyclic_temp", d)

    # orthotropic elastic + plasticity (anisotropic elasticity with von Mises plasticity), orientation
    m, co, ne = box(4, 1, 1, 20., 5., 5., "C3D20R")
    d = hdr("orthotropic elasticity with isotropic-kinematic linear hardening plasticity and orientation")
    d += m + "*MATERIAL,NAME=AP\n*ELASTIC,TYPE=ORTHO\n" + ortho_line(ORTHO, 20.) + ortho_line([0.9 * x for x in ORTHO], 400.)
    d += "*PLASTIC,HARDENING=COMBINED\n300.,0.,20.\n400.,0.1,20.\n250.,0.,400.\n330.,0.1,400.\n"
    d += "*CYCLIC HARDENING\n300.,0.,20.\n350.,0.1,20.\n250.,0.,400.\n290.,0.1,400.\n"
    d += "*ORIENTATION,NAME=OR1\n1.,0.2,0.,-0.2,1.,0.\n"
    d += section("AP", "OR1") + SYM + "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,200.\n"
    d += step("*BOUNDARY\nXL,1,1,0.06\n" + prints(nset="NLLL", el="S,E,PEEQ", efile="S,PEEQ,SDV"), params=",INC=100", procline="0.1,1.")
    d += step("*BOUNDARY\nXL,1,1,-0.02\n" + prints(nset="NLLL", el="S,PEEQ", efile="S"), params=",INC=100", procline="0.1,1.")
    add("plastic_ortho_combined_orient", d)

    # change material / change plastic between steps (isotropic)
    m, co, ne = box(2, 1, 1, 10., 5., 5., "C3D8")
    d = hdr("*CHANGE MATERIAL with *CHANGE PLASTIC (isotropic, temperature-dependent) between steps")
    d += m + "*MATERIAL,NAME=M1\n*ELASTIC\n210000.,.3,0.\n200000.,.3,300.\n"
    d += "*PLASTIC\n300.,0.,0.\n400.,0.05,0.\n450.,0.2,0.\n250.,0.,300.\n320.,0.05,300.\n360.,0.2,300.\n"
    d += section("M1") + SYM + "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,100.\n"
    pr = prints(nset="NLLL", el="S,PE,PEEQ", efile="S,PEEQ")
    d += step("*BOUNDARY\nXL,1,1,0.08\n" + pr, procline="0.2,1.")
    d += step("*CHANGE MATERIAL,NAME=M1\n*CHANGE PLASTIC\n500.,0.,0.\n600.,0.05,0.\n650.,0.2,0.\n420.,0.,300.\n500.,0.05,300.\n540.,0.2,300.\n"
              + "*BOUNDARY\nXL,1,1,0.2\n" + pr, procline="0.2,1.")
    add("change_plastic_isotropic", d)

    # change plastic with kinematic hardening
    d = hdr("*CHANGE MATERIAL with *CHANGE PLASTIC,HARDENING=KINEMATIC")
    d += m + "*MATERIAL,NAME=M2\n*ELASTIC\n210000.,.3\n*PLASTIC,HARDENING=KINEMATIC\n300.,0.\n420.,0.1\n"
    d += section("M2") + SYM
    d += step("*BOUNDARY\nXL,1,1,0.1\n" + pr, procline="0.2,1.")
    d += step("*CHANGE MATERIAL,NAME=M2\n*CHANGE PLASTIC,HARDENING=KINEMATIC\n350.,0.\n500.,0.1\n"
              + "*BOUNDARY\nXL,1,1,-0.05\n" + pr, procline="0.2,1.")
    add("change_plastic_kinematic", d)

    # Johnson-Cook hardening with temperature softening, material name without JOHNSONCOOK prefix, dynamic
    m, co, ne = box(2, 1, 1, 10., 5., 5., "C3D8")
    d = hdr("Johnson-Cook hardening with rate dependence and thermal softening, implicit dynamics")
    d += m + "*MATERIAL,NAME=TI64\n*ELASTIC\n110000.,.34\n*PLASTIC,HARDENING=JOHNSON COOK\n862.,331.,0.34,0.8,1878.,293.\n"
    d += "*RATE DEPENDENT,TYPE=JOHNSON COOK\n0.012,1.\n*DENSITY\n4.43E-9\n"
    d += section("TI64") + SYM + "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,600.\n"
    d += step("*BOUNDARY\nXL,1,1,0.3\n" + prints(nset="NLLL", el="S,PEEQ,SDV", efile="S,PEEQ"),
              params=",NLGEOM,INC=1000", proc="*DYNAMIC", procline="1.E-4,1.E-3")
    add("johnson_cook_dynamic_temp", d)

    # deformation plasticity (Ramberg-Osgood), temperature-dependent
    m, co, ne = box(6, 1, 1, 60., 6., 6., "C3D20R")
    d = hdr("deformation plasticity (Ramberg-Osgood) with temperature table, cantilever")
    d += m + "*MATERIAL,NAME=RO\n*DEFORMATION PLASTICITY\n200000.,.3,300.,8.,0.4,0.\n150000.,.32,200.,6.,0.5,500.\n"
    d += section("RO") + CLAMP + "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,0.\n"
    d += step("*TEMPERATURE\n" + tempfield(co, lambda x, y, z: 5 * x) + "*CLOAD\nXL,3,-3.\n"
              + prints(nset="NLLL", el="S,E,PEEQ", efile="S,PEEQ"), procline="0.25,1.")
    add("deformation_plasticity_temp", d)

    # *PLASTIC NLGEOM large strain bending (C3D8I) -> finite strain plasticity
    m, co, ne = box(10, 1, 2, 50., 5., 5., "C3D8I")
    d = hdr("finite-strain isotropic plasticity, large-deflection cantilever (NLGEOM)")
    d += m + "*MATERIAL,NAME=PL\n*ELASTIC\n70000.,.33\n*PLASTIC\n150.,0.\n200.,0.05\n230.,0.3\n"
    d += section("PL") + CLAMP
    d += step("*CLOAD\nNLLL,3,-60.\n" + prints(nset="NLLL", elset="E1", el="S,E,PEEQ,ENER", efile="S,PEEQ"),
              params=",NLGEOM,INC=100", procline="0.1,1.")
    add("plastic_nlgeom_bending", d)


# =================================================================== CREEP
def creep_cases():
    m, co, ne = box(2, 1, 1, 10., 5., 5., "C3D8")
    pr = prints(nset="NLLL", el="S,E,CEEQ,PEEQ", efile="S,CEEQ")
    # Norton creep, temperature table interpolated at elastic temperature points
    d = hdr("Norton creep with a temperature table under constant load, *VISCO")
    d += m + "*MATERIAL,NAME=CR\n*ELASTIC\n200000.,.3,100.\n180000.,.3,600.\n"
    d += "*CREEP,LAW=NORTON\n1.E-12,4.,0.,100.\n5.E-11,4.5,0.,400.\n1.E-10,5.,0.,600.\n"
    d += section("CR") + SYM + "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,450.\n"
    d += step("*CLOAD\nXL,1,10.\n" + pr, params=",INC=200", proc="*VISCO,CETOL=1.E-3", procline="1.,100.")
    add("creep_norton_temp", d)

    # Norton creep with time hardening m != 0, combined with plasticity (viscoplastic)
    d = hdr("viscoplasticity: isotropic hardening plus Norton creep with time exponent")
    d += m + "*MATERIAL,NAME=VP\n*ELASTIC\n200000.,.3\n*PLASTIC\n100.,0.\n150.,0.05\n*CREEP\n1.E-9,3.,-0.5\n"
    d += section("VP") + SYM
    d += step("*BOUNDARY\nXL,1,1,0.03\n" + pr, procline="0.5,1.")
    d += step(pr, params=",INC=200", proc="*VISCO,CETOL=1.E-3", procline="0.1,50.")
    add("viscoplastic_iso_norton", d)

    # user creep law (creep.f), isotropic elastic, NLGEOM
    d = hdr("isotropic elasticity with *CREEP,LAW=USER (creep.f), NLGEOM, relaxation under held displacement")
    d += m + "*MATERIAL,NAME=CU\n*ELASTIC\n200000.,.3\n*CREEP,LAW=USER\n"
    d += section("CU") + SYM + "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,400.\n"
    d += step("*BOUNDARY\nXL,1,1,0.001\n" + pr, params=",NLGEOM", procline="1.,1.")
    d += step(pr, params=",NLGEOM,INC=200", proc="*VISCO,CETOL=1.E-3", procline="0.1,100.")
    add("creep_user_iso_relax", d)

    # orthotropic + Norton creep with orientation -> anisotropic viscoplastic model
    m2, co2, ne2 = box(3, 1, 1, 15., 5., 5., "C3D20R")
    d = hdr("orthotropic elasticity with Norton creep and a rotated orientation")
    d += m2 + "*MATERIAL,NAME=OC\n*ELASTIC,TYPE=ORTHO\n" + ortho_line(ORTHO)
    d += "*CREEP\n1.E-10,5.,0.\n*ORIENTATION,NAME=OR1\n1.,1.,0.,-1.,1.,0.\n"
    d += section("OC", "OR1") + SYM
    d += step("*CLOAD\nXL,1,12.5\n" + prints(nset="NLLL", el="S,E,CEEQ", efile="S,CEEQ,SDV"),
              params=",INC=200", proc="*VISCO,CETOL=1.E-3", procline="0.1,1.")
    add("creep_ortho_norton_orient", d)

    # orthotropic + user creep -> umat_aniso_creep, with orientation, NLGEOM variant
    d = hdr("orthotropic elasticity with *CREEP,LAW=USER (anisotropic creep model), orientation, NLGEOM")
    d += m2 + "*MATERIAL,NAME=OU\n*ELASTIC,TYPE=ORTHO\n" + ortho_line(ORTHO) + "*CREEP,LAW=USER\n"
    d += "*ORIENTATION,NAME=OR1\n1.,0.,0.,0.,1.,0.\n3,25.\n"
    d += section("OU", "OR1") + SYM
    d += step("*CLOAD\nXL,1,12.5\n" + prints(nset="NLLL", el="S,E,CEEQ,SDV", efile="S,SDV"),
              params=",NLGEOM,INC=200", proc="*VISCO,CETOL=1.E-3", procline="0.1,1.")
    add("creep_ortho_user_orient_nlgeom", d)

    # orthotropic + plasticity + Norton creep, temperature dependent (anisotropic viscoplasticity)
    d = hdr("orthotropic elasticity with linear hardening plasticity and Norton creep at two temperatures, *VISCO")
    d += m2 + "*MATERIAL,NAME=OVP\n*ELASTIC,TYPE=ORTHO\n" + ortho_line(ORTHO, 100.) + ortho_line([0.85 * x for x in ORTHO], 600.)
    d += "*PLASTIC\n200.,0.,100.\n300.,0.1,100.\n150.,0.,600.\n220.,0.1,600.\n"
    d += "*CREEP\n1.E-12,4.,0.,100.\n1.E-10,4.,0.,600.\n"
    d += "*ORIENTATION,NAME=OR1\n1.,0.5,0.,-0.5,1.,0.\n" + section("OVP", "OR1") + SYM
    d += "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,350.\n"
    d += step("*BOUNDARY\nXL,1,1,0.012\n" + prints(nset="NLLL", el="S,E,PEEQ", efile="S,PEEQ"), params=",INC=100", procline="0.1,1.")
    d += step(prints(nset="NLLL", el="S,E,PEEQ", efile="S,PEEQ"), params=",INC=200", proc="*VISCO,CETOL=1.E-3", procline="0.1,10.")
    add("viscoplastic_ortho_temp", d)

    # change material/plastic before a creep step
    d = hdr("plastic preload, then *CHANGE PLASTIC and a creep (*VISCO) step")
    d += m + "*MATERIAL,NAME=PC\n*ELASTIC\n200000.,.3\n*PLASTIC\n200.,0.\n260.,0.05\n*CREEP\n1.E-10,4.,0.\n"
    d += section("PC") + SYM
    d += step("*BOUNDARY\nXL,1,1,0.03\n" + pr, procline="0.5,1.")
    d += step("*CHANGE MATERIAL,NAME=PC\n*CHANGE PLASTIC\n150.,0.\n200.,0.05\n" + pr,
              params=",INC=200", proc="*VISCO,CETOL=1.E-3", procline="0.1,20.")
    add("creep_change_plastic", d)


# ============================================================== HYPERELASTIC
HYPER = {
    "arruda_boyce": ("ARRUDA-BOYCE", ["0.5,7.,0.01"]),
    "mooney_rivlin": ("MOONEY-RIVLIN", ["0.4,0.1,0.02,0.", "0.3,0.08,0.02,100."]),
    "neo_hooke": ("NEO HOOKE", ["0.5,0.02"]),
    "ogden1": ("OGDEN,N=1", ["0.6,2.5,0.02"]),
    "ogden2": ("OGDEN,N=2", ["0.6,1.3,0.01,5.0,0.02,0.03,0."]),
    "ogden3": ("OGDEN,N=3", ["0.63,1.3,0.0012,5.0,-0.01,-2.0,0.02,0.03,", "0.04,0."]),
    "poly1": ("POLYNOMIAL,N=1", ["0.3,0.05,0.02"]),
    "poly2": ("POLYNOMIAL,N=2", ["0.3,0.05,0.01,0.002,0.001,0.02,0.03,0."]),
    "poly3": ("POLYNOMIAL,N=3", ["0.3,0.05,0.01,0.002,0.001,0.0005,0.0002,0.0001,", "0.00005,0.02,0.03,0.04,0."]),
    "redpoly1": ("REDUCED POLYNOMIAL,N=1", ["0.4,0.02"]),
    "redpoly2": ("REDUCED POLYNOMIAL,N=2", ["0.4,-0.01,0.02,0.03,0."]),
    "redpoly3": ("REDUCED POLYNOMIAL,N=3", ["0.4,-0.01,0.001,0.02,0.03,0.04,0."]),
    "yeoh": ("YEOH", ["0.5,-0.02,0.002,0.02,0.03,0.04,0."]),
}


def hyper_cases():
    for name, (param, lines) in HYPER.items():
        multi = name in ("mooney_rivlin",)
        m, co, ne = box(2, 1, 1, 10., 5., 5., "C3D8" if name in ("neo_hooke", "ogden2", "poly2", "redpoly2") else "C3D20R")
        d = hdr(f"hyperelastic {param}: uniaxial stretch then shear (NLGEOM)")
        d += m + f"*MATERIAL,NAME=RUB\n*HYPERELASTIC,{param}\n" + "\n".join(lines) + "\n"
        d += section("RUB") + SYM
        if multi:
            d += "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,60.\n"
        pr = prints(nset="NLLL", el="S,E,ENER", efile="S,E")
        d += step("*BOUNDARY\nXL,1,1,6.\n" + pr, params=",NLGEOM,INC=100", procline="0.1,1.")
        d += step("*BOUNDARY\nXL,1,1,6.\nXL,2,2,2.\n" + pr, params=",NLGEOM,INC=100", procline="0.1,1.")
        add(f"hyper_{name}", d)

    # compression + bending on a cantilever for one model (C3D8 Mooney-Rivlin via bending)
    m, co, ne = box(8, 1, 2, 40., 5., 5., "C3D20R")
    d = hdr("hyperelastic Ogden N=3, large deflection rubber cantilever with distributed pressure")
    d += m + "*MATERIAL,NAME=RUB\n*HYPERELASTIC,OGDEN,N=3\n0.63,1.3,0.0012,5.0,-0.01,-2.0,0.01,0.01,\n0.01,0.\n"
    d += section("RUB") + CLAMP + "*SURFACE,NAME=TOP,TYPE=NODE\nZL,\n"
    d += step("*CLOAD\nNLLL,3,-0.05\n" + prints(nset="NLLL", elset="E1", el="S,E", efile="S"),
              params=",NLGEOM,INC=100", procline="0.1,1.")
    add("hyper_ogden3_cantilever", d)

    for n, lines in ((1, ["0.164861,8.88413,0.2,0."]),
                     (2, ["0.164861,8.88413,2.302e-5,-4.81798,0.,0.", "0.12,8.,2.e-5,-4.5,0.,0.,100."]),
                     (3, ["0.16,8.8,2.3e-5,-4.8,0.01,2.,0.,0.", "0.,"])):
        m, co, ne = box(2, 1, 1, 10., 5., 5., "C3D8")
        d = hdr(f"hyperfoam N={n}: uniaxial compression and recovery (NLGEOM)")
        lines2 = lines
        if n == 2:
            lines2 = ["0.164861,8.88413,2.302e-5,-4.81798,0.,0.,0."] + lines[1:]
        d += m + f"*MATERIAL,NAME=FOAM\n*HYPERFOAM,N={n}\n" + "\n".join(lines2) + "\n"
        d += section("FOAM") + SYM
        if n == 2:
            d += "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,40.\n"
        pr = prints(nset="NLLL", el="S,E,ENER", efile="S,E")
        d += step("*BOUNDARY\nXL,1,1,-4.\n" + pr, params=",NLGEOM,INC=100", procline="0.1,1.")
        d += step("*BOUNDARY\nXL,1,1,-1.\n" + pr, params=",NLGEOM,INC=100", procline="0.25,1.")
        add(f"hyperfoam_n{n}", d)


# ============================================================ USER MATERIALS
def umat_cases():
    m, co, ne = box(4, 1, 1, 20., 5., 5., "C3D20")
    # ABAQUS-style umat with orientation, linear and NLGEOM
    d = hdr("ABAQUS user material (umat.f) with a rotated orientation, linear static")
    d += m + "*MATERIAL,NAME=ABAQUS\n*USER MATERIAL,CONSTANTS=2\n210000.,.3\n"
    d += "*ORIENTATION,NAME=OR1\n1.,1.,0.,-1.,1.,0.\n" + section("ABAQUS", "OR1") + CLAMP
    d += step("*CLOAD\nNLLL,3,-200.\nNLLL,2,100.\n" + prints(nset="NLLL", el="S,E", efile="S"))
    add("umat_abaqus_orient", d)

    d = hdr("ABAQUSNL user material with orientation, NLGEOM")
    d += m + "*MATERIAL,NAME=ABAQUSNL\n*USER MATERIAL,CONSTANTS=2\n210000.,.3\n"
    d += "*ORIENTATION,NAME=OR1\n1.,1.,0.,-1.,1.,0.\n" + section("ABAQUSNL", "OR1") + CLAMP
    d += step("*CLOAD\nNLLL,3,-200.\n" + prints(nset="NLLL", el="S,E", efile="S"), params=",NLGEOM", procline="0.25,1.")
    add("umat_abaqusnl_orient", d)

    # Ciarlet large-strain linear elasticity, temperature table
    d = hdr("Ciarlet large-strain elasticity (CIARLET_EL user material) with temperature table, NLGEOM")
    d += m + "*MATERIAL,NAME=CIARLET_ELSTEEL\n*USER MATERIAL,CONSTANTS=2\n210000.,.3,0.\n180000.,.3,400.\n"
    d += section("CIARLET_ELSTEEL") + SYM + "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,100.\n"
    d += step("*BOUNDARY\nXL,1,1,2.\n" + prints(nset="NLLL", el="S,E", efile="S"), params=",NLGEOM", procline="0.25,1.")
    d += step("*TEMPERATURE\nNALL,300.\n*BOUNDARY\nXL,1,1,2.\nXL,3,3,1.\n" + prints(nset="NLLL", el="S,E", efile="S"), params=",NLGEOM", procline="0.25,1.")
    add("umat_ciarlet_temp", d)

    # elastic fiber: two fibers, orientation
    mb, cob, neb = box(2, 1, 1, 10., 5., 5., "C3D8")
    d = hdr("ELASTIC_FIBER (Holzapfel) material with two fiber families and a local orientation, NLGEOM")
    d += mb + "*MATERIAL,NAME=ELASTIC_FIBERART\n*USER MATERIAL,CONSTANTS=10\n"
    d += "1.92505,0.026,0.7071,0.7071,2.3632,0.8393,0.7071,-0.7071,\n2.3632,0.8393\n"
    d += "*ORIENTATION,NAME=OR1\n1.,0.,0.,0.,1.,0.\n2,30.\n" + section("ELASTIC_FIBERART", "OR1") + SYM
    pr = prints(nset="NLLL", el="S,E", efile="S")
    d += step("*BOUNDARY\nXL,1,1,3.\n" + pr, params=",NLGEOM,INC=100", procline="0.1,1.")
    d += step("*BOUNDARY\nXL,1,1,-1.\n" + pr, params=",NLGEOM,INC=100", procline="0.1,1.")
    add("umat_elastic_fiber_orient", d)

    mb, cob, neb = box(2, 1, 1, 10., 5., 5., "C3D8")
    # tension only / compression only: bending of a cantilever
    for nm, lab in (("TENSION_ONLY", "tension_only"), ("COMPRESSION_ONLY", "compression_only")):
        d = hdr(f"{nm} user material: uniaxial loading then reversal with transverse stretch, temperature table, NLGEOM")
        sg = 1. if nm == "TENSION_ONLY" else -1.
        d += mb + f"*MATERIAL,NAME={nm}X\n*USER MATERIAL,CONSTANTS=2\n3000.,1.,0.\n2500.,1.,100.\n"
        d += section(f"{nm}X") + SYM + "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,50.\n"
        pr = prints(nset="NLLL", el="S,E", efile="S")
        d += step(f"*BOUNDARY\nXL,1,1,{0.5 * sg}\n" + pr, params=",NLGEOM,INC=100", procline="0.1,1.")
        d += step(f"*BOUNDARY\nXL,1,1,{-0.2 * sg}\nYL,2,2,{0.3 * sg}\n" + pr, params=",NLGEOM,INC=100", procline="0.1,1.")
        d += step(f"*BOUNDARY\nXL,1,1,{0.4 * sg}\nYL,2,2,{0.2 * sg}\n" + pr, params=",NLGEOM,INC=100", procline="0.1,1.")
        add(f"umat_{lab}_uniaxial", d)

    # ideal gas: compression of a gas-filled block
    d = hdr("IDEAL_GAS user material with *PHYSICAL CONSTANTS, compression (NLGEOM)")
    d += mb + "*MATERIAL,NAME=IDEAL_GASAIR\n*USER MATERIAL,CONSTANTS=1\n0.287E-3\n"
    d += section("IDEAL_GASAIR") + SYM + "*PHYSICAL CONSTANTS,ABSOLUTE ZERO=-273.15\n"
    d += "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,20.\n"
    d += step("*BOUNDARY\nXL,1,1,-3.\nYL,2,2,0.\nZL,3,3,0.\n*TEMPERATURE\nNALL,80.\n" + prints(nset="NLLL", el="S,E", efile="S"),
              params=",NLGEOM", procline="0.25,1.")
    add("umat_ideal_gas", d)

    # single crystal, rotated, shear, two temperatures
    sc = ("135468.,68655.,201207.,1550.,3.89,18.E4,1500.,1.5,\n100.,80.,-80.,500.,980.,3.89,9.E4,1500.,\n2.,100.,70.,-50.,{t}\n")
    d = hdr("Cailletaud single crystal model with temperature table and rotated crystal axes, shear loading")
    d += mb + "*MATERIAL,NAME=SINGLE_CRYSTALNI\n*USER MATERIAL,CONSTANTS=21\n" + sc.format(t="20.")
    d += sc.replace("135468.", "120000.").format(t="800.") + "*DEPVAR\n60\n"
    d += "*ORIENTATION,NAME=OR1\n1.,0.,1.,0.,1.,0.\n" + section("SINGLE_CRYSTALNI", "OR1")
    d += "*BOUNDARY\nX0,1,3\n*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,400.\n"
    d += step("*BOUNDARY\nXL,1,1,0.\nXL,2,2,0.06\nXL,3,3,0.\n" + prints(nset="XL", nodes="RF", elset="E1", el="S,SDV", efile="S,SDV"),
              params=",NLGEOM,INC=200", procline="0.1,1.")
    add("umat_single_crystal_shear", d)

    d = hdr("Cailletaud single crystal creep model with orientation, *VISCO")
    d += mb + "*MATERIAL,NAME=SINGLE_CRYSTAL_CREEPX\n*USER MATERIAL,CONSTANTS=7\n135468.,68655.,201207.,1550.,3.89,980.,3.89,400.\n"
    d += "120000.,60000.,180000.,1300.,3.5,900.,3.5,900.\n*DEPVAR\n24\n"
    d += "*ORIENTATION,NAME=OR1\n1.,1.,0.,-1.,1.,0.\n" + section("SINGLE_CRYSTAL_CREEPX", "OR1") + SYM
    d += "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,600.\n"
    d += step("*CLOAD\nXL,1,50.\n" + prints(nset="NLLL", elset="E1", el="S,SDV", efile="S,SDV"),
              params=",INC=200", proc="*VISCO,CETOL=1.E-3", procline="0.1,1.")
    add("umat_single_crystal_creep", d)

    # aniso creep user material with orientation and temperature table
    d = hdr("ANISO_CREEP user material (orthotropic elasticity, creep.f) with orientation and temperatures")
    d += mb + "*MATERIAL,NAME=ANISO_CREEPX\n*USER MATERIAL,CONSTANTS=9\n"
    d += "282692.3,121153.8,282692.3,121153.8,121153.8,282692.3,80769.,80769.,\n80769.,20.\n"
    d += "250000.,110000.,250000.,110000.,110000.,250000.,70000.,70000.,\n70000.,500.\n*DEPVAR\n7\n"
    d += "*ORIENTATION,NAME=OR1\n1.,1.,0.,-1.,1.,0.\n" + section("ANISO_CREEPX", "OR1") + SYM
    d += "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,300.\n"
    d += step("*CLOAD\nXL,1,20.\n" + prints(nset="NLLL", elset="E1", el="S,SDV", efile="S,SDV"),
              params=",INC=200", proc="*VISCO,CETOL=1.E-3", procline="0.1,1.")
    add("umat_aniso_creep_orient", d)

    # undo nlgeom (orthotropic, 9 constants), large rotation of a beam
    d = hdr("UNDO_NLGEOM_LIN_EL user material (orthotropic) for rotation-insensitive linear strains under large rotation")
    d += m + "*MATERIAL,NAME=UNDO_NLGEOM_LIN_ELORT\n*USER MATERIAL,CONSTANTS=9\n" + ortho_line(ORTHO)
    d += section("UNDO_NLGEOM_LIN_ELORT") + "*NODE\n9001,0.,2.5,2.5\n9002,0.,2.5,2.5\n"
    d += "*RIGID BODY,NSET=X0,REF NODE=9001,ROT NODE=9002\n*BOUNDARY\n9001,1,3\n9002,1,2\n"
    d += step("*BOUNDARY\n9002,3,3,0.8\n*CLOAD\nXL,1,100.\n" + prints(nset="NLLL", el="S,E", efile="S"),
              params=",NLGEOM", procline="0.25,1.")
    add("umat_undo_nlgeom_ortho_rotation", d)

    # LIN_ISO_EL user material with temperature table vs. the builtin, in one model (two element sets)
    d = hdr("LIN_ISO_EL user material with temperature table, cantilever with thermal gradient")
    d += m + "*MATERIAL,NAME=LIN_ISO_ELT\n*USER MATERIAL,CONSTANTS=2\n210000.,.3,0.\n150000.,.28,500.\n"
    d += section("LIN_ISO_ELT") + CLAMP + "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,0.\n"
    d += step("*TEMPERATURE\n" + tempfield(co, lambda x, y, z: 20 * x) + "*CLOAD\nNLLL,3,-100.\n" + prints(nset="NLLL", el="S,E", efile="S"))
    add("umat_lin_iso_el_temp", d)

    # *DEPVAR + *INITIAL CONDITIONS,TYPE=SOLUTION for ANISO_CREEP state variables
    d = hdr("*INITIAL CONDITIONS,TYPE=SOLUTION: prescribed initial creep state variables for ANISO_CREEP")
    d += mb + "*MATERIAL,NAME=ANISO_CREEP\n*USER MATERIAL,CONSTANTS=9\n"
    d += "282692.3,121153.8,282692.3,121153.8,121153.8,282692.3,80769.,80769.,\n80769.\n*DEPVAR\n7\n"
    d += section("ANISO_CREEP") + SYM + "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,100.\n"
    d += "*INITIAL CONDITIONS,TYPE=SOLUTION\n"
    for e in (1, 2):
        for ip in range(1, 9):
            d += f"{e},{ip},2.E-5,2.E-5,-1.E-5,-1.E-5,0.,0.,\n0.,\n"
    d += step("*CLOAD\nXL,1,20.\n" + prints(nset="NLLL", elset="E1", el="S,SDV", efile="S,SDV"),
              params=",INC=200", proc="*VISCO,CETOL=1.E-3", procline="0.1,1.")
    add("initial_solution_depvar", d)

    d = hdr("*INITIAL CONDITIONS,TYPE=SOLUTION,USER (sdvini.f) with an ABAQUS umat and *DEPVAR")
    d += mb + "*MATERIAL,NAME=ABAQUS\n*USER MATERIAL,CONSTANTS=2\n210000.,.3\n*DEPVAR\n4\n"
    d += section("ABAQUS") + SYM + "*INITIAL CONDITIONS,TYPE=SOLUTION,USER\n"
    d += step("*BOUNDARY\nXL,1,1,0.01\n" + prints(nset="NLLL", elset="E1", el="S,SDV", efile="S,SDV"))
    add("initial_solution_user", d)


# ===================================================== INITIAL CONDITIONS etc.
def initial_cases():
    m, co, ne = box(2, 1, 1, 10., 5., 5., "C3D8")
    # explicit initial stresses at every integration point, equilibrated by a static step
    d = hdr("*INITIAL CONDITIONS,TYPE=STRESS per integration point: residual stress relaxation in a free block")
    d += m + "*MATERIAL,NAME=EL\n*ELASTIC\n210000.,.3\n" + section("EL") + "*BOUNDARY\nN000,1,3\nNL00,2,3\nX0,1,1\n"
    d += "*INITIAL CONDITIONS,TYPE=STRESS\n"
    for e in (1, 2):
        for ip in range(1, 9):
            d += f"{e},{ip},{50. * e:.1f},{-20. * ip:.1f},10.,5.,0.,-3.\n"
    d += step(prints(nset="NALL", nodes="U", el="S,E", efile="S"))
    add("initial_stress_explicit", d)

    # user initial stresses (sigini.f), plastic material
    m2, co2, ne2 = box(3, 2, 1, 15., 10., 5., "C3D20R")
    d = hdr("*INITIAL CONDITIONS,TYPE=STRESS,USER (sigini.f) on a plastic block, then loading (NLGEOM)")
    d += m2 + "*MATERIAL,NAME=PL\n*ELASTIC\n210000.,.3\n*PLASTIC\n800.,0.\n900.,0.1\n" + section("PL") + SYM
    d += "*INITIAL CONDITIONS,TYPE=STRESS,USER\n"
    d += step("*BOUNDARY\nXL,1,1,0.02\n" + prints(nset="XL", nodes="U,RF", elset="E1", el="S,PEEQ", efile="S"),
              params=",NLGEOM", procline="0.5,1.")
    add("initial_stress_user_plastic", d)

    # initial plastic strain + initial strain increase
    d = hdr("*INITIAL CONDITIONS,TYPE=PLASTIC STRAIN with *INITIAL STRAIN INCREASE in later steps")
    d += m + "*MATERIAL,NAME=EL\n*ELASTIC\n210000.,.3\n" + section("EL") + SYM
    d += "*INITIAL CONDITIONS,TYPE=PLASTIC STRAIN\n"
    for e in (1, 2):
        for ip in range(1, 9):
            d += f"{e},{ip},0.001,-0.0005,-0.0005,0.,0.,0.\n"
    d += "99,1,0.1,0.,0.,0.,0.,0.\n"
    pr = prints(nset="NALL", nodes="U", el="S,E", efile="S")
    d += step(pr)
    inc = "*INITIAL STRAIN INCREASE\n" + "".join(f"1,{ip},0.0005,0.,0.,0.0002,0.,0.\n" for ip in range(1, 9))
    d += step(inc + pr)
    d += step("*INITIAL STRAIN INCREASE\n2,3,0.,0.001,0.,0.,0.,0.\n" + pr)
    add("initial_plastic_strain_increase", d)

    # initial plastic strain with plasticity, NLGEOM
    d = hdr("*INITIAL CONDITIONS,TYPE=PLASTIC STRAIN in an elastoplastic block with NLGEOM")
    d += m + "*MATERIAL,NAME=PL\n*ELASTIC\n210000.,.3\n*PLASTIC\n300.,0.\n400.,0.1\n" + section("PL") + SYM
    d += "*INITIAL CONDITIONS,TYPE=PLASTIC STRAIN\n"
    for ip in range(1, 9):
        d += f"1,{ip},0.002,-0.001,-0.001,0.,0.,0.\n"
    d += step("*BOUNDARY\nXL,1,1,0.03\n" + prints(nset="NLLL", el="S,E,PEEQ", efile="S"), params=",NLGEOM", procline="0.25,1.")
    add("initial_plastic_strain_nlgeom", d)

    # initial displacement + velocity with node sets (one generated), implicit dynamics
    m3, co3, ne3 = box(6, 1, 1, 60., 5., 5., "C3D8I")
    d = hdr("*INITIAL CONDITIONS,TYPE=DISPLACEMENT and TYPE=VELOCITY with node sets, implicit dynamics with Rayleigh *DAMPING")
    d += m3 + "*NSET,NSET=NGEN,GENERATE\n1,%d,1\n" % len(co3)
    d += "*MATERIAL,NAME=EL\n*ELASTIC\n210000.,.3\n*DENSITY\n7.8E-9\n*DAMPING,ALPHA=5.,BETA=1.E-5\n"
    d += section("EL") + CLAMP
    d += "*INITIAL CONDITIONS,TYPE=VELOCITY\nNGEN,3,1000.\nX0,3,0.\nNLLL,2,200.\n"
    d += "*INITIAL CONDITIONS,TYPE=DISPLACEMENT\nXL,3,0.5\n" + "".join(
        f"{n},3,{0.5 * (x / 60.) ** 2:.6g}\n" for n, x, y, z in co3 if 0 < x < 60)
    d += step(prints(nset="NLLL", nodes="U,V", elset="E1", el="S", nfile="U,V", efile="S"),
              params=",INC=1000", proc="*DYNAMIC", procline="1.E-5,4.E-4")
    add("initial_disp_velocity_dynamic", d)

    # beam elements with initial temperature gradients
    d = hdr("*INITIAL CONDITIONS,TYPE=TEMPERATURE with beam temperature gradients (B32R), thermal bending")
    d += "*NODE,NSET=NALL\n" + "".join(f"{i},{i * 5.},0.,0.\n" for i in range(1, 22))
    d += "*ELEMENT,TYPE=B32R,ELSET=EALL\n" + "".join(f"{e},{2 * e - 1},{2 * e},{2 * e + 1}\n" for e in range(1, 11))
    d += "*MATERIAL,NAME=EL\n*ELASTIC\n210000.,.3\n*EXPANSION,ZERO=0.\n1.2E-5\n"
    d += "*BEAM SECTION,ELSET=EALL,MATERIAL=EL,SECTION=RECT\n4.,2.\n0.,1.,0.\n"
    d += "*BOUNDARY\n1,1,6\n*NSET,NSET=TIP\n21,\n"
    d += "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,0.,0.,0.\n"
    d += step("*TEMPERATURE\nNALL,100.,20.,-10.\n" + prints(nset="TIP", nodes="U", el="S", efile="S"))
    add("initial_temp_beam_gradient", d)


# ======================================================== DAMPING / THERMAL
def misc_cases():
    m, co, ne = box(6, 1, 1, 60., 5., 5., "C3D20R")
    d = hdr("*DAMPING,STRUCTURAL in a steady state dynamics step after *FREQUENCY, temperature-dependent density")
    d += m + "*MATERIAL,NAME=EL\n*ELASTIC\n210000.,.3\n*DENSITY\n7.8E-9,0.\n7.6E-9,200.\n*DAMPING,STRUCTURAL=0.02\n"
    d += section("EL") + CLAMP + "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,100.\n"
    d += step("*NODE FILE\nU\n", proc="*FREQUENCY", procline="4")
    d += step("*CLOAD\nNLLL,3,1.\n*NODE PRINT,NSET=NLLL\nU\n", proc="*STEADY STATE DYNAMICS", procline="100.,2000.,20")
    add("damping_structural_ssd", d)

    # orthotropic conductivity + specific heat table, transient heat transfer with orientation
    m, co, ne = box(5, 2, 1, 50., 20., 5., "C3D8")
    d = hdr("orthotropic temperature-dependent conductivity and specific heat with orientation, transient heat transfer")
    d += m + "*MATERIAL,NAME=TH\n*CONDUCTIVITY,TYPE=ORTHO\n50.,10.,5.,0.\n40.,8.,4.,500.\n"
    d += "*SPECIFIC HEAT\n450.E6,0.\n600.E6,500.\n*DENSITY\n7.8E-9\n"
    d += "*ORIENTATION,NAME=OR1\n1.,1.,0.,-1.,1.,0.\n" + section("TH", "OR1")
    d += "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,20.\n*BOUNDARY\nX0,11,11,400.\n"
    d += step("*NODE PRINT,NSET=XL\nNT\n*EL PRINT,ELSET=E1\nHFL\n*NODE FILE\nNT\n*EL FILE\nHFL\n",
              params=",INC=200", proc="*HEAT TRANSFER", procline="1.,20.")
    add("conductivity_ortho_transient", d)

    # anisotropic conductivity, steady state, and iso conductivity table in a second material
    m, co, ne = box(4, 4, 1, 40., 40., 5., "C3D20R")
    d = hdr("anisotropic conductivity (TYPE=ANISO) and isotropic table in two regions, steady heat transfer")
    d += m + "*ELSET,ELSET=LEFT\n" + ",".join(str(e) for e in range(1, 17) if (e - 1) % 4 < 2) + ",\n"
    d += "*ELSET,ELSET=RIGHT\n" + ",".join(str(e) for e in range(1, 17) if (e - 1) % 4 >= 2) + ",\n"
    d += "*MATERIAL,NAME=AN\n*CONDUCTIVITY,TYPE=ANISO\n50.,20.,5.,15.,0.,0.,0.\n40.,15.,4.,10.,0.,0.,300.\n"
    d += "*MATERIAL,NAME=IS\n*CONDUCTIVITY,TYPE=ISO\n10.,0.\n20.,300.\n"
    d += section("AN", elset="LEFT") + section("IS", elset="RIGHT")
    d += "*BOUNDARY\nX0,11,11,300.\nXL,11,11,0.\n"
    d += step("*NODE PRINT,NSET=Y0\nNT\n*EL PRINT,ELSET=E1\nHFL\n*NODE FILE\nNT\n",
              proc="*HEAT TRANSFER,STEADY STATE", procline="1.,1.")
    add("conductivity_aniso_steady", d)

    # coupled temperature-displacement with temperature-dependent plastic + expansion
    m, co, ne = box(4, 1, 1, 40., 5., 5., "C3D8")
    d = hdr("coupled temperature-displacement with temperature-dependent plasticity, expansion and conductivity")
    d += m + "*MATERIAL,NAME=TP\n*ELASTIC\n210000.,.3,0.\n150000.,.3,800.\n*PLASTIC\n300.,0.,0.\n350.,0.1,0.\n100.,0.,800.\n130.,0.1,800.\n"
    d += "*EXPANSION,ZERO=0.\n1.2E-5,0.\n1.6E-5,800.\n*CONDUCTIVITY\n50.,0.\n30.,800.\n*SPECIFIC HEAT\n450.E6\n*DENSITY\n7.8E-9\n"
    d += section("TP") + "*BOUNDARY\nX0,1,3\nXL,1,3\n*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,0.\n"
    d += step("*BOUNDARY\nX0,11,11,700.\n" + prints(nset="NLLL", nodes="U,NT,RF", elset="EALL", el="S,PEEQ", nfile="U,NT", efile="S,PEEQ"),
              params=",INC=200", proc="*COUPLED TEMPERATURE-DISPLACEMENT", procline="1.,10.")
    add("coupled_thermal_plastic", d)

    # Mohr-Coulomb plasticity with hardening
    m, co, ne = box(1, 1, 2, 5., 5., 10., "C3D8")
    d = hdr("Mohr-Coulomb plasticity with cohesion hardening, triaxial compression")
    d += m + "*MATERIAL,NAME=SOIL\n*ELASTIC\n20000.,.25\n*MOHR COULOMB\n30.,10.\n*MOHR COULOMB HARDENING\n20.,0.\n30.,0.02\n35.,0.1\n"
    d += section("SOIL") + "*BOUNDARY\nX0,1,1\nY0,2,2\nZ0,3,3\n*SURFACE,NAME=SX,TYPE=ELEMENT\n" + "".join(f"{e},S4\n" for e in (1, 2))
    d += step("*DLOAD\n" + "".join(f"{e},P4,20.\n{e},P5,20.\n" for e in (1, 2)) + "*BOUNDARY\nZL,3,3,-0.3\n"
              + prints(nset="ZL", nodes="U,RF", el="S,E,PEEQ", efile="S,PEEQ"), params=",INC=200", procline="0.05,1.")
    add("mohr_coulomb_hardening", d)

    # unrecognized parameters on many material cards: warnings, run continues
    m, co, ne = box(2, 1, 1, 10., 5., 5., "C3D8")
    d = hdr("unrecognized parameters on material cards produce warnings but the analysis runs")
    d += m + "*MATERIAL,NAME=W\n*ELASTIC,TYPE=ISO\n210000.,.3\n*DENSITY,FOO=1\n7.8E-9\n*EXPANSION,BAR=2\n1.2E-5\n"
    d += "*PLASTIC,HARDENING=ISOTROPIC,COLOR=RED\n300.,0.\n400.,0.1\n*CONDUCTIVITY,SPEED=3\n50.\n*SPECIFIC HEAT,X=1\n450.E6\n"
    d += "*DAMPING,GAMMA=0.1\n*MATERIAL,NAME=W2\n*DEFORMATION PLASTICITY,TYPE=X\n200000.,.3,300.,8.,0.4\n"
    d += "*MATERIAL,NAME=W3\n*HYPERFOAM,N=1,Q=2\n0.16,8.8,0.2\n*MATERIAL,NAME=W4\n*HYPERELASTIC,NEO HOOKE,ZZZ\n0.5,0.02\n"
    d += "*MATERIAL,NAME=W5\n*ELASTIC\n210000.,.3\n*CREEP,LAW=NORTON,Y=1\n1.E-10,5.,0.\n"
    d += "*MATERIAL,NAME=W6\n*ELASTIC\n210000.,.3\n*PLASTIC,HARDENING=COMBINED\n300.,0.\n*CYCLIC HARDENING,K=1\n300.,0.\n"
    d += "*MATERIAL,NAME=W7\n*USER MATERIAL,CONSTANTS=2,FOO=3\n210000.,.3\n*DEPVAR,BAR=1\n2\n"
    d += "*ORIENTATION,NAME=OR1,DEFINITION=COORDINATES\n1.,0.,0.,0.,1.,0.\n"
    d += section("W", "OR1") + SYM + "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,0.\n"
    d += step("*BOUNDARY\nXL,1,1,0.03\n" + prints(nset="NLLL", el="S,PEEQ", efile="S"), procline="0.5,1.")
    add("warnings_unknown_parameters", d)


# ================================================================ ERRORS
def error_cases():
    m, co, ne = box(1, 1, 1, 5., 5., 5., "C3D8")
    tail = section("M") + SYM + step("*BOUNDARY\nXL,1,1,0.01\n" + prints(nset="NLLL", el="S", nfile="", efile=""))
    errs = {
        "elastic_unknown_type": "*MATERIAL,NAME=M\n*ELASTIC,TYPE=CUBIC\n210000.,.3\n",
        "elastic_poisson_half": "*MATERIAL,NAME=M\n*ELASTIC\n210000.,.5\n",
        "plastic_after_aniso": "*MATERIAL,NAME=M\n*ELASTIC,TYPE=ANISO\n" + aniso_lines() + "*PLASTIC\n300.,0.\n",
        "hyperelastic_bad_order": "*MATERIAL,NAME=M\n*HYPERELASTIC,NEO HOOKE,N=2\n0.5,0.02\n",
                "creep_without_elastic": "*MATERIAL,NAME=M\n*CREEP\n1.E-10,5.,0.\n",
        "density_without_material": "*DENSITY\n7.8E-9\n*MATERIAL,NAME=M\n*ELASTIC\n210000.,.3\n",
        "rate_dependent_without_type": "*MATERIAL,NAME=M\n*ELASTIC\n210000.,.3\n*PLASTIC,HARDENING=JOHNSON COOK\n240.,1220.,.66,0.77\n*RATE DEPENDENT\n0.03,1.\n",
    }
    for k, mat in errs.items():
        add("err_" + k, hdr("error: " + k.replace("_", " ")) + m + mat + tail)
    # model-definition / step placement errors
    d = hdr("error: *CHANGE MATERIAL naming a nonexistent material")
    d += m + "*MATERIAL,NAME=M\n*ELASTIC\n210000.,.3\n*PLASTIC\n300.,0.\n" + section("M") + SYM
    d += step("*CHANGE MATERIAL,NAME=NOPE\n*CHANGE PLASTIC\n200.,0.\n*BOUNDARY\nXL,1,1,0.01\n")
    add("err_change_material_nonexistent", d)
    d = hdr("error: *CHANGE PLASTIC for a material without plastic data")
    d += m + "*MATERIAL,NAME=M\n*ELASTIC\n210000.,.3\n" + section("M") + SYM
    d += step("*CHANGE MATERIAL,NAME=M\n*CHANGE PLASTIC\n200.,0.\n*BOUNDARY\nXL,1,1,0.01\n")
    add("err_change_plastic_elastic_only", d)


# ============================================================ round 2 additions
def mixed_elements():
    """Unconnected single elements of every solid type, each sitting on the plane y=0."""
    nodes, els = [], []
    nid = [0]

    def node(x, y, z):
        nid[0] += 1
        nodes.append((nid[0], x, y, z))
        return nid[0]

    def mid(a, b):
        pa, pb = nodes[a - 1], nodes[b - 1]
        return node((pa[1] + pb[1]) / 2, (pa[2] + pb[2]) / 2, (pa[3] + pb[3]) / 2)

    off = 0.
    # hexahedra
    for et in ("C3D8R", "C3D8", "C3D20", "C3D20R"):
        c = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)]
        ids = [node(x + off, y, z) for x, y, z in c]
        if et.startswith("C3D20"):
            ed = [(0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4), (0, 4), (1, 5), (2, 6), (3, 7)]
            ids += [mid(ids[a], ids[b]) for a, b in ed]
        els.append((et, ids)); off += 2
    # wedges (triangle 1-2-3 in z=0, 4-5-6 in z=1)
    for et in ("C3D6", "C3D15"):
        c = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (0, 1, 1)]
        ids = [node(x + off, y, z) for x, y, z in c]
        if et == "C3D15":
            ed = [(0, 1), (1, 2), (2, 0), (3, 4), (4, 5), (5, 3), (0, 3), (1, 4), (2, 5)]
            ids += [mid(ids[a], ids[b]) for a, b in ed]
        els.append((et, ids)); off += 2
    # tetrahedra
    for et in ("C3D4", "C3D10"):
        c = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)]
        ids = [node(x + off, y, z) for x, y, z in c]
        if et == "C3D10":
            ed = [(0, 1), (1, 2), (2, 0), (0, 3), (1, 3), (2, 3)]
            ids += [mid(ids[a], ids[b]) for a, b in ed]
        els.append((et, ids)); off += 2
    t = "*NODE,NSET=NALL\n" + "".join(f"{n},{x:.6g},{y:.6g},{z:.6g}\n" for n, x, y, z in nodes)
    for i, (et, ids) in enumerate(els, 1):
        lines = [str(i)] + [str(x) for x in ids]
        txt = ",".join(lines[:16]) + ("," + "\n" + ",".join(lines[16:]) if len(lines) > 16 else "")
        t += f"*ELEMENT,TYPE={et},ELSET=EALL\n{txt}\n"
    t += "*NSET,NSET=BOT\n" + "".join(f"{n},\n" for n, x, y, z in nodes if abs(y) < 1e-9)
    t += "*NSET,NSET=TOPN\n" + "".join(f"{n},\n" for n, x, y, z in nodes if abs(y - 1) < 1e-9)
    return t, len(els)


def round2_cases():
    # user initial stress (sigini.f) on every solid element type, then a load step
    t, nel = mixed_elements()
    d = hdr("*INITIAL CONDITIONS,TYPE=STRESS,USER on hexahedral, wedge and tetrahedral elements (linear and quadratic)")
    d += t + "*MATERIAL,NAME=EL\n*ELASTIC\n210000.,.3\n" + section("EL") + "*BOUNDARY\nBOT,1,3\n"
    d += "*INITIAL CONDITIONS,TYPE=STRESS,USER\n"
    d += step("*CLOAD\nTOPN,2,10.\n" + prints(nset="TOPN", nodes="U", el="S,E", efile="S"))
    add("initial_stress_user_all_elements", d)

    # explicit initial plastic strains on the same mixed mesh
    d = hdr("*INITIAL CONDITIONS,TYPE=PLASTIC STRAIN and *INITIAL STRAIN INCREASE on mixed solid element types")
    d += t + "*MATERIAL,NAME=EL\n*ELASTIC\n210000.,.3\n" + section("EL") + "*BOUNDARY\nBOT,1,3\n"
    d += "*INITIAL CONDITIONS,TYPE=PLASTIC STRAIN\n"
    for e in range(1, nel + 1):
        d += f"{e},1,0.001,0.,-0.001,0.0005,0.,0.\n"
    d += step(prints(nset="TOPN", nodes="U", el="S", efile="S"))
    d += step("*INITIAL STRAIN INCREASE\n" + "".join(f"{e},1,0.,0.001,0.,0.,0.0002,0.\n" for e in range(1, nel + 1))
              + prints(nset="TOPN", nodes="U", el="S", efile="S"))
    add("initial_plastic_strain_all_elements", d)

    # orientation through a *DISTRIBUTION with an additional rotation, orthotropic material
    m, co, ne = box(4, 1, 1, 20., 5., 5., "C3D20R")
    d = hdr("orthotropic material with an *ORIENTATION defined through a *DISTRIBUTION plus an additional rotation")
    d += m + "*ELSET,ELSET=EA\n1,2\n*ELSET,ELSET=EB\n4,\n"
    d += "*DISTRIBUTION,NAME=DI\n,1.,0.,0.,0.,1.,0.\nEA,1.,1.,0.,-1.,1.,0.\nEB,0.,0.,1.,0.,1.,0.\n"
    d += "*ORIENTATION,NAME=OR1\nDI\n3,10.\n"
    d += "*MATERIAL,NAME=ORT\n*ELASTIC,TYPE=ORTHO\n" + ortho_line(ORTHO) + section("ORT", "OR1") + CLAMP
    d += step("*CLOAD\nXL,1,100.\nXL,3,-20.\n" + prints(nset="XL", nodes="U", el="S,E", efile="S,E"))
    add("orientation_distribution_rotation", d)

    # cylindrical distribution-based orientation with anisotropic expansion and heating
    d = hdr("cylindrical *ORIENTATION through a *DISTRIBUTION, orthotropic expansion under heating")
    d += m + "*ELSET,ELSET=EA\n1,2\n"
    d += "*DISTRIBUTION,NAME=DC\n,0.,2.5,2.5,20.,2.5,2.5\nEA,0.,0.,0.,20.,0.,0.\n"
    d += "*ORIENTATION,NAME=OC,SYSTEM=CYLINDRICAL\nDC\n"
    d += "*MATERIAL,NAME=ORT\n*ELASTIC,TYPE=ORTHO\n" + ortho_line(ORTHO)
    d += "*EXPANSION,TYPE=ORTHO\n1.E-5,3.E-5,0.5E-5\n" + section("ORT", "OC") + SYM
    d += "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,0.\n"
    d += step("*TEMPERATURE\nNALL,100.\n" + prints(nset="XL", nodes="U", el="S,E,ME", efile="S"))
    add("orientation_distribution_cylindrical", d)

    # gas network with initial total pressures and mass flows given by node sets
    d = hdr("gas pipe network with *INITIAL CONDITIONS of TYPE=TOTAL PRESSURE, MASS FLOW and TEMPERATURE on node sets")
    d += "*NODE,NSET=NALL\n" + "".join(f"{i},{i}.,0.,0.\n" for i in range(1, 8))
    d += "*ELEMENT,TYPE=D,ELSET=EGAS\n2,2,3,4\n3,4,5,6\n*ELEMENT,TYPE=D,ELSET=EIO\n1,0,1,2\n4,6,7,0\n"
    d += "*NSET,NSET=NCORN\n2,4,6\n*NSET,NSET=NMID\n3,5\n*NSET,NSET=NIN\n2,\n"
    d += "*MATERIAL,NAME=GAS\n*SPECIFIC GAS CONSTANT\n287.\n*FLUID CONSTANTS\n1.0045E3,1.84135E-05,300\n1.0292E3,2.66931E-05,500\n1.0745E3,3.33396E-05,700\n1.0982E3,3.62717E-05,800\n"
    d += "*FLUID SECTION,MATERIAL=GAS,ELSET=EGAS,TYPE=GAS PIPE FANNO ISOTHERMAL\n706.8583E-6,30E-3,50E-3,0,1,0,0\n"
    d += "*FLUID SECTION,MATERIAL=GAS,ELSET=EIO,TYPE=GAS PIPE FANNO ISOTHERMAL\n706.8583E-6,30E-3,50E-3,0,1,0,0\n"
    d += "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNCORN,700.\n*INITIAL CONDITIONS,TYPE=TOTAL PRESSURE\nNCORN,5.E5\n4,4.5E5\n"
    d += "*INITIAL CONDITIONS,TYPE=MASS FLOW\nNMID,0.5\n"
    d += "*BOUNDARY\n2,0,0,700.\n2,2,2,5.E5\n6,2,2,4.E5\n"
    d += step("*NODE PRINT,NSET=NALL\nU,NT,MF,PN\n", params=",INC=100", proc="*HEAT TRANSFER,STEADY STATE", procline="1.,1.")
    add("initial_network_pressure_massflow", d)

    # more error cases
    m, co, ne = box(1, 1, 1, 5., 5., 5., "C3D8")
    tail = section("M") + SYM + step("*BOUNDARY\nXL,1,1,0.01\n" + prints(nset="NLLL", el="S", nfile="", efile=""))
    errs = {
        "hyperelastic_n4": "*MATERIAL,NAME=M\n*HYPERELASTIC,POLYNOMIAL,N=4\n0.3,0.05,0.02\n",
        "plastic_user_ortho": "*MATERIAL,NAME=M\n*ELASTIC,TYPE=ORTHO\n" + ortho_line(ORTHO) + "*PLASTIC,HARDENING=USER\n",
        "cyclic_hardening_without_combined": "*MATERIAL,NAME=M\n*ELASTIC\n210000.,.3\n*PLASTIC\n300.,0.\n*CYCLIC HARDENING\n300.,0.\n",
        "user_material_no_constants": "*MATERIAL,NAME=ABAQUS\n*USER MATERIAL\n210000.,.3\n",
    }
    for k, mat in errs.items():
        add("err_" + k, hdr("error: " + k.replace("_", " ")) + m + mat + tail.replace("MATERIAL=M", "MATERIAL=" + ("ABAQUS" if "user_material" in k else "M")))
    d = hdr("error: additional rotation on a cylindrical *ORIENTATION")
    d += m + "*MATERIAL,NAME=M\n*ELASTIC,TYPE=ORTHO\n" + ortho_line(ORTHO)
    d += "*ORIENTATION,NAME=OC,SYSTEM=CYLINDRICAL\n0.,0.,0.,1.,0.,0.\n1,30.\n" + tail.replace("MATERIAL=M", "MATERIAL=M,ORIENTATION=OC")
    add("err_orientation_cylindrical_rotation", d)
    d = hdr("error: *INITIAL CONDITIONS,TYPE=STRESS for a nonexistent element")
    d += m + "*MATERIAL,NAME=M\n*ELASTIC\n210000.,.3\n*INITIAL CONDITIONS,TYPE=STRESS\n7,1,10.,0.,0.,0.,0.,0.\n" + tail
    add("err_initial_stress_bad_element", d)
    d = hdr("error: *CHANGE PLASTIC with more temperatures than the original *PLASTIC data")
    d += m + "*MATERIAL,NAME=M\n*ELASTIC\n210000.,.3\n*PLASTIC\n300.,0.,0.\n350.,0.1,0.\n" + section("M") + SYM
    d += step("*BOUNDARY\nXL,1,1,0.01\n")
    d += step("*CHANGE MATERIAL,NAME=M\n*CHANGE PLASTIC\n300.,0.,0.\n350.,0.1,0.\n200.,0.,500.\n250.,0.1,500.\n*BOUNDARY\nXL,1,1,0.02\n")
    add("err_change_plastic_too_many_temps", d)


if __name__ == "__main__":
    elastic_cases()
    plastic_cases()
    creep_cases()
    hyper_cases()
    umat_cases()
    initial_cases()
    misc_cases()
    error_cases()
    round2_cases()
    with open(HERE / "cases.jsonl", "w") as f:
        for c in CASES:
            f.write(json.dumps(c) + "\n")
    print(len(CASES), "cases")
