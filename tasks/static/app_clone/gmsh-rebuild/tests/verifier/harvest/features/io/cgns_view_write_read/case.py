import gmsh

gmsh.initialize()
gmsh.option.setNumber("General.Terminal", 1)
gmsh.model.add("cgns_view")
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
nodes, coords, _ = gmsh.model.mesh.getNodes()
v = gmsh.view.add("f")
gmsh.view.addModelData(v, 0, gmsh.model.getCurrent(), "NodeData", nodes, [[coords[3 * i]] for i in range(len(nodes))])
gmsh.write("mesh.cgns")
try:
    gmsh.view.write(v, "field.cgns")
except Exception as e:
    print("view write failed", e)
gmsh.clear()
gmsh.option.setNumber("Mesh.CgnsImportIgnoreSolution", 0)
gmsh.merge("mesh.cgns")
print("views", gmsh.view.getTags())
gmsh.finalize()
