import os
import gmsh

gmsh.initialize()
gmsh.option.setNumber("General.Terminal", 1)
gmsh.model.add("med_view")
g = gmsh.model.geo
p = [g.addPoint(x, y, 0, 0.25) for x, y in ((0, 0), (1, 0), (1, 1), (0, 1))]
ls = [g.addLine(p[i], p[(i + 1) % 4]) for i in range(4)]
s = g.addPlaneSurface([g.addCurveLoop(ls)])
for c in ls:
    g.mesh.setTransfiniteCurve(c, 5)
g.mesh.setTransfiniteSurface(s)
g.synchronize()
gmsh.model.addPhysicalGroup(2, [s], 1, "dom")
gmsh.model.mesh.generate(2)
gmsh.write("mesh.med")
nodes, coords, _ = gmsh.model.mesh.getNodes()
et, etags, _ = gmsh.model.mesh.getElements(2)
m = gmsh.model.getCurrent()
v = gmsh.view.add("nodal")
for s_idx in range(3):
    gmsh.view.addModelData(
        v, s_idx, m, "NodeData", nodes, [[coords[3 * i] + s_idx] for i in range(len(nodes))], time=0.1 * s_idx
    )
w = gmsh.view.add("cellvec")
gmsh.view.addModelData(w, 0, m, "ElementData", etags[0], [[1.0 * k, 2.0, 3.0] for k in range(len(etags[0]))])
for t, f in ((v, "nodal.med"), (w, "cell.med")):
    try:
        gmsh.view.write(t, f)
    except Exception:
        print("write failed", f)
gmsh.clear()
for f in ["mesh.med", "nodal.med", "cell.med"]:
    if os.path.exists(f):
        try:
            gmsh.merge(f)
        except Exception:
            print("merge failed", f)
print("views", gmsh.view.getTags())
for t in gmsh.view.getTags():
    gmsh.view.write(t, "back%d.pos" % t)
gmsh.finalize()
