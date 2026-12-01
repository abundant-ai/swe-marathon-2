import gmsh, sys
gmsh.initialize(sys.argv)
gmsh.option.setNumber('General.Terminal', 1)

import math
gmsh.model.add('tube')
gmsh.model.occ.addCylinder(0, 0, 0, 0, 0, 1, 0.3)
gmsh.model.occ.synchronize()
gmsh.option.setNumber('Mesh.MeshSizeMax', 0.12)
gmsh.model.mesh.generate(2)
gmsh.model.occ.remove(gmsh.model.occ.getEntities(3))
gmsh.model.occ.synchronize()
lat = [(2, 1)]
N = 4; d = [0.005]
for i in range(1, N): d.append(d[-1] + 0.005 * 1.5**i)
e = gmsh.model.geo.extrudeBoundaryLayer(lat, [1] * N, d, True, True)
gmsh.model.geo.synchronize()
print('extruded', e)
gmsh.model.mesh.generate(3)
print('nodes', len(gmsh.model.mesh.getNodes()[0]))
gmsh.write('out.msh')

gmsh.finalize()
