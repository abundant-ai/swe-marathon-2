import math
import sys
import gmsh

gmsh.initialize(sys.argv)
gmsh.option.setNumber("General.Terminal", 0)

gmsh.model.occ.addDisk(0, 0, 0, 1, 0.6)
gmsh.model.occ.synchronize()
gmsh.option.setNumber("Mesh.MeshSizeMax", 0.25)
gmsh.model.mesh.generate(2)
gmsh.model.mesh.setOrder(4)
etype = gmsh.model.mesh.getElementType("triangle", 4)
t0 = gmsh.model.mesh.getElementsByType(etype)[0]
q0 = [float(x) for x in gmsh.model.mesh.getElementQualities(t0, "minSJ")]
ok0 = len(t0) > 0 and len(q0) == len(t0) and all(math.isfinite(x) for x in q0) and max(q0) <= 1.0 + 1e-6
print("min sj before", "ok" if ok0 else "FAIL")
gmsh.model.mesh.optimize("HighOrderElastic")
gmsh.model.mesh.optimize("HighOrder", niter=2)
t1 = gmsh.model.mesh.getElementsByType(etype)[0]
q1 = [float(x) for x in gmsh.model.mesh.getElementQualities(t1, "minSJ")]
ok1 = (
    len(t1) > 0
    and len(q1) == len(t1)
    and all(math.isfinite(x) for x in q1)
    and min(q1) > 0.0
    and max(q1) <= 1.0 + 1e-6
    and (not q0 or min(q1) >= min(q0) - 1e-6)
)
print("min sj after", "ok" if ok1 else "FAIL")
gmsh.write("out.msh")

gmsh.finalize()
