import gmsh, sys
gmsh.initialize(sys.argv)
gmsh.option.setNumber('General.Terminal', 1)

gmsh.model.occ.addBox(0, 0, 0, 1, 1, 1)
gmsh.model.occ.synchronize()
gmsh.option.setNumber('Mesh.MeshSizeMax', 0.3)
gmsh.model.mesh.generate(3)
for m in ['RCMK', 'Hilbert', 'Metis']:
    old, new = gmsh.model.mesh.computeRenumbering(m)
    print(m, len(old), list(new[:10]))
    gmsh.model.mesh.renumberNodes(old, new)
    gmsh.write('ren_' + m + '.msh')
oldE, newE = gmsh.model.mesh.computeRenumbering('RCMK', elementTags=[])
gmsh.model.mesh.renumberElements()
gmsh.model.mesh.reverse([(3, 1)])
gmsh.model.mesh.reverseElements(list(gmsh.model.mesh.getElementsByType(4)[0][:5]))
gmsh.write('out.msh')

gmsh.finalize()
