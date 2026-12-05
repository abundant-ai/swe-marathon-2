import gmsh, math
from _h import call, start
start()
m, o = gmsh.model, gmsh.model.occ
def sq(z):
    p = [o.addPoint(x, y, z) for x, y in [(0, 0), (1, 0), (1, 1), (0, 1)]]
    return [o.addLine(p[i], p[(i + 1) % 4]) for i in range(4)]
cl = o.addCurveLoop(sq(0))
pt = o.addPoint(0.5, 0.5, 0.3)
call("fill_pts", o.addSurfaceFilling, cl, -1, [pt])
call("fill_params", o.addSurfaceFilling, o.addCurveLoop(sq(2)), -1, [], 3, 10, 3, True, 1e-4, 1e-3, 0.05, 0.2, 6, 5)
call("fill_bad", o.addSurfaceFilling, 9999)
def bsw(z):
    a = o.addBSpline([o.addPoint(0, 0, z), o.addPoint(0.5, -0.2, z), o.addPoint(1, 0, z)])
    b = o.addBSpline([o.addPoint(1, 0, z), o.addPoint(1.2, 0.5, z + 0.2), o.addPoint(1, 1, z)])
    c = o.addBSpline([o.addPoint(1, 1, z), o.addPoint(0.5, 1.2, z), o.addPoint(0, 1, z)])
    d = o.addBSpline([o.addPoint(0, 1, z), o.addPoint(-0.2, 0.5, z + 0.2), o.addPoint(0, 0, z)])
    return o.addWire([a, b, c, d])
for i, ty in enumerate(["Stretch", "Coons", "Curved", "", "Bogus"]):
    call("bsfill_" + (ty or "def"), o.addBSplineFilling, bsw(4 + i), -1, ty)
def bzw(z, n):
    pts = [o.addPoint(math.cos(2 * math.pi * k / n), math.sin(2 * math.pi * k / n), z) for k in range(n)]
    cs = []
    for k in range(n):
        mid = o.addPoint(1.3 * math.cos(2 * math.pi * (k + .5) / n), 1.3 * math.sin(2 * math.pi * (k + .5) / n), z + 0.3)
        cs.append(o.addBezier([pts[k], mid, pts[(k + 1) % n]]))
    return o.addWire(cs)
for n in [2, 3, 4]:
    for ty in ["Stretch", "Coons", "Curved"]:
        call(f"bzfill_{n}_{ty}", o.addBezierFilling, bzw(10 + n + (0.1 if ty == "Coons" else 0.2 if ty == "Curved" else 0), n), -1, ty)
call("bsfill_line", o.addBSplineFilling, o.addWire(sq(20)))
call("bzfill_5", o.addBezierFilling, bzw(30, 5))
o.synchronize()
for d, t in m.getEntities(2):
    call(f"area{t}", o.getMass, d, t)
gmsh.option.setNumber("Mesh.MeshSizeMax", 0.25)
m.mesh.generate(1)
gmsh.write("out.msh")
gmsh.write("out.brep")
gmsh.finalize()
