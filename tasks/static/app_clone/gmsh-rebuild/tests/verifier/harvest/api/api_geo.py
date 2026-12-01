"""Built-in kernel construction, transforms, mesh constraints and their meshes."""
import gmsh
from _h import call, start

start()
m, g = gmsh.model, gmsh.model.geo
m.add("geo")
p = [call(f"pt{i}", g.addPoint, x, y, 0, 0.1) for i, (x, y) in enumerate([(0, 0), (1, 0), (1, 1), (0, 1), (0.5, 0.5), (0.3, 0.7), (0.2, 0.2)])]
c = call("c", g.addPoint, 2, 0, 0, 0.1); c2 = call("c2", g.addPoint, 2.5, 0, 0, 0.1); c3 = call("c3", g.addPoint, 2, 0.5, 0, 0.1)
l = [call(f"l{i}", g.addLine, p[i], p[(i + 1) % 4]) for i in range(4)]
call("arc", g.addCircleArc, c2, c, c3)
call("ellarc", g.addEllipseArc, c2, c, c3, c3)
call("spline", g.addSpline, [p[0], p[6], p[4], p[2]])
call("bspline", g.addBSpline, [p[0], p[6], p[5], p[3]])
call("bezier", g.addBezier, [p[1], p[4], p[3]])
call("polyline", g.addPolyline, [p[0], p[4], p[2]])
call("cspline", g.addCompoundSpline, [l[0], l[1]], 5)
call("cbspline", g.addCompoundBSpline, [l[2], l[3]], 5)
cl = call("cl", g.addCurveLoop, l)
call("cls", g.addCurveLoops, l)
s = call("ps", g.addPlaneSurface, [cl])
q = [call(f"q{i}", g.addPoint, x, y, 1, 0.2) for i, (x, y) in enumerate([(0, 0), (1, 0), (1, 1)])]
ql = [g.addLine(q[0], q[1]), g.addLine(q[1], q[2]), g.addLine(q[2], q[0])]
qcl = g.addCurveLoop(ql)
call("filling", g.addSurfaceFilling, [qcl])
call("extrude", g.extrude, [(2, s)], 0, 0, 0.5, [3, 2], [0.5, 1], True)
call("revolve", g.revolve, [(1, ql[0])], 0, 0, 1, 0, 0, 1, 1.0, [4])
call("twist", g.twist, [(1, ql[1])], 0, 0, 1, 0, 0, 1, 0, 0, 1, 0.5, [4])
call("copy", g.copy, [(2, s)])
call("translate", g.translate, [(2, s + 100)] if False else g.copy([(2, s)]), 3, 0, 0)
call("rotate", g.rotate, g.copy([(1, l[0])]), 0, 0, 0, 0, 0, 1, 0.3)
call("dilate", g.dilate, g.copy([(1, l[1])]), 0, 0, 0, 2, 2, 2)
call("mirror", g.mirror, g.copy([(1, l[2])]), 1, 0, 0, 0)
call("symmetrize", g.symmetrize, g.copy([(1, l[3])]), 0, 1, 0, 0)
call("split", g.splitCurve, call("spl2", g.addSpline, [p[0], p[6], p[5], p[2]]), [p[6]])
call("dups", g.removeAllDuplicates)
call("maxtag", g.getMaxTag, 1); call("setmaxtag", g.setMaxTag, 1, 500)
call("geomsphere", g.addGeometry, "Sphere", [0, 0, 0, 1]) if hasattr(g, "addGeometry") else None
call("phys", g.addPhysicalGroup, 2, [s], -1, "plate")
call("sync", g.synchronize)
call("setsize", g.mesh.setSize, [(0, p[4])], 0.02)
call("trans", g.mesh.setTransfiniteCurve, l[0], 10, "Progression", 1.2)
call("trans2", g.mesh.setTransfiniteCurve, l[2], 10, "Bump", 0.3)
call("trans3", g.mesh.setTransfiniteCurve, l[1], 8, "Beta", 1.1)
call("smooth", g.mesh.setSmoothing, 2, s, 3)
call("reverse", g.mesh.setReverse, 1, l[0])
call("alg", g.mesh.setAlgorithm, 2, s, 8)
call("sfb", g.mesh.setSizeFromBoundary, 2, s, 0)
call("sync2", g.synchronize)
call("entities", m.getEntities)
call("bl", g.extrudeBoundaryLayer, [(1, ql[2])], [3], [0.05], True) if False else None
call("mesh2", m.mesh.generate, 2)
call("nodes", m.mesh.getNodes)
call("elems", m.mesh.getElementTypes)
gmsh.write("geo.msh"); gmsh.write("geo.geo_unrolled")
# transfinite, recombined, embedded, periodic, compound
for variant in ["tfi", "tfi_quad", "embed", "periodic", "compound", "remove", "bl3d", "volume"]:
    print("=====", variant, flush=True)
    gmsh.clear(); m.add(variant)
    a = [g.addPoint(x, y, 0, 0.2) for x, y in [(0, 0), (1, 0), (1, 1), (0, 1)]]
    L = [g.addLine(a[i], a[(i + 1) % 4]) for i in range(4)]
    S = g.addPlaneSurface([g.addCurveLoop(L)])
    if variant.startswith("tfi"):
        for x in L:
            g.mesh.setTransfiniteCurve(x, 7)
        call("tfs", g.mesh.setTransfiniteSurface, S, "Alternate" if variant == "tfi" else "Left", a)
        if variant == "tfi_quad":
            call("rec", g.mesh.setRecombine, 2, S)
    if variant == "embed":
        e = g.addPoint(0.3, 0.4, 0, 0.01); g.synchronize(); call("embed", m.mesh.embed, 0, [e], 2, S)
    if variant == "periodic":
        g.synchronize(); call("per", m.mesh.setPeriodic, 1, [L[2]], [L[0]], [1, 0, 0, 0, 0, 1, 0, 1, 0, 0, 1, 0, 0, 0, 0, 1])
    if variant == "compound":
        g.synchronize(); call("comp", m.mesh.setCompound, 1, [L[0], L[1]])
    if variant == "remove":
        call("remove", g.remove, [(2, S)], True)
    if variant == "bl3d":
        call("ebl", g.extrudeBoundaryLayer, [(2, S)], [4], [0.1], True)
    if variant == "volume":
        ex = g.extrude([(2, S)], 0, 0, 1)
        g.synchronize()
        sl = g.addSurfaceLoop([t for d, t in m.getBoundary([(3, ex[1][1])], False, False)])
        call("vol", g.addVolume, [sl])
        call("tfv", g.mesh.setTransfiniteVolume, ex[1][1])
    g.synchronize()
    call("outward", m.mesh.setOutwardOrientation, 1) if variant == "volume" else None
    call("gen", m.mesh.generate, 3 if variant in ("bl3d", "volume") else 2)
    call("nodes", m.mesh.getNodes)
    call("etypes", m.mesh.getElementTypes)
    call("periodicnodes", m.mesh.getPeriodicNodes, 1, L[2], True) if variant == "periodic" else None
    call("periodickeys", m.mesh.getPeriodicKeys, 1, "Lagrange", L[2]) if variant == "periodic" else None
    call("perent", m.mesh.getPeriodic, 1, [L[2]]) if variant == "periodic" else None
    gmsh.write(variant + ".msh")
gmsh.finalize()
