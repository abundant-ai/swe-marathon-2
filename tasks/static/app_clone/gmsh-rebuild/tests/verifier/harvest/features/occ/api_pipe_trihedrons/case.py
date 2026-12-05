import gmsh, math
from _h import call, start
start()
m, o = gmsh.model, gmsh.model.occ
path_pts = [o.addPoint(0, 0, 0), o.addPoint(0, 0, 1), o.addPoint(1, 0, 2), o.addPoint(2, 1, 2)]
path = o.addWire([o.addBSpline(path_pts)])
for i, tri in enumerate(["DiscreteTrihedron", "CorrectedFrenet", "Fixed", "Frenet", "ConstantNormal", "Darboux",
                         "GuideAC", "GuidePlan", "GuideACWithContact", "GuidePlanWithContact", "Bogus"]):
    d = o.addDisk(0, 0, 0, 0.1, 0.1)
    call("pipe_" + tri, o.addPipe, [(2, d)], path, tri)
c = o.addCircle(0, 0, 0, 0.1)
call("pipe_curve", o.addPipe, [(1, c)], path)
p0 = o.addPoint(0.05, 0, 0)
call("pipe_point", o.addPipe, [(0, p0)], path)
call("pipe_badwire", o.addPipe, [(2, o.addDisk(0, 0, 0, 0.1, 0.1))], 9999)
o.synchronize()
for d, t in m.getEntities(3):
    call(f"vol{t}", o.getMass, d, t)
gmsh.write("out.brep")
gmsh.finalize()
