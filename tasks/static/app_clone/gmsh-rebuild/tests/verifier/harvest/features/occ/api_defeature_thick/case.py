import gmsh, math
from _h import call, start
start()
m, o = gmsh.model, gmsh.model.occ
b = o.addBox(0, 0, 0, 2, 2, 1)
cy = o.addCylinder(1, 1, 0.5, 0, 0, 1, 0.2)
o.fuse([(3, b)], [(3, cy)])
o.synchronize()
call("faces_before", lambda: len(m.getEntities(2)))
cyl_faces = [t for d, t in m.getEntities(2) if m.getType(d, t) == "Cylinder" or o.getCenterOfMass(d, t)[2] > 1.2]
call("cyl_faces", lambda: cyl_faces)
call("defeature", o.defeature, [1], cyl_faces, True)
call("defeature_bad", o.defeature, [1], [9999])
o.synchronize()
call("faces_after", lambda: len(m.getEntities(2)))
t = o.addBox(5, 0, 0, 1, 1, 1)
o.synchronize()
top = [tt for d, tt in m.getBoundary([(3, t)], oriented=False) if abs(o.getCenterOfMass(2, abs(tt))[2] - 1) < 1e-6]
call("thick_out", o.addThickSolid, t, top, 0.1)
call("thick_in", o.addThickSolid, t, top, -0.1)
call("thick_noexcl", o.addThickSolid, t, [], 0.05)
call("thick_bad", o.addThickSolid, 9999, [], 0.1)
o.synchronize()
for d, tt in m.getEntities(3):
    call(f"vol{tt}", o.getMass, d, tt)
gmsh.write("out.brep")
gmsh.finalize()
