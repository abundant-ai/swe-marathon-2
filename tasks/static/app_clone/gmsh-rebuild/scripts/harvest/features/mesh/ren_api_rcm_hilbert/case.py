import gmsh, sys
gmsh.initialize(sys.argv)
gmsh.option.setNumber('General.Terminal', 0)

gmsh.model.occ.addBox(0, 0, 0, 1, 1, 1)
gmsh.model.occ.synchronize()
gmsh.option.setNumber('Mesh.MeshSizeMax', 0.3)
gmsh.model.mesh.generate(3)
for m in ['RCMK', 'Hilbert', 'Metis']:
    cur = [int(t) for t in gmsh.model.mesh.getNodes()[0]]
    cur_set = set(cur)
    old, new = gmsh.model.mesh.computeRenumbering(m)
    old_l, new_l = [int(t) for t in old], [int(t) for t in new]
    ok = (
        len(cur_set) > 0
        and len(old_l) == len(new_l) == len(cur_set)
        and set(old_l) == cur_set
        and len(set(new_l)) == len(cur_set)
        and min(new_l) >= 1
    )
    print(m, 'ok' if ok else 'bad')
    gmsh.model.mesh.renumberNodes(old, new)
    gmsh.write('ren_' + m + '.msh')
oldE, newE = gmsh.model.mesh.computeRenumbering('RCMK', elementTags=[])
gmsh.model.mesh.renumberElements()
ren_et = [int(t) for arr in gmsh.model.mesh.getElements()[1] for t in arr]
print('renumberElements', 'ok' if (len(ren_et) > 0 and set(ren_et) == set(range(1, len(ren_et) + 1))) else 'bad')
gmsh.model.mesh.reverse([(3, 1)])
gmsh.model.mesh.reverseElements(list(gmsh.model.mesh.getElementsByType(4)[0][:5]))
gmsh.write('out.msh')

gmsh.finalize()
