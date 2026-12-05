import gmsh, sys
gmsh.initialize(sys.argv)
gmsh.option.setNumber('General.Terminal', 1)

gmsh.merge('torus.stl')
gmsh.model.mesh.classifySurfaces(0.6, True, True, 0.6, True)
gmsh.model.mesh.createGeometry()
print('surfaces', len(gmsh.model.getEntities(2)), 'curves', len(gmsh.model.getEntities(1)))
gmsh.option.setNumber('Mesh.MeshSizeMax', 0.3)
gmsh.model.mesh.generate(2)
gmsh.write('out.msh')

gmsh.finalize()
