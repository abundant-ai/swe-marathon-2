import gmsh, math
from _h import call, start
start()
m, o = gmsh.model, gmsh.model.occ
r = o.addRectangle(0, 0, 0, 2, 1)
o.synchronize()
cl = o.getCurveLoops(r)
call("cloops", lambda: cl)
c = [t for d, t in m.getBoundary([(2, r)], oriented=False)]
call("fillet2d", o.fillet2D, c[0], c[1], 0.2)
call("fillet2d_rev", o.fillet2D, c[2], c[3], 0.1, -1, -1, True)
call("chamfer2d", o.chamfer2D, c[1], c[2], 0.1, 0.2)
call("fillet2d_bad", o.fillet2D, c[0], 9999, 0.1)
call("chamfer2d_bad", o.chamfer2D, 9998, 9999, 0.1, 0.1)
p = [o.addPoint(x, y, 0) for x, y in [(5, 0), (7, 0), (7, 1), (6, 2), (5, 1)]]
ls = [o.addLine(p[i], p[(i + 1) % 5]) for i in range(5)]
loop = o.addCurveLoop(ls)
call("offset_out", o.offsetCurve, loop, 0.2)
call("offset_in", o.offsetCurve, loop, -0.2)
call("offset_circle", o.offsetCurve, o.addCurveLoop([o.addCircle(10, 0, 0, 1)]), 0.5)
call("offset_bad", o.offsetCurve, 9999, 0.1)
call("fillet2d_pt", o.fillet2D, ls[0], ls[1], 0.2, -1, p[1])
o.synchronize()
for d, t in m.getEntities(1):
    call(f"len{t}", o.getMass, d, t)
gmsh.write("out.brep")
gmsh.finalize()
