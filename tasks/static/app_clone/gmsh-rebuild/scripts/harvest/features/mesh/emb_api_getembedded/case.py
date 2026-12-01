import gmsh, sys
gmsh.initialize(sys.argv)
gmsh.option.setNumber('General.Terminal', 1)

gmsh.model.occ.addBox(0, 0, 0, 1, 1, 1)
p = gmsh.model.occ.addPoint(0.5, 0.5, 0.5, 0.05)
gmsh.model.occ.synchronize()
gmsh.model.mesh.embed(0, [p], 3, 1)
print('embedded', gmsh.model.mesh.getEmbedded(3, 1))
gmsh.option.setNumber('Mesh.MeshSizeMax', 0.3)
gmsh.model.mesh.generate(3)
gmsh.model.mesh.removeEmbedded([(3, 1)])
print('after remove', gmsh.model.mesh.getEmbedded(3, 1))
gmsh.write('out.msh')

gmsh.finalize()
