import gmsh
gmsh.initialize()
gmsh.option.setNumber("General.Terminal", 1)
o = gmsh.model.occ
b = o.addBox(0, 0, 0, 1, 1, 1); c = o.addCylinder(2, 0, 0, 0, 0, 1, 0.4)
o.synchronize()
gmsh.model.setEntityName(3, b, "Part A")
gmsh.model.setEntityName(3, c, "Part B")
gmsh.model.setColor([(3, c)], 10, 20, 250)
for fmt in ["step", "iges", "xao"]:
    gmsh.write("x." + fmt)
for lab in [0, 1, 2]:
    for fmt in ["step", "iges", "xao"]:
        gmsh.clear()
        gmsh.option.setNumber("Geometry.OCCImportLabels", lab)
        gmsh.merge("x." + fmt)
        ents = gmsh.model.getEntities()
        print(fmt, lab, len(ents))
        for d, t in ents:
            if d >= 2:
                print("  ", d, t, repr(gmsh.model.getEntityName(d, t)), gmsh.model.getColor(d, t))
        for d, t in gmsh.model.getPhysicalGroups():
            print("   phys", d, t, gmsh.model.getPhysicalName(d, t), list(gmsh.model.getEntitiesForPhysicalGroup(d, t)))
gmsh.finalize()
