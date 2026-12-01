"""OpenCASCADE kernel: primitives, curves, surfaces, booleans, features, transforms, queries, I/O."""
import gmsh
from _h import call, start

start()
m, o = gmsh.model, gmsh.model.occ
m.add("occ")
prims = {
    "box": lambda: o.addBox(0, 0, 0, 1, 1, 1), "sphere": lambda: o.addSphere(3, 0, 0, 0.5),
    "sphere_part": lambda: o.addSphere(5, 0, 0, 0.5, -1, -1.0, 1.0, 3.0),
    "cyl": lambda: o.addCylinder(0, 3, 0, 0, 0, 1, 0.3), "cone": lambda: o.addCone(3, 3, 0, 0, 0, 1, 0.4, 0.1),
    "wedge": lambda: o.addWedge(6, 3, 0, 1, 1, 1, -1, 0.5), "torus": lambda: o.addTorus(0, 6, 0, 1, 0.2),
    "rect": lambda: o.addRectangle(3, 6, 0, 1, 1, -1, 0.2), "disk": lambda: o.addDisk(6, 6, 0, 0.5, 0.3),
}
for k, f in prims.items():
    call(k, f)
pts = [o.addPoint(x, y, 10, 0.1) for x, y in [(0, 0), (1, 0), (1, 1), (0, 1), (0.5, 1.5)]]
call("line", o.addLine, pts[0], pts[1])
call("circle", o.addCircle, 0, 0, 12, 0.5)
call("circlearc", o.addCircleArc, pts[1], pts[0], pts[3])
call("ellipse", o.addEllipse, 0, 0, 14, 1, 0.5)
call("spline", o.addSpline, pts)
call("bspline", o.addBSpline, pts, -1, 3)
call("bezier", o.addBezier, pts[:4])
w = call("wire", o.addWire, [o.addLine(pts[0], pts[1]), o.addLine(pts[1], pts[2]), o.addLine(pts[2], pts[0])])
cl = call("curveloop", o.addCurveLoop, [o.addCircle(0, 0, 20, 1)])
call("planesurf", o.addPlaneSurface, [cl])
call("filling", o.addSurfaceFilling, o.addCurveLoop([o.addCircle(0, 0, 22, 1)]))
call("bsplinefill", lambda: o.addBSplineFilling(o.addWire([o.addBSpline([o.addPoint(0, 0, 24), o.addPoint(0.5, -0.2, 24), o.addPoint(1, 0, 24)]), o.addBSpline([o.addPoint(1, 0, 24), o.addPoint(1.2, 0.5, 24.2), o.addPoint(1, 1, 24)]), o.addBSpline([o.addPoint(1, 1, 24), o.addPoint(0.5, 1.2, 24), o.addPoint(0, 1, 24)]), o.addBSpline([o.addPoint(0, 1, 24), o.addPoint(-0.2, 0.5, 24.2), o.addPoint(0, 0, 24)])]), -1, "Stretch"))
call("bezierfill", lambda: o.addBezierFilling(o.addWire([o.addBezier([o.addPoint(0, 0, 26), o.addPoint(1, 0, 26.5), o.addPoint(1, 1, 26)]), o.addLine(o.addPoint(1, 1, 26), o.addPoint(0, 0, 26))])))
P = [o.addPoint(i, j, 30 + 0.2 * (i * j), 0.1) for j in range(4) for i in range(4)]
call("bsplinesurf", o.addBSplineSurface, P, 4)
call("beziersurf", o.addBezierSurface, P, 4)
c1 = o.addCircle(0, 0, 40, 1); c2 = o.addCircle(0, 0, 41, 0.5)
call("thru", o.addThruSections, [o.addCurveLoop([c1]), o.addCurveLoop([c2])], -1, True, False)
call("thrusurf", o.addThruSections, [o.addWire([o.addCircle(0, 0, 43, 1)]), o.addWire([o.addCircle(0, 0, 44, 0.7)])], -1, False, True)
d = o.addDisk(0, 0, 50, 0.2, 0.2)
path = o.addWire([o.addBSpline([o.addPoint(0, 0, 50), o.addPoint(0, 0, 51), o.addPoint(1, 0, 52)])])
call("pipe", o.addPipe, [(2, d)], path)
call("pipeFrenet", o.addPipe, [(2, o.addDisk(0, 0, 50, 0.2, 0.2))], path, "Frenet")
b = o.addBox(10, 0, 0, 1, 1, 1)
call("thick", o.addThickSolid, b, [o.getEntities(2)[-1][1]], 0.1)
call("extrude", o.extrude, [(2, o.addRectangle(10, 3, 0, 1, 1))], 0, 0, 1, [5], [1], True)
call("revolve", o.revolve, [(2, o.addRectangle(10, 6, 0, 0.5, 0.5))], 10, 5, 0, 1, 0, 0, 3.1)
call("sync", o.synchronize)
# booleans
A = o.addBox(20, 0, 0, 1, 1, 1); B = o.addSphere(21, 1, 1, 0.6)
call("fuse", o.fuse, [(3, A)], [(3, B)], -1, False, False)
call("cut", o.cut, [(3, A)], [(3, B)], -1, False, False)
call("intersect", o.intersect, [(3, A)], [(3, B)], -1, False, False)
call("fragment", o.fragment, [(3, A)], [(3, B)])
F = o.addBox(30, 0, 0, 1, 1, 1)
o.synchronize()
edges = sorted({t for d, t in m.getBoundary(m.getBoundary([(3, F)]), False, False)})
call("fillet", o.fillet, [F], edges[:4], [0.1], True)
G = o.addBox(33, 0, 0, 1, 1, 1); o.synchronize()
eg = sorted({t for d, t in m.getBoundary(m.getBoundary([(3, G)]), False, False)})
fs = [t for d, t in m.getBoundary([(3, G)], False, False, False)]
call("chamfer", o.chamfer, [G], eg[:1], fs[:1], [0.1], True)
R = o.addRectangle(36, 0, 0, 1, 1); o.synchronize()
call("fillet2d", o.fillet2D, [t for d, t in m.getBoundary([(2, R)])][:2] if hasattr(o, "fillet2D") else [], 0.1) if False else None
call("defeature", o.defeature, [F], [o.getEntities(2)[0][1]]) if False else None
# transforms
T = o.addBox(40, 0, 0, 1, 1, 1)
call("translate", o.translate, [(3, T)], 1, 0, 0)
call("rotate", o.rotate, [(3, T)], 40, 0, 0, 0, 0, 1, 0.5)
call("dilate", o.dilate, [(3, T)], 40, 0, 0, 1.5, 1, 1)
call("mirror", o.mirror, o.copy([(3, T)]), 1, 0, 0, -45)
call("symm", o.symmetrize, o.copy([(3, T)]), 0, 1, 0, 0)
call("affine", o.affineTransform, o.copy([(3, T)]), [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 5])
call("remove", o.remove, o.copy([(3, T)]), True)
call("removeDup", o.removeAllDuplicates)
call("heal", o.healShapes)
call("convertNURBS", lambda: o.convertToNURBS([(3, o.addBox(45, 0, 0, 1, 1, 1))]))
call("sync2", o.synchronize)
for d, tg in o.getEntities(3)[:12]:
    call(f"mass{tg}", o.getMass, d, tg)
    call(f"com{tg}", o.getCenterOfMass, d, tg)
    call(f"inertia{tg}", o.getMatrixOfInertia, d, tg)
    call(f"bbox{tg}", o.getBoundingBox, d, tg)
    call(f"sloops{tg}", o.getSurfaceLoops, tg)
for d, tg in o.getEntities(2)[:10]:
    call(f"cloops{tg}", o.getCurveLoops, tg)
    call(f"type{tg}", m.getType, d, tg)
call("inbox", o.getEntitiesInBoundingBox, -1, -1, -1, 2, 2, 2, 3)
call("dist", lambda: o.getDistance(3, o.getEntities(3)[0][1], 3, o.getEntities(3)[1][1]))
call("maxtag", o.getMaxTag, 3)
call("meshsize", o.mesh.setSize, o.getEntities(0), 0.3)
call("sync3", o.synchronize)
call("ents", m.getEntities)
gmsh.option.setNumber("Mesh.MeshSizeMax", 0.4)
call("mesh2", m.mesh.generate, 2)
call("nodes", m.mesh.getNodes)
for ext in ["step", "brep", "xao", "stl", "iges"]:
    call(f"write_{ext}", gmsh.write, "occ." + ext)
gmsh.clear()
call("import_step", o.importShapes, "t20_data.step", False)
call("import_brep", o.importShapes, "occ.brep", True)
call("sync4", o.synchronize)
call("ents2", m.getEntities)
call("mesh_import", m.mesh.generate, 2)
call("nodes2", m.mesh.getNodes)
gmsh.finalize()
