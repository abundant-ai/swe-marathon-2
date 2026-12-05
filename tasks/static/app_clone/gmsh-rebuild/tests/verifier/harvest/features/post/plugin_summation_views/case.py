import gmsh, sys, math
gmsh.initialize(sys.argv)
gmsh.option.setNumber('General.Terminal', 1)
gmsh.open('data.geo')
gmsh.plugin.setNumber('Summation', 'View 0', 0)
gmsh.plugin.setNumber('Summation', 'View 1', 1)
gmsh.plugin.setNumber('Summation', 'View 2', 2)
gmsh.plugin.setString('Summation', 'Resuling View Name', 'sum')
print('new view', gmsh.plugin.run('Summation'))
for i, t in enumerate(gmsh.view.getTags()):
    gmsh.view.write(t, 'out_%d.pos' % i)
gmsh.finalize()
