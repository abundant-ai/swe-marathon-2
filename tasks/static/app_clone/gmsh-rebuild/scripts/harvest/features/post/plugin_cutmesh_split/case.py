import gmsh, sys, math
gmsh.initialize(sys.argv)
gmsh.option.setNumber('General.Terminal', 1)
gmsh.open('data.geo')
gmsh.plugin.setNumber('CutMesh', 'View', 1)
gmsh.plugin.setNumber('CutMesh', 'Split', 1)
gmsh.plugin.setNumber('CutMesh', 'SaveTri', 1)
print('new view', gmsh.plugin.run('CutMesh'))
gmsh.write("cut.msh")
for i, t in enumerate(gmsh.view.getTags()):
    gmsh.view.write(t, 'out_%d.pos' % i)
gmsh.finalize()
