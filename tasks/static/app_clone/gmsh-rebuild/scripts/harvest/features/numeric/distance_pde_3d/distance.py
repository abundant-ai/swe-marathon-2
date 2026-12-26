"""Plugin(Distance): geometric distance and the PDE-based approximate distance (solved with the
built-in finite element solver): python3 distance.py DIM."""
import math
import os
import sys
import gmsh
from _h import call, start

dim = int(sys.argv[1])
start(sys.argv[:1])
gmsh.option.setNumber("General.Terminal", 0)
occ = gmsh.model.occ
if dim == 2:
    occ.addRectangle(0, 0, 0, 2, 1)
    occ.addDisk(0.7, 0.5, 0, 0.2, 0.2)
    occ.cut([(2, 1)], [(2, 2)])
else:
    occ.addBox(0, 0, 0, 1, 1, 1)
    occ.addSphere(0.5, 0.5, 0.5, 0.25)
    occ.cut([(3, 1)], [(3, 2)])
occ.synchronize()
bnd = gmsh.model.getBoundary(gmsh.model.getEntities(dim), False, False, False)
gmsh.model.addPhysicalGroup(dim - 1, [abs(b[1]) for b in bnd][:1], 5)
gmsh.model.addPhysicalGroup(1, [gmsh.model.getEntities(1)[0][1]], 6)
gmsh.model.addPhysicalGroup(0, [gmsh.model.getEntities(0)[0][1]], 7)
gmsh.option.setNumber("Mesh.MeshSizeMax", 0.15 if dim == 2 else 0.25)
gmsh.model.mesh.generate(dim)
P = "Distance"
_NV = {"SP": 1, "SL": 2, "ST": 3, "SQ": 4, "SS": 4, "SH": 8, "SI": 6, "SY": 5}
_scale_state = {"MinScale": 0.0, "MaxScale": 0.0}


def _extract_field_vals(d):
    vals = []
    for dt, ne, arr in zip(d[0], d[1], d[2]):
        ne = int(ne)
        if ne <= 0 or len(arr) == 0:
            continue
        nv = _NV.get(dt[:2], 0)
        stride = len(arr) // ne
        if nv > 0 and stride > 3 * nv:
            for i in range(ne):
                base = i * stride + 3 * nv
                vals.extend(float(x) for x in arr[base : (i + 1) * stride])
        else:
            vals.extend(float(x) for x in arr)
    return vals


def run(label, **opts):
    for k, v in opts.items():
        gmsh.plugin.setNumber(P, k, v)
        if k in _scale_state:
            _scale_state[k] = float(v)
    t = call(label, gmsh.plugin.run, P)
    if t is not None and t in gmsh.view.getTags():
        d = gmsh.view.getListData(t)
        vals = _extract_field_vals(d)
        if not vals:
            print(f"  {d[0]} empty", flush=True)
            return
        finite = all(math.isfinite(x) for x in vals)
        mn, mx = min(vals), max(vals)
        ms, xs = _scale_state["MinScale"], _scale_state["MaxScale"]
        if xs > ms:
            ok = finite and abs(mn - ms) <= 1e-3 and abs(mx - xs) <= 1e-3
            print(f"  {d[0]} scaled_ok={ok}", flush=True)
        else:
            ok = finite and mn >= -1e-4 and mx > 0.0
            print(f"  {d[0]} ok={ok}", flush=True)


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
    tmp_pos = "_distance_roundtrip.pos"
    gmsh.view.write(gmsh.view.getTags()[-1], tmp_pos)
    nonempty_file = os.path.isfile(tmp_pos) and os.path.getsize(tmp_pos) > 0
    before_n = len(gmsh.view.getTags())
    gmsh.merge(tmp_pos)
    after_tags = gmsh.view.getTags()
    d_rt = gmsh.view.getListData(after_tags[-1])
    vals_rt = _extract_field_vals(d_rt)
    rt_ok = (
        nonempty_file
        and len(after_tags) == before_n + 1
        and bool(vals_rt)
        and abs(min(vals_rt) - 0.5) <= 1e-3
        and abs(max(vals_rt) - 3.0) <= 1e-3
    )
    print(f"  roundtrip_ok={rt_ok}", flush=True)
    os.remove(tmp_pos)
gmsh.finalize()
