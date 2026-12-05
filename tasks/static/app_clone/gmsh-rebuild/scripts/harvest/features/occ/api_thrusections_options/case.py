import gmsh, math
from _h import call, start
start()
m, o = gmsh.model, gmsh.model.occ
def loop(z, r, n=None):
    if n is None:
        return o.addCurveLoop([o.addCircle(0, 0, z, r)])
    p = [o.addPoint(r * math.cos(2 * math.pi * k / n), r * math.sin(2 * math.pi * k / n), z) for k in range(n)]
    return o.addCurveLoop([o.addLine(p[k], p[(k + 1) % n]) for k in range(n)])
for i, (cont, par) in enumerate([("C0", ""), ("G1", ""), ("C1", ""), ("G2", ""), ("C2", ""), ("C3", ""), ("CN", ""),
                                  ("", "ChordLength"), ("", "Centripetal"), ("", "IsoParametric"), ("Bogus", "Bogus")]):
    z = 3 * i
    call(f"thru_{cont}_{par}", o.addThruSections, [loop(z, 1), loop(z + 1, 0.5), loop(z + 2, 0.9)], -1, True, False, 4, cont, par, False)
call("thru_smooth", o.addThruSections, [loop(40, 1), loop(41, 0.5), loop(42, 0.9)], -1, True, False, -1, "", "", True)
call("thru_maxdeg2", o.addThruSections, [loop(50, 1), loop(51, 0.5), loop(52, 0.9)], -1, True, False, 2)
call("thru_ruled_shell", o.addThruSections, [loop(60, 1, 4), loop(61, 0.5, 4)], -1, False, True)
call("thru_square_circle", o.addThruSections, [loop(70, 1, 4), loop(71, 0.5)], -1, True, False)
call("thru_one", o.addThruSections, [loop(80, 1)])
o.synchronize()
for d, t in m.getEntities(3):
    call(f"vol{t}", o.getMass, d, t)
gmsh.option.setNumber("Mesh.MeshSizeMax", 0.4)
m.mesh.generate(2)
gmsh.write("out.msh")
gmsh.finalize()
