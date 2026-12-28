import math
import sys
import gmsh

gmsh.initialize(sys.argv)
gmsh.option.setNumber("General.Terminal", 0)

gmsh.model.occ.addBox(0, 0, 0, 1, 1, 1)
gmsh.model.occ.synchronize()
gmsh.option.setNumber("Mesh.MeshSizeMax", 0.3)
gmsh.option.setNumber("Mesh.Optimize", 0)
gmsh.model.mesh.generate(3)


def check_stage(label):
    t = gmsh.model.mesh.getElementsByType(4)[0]
    n = len(t)
    v = gmsh.model.mesh.getElementQualities(t, "gamma")
    if n <= 0 or len(v) != n:
        print(f"{label} FAIL count {n} {len(v)}")
        return None
    vals = [float(x) for x in v]
    if not all(math.isfinite(x) for x in vals):
        print(f"{label} FAIL nonfinite")
        return None
    mn = min(vals)
    mean = sum(vals) / n
    mx = max(vals)
    ok = (mn > 0.0) and (mean >= 0.3) and (mx <= 1.0 + 1e-6) and (mn <= mean <= mx + 1e-12)
    print(f"{label} {'ok' if ok else 'FAIL'}")
    return mn, mean


check_stage("raw")
gmsh.model.mesh.optimize("", force=True)
check_stage("gmsh")
gmsh.model.mesh.optimize("Netgen", force=True, niter=3)
check_stage("netgen")
gmsh.model.mesh.optimize("Relocate3D", niter=5, dimTags=[(3, 1)])
check_stage("relocate")
gmsh.write("out.msh")

gmsh.finalize()
