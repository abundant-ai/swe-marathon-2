#!/usr/bin/env python3
"""covcmp.py BASE_SUMMARY MERGED_SUMMARY [MINE_TRACE]: per-file line coverage before -> after for the
materials target files, plus totals."""
import json, sys
b = {f["filename"]: f for f in json.load(open(sys.argv[1]))["files"]}
mj = json.load(open(sys.argv[2]))
m = {f["filename"]: f for f in mj["files"]}
T = ["initialconditionss.f", "ddebdf.f", "ddeabm.f", "plastics.f", "creeps.f", "hyperelastics.f",
     "hyperfoams.f", "cyclichardenings.f", "changeplastics.f", "changematerials.f", "ratedependents.f",
     "incplas.f", "elastics.f", "expansions.f", "orientations.f", "deformationplasticitys.f",
     "initialstrainincreases.f", "usermaterials.f", "depvars.f", "dampings.f", "densitys.f",
     "conductivitys.f", "specificheats.f", "materials.f", "rubber.f", "umat_main.f", "umat_abaqus.f",
     "umat_abaqusnl.f", "umat_aniso_creep.f", "umat_aniso_plas.f", "umat_ciarlet_el.f",
     "umat_compression_only.f", "umat_tension_only.f", "umat_elastic_fiber.f", "umat_single_crystal.f",
     "umat_single_crystal_creep.f", "umat_johnson_cook.f", "umat_undo_nlgeom_lin_el.f", "mohrcoulomb.f",
     "mohrcoulombhardenings.f", "mohrcoulombs.f", "sdvini.f", "anisotropic.f", "mafillsm.f",
     "resultsmech.f", "linel.f", "thermmodel.f", "materialdata_me.f", "materialdata_th.f", "incplas_lin.f"]
tb = ta = tt = 0
for f in T:
    if f not in m:
        continue
    x, y = b.get(f, {"line_covered": 0}), m[f]
    tb += x["line_covered"]; ta += y["line_covered"]; tt += y["line_total"]
    print(f"{f:32s} {x['line_covered']:5d} -> {y['line_covered']:5d} / {y['line_total']:5d}")
print(f"{'targets total':32s} {tb:5d} -> {ta:5d} / {tt:5d}")
bt = json.load(open(sys.argv[1]))
print(f"all ccx lines: {bt['line_covered']} -> {mj['line_covered']} / {mj['line_total']}")
