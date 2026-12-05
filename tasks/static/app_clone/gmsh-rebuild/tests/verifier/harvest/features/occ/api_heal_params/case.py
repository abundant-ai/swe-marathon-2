import gmsh, math
from _h import call, start
start()
m, o = gmsh.model, gmsh.model.occ
p = [o.addPoint(x, y, 0) for x, y in [(0, 0), (1, 0), (1, 1e-6), (1, 1), (0, 1)]]
l = [o.addLine(p[i], p[(i + 1) % 5]) for i in range(5)]
s = o.addPlaneSurface([o.addCurveLoop(l)])
b = o.addBox(2, 0, 0, 1, 1, 1)
o.synchronize()
faces = m.getBoundary([(3, b)])
o.remove([(3, b)])
call("heal_none", o.healShapes, [], 1e-8, False, False, False, False, False)
call("heal_edges", o.healShapes, [(2, s)], 1e-3, False, True, False, False, False)
call("heal_faces", o.healShapes, [(2, s)], 1e-3, True, False, True, False, False)
call("heal_sew", o.healShapes, [(2, abs(t)) for d, t in faces], 1e-6, False, False, False, True, True)
call("heal_all", o.healShapes)
call("heal_bad", o.healShapes, [(3, 9999)])
o.synchronize()
call("ents", m.getEntities)
call("nurbs", o.convertToNURBS, o.getEntities(3))
call("nurbs_bad", o.convertToNURBS, [(3, 9999)])
o.synchronize()
for d, t in m.getEntities(2):
    call(f"type{t}", m.getType, d, t)
gmsh.finalize()
