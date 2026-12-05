import gmsh, sys
gmsh.initialize(sys.argv)
gmsh.option.setNumber('General.Terminal', 1)

gmsh.model.occ.addBox(0, 0, 0, 1, 1, 1)
gmsh.model.occ.synchronize()
gmsh.option.setNumber('Mesh.MeshSizeMax', 0.3)
T = [1,0,0,1, 0,1,0,0, 0,0,1,0, 0,0,0,1]
gmsh.model.mesh.setPeriodic(2, [2], [1], T)
gmsh.model.mesh.generate(3)
tm, nt, nm, a = gmsh.model.mesh.getPeriodicNodes(2, 2, includeHighOrderNodes=False)
print('master', tm, 'nodes', len(nt), 'affine', [round(x, 6) for x in a])
k = gmsh.model.mesh.getPeriodicKeys(gmsh.model.mesh.getElementType('triangle', 1), 'Lagrange', 2)
print('keys', k[0], len(k[1]))
gmsh.write('out.msh')
gmsh.option.setNumber('Mesh.MshFileVersion', 2.2)
gmsh.write('out22.msh')

gmsh.finalize()
