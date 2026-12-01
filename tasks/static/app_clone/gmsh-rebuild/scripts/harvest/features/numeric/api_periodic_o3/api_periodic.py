"""Periodic meshes through the API: setPeriodic, getPeriodic, getPeriodicNodes (with high-order
nodes) and getPeriodicKeys for nodal and hierarchical function spaces."""
import sys, gmsh
from _h import call, start

order = int(sys.argv[1]) if len(sys.argv) > 1 else 1
start(sys.argv[:1])
m, mesh, occ = gmsh.model, gmsh.model.mesh, gmsh.model.occ
occ.addBox(0, 0, 0, 1, 1, 1)
occ.synchronize()
T = [1, 0, 0, 1, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
call("set periodic x", mesh.setPeriodic, 2, [2], [1], T)
call("set periodic bad transform", mesh.setPeriodic, 2, [4], [3], [1, 0, 0])
call("set periodic mismatch", mesh.setPeriodic, 2, [4, 6], [3], T)
call("set periodic bad entity", mesh.setPeriodic, 2, [99], [3], T)
call("set periodic curves", mesh.setPeriodic, 1, [2], [4], [1, 0, 0, 0, 0, 1, 0, 1, 0, 0, 1, 0, 0, 0, 0, 1])
gmsh.option.setNumber("Mesh.MeshSizeMax", 0.35)
mesh.generate(3)
if order > 1:
    mesh.setOrder(order)
call("get periodic", mesh.getPeriodic, 2, [1, 2, 3, 4])
call("get periodic curves", mesh.getPeriodic, 1, list(range(1, 13)))
call("get periodic bad", mesh.getPeriodic, 2, [99])
for hon in (False, True):
    call(f"periodic nodes 2 high-order={hon}", mesh.getPeriodicNodes, 2, 2, hon)
call("periodic nodes master", mesh.getPeriodicNodes, 2, 1)
call("periodic nodes non periodic", mesh.getPeriodicNodes, 2, 5)
call("periodic nodes bad", mesh.getPeriodicNodes, 2, 99)
tri = mesh.getElementType("Triangle", order)
for fs in ["Lagrange", f"Lagrange{order}", "IsoParametric", "H1Legendre1", "H1Legendre3", "HcurlLegendre0",
           "HcurlLegendre2", "GradH1Legendre2", "Foo"]:
    call(f"periodic keys {fs}", mesh.getPeriodicKeys, tri, fs, 2)
    call(f"periodic keys {fs} no coord", mesh.getPeriodicKeys, tri, fs, 2, False)
call("periodic keys non periodic surface", mesh.getPeriodicKeys, tri, "Lagrange", 5)
call("periodic keys bad type", mesh.getPeriodicKeys, 999, "Lagrange", 2)
call("periodic keys lines", mesh.getPeriodicKeys, mesh.getElementType("Line", order), "H1Legendre2", 2)
gmsh.write("periodic.msh")
gmsh.finalize()
