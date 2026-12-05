import gmsh, math
from _h import call, start
start()
m, o = gmsh.model, gmsh.model.occ
b = o.addBox(0, 0, 0, 1, 1, 1)
o.synchronize()
f = [t for d, t in m.getBoundary([(3, b)])]
o.remove([(3, b)])
call("sl", o.addSurfaceLoop, f, 10)
call("sl_sew", o.addSurfaceLoop, f, 11, True)
call("vol", o.addVolume, [10])
call("vol_bad", o.addVolume, [9999])
call("sl_bad", o.addSurfaceLoop, [9999])
call("sl_open", o.addSurfaceLoop, f[:3])
call("ps_bad", o.addPlaneSurface, [9999])
call("cl_bad", o.addCurveLoop, [9999])
call("line_bad", o.addLine, 9998, 9999)
call("pt_dup", o.addPoint, 0, 0, 0, 0.1, 1)
o.synchronize()
call("sloops", o.getSurfaceLoops, 1)
call("ents", m.getEntities)
gmsh.finalize()
