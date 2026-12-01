import gmsh, sys
gmsh.initialize(sys.argv)
gmsh.option.setNumber('General.Terminal', 1)

gmsh.model.occ.addBox(0, 0, 0, 1, 1, 1)
gmsh.model.occ.addBox(1, 0, 0, 1, 1, 1)
gmsh.model.occ.fragment([(3, 1)], [(3, 2)])
gmsh.model.occ.synchronize()
gmsh.option.setNumber('Mesh.MeshSizeMax', 0.3)
gmsh.model.mesh.setTransfiniteAutomatic([], 2.35, True)
gmsh.model.mesh.generate(3)
for t in gmsh.model.mesh.getElementTypes():
    print(gmsh.model.mesh.getElementProperties(t)[0], len(gmsh.model.mesh.getElementsByType(t)[0]))
gmsh.write('out.msh')

gmsh.finalize()
