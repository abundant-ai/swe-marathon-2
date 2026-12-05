import gmsh, sys
gmsh.initialize(sys.argv)
gmsh.option.setNumber('General.Terminal', 1)

gmsh.model.occ.addRectangle(0, 0, 0, 1, 1)
gmsh.model.occ.synchronize()
gmsh.option.setNumber('Mesh.MeshSizeMax', 0.2)
gmsh.option.setNumber('Mesh.RecombineAll', 1)
gmsh.model.mesh.generate(2)
gmsh.model.mesh.splitQuadrangles(2)
print('tris after split', len(gmsh.model.mesh.getElementsByType(2)[0]))
gmsh.model.mesh.recombine()
print('quads after recombine', len(gmsh.model.mesh.getElementsByType(3)[0]))
gmsh.model.mesh.refine()
print('after refine', [len(x) for x in gmsh.model.mesh.getElements(2)[1]])
gmsh.model.mesh.splitQuadrangles(4)
gmsh.write('out.msh')

gmsh.finalize()
