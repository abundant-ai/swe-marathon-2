import gmsh, math
from _h import call, start
start()
m, o = gmsh.model, gmsh.model.occ
P = [o.addPoint(i, j, 0.3 * math.sin(i + j)) for j in range(5) for i in range(5)]
call("bsurf_deg2", o.addBSplineSurface, P, 5, -1, 2, 2)
call("bsurf_weights", o.addBSplineSurface, P, 5, -1, 3, 3, [1.0 + 0.1 * k for k in range(25)])
call("bsurf_knots", o.addBSplineSurface, P, 5, -1, 2, 2, [], [0, 1, 2, 3], [0, 1, 2, 3], [3, 1, 1, 3], [3, 1, 1, 3])
call("bsurf_bad", o.addBSplineSurface, P, 4)
call("bsurf_bad2", o.addBSplineSurface, P, 5, -1, 7, 7)
Q = [o.addPoint(i, j, 3 + 0.2 * i * j) for j in range(4) for i in range(4)]
s = call("bsurf_base", o.addBSplineSurface, Q, 4)
o.synchronize()
# trimmed by wire in parametric space (2D) and 3D
pp = [o.addPoint(x, y, 0) for x, y in [(0.2, 0.2), (0.8, 0.2), (0.8, 0.8), (0.2, 0.8)]]
w = o.addWire([o.addLine(pp[i], pp[(i + 1) % 4]) for i in range(4)])
call("bsurf_trim2d", o.addBSplineSurface, Q, 4, -1, 3, 3, [], [], [], [], [], [w], False)
call("bezsurf_trim2d", o.addBezierSurface, Q, 4, -1, [w], False)
c3 = o.addCircle(1.5, 1.5, 4.0, 0.5)
w3 = o.addWire([c3])
call("bsurf_trim3d", o.addBSplineSurface, Q, 4, -1, 3, 3, [], [], [], [], [], [w3], True)
call("trimmed", o.addTrimmedSurface, s, [w], False)
call("trimmed_none", o.addTrimmedSurface, s)
call("trimmed_bad", o.addTrimmedSurface, 9999)
o.synchronize()
for d, t in m.getEntities(2):
    call(f"type{t}", m.getType, d, t)
    call(f"area{t}", o.getMass, d, t)
    call(f"loops{t}", o.getCurveLoops, t)
gmsh.option.setNumber("Mesh.MeshSizeMax", 0.3)
m.mesh.generate(2)
gmsh.write("out.msh")
gmsh.finalize()
