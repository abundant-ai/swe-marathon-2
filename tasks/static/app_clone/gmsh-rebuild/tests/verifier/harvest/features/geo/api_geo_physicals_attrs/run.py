
import gmsh, sys
def call(label, f, *a):
    try:
        r = f(*a)
        print(label, r if not hasattr(r, "tolist") else r.tolist(), flush=True)
        return r
    except Exception as e:
        print(label, "EXC", str(e).split("\n")[0], flush=True)
        return None
gmsh.initialize(sys.argv)
gmsh.option.setNumber("General.Terminal", 1)
g = gmsh.model.geo

gmsh.model.add("phys")
p = [g.addPoint(x, y, 0, 0.25) for x, y in [(0,0),(1,0),(1,1),(0,1)]]
L = [g.addLine(p[i], p[(i+1)%4]) for i in range(4)]
s = g.addPlaneSurface([g.addCurveLoop(L)])
call("pg1", g.addPhysicalGroup, 1, [L[0], L[1]], 5, "two")
call("pg_dup", g.addPhysicalGroup, 1, [L[2]], 5)
call("pg_auto", g.addPhysicalGroup, 1, [L[3]])
call("pg_surf", g.addPhysicalGroup, 2, [s], -1, "dom")
call("rm_bad", g.removePhysicalGroups, [(1, 77)])
g.synchronize()
call("groups", gmsh.model.getPhysicalGroups)
call("rm_all", g.removePhysicalGroups)
g.synchronize()
call("groups_after", gmsh.model.getPhysicalGroups)
g.addPhysicalGroup(2, [s], 9, "again")
call("size", g.mesh.setSize, [(0, p[0]), (0, p[2])], 0.05)
call("size_bad", g.mesh.setSize, [(1, 999)], 0.05)
call("tfc", g.mesh.setTransfiniteCurve, L[0], 6, "Progression", -1.3)
call("tfc_bad_type", g.mesh.setTransfiniteCurve, L[1], 6, "Nope", 1)
call("tfc_neg", g.mesh.setTransfiniteCurve, -L[2], 6, "Progression", 1.2)
call("tfs_bad", g.mesh.setTransfiniteSurface, s, "Weird", [p[0], p[1]])
call("tfs", g.mesh.setTransfiniteSurface, s, "Right", [])
call("rec", g.mesh.setRecombine, 2, s, 30)
call("rec_bad", g.mesh.setRecombine, 3, 999)
call("smooth_bad", g.mesh.setSmoothing, 1, 999, 3)
call("rev_surf", g.mesh.setReverse, 2, s, True)
call("rev_bad", g.mesh.setReverse, 3, 1)
call("alg_bad", g.mesh.setAlgorithm, 1, L[0], 3)
call("sfb_bad", g.mesh.setSizeFromBoundary, 1, L[0], 0)
call("tfv_bad", g.mesh.setTransfiniteVolume, 999)
for x in L[1:]:
    g.mesh.setTransfiniteCurve(x, 6)
g.synchronize()
gmsh.model.mesh.generate(2)
gmsh.write("phys.msh")
gmsh.write("phys.geo_unrolled")
gmsh.finalize()
