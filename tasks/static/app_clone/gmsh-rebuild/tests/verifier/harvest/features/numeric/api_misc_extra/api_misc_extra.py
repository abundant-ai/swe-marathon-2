"""Remaining API functions: OCC offset curves, 2D chamfers, trimmed surfaces, closest entities,
points on built-in geometries, logger timers."""
import sys, gmsh
from _h import call, start

start(sys.argv[:1])
m, occ, geo = gmsh.model, gmsh.model.occ, gmsh.model.geo
r = occ.addRectangle(0, 0, 0, 2, 1)
occ.synchronize()
cl = occ.addCurveLoop([1, 2, 3, 4])
call("offset curve +0.2", occ.offsetCurve, cl, 0.2)
call("offset curve -0.1", occ.offsetCurve, cl, -0.1)
call("offset curve too large", occ.offsetCurve, cl, -5)
call("offset curve bad loop", occ.offsetCurve, 999, 0.1)
call("chamfer2D", occ.chamfer2D, 1, 2, 0.2, 0.3)
call("chamfer2D non adjacent", occ.chamfer2D, 1, 3, 0.1, 0.1)
call("chamfer2D bad", occ.chamfer2D, 99, 2, 0.1, 0.1)
s = occ.addSphere(5, 0, 0, 1)
occ.synchronize()
sphere_face = m.getBoundary([(3, s)])[0][1]
c = occ.addCircle(5, 0, 0, 1.0, zAxis=[0, 0, 1])
w = occ.addWire([c])
call("trimmed surface no wire", occ.addTrimmedSurface, sphere_face)
call("trimmed surface wire", occ.addTrimmedSurface, sphere_face, [w], False)
call("trimmed surface wire3D", occ.addTrimmedSurface, sphere_face, [w], True)
call("trimmed surface bad", occ.addTrimmedSurface, 999)
occ.synchronize()
call("entities", m.getEntities)
ents = m.getEntities()
for n in (1, 3, 100):
    call(f"closest {n}", occ.getClosestEntities, 0.5, 0.5, 0.5, ents, n)
call("closest to surfaces", occ.getClosestEntities, 5, 0, 2, [e for e in ents if e[0] == 2], 2)
call("closest empty", occ.getClosestEntities, 0, 0, 0, [])
call("closest bad", occ.getClosestEntities, 0, 0, 0, [(3, 999)])
gmsh.option.setNumber("Mesh.MeshSizeMax", 0.3)
call("mesh 2", m.mesh.generate, 2)
call("nodes", lambda: len(m.mesh.getNodes()[0]))
# built-in kernel: points on geometries
gmsh.clear()
g = geo.addGeometry("Sphere", [0, 0, 0, 1])
call("geometry tag", lambda: g)
pts = [call(f"point on sphere {u},{v}", geo.addPointOnGeometry, g, u, v, 0, 0.1) for u, v in
       [(0.1, 0.1), (0.9, 0.1), (0.9, 0.9), (0.1, 0.9)]]
call("point on bad geometry", geo.addPointOnGeometry, 99, 0.5, 0.5)
lines = [geo.addLine(pts[i], pts[(i + 1) % 4]) for i in range(4)]
geo.synchronize()
call("points", m.getEntities, 0)
call("bbox", m.getBoundingBox, -1, -1)
g2 = call("polar sphere", geo.addGeometry, "PolarSphere", [0, 0, 0, 1])
call("point on polar sphere", geo.addPointOnGeometry, g2, 0.3, 0.2)
call("bad geometry", geo.addGeometry, "Foo", [1])
call("sphere wrong args", geo.addGeometry, "Sphere", [1])
geo.synchronize()
call("mesh 1", m.mesh.generate, 1)
call("line nodes", lambda: len(m.mesh.getNodes(1)[0]))
# logger timers and memory (only their sign is stable)
call("wall time > 0", lambda: gmsh.logger.getWallTime() > 0)
call("cpu time >= 0", lambda: gmsh.logger.getCpuTime() >= 0)
call("total memory > 0", lambda: gmsh.logger.getTotalMemory() > 0)
call("memory > 0", lambda: gmsh.logger.getMemory() > 0)
gmsh.finalize()
