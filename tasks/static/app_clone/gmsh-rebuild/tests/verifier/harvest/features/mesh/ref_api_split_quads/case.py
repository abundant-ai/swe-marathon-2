import sys
import gmsh

gmsh.initialize(sys.argv)
gmsh.option.setNumber("General.Terminal", 1)

gmsh.model.occ.addRectangle(0, 0, 0, 1, 1)
gmsh.model.occ.synchronize()
gmsh.option.setNumber("Mesh.MeshSizeMax", 0.2)
gmsh.option.setNumber("Mesh.RecombineAll", 1)
gmsh.model.mesh.generate(2)
gmsh.model.mesh.splitQuadrangles(2)
n_tri_split = len(gmsh.model.mesh.getElementsByType(2)[0])
n_quad_split = len(gmsh.model.mesh.getElementsByType(3)[0])
print("tris after split", n_tri_split > 0, n_quad_split == 0)
gmsh.model.mesh.recombine()
n_quad_recomb = len(gmsh.model.mesh.getElementsByType(3)[0])
print("quads after recombine", n_quad_recomb > 0)
n_before_refine = sum(len(x) for x in gmsh.model.mesh.getElements(2)[1])
gmsh.model.mesh.refine()
n_after_refine = sum(len(x) for x in gmsh.model.mesh.getElements(2)[1])
print("after refine", n_before_refine > 0 and n_after_refine == 4 * n_before_refine)
gmsh.model.mesh.splitQuadrangles(4)
gmsh.write("out.msh")

gmsh.finalize()
