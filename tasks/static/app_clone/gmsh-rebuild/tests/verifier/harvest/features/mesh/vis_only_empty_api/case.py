import gmsh, sys
gmsh.initialize(sys.argv)
gmsh.option.setNumber('General.Terminal', 1)

gmsh.model.occ.addBox(0, 0, 0, 1, 1, 1)
gmsh.model.occ.addBox(1, 0, 0, 1, 1, 1)
gmsh.model.occ.fragment([(3, 1)], [(3, 2)])
gmsh.model.occ.synchronize()
gmsh.option.setNumber('Mesh.MeshSizeMax', 0.3)
gmsh.model.mesh.generate(3)
gmsh.model.mesh.clear([(3, 2)])
print('after clear', len(gmsh.model.mesh.getElements(3, 2)[1]))
gmsh.option.setNumber('Mesh.MeshOnlyEmpty', 1)
gmsh.option.setNumber('Mesh.MeshSizeMax', 0.15)
gmsh.model.mesh.generate(3)
print('vol1', len(gmsh.model.mesh.getElements(3, 1)[1][0]), 'vol2', len(gmsh.model.mesh.getElements(3, 2)[1][0]))
gmsh.write('out.msh')

gmsh.finalize()
