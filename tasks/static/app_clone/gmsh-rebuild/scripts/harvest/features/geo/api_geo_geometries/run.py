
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

gmsh.model.add("geoms")
call("sphere", g.addGeometry, "Sphere", [0, 0, 0, 1])
call("polar", g.addGeometry, "PolarSphere", [0, 0, 0, 2], [], 10)
call("param", g.addGeometry, "ParametricSurface", [], ["u", "v", "0.2*Sin(3*u)"], 20)
call("sphere_bad", g.addGeometry, "Sphere", [0, 0])
call("polar_bad", g.addGeometry, "PolarSphere", [1])
call("param_bad", g.addGeometry, "ParametricSurface", [], ["u"])
call("unknown", g.addGeometry, "Torus", [1, 2])
a = call("a", g.addPointOnGeometry, 1, 0.1, 0.2, 0, 0.1)
b = call("b", g.addPointOnGeometry, 1, 0.6, 0.2, 0, 0.1)
c = call("c", g.addPointOnGeometry, 1, 0.6, 0.7, 0, 0.1)
d = call("d", g.addPointOnGeometry, 1, 0.1, 0.7, 0, 0.1)
call("bad_geom", g.addPointOnGeometry, 99, 0.1, 0.1)
l = [g.addSpline([a, b]), g.addSpline([b, c]), g.addSpline([c, d]), g.addSpline([d, a])]
cl = g.addCurveLoop(l)
s = call("surf", g.addSurfaceFilling, [cl])
e = call("e", g.addPointOnGeometry, 20, 0, 0, 0, 0.1)
f = call("f", g.addPointOnGeometry, 20, 1, 0, 0, 0.1)
call("pts_polar", g.addPointOnGeometry, 10, 0.2, 0.3)
g.synchronize()
for t in [a, b, c, d, e, f]:
    if t:
        print("coord", t, [round(float(x), 8) for x in gmsh.model.getValue(0, t, [])])
gmsh.model.mesh.generate(2)
gmsh.write("geoms.msh")
gmsh.write("geoms.geo_unrolled")
gmsh.finalize()
