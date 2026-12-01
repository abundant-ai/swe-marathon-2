import gmsh, math
from _h import call, start
start()
m, o = gmsh.model, gmsh.model.occ
g = m.geo
p1 = g.addPoint(0, 0, 0); p2 = g.addPoint(1, 0, 0); g.addLine(p1, p2)
g.synchronize()
call("ents_geo", m.getEntities)
o.addBox(2, 0, 0, 1, 1, 1)
o.synchronize()
call("ents_both", m.getEntities)
call("occ_fuse_geo_ent", o.fuse, [(1, 1)], [(3, 1)])
g.addPoint(5, 5, 5, 0.1, 100)
g.synchronize()
call("ents_end", m.getEntities)
gmsh.option.setNumber("Mesh.MeshSizeMax", 0.4)
m.mesh.generate(1)
gmsh.write("out.msh")
call("write_brep", gmsh.write, "out.brep")
call("write_step", gmsh.write, "out.step")
gmsh.finalize()
