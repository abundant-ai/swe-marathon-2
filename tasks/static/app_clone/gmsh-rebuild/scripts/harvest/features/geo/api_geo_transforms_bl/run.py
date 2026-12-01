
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

gmsh.model.add("tr")
p = [g.addPoint(x, y, 0, 0.3) for x, y in [(0,0),(1,0),(1,1),(0,1)]]
L = [g.addLine(p[i], p[(i+1)%4]) for i in range(4)]
s = g.addPlaneSurface([g.addCurveLoop(L)])
call("copy_bad", g.copy, [(2, 999)])
call("translate_bad", g.translate, [(3, 999)], 1, 0, 0)
call("remove_bad", g.remove, [(2, 999)])
call("remove_pt_used", g.remove, [(0, p[0])])
call("split_bad", g.splitCurve, 999, [p[0]])
call("split_line", g.splitCurve, L[0], [p[1]])
call("ext_layers", g.extrude, [(2, s)], 0, 0, 1, [2, 3], [0.3, 1], True)
call("rev_layers", g.revolve, [(1, L[1])], 0, 3, 0, 1, 0, 0, 1.2, [3], [], True)
call("twist_layers", g.twist, [(1, L[3])], 0, 0, 0, 0, 0, 1, 0, 1, 0, 0.7, [3], [], True)
call("ext_bad", g.extrude, [(2, 999)], 0, 0, 1)
call("ext_mismatch", g.extrude, [(1, L[2])], 0, 1, 0, [1, 2], [1])
call("bl2", g.extrudeBoundaryLayer, [(1, L[2])], [2, 2], [0.02, 0.05], True, False, 1)
call("bl_second", g.extrudeBoundaryLayer, [(1, L[0])], [3], [0.1], False, True)
g.synchronize()
call("ents", gmsh.model.getEntities)
call("gen", gmsh.model.mesh.generate, 2)
gmsh.write("tr.msh")
gmsh.finalize()
