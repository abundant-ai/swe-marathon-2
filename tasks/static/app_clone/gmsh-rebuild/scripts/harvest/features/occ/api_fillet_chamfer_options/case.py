import gmsh, math
from _h import call, start
start()
m, o = gmsh.model, gmsh.model.occ
b = o.addBox(0, 0, 0, 1, 1, 1)
o.synchronize()
e = sorted({abs(t) for d, t in m.getBoundary(m.getBoundary([(3, b)]), False, False)})
call("fillet_keep", o.fillet, [b], e[:2], [0.1], False)
call("fillet_2radii", o.fillet, [b], e[:2], [0.1, 0.2], False)
call("fillet_4radii", o.fillet, [b], e[:2], [0.05, 0.2, 0.1, 0.15], False)
call("fillet_bad3", o.fillet, [b], e[:2], [0.1, 0.2, 0.3], False)
call("fillet_noradii", o.fillet, [b], e[:2], [], False)
f = [t for d, t in m.getBoundary([(3, b)], False, False, False)]
call("chamfer_keep", o.chamfer, [b], e[:1], f[:1], [0.1], False)
call("chamfer_2", o.chamfer, [b], e[:2], f[:2], [0.1, 0.05], False)
call("chamfer_asym", o.chamfer, [b], e[:1], f[:1], [0.1, 0.2], False)
call("chamfer_bad", o.chamfer, [b], e[:2], f[:1], [0.1, 0.2, 0.3], False)
call("fillet_vol_bad", o.fillet, [9999], e[:1], [0.1])
call("fillet_all", o.fillet, [b], e, [0.1], True)
o.synchronize()
for d, t in m.getEntities(3):
    call(f"vol{t}", o.getMass, d, t)
gmsh.finalize()
