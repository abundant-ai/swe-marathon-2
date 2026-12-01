import gmsh
gmsh.initialize(); gmsh.option.setNumber("General.Terminal", 1)
for hd in [True, False]:
    gmsh.clear()
    out = gmsh.model.occ.importShapes("shape.brep", hd)
    print("highestDimOnly", hd, len(out), out[:6])
    gmsh.model.occ.synchronize()
    print("ents", [len(gmsh.model.getEntities(d)) for d in range(4)])
for fmt in ["brep", "step", "iges", "nonsense"]:
    gmsh.clear()
    try:
        print(fmt, gmsh.model.occ.importShapes("shape.brep", True, fmt))
    except Exception as e:
        print(fmt, "ERROR", e)
try:
    gmsh.model.occ.importShapes("missing.step")
except Exception as e:
    print("missing ERROR", e)
gmsh.finalize()
