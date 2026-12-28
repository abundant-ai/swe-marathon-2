import sys
import gmsh

gmsh.initialize(sys.argv)
gmsh.option.setNumber("General.Terminal", 1)

gmsh.model.occ.addBox(0, 0, 0, 1, 1, 1)
gmsh.model.occ.addBox(1, 0, 0, 1, 1, 1)
gmsh.model.occ.fragment([(3, 1)], [(3, 2)])
gmsh.model.occ.synchronize()
gmsh.option.setNumber("Mesh.MeshSizeMax", 0.3)
gmsh.model.mesh.generate(3)
vol1_before = [int(t) for t in gmsh.model.mesh.getElements(3, 1)[1][0]]
gmsh.model.mesh.clear([(3, 2)])
print("after clear", len(gmsh.model.mesh.getElements(3, 2)[1]))
gmsh.option.setNumber("Mesh.MeshOnlyEmpty", 1)
gmsh.option.setNumber("Mesh.MeshSizeMax", 0.15)
gmsh.model.mesh.generate(3)
vol1_after = [int(t) for t in gmsh.model.mesh.getElements(3, 1)[1][0]]
vol2_after = [int(t) for t in gmsh.model.mesh.getElements(3, 2)[1][0]]
print("vol1_unchanged", len(vol1_before) > 0 and vol1_after == vol1_before, "vol2_finer", len(vol2_after) > len(vol1_after))
gmsh.write("out.msh")

gmsh.finalize()
