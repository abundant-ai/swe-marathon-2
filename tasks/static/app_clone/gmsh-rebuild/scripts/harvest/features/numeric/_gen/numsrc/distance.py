"""Plugin(Distance): geometric distance and the PDE-based approximate distance (solved with the
built-in finite element solver): python3 distance.py DIM."""
import sys, gmsh
from _h import call, start

dim = int(sys.argv[1])
start(sys.argv[:1])
occ = gmsh.model.occ
if dim == 2:
    occ.addRectangle(0, 0, 0, 2, 1); occ.addDisk(0.7, 0.5, 0, 0.2, 0.2)
    occ.cut([(2, 1)], [(2, 2)])
else:
    occ.addBox(0, 0, 0, 1, 1, 1); occ.addSphere(0.5, 0.5, 0.5, 0.25)
    occ.cut([(3, 1)], [(3, 2)])
occ.synchronize()
bnd = gmsh.model.getBoundary(gmsh.model.getEntities(dim), False, False, False)
gmsh.model.addPhysicalGroup(dim - 1, [abs(b[1]) for b in bnd][:1], 5)
gmsh.model.addPhysicalGroup(1, [gmsh.model.getEntities(1)[0][1]], 6)
gmsh.model.addPhysicalGroup(0, [gmsh.model.getEntities(0)[0][1]], 7)
gmsh.option.setNumber("Mesh.MeshSizeMax", 0.15 if dim == 2 else 0.25)
gmsh.model.mesh.generate(dim)
P = "Distance"


def run(label, **opts):
    for k, v in opts.items():
        gmsh.plugin.setNumber(P, k, v)
    t = call(label, gmsh.plugin.run, P)
    if t is not None and t in gmsh.view.getTags():
        d = gmsh.view.getListData(t)
        vals = [x for arr in d[2] for x in arr]
        print(f"  {d[0]} {d[1]} {len(vals)} values sum={sum(vals):.8g}", flush=True)


run("geometric all boundaries", DistanceType=0, PhysicalPoint=0, PhysicalLine=0, PhysicalSurface=0)
# (distance to an existing physical point segfaults the gold)
run("geometric to missing physical", PhysicalPoint=0, PhysicalLine=99)
run("geometric to physical line", PhysicalLine=6)
key = "PhysicalSurface" if dim == 3 else "PhysicalLine"
run("geometric to boundary group", **{"PhysicalLine": 0, "PhysicalSurface": 0, key: 5})
run("geometric scaled", MinScale=1, MaxScale=2)
run("pde type 1", DistanceType=1, MinScale=0, MaxScale=0, PhysicalPoint=0, PhysicalLine=0, PhysicalSurface=0)
run("pde type 3", DistanceType=3)
run("pde to boundary group", **{"DistanceType": 1, "PhysicalLine": 0, "PhysicalSurface": 0, key: 5})
run("pde to physical line", DistanceType=2, PhysicalSurface=0, PhysicalLine=6)
run("pde missing group", DistanceType=1, PhysicalLine=0, PhysicalPoint=42)
run("pde scaled", DistanceType=1, PhysicalPoint=0, MinScale=0.5, MaxScale=3)
if dim == 2:
    gmsh.view.write(gmsh.view.getTags()[-1], "distance.pos")
gmsh.finalize()
