import gmsh, sys
gmsh.initialize(sys.argv)
gmsh.option.setNumber('General.Terminal', 1)

gmsh.model.occ.addDisk(0, 0, 0, 1, 0.6)
gmsh.model.occ.synchronize()
gmsh.option.setNumber('Mesh.MeshSizeMax', 0.25)
gmsh.model.mesh.generate(2)
gmsh.model.mesh.setOrder(4)
q0 = gmsh.model.mesh.getElementQualities(gmsh.model.mesh.getElementsByType(gmsh.model.mesh.getElementType('triangle', 4))[0], 'minSJ')
print('min sj before %.6f' % min(q0))
gmsh.model.mesh.optimize('HighOrderElastic')
gmsh.model.mesh.optimize('HighOrder', niter=2)
q1 = gmsh.model.mesh.getElementQualities(gmsh.model.mesh.getElementsByType(gmsh.model.mesh.getElementType('triangle', 4))[0], 'minSJ')
print('min sj after %.6f' % min(q1))
gmsh.write('out.msh')

gmsh.finalize()
