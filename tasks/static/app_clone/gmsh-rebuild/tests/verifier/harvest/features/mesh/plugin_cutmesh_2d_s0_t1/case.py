import gmsh, sys
gmsh.initialize(sys.argv)
gmsh.option.setNumber('General.Terminal', 1)

if 2 == 2:
    gmsh.model.occ.addRectangle(-1, -1, 0, 2, 2)
else:
    gmsh.model.occ.addBox(-1, -1, -1, 2, 2, 2)
gmsh.model.occ.synchronize()
gmsh.option.setNumber('Mesh.MeshSizeMax', 0.4)
gmsh.model.mesh.generate(2)
gmsh.plugin.run('NewView')
gmsh.plugin.setNumber('MathEval', 'View', 0)
gmsh.plugin.setString('MathEval', 'Expression0', 'x + 0.3*y - 0.1')
gmsh.plugin.run('MathEval')
gmsh.plugin.setNumber('CutMesh', 'View', 1)
gmsh.plugin.setNumber('CutMesh', 'Split', 0)
gmsh.plugin.setNumber('CutMesh', 'SaveTri', 1)
gmsh.plugin.run('CutMesh')
print('models', gmsh.model.list())
gmsh.write('out.msh')

gmsh.finalize()
