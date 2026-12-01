import gmsh, sys
gmsh.initialize(sys.argv)
gmsh.option.setNumber('General.Terminal', 1)

gmsh.model.occ.addBox(0, 0, 0, 1, 1, 1)
gmsh.model.occ.synchronize()
gmsh.option.setNumber('Mesh.MeshSizeMax', 0.3)
gmsh.model.mesh.generate(3)
gmsh.model.mesh.partition(3)
print('partitions', gmsh.model.getNumberOfPartitions())
for e in gmsh.model.getEntities(3):
    print(e, gmsh.model.getPartitions(*e), gmsh.model.getParent(*e))
gmsh.write('part.msh')
gmsh.model.mesh.unpartition()
print('after unpartition', gmsh.model.getNumberOfPartitions())
els = gmsh.model.mesh.getElementsByType(4)[0]
parts = [1 + (i % 2) for i in range(len(els))]
gmsh.model.mesh.partition(2, list(els), parts)
gmsh.write('manual.msh')

gmsh.finalize()
