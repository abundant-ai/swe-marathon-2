"""Periodic meshes through the API: setPeriodic, getPeriodic, getPeriodicNodes (with high-order
nodes) and getPeriodicKeys for nodal and hierarchical function spaces."""
import math
import sys
import gmsh
from _h import call, start

order = int(sys.argv[1]) if len(sys.argv) > 1 else 1
start(sys.argv[:1])
gmsh.option.setNumber("General.Terminal", 0)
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
gmsh.option.setNumber("General.Terminal", 1)
call("get periodic", mesh.getPeriodic, 2, [1, 2, 3, 4])
call("get periodic curves", mesh.getPeriodic, 1, list(range(1, 13)))
call("get periodic bad", mesh.getPeriodic, 2, [99])

all_ntags, all_coords, _ = mesh.getNodes()
coord_by_tag = {
    int(t): (float(all_coords[3 * i]), float(all_coords[3 * i + 1]), float(all_coords[3 * i + 2]))
    for i, t in enumerate(all_ntags)
}
for hon in (False, True):
    try:
        mtag, ntags, mntags, aff = mesh.getPeriodicNodes(2, 2, hon)
        ok_p = (
            int(mtag) == 1
            and len(ntags) == len(mntags) > 0
            and len(aff) == 16
            and all(abs(float(a) - float(b)) <= 1e-9 for a, b in zip(aff, T))
        )
        if ok_p:
            for st, mt in zip(ntags, mntags):
                sx, sy, sz = coord_by_tag[int(st)]
                mx, my, mz = coord_by_tag[int(mt)]
                if max(abs(sx - (mx + 1.0)), abs(sy - my), abs(sz - mz)) > 1e-7:
                    ok_p = False
                    break
        print(f"periodic nodes 2 high-order={hon}: {'ok' if ok_p else 'FAIL'}", flush=True)
    except Exception as ex:
        print(f"periodic nodes 2 high-order={hon}: ERROR {str(ex)[:200]}", flush=True)
call("periodic nodes master", mesh.getPeriodicNodes, 2, 1)
call("periodic nodes non periodic", mesh.getPeriodicNodes, 2, 5)
call("periodic nodes bad", mesh.getPeriodicNodes, 2, 99)
tri = mesh.getElementType("Triangle", order)
for fs in ["Lagrange", f"Lagrange{order}", "IsoParametric", "H1Legendre1", "H1Legendre3", "HcurlLegendre0",
           "HcurlLegendre2", "GradH1Legendre2", "Foo"]:
    for ret_c, sfx in ((True, ""), (False, " no coord")):
        try:
            tm, tk, tkm, ek, ekm, ck, ckm = mesh.getPeriodicKeys(tri, fs, 2, ret_c)
            ok_k = (
                int(tm) == 1
                and len(tk) == len(tkm) == len(ek) == len(ekm) > 0
                and ((len(ck) == 3 * len(tk) and len(ckm) == 3 * len(tk)) if ret_c else (len(ck) == 0 and len(ckm) == 0))
                and all(math.isfinite(float(c)) for c in ck)
                and all(math.isfinite(float(c)) for c in ckm)
            )
            print(f"periodic keys {fs}{sfx}: {'ok' if ok_k else 'FAIL'}", flush=True)
        except Exception as ex:
            print(f"periodic keys {fs}{sfx}: ERROR {str(ex)[:200]}", flush=True)
call("periodic keys non periodic surface", mesh.getPeriodicKeys, tri, "Lagrange", 5)
call("periodic keys bad type", mesh.getPeriodicKeys, 999, "Lagrange", 2)
try:
    tm, tk, tkm, ek, ekm, ck, ckm = mesh.getPeriodicKeys(mesh.getElementType("Line", order), "H1Legendre2", 2)
    ok_l = (
        int(tm) == 1
        and len(tk) == len(tkm) == len(ek) == len(ekm) > 0
        and len(ck) == 3 * len(tk)
        and len(ckm) == 3 * len(tk)
        and all(math.isfinite(float(c)) for c in ck)
        and all(math.isfinite(float(c)) for c in ckm)
    )
    print(f"periodic keys lines: {'ok' if ok_l else 'FAIL'}", flush=True)
except Exception as ex:
    print(f"periodic keys lines: ERROR {str(ex)[:200]}", flush=True)
gmsh.write("periodic.msh")
gmsh.finalize()
