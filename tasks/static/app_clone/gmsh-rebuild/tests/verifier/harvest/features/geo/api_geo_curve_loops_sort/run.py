
import gmsh, sys
def call(label, f, *a):
    try:
        r = f(*a)
        print(label, r if not hasattr(r, "tolist") else r.tolist(), flush=True)
        return r
    except Exception as e:
        print(label, "EXC", str(e).split("\n")[0], flush=True)
        return None
gmsh.initialize(sys.argv)
gmsh.option.setNumber("General.Terminal", 1)
g = gmsh.model.geo

gmsh.model.add("loops")
p = [g.addPoint(x, y, 0, 0.2) for x, y in [(0,0),(1,0),(1,1),(0,1),(0.3,0.3),(0.6,0.3),(0.6,0.6),(0.3,0.6),(3,0),(4,0),(4,1)]]
L = [g.addLine(p[i], p[(i+1)%4]) for i in range(4)]
H = [g.addLine(p[4+i], p[4+(i+1)%4]) for i in range(4)]
T = [g.addLine(p[8], p[9]), g.addLine(p[9], p[10]), g.addLine(p[10], p[8])]
# shuffled and partly reversed curves: addCurveLoops must sort them into loops
call("loops", g.addCurveLoops, [L[2], H[1], T[1], -L[0], H[3], L[1], T[0], H[0], L[3], H[2], T[2]])
call("loops_unknown", g.addCurveLoops, [L[0], 999])
call("loops_open", g.addCurveLoops, [L[0], L[1]])
call("loop_wrong", g.addCurveLoop, [L[0], L[2]])
call("loop_reorient", g.addCurveLoop, [L[0], -L[1], L[2], L[3]], -1, True)
call("loop_tag", g.addCurveLoop, [H[0], H[1], H[2], H[3]], 50)
call("loop_dup", g.addCurveLoop, [H[0], H[1], H[2], H[3]], 50)
call("plane", g.addPlaneSurface, [1, 50])
call("plane_bad", g.addPlaneSurface, [777])
call("line_bad", g.addLine, 1, 999)
call("pt_dup", g.addPoint, 0, 0, 0, 0.1, 1)
call("polyline", g.addPolyline, [p[0], p[4], p[6], p[2]])
call("polyline_short", g.addPolyline, [p[0]])
call("spline_closed", g.addSpline, [p[4], p[5], p[6], p[7], p[4]])
call("bspline_bad", g.addBSpline, [p[0]])
call("bezier_bad", g.addBezier, [p[0], 999])
call("circle_bad", g.addCircleArc, p[0], p[1], 999)
call("circle_nz", g.addCircleArc, p[1], p[0], p[3], -1, 0, 0, 1)
call("ellipse_bad", g.addEllipseArc, p[0], p[1], 999, p[3])
call("cspline_bad", g.addCompoundSpline, [999], 5)
call("filling_sphere", g.addSurfaceFilling, [50], -1, p[4])
call("filling_badsphere", g.addSurfaceFilling, [50], -1, 999)
call("sloop_bad", g.addSurfaceLoop, [999])
call("vol_bad", g.addVolume, [999])
call("maxtags", lambda: [g.getMaxTag(d) for d in range(4)])
call("setmax", g.setMaxTag, 0, 100)
call("newpt", g.addPoint, 5, 5, 0)
call("setmax_bad", g.setMaxTag, 7, 1)
call("dups", g.removeAllDuplicates)
g.synchronize()
call("ents", gmsh.model.getEntities)
gmsh.model.mesh.generate(1)
gmsh.write("loops.msh")
gmsh.write("loops.geo_unrolled")
gmsh.finalize()
