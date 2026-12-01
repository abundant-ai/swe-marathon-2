import gmsh
gmsh.initialize()
gmsh.option.setNumber("General.Terminal", 1)
gmsh.open("t1.geo")
gmsh.option.setNumber("Mesh.MeshSizeFactor", 2)
gmsh.model.mesh.generate(2)
nodes, coords, _ = gmsh.model.mesh.getNodes()
v = gmsh.view.add("f")
gmsh.view.addModelData(v, 0, gmsh.model.getCurrent(), "NodeData", nodes, [[coords[3*i]] for i in range(len(nodes))])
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
