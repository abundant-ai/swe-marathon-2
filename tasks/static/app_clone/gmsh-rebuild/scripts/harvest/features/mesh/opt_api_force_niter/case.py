import gmsh, sys
gmsh.initialize(sys.argv)
gmsh.option.setNumber('General.Terminal', 1)

gmsh.model.occ.addBox(0, 0, 0, 1, 1, 1)
gmsh.model.occ.synchronize()
gmsh.option.setNumber('Mesh.MeshSizeMax', 0.3)
gmsh.option.setNumber('Mesh.Optimize', 0)
gmsh.model.mesh.generate(3)
def q():
    t = gmsh.model.mesh.getElementsByType(4)[0]
    v = gmsh.model.mesh.getElementQualities(t, 'gamma')
    return min(v), sum(v)/len(v)
print('raw %.5f %.5f' % q())
gmsh.model.mesh.optimize('', force=True)
print('gmsh %.5f %.5f' % q())
gmsh.model.mesh.optimize('Netgen', force=True, niter=3)
print('netgen %.5f %.5f' % q())
gmsh.model.mesh.optimize('Relocate3D', niter=5, dimTags=[(3, 1)])
print('relocate %.5f %.5f' % q())
gmsh.write('out.msh')

gmsh.finalize()
