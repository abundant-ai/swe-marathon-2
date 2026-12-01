import gmsh, sys, math
gmsh.initialize(sys.argv)
gmsh.option.setNumber('General.Terminal', 1)
gmsh.open('data.geo')
gmsh.plugin.setNumber('GaussPoints', 'Order', 2)
gmsh.plugin.setNumber('GaussPoints', 'Dimension', 3)
gmsh.plugin.setNumber('GaussPoints', 'PhysicalGroup', 1)
print('new view', gmsh.plugin.run('GaussPoints'))
for i, t in enumerate(gmsh.view.getTags()):
    gmsh.view.write(t, 'out_%d.pos' % i)
gmsh.finalize()
