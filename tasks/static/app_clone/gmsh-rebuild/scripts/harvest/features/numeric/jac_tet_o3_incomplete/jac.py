"""Jacobians, qualities and point location on a curved mesh of one element family and order:
python3 jac.py FAMILY ORDER [incomplete]."""
import math
import sys
import gmsh
from _h import call, start
from _m import DIM, build

fam, order = sys.argv[1], int(sys.argv[2])
inc = len(sys.argv) > 3 and sys.argv[3] == "incomplete"
start(sys.argv[:1])
gmsh.option.setNumber("General.Terminal", 0)
m = gmsh.model.mesh
et = build(fam, order, incomplete=inc)
props = call("properties", m.getElementProperties, et)   # fails for prisms of order >= 3
tags, ntags = m.getElementsByType(et)
tag_list = [int(t) for t in tags]
tag_set = set(tag_list)
n_el = len(tag_list)
node_tags, node_coords, _ = m.getNodes()
all_ntags = {int(t) for t in node_tags}
xs = [float(node_coords[i]) for i in range(0, len(node_coords), 3)]
ys = [float(node_coords[i + 1]) for i in range(0, len(node_coords), 3)]
zs = [float(node_coords[i + 2]) for i in range(0, len(node_coords), 3)]
bmin = (min(xs) - 1.0, min(ys) - 1.0, min(zs) - 1.0)
bmax = (max(xs) + 1.0, max(ys) + 1.0, max(zs) + 1.0)
if props is None:
    props = (None, DIM[fam], order, len(ntags) // max(1, n_el), None)
dim = int(props[1])
n_nodes_el = int(props[3])
print("element type", et, props[0], "dim", dim, "order", props[2], "nodes", n_nodes_el, flush=True)
print("has_mesh", n_el > 0 and len(all_ntags) > 0, flush=True)
sel = [tag_list[k] for k in range(0, n_el, max(1, n_el // 4))][:4]
tag_idx = {t: i for i, t in enumerate(tag_list)}


def _all_finite(seq):
    return all(math.isfinite(float(v)) for v in seq)


def _det3x3(j, off):
    a00, a10, a20 = float(j[off]), float(j[off + 1]), float(j[off + 2])
    a01, a11, a21 = float(j[off + 3]), float(j[off + 4]), float(j[off + 5])
    a02, a12, a22 = float(j[off + 6]), float(j[off + 7]), float(j[off + 8])
    return (
        a00 * (a11 * a22 - a12 * a21)
        - a01 * (a10 * a22 - a12 * a20)
        + a02 * (a10 * a21 - a11 * a20)
    )


def _check_jac_tuple(r, expect_el, n_q):
    j, det, pts = r
    total = expect_el * n_q
    if len(j) != 9 * total or len(det) != total or len(pts) != 3 * total:
        return False
    if not (_all_finite(j) and _all_finite(det) and _all_finite(pts)):
        return False
    if total == 0:
        return True
    # Check 3x3 Jacobian matrix determinant matches reported det and evaluation coords are non-degenerate
    step = max(1, total // 32)
    max_coord = 0.0
    for k in range(0, total, step):
        dk = float(det[k])
        d3 = _det3x3(j, 9 * k)
        if abs(abs(d3) - abs(dk)) > 1e-5 * max(1.0, abs(dk), abs(d3)):
            return False
        if dim > 0 and abs(dk) <= 1e-15:
            return False
        px, py, pz = float(pts[3 * k]), float(pts[3 * k + 1]), float(pts[3 * k + 2])
        if not (bmin[0] <= px <= bmax[0] and bmin[1] <= py <= bmax[1] and bmin[2] <= pz <= bmax[2]):
            return False
        max_coord = max(max_coord, abs(px), abs(py), abs(pz))
    return max_coord > 1e-6


gauss2_det = None
for rule in ["Gauss1", "Gauss2", "Gauss5", "CompositeGauss2"]:
    ip, w = m.getIntegrationPoints(et, rule)
    n_q = len(w)
    try:
        r = m.getJacobians(et, ip)
        ok = _check_jac_tuple(r, n_el, n_q)
        vol = sum(float(w[i % n_q]) * float(r[1][i]) for i in range(len(r[1])))
        ok = ok and math.isfinite(vol) and (vol > 0.0 if dim > 0 else True)
        print(f"jacobians {rule}: {'ok' if ok else 'FAIL'}", flush=True)
        if rule == "Gauss2":
            gauss2_det = [float(v) for v in r[1]]
    except Exception as ex:
        print(f"jacobians {rule}: ERROR {str(ex)[:200]}", flush=True)

ip, w = m.getIntegrationPoints(et, "Gauss2")
n_q = len(w)
if props[4] is not None:
    loc = [c for i in range(n_nodes_el) for c in (list(props[4][i * dim:(i + 1) * dim]) + [0.0] * (3 - dim))]
    try:
        r = m.getJacobians(et, loc)
        print(f"jacobians at nodes: {'ok' if _check_jac_tuple(r, n_el, n_nodes_el) else 'FAIL'}", flush=True)
    except Exception as ex:
        print(f"jacobians at nodes: ERROR {str(ex)[:200]}", flush=True)
call("jacobians no points", m.getJacobians, et, [])
ent0 = gmsh.model.getEntities(dim)[0][1]
try:
    r = m.getJacobians(et, ip, ent0)
    n_ent = len(m.getElementsByType(et, ent0)[0])
    print(f"jacobians tag: {'ok' if _check_jac_tuple(r, n_ent, n_q) else 'FAIL'}", flush=True)
except Exception as ex:
    print(f"jacobians tag: ERROR {str(ex)[:200]}", flush=True)
try:
    r0 = m.getJacobians(et, ip, -1, 0, 2)
    r1 = m.getJacobians(et, ip, -1, 1, 2)
    ok_t = (
        len(r0[1]) + len(r1[1]) == n_el * n_q
        and _check_jac_tuple(r0, len(r0[1]) // max(1, n_q), n_q)
        and _check_jac_tuple(r1, len(r1[1]) // max(1, n_q), n_q)
    )
    print(f"jacobians task 2/2: {'ok' if ok_t else 'FAIL'}", flush=True)
except Exception as ex:
    print(f"jacobians task 2/2: ERROR {str(ex)[:200]}", flush=True)

for k, e in enumerate(sel):
    try:
        rj = m.getJacobian(e, ip)
        ok_j = _check_jac_tuple(rj, 1, n_q)
        if ok_j and gauss2_det is not None:
            off = tag_idx[e] * n_q
            ok_j = all(abs(float(rj[1][q]) - gauss2_det[off + q]) <= 1e-9 * max(1.0, abs(gauss2_det[off + q]))
                       for q in range(n_q))
        print(f"jacobian #{k}: {'ok' if ok_j else 'FAIL'}", flush=True)
    except Exception as ex:
        print(f"jacobian #{k}: ERROR {str(ex)[:200]}", flush=True)
    try:
        rc = m.getJacobian(e, [0.2, 0.2, 0.2])
        print(f"jacobian #{k} centre: {'ok' if _check_jac_tuple(rc, 1, 1) else 'FAIL'}", flush=True)
    except Exception as ex:
        print(f"jacobian #{k} centre: ERROR {str(ex)[:200]}", flush=True)

call("jacobian bad element", m.getJacobian, 999999, ip)
call("jacobian no points", m.getJacobian, sel[0], [])

qn = ["minSICN", "minSIGE", "minSJ", "gamma", "eta", "minIsotropy", "angleShape", "volume",
      "minEdge", "maxEdge", "outerRadius", "innerRadius", "minDetJac", "maxDetJac", "Foo"]
pos_all = {"minEdge", "maxEdge", "volume", "minDetJac", "maxDetJac"}
pos_2d3d = {"gamma", "eta", "outerRadius", "innerRadius", "minSICN", "minSIGE", "minSJ"}
for q in qn:
    try:
        vals = m.getElementQualities(tag_list, q)
        fvals = [float(v) for v in vals]
        ok_q = len(fvals) == n_el and _all_finite(fvals)
        if ok_q and q in pos_all and dim >= 1:
            ok_q = min(fvals) > 0.0
        elif ok_q and q in pos_2d3d and dim >= 2:
            ok_q = max(fvals) > 0.0
        print(f"quality {q}: {'ok' if ok_q else 'FAIL'}", flush=True)
    except Exception as ex:
        print(f"quality {q}: ERROR {str(ex)[:200]}", flush=True)
try:
    vals = [float(v) for v in m.getElementQualities(sel)]
    ok_d = len(vals) == len(sel) and _all_finite(vals) and (max(vals) > 0.0 if dim >= 2 else True)
    print(f"quality default: {'ok' if ok_d else 'FAIL'}", flush=True)
except Exception as ex:
    print(f"quality default: ERROR {str(ex)[:200]}", flush=True)
try:
    q0 = [float(v) for v in m.getElementQualities(tag_list, "gamma", 0, 2)]
    q1 = [float(v) for v in m.getElementQualities(tag_list, "gamma", 1, 2)]
    ok_qt = len(q0) + len(q1) == n_el and _all_finite(q0) and _all_finite(q1) and (max(q0 + q1) > 0.0 if dim >= 2 else True)
    print(f"quality task: {'ok' if ok_qt else 'FAIL'}", flush=True)
except Exception as ex:
    print(f"quality task: ERROR {str(ex)[:200]}", flush=True)
call("quality bad tag", m.getElementQualities, [999999], "gamma")
call("quality empty", m.getElementQualities, [], "gamma")
call("quality bad numTasks", m.getElementQualities, sel, "gamma", 0, 0)

for fast in (False, True):
    for prim in (False, True):
        try:
            bc = [float(v) for v in m.getBarycenters(et, -1, fast, prim)]
            ok_b = len(bc) == 3 * n_el and _all_finite(bc) and max(abs(v) for v in bc) > 1e-6
            print(f"barycenters fast={fast} primary={prim}: {'ok' if ok_b else 'FAIL'}", flush=True)
        except Exception as ex:
            print(f"barycenters fast={fast} primary={prim}: ERROR {str(ex)[:200]}", flush=True)

bary = m.getBarycenters(et, -1, False, True)
# complete prisms of order >= 3 have no nodal basis in the gold: point location throws an
# uncaught C++ exception there (abort), so only their error message is recorded
nobasis = fam == "pri" and order >= 3 and not inc
if nobasis:
    call("local coords (no basis)", m.getLocalCoordinatesInElement, sel[0], *bary[:3])
    sel = []
for k, e in enumerate(sel):
    i = tag_idx[e]
    x, y, z = float(bary[3 * i]), float(bary[3 * i + 1]), float(bary[3 * i + 2])
    try:
        uvw = m.getLocalCoordinatesInElement(e, x, y, z)
        print(f"local coords #{k}: {'ok' if len(uvw) == 3 and _all_finite(uvw) else 'FAIL'}", flush=True)
    except Exception as ex:
        print(f"local coords #{k}: ERROR {str(ex)[:200]}", flush=True)
    try:
        uvw_f = m.getLocalCoordinatesInElement(e, x + 5, y - 3, z + 1)
        print(f"local coords #{k} far: {'ok' if len(uvw_f) == 3 and _all_finite(uvw_f) else 'FAIL'}", flush=True)
    except Exception as ex:
        print(f"local coords #{k} far: ERROR {str(ex)[:200]}", flush=True)
    for strict in (False, True):
        sfx = " strict" if strict else ""
        try:
            res = m.getElementByCoordinates(x, y, z, dim, strict)
            ok_c = (
                int(res[0]) in tag_set
                and int(res[1]) == et
                and all(int(t) in all_ntags for t in res[2])
                and _all_finite(res[3:6])
            )
            print(f"element by coords #{k}{sfx}: {'ok' if ok_c else 'FAIL'}", flush=True)
        except Exception as ex:
            print(f"element by coords #{k}{sfx}: ERROR {str(ex)[:200]}", flush=True)
        try:
            res_l = m.getElementsByCoordinates(x, y, z, dim, strict)
            ok_l = all(int(t) in tag_set for t in res_l) and (len(res_l) >= 1 if not strict else True)
            print(f"elements by coords #{k}{sfx}: {'ok' if ok_l else 'FAIL'}", flush=True)
        except Exception as ex:
            print(f"elements by coords #{k}{sfx}: ERROR {str(ex)[:200]}", flush=True)
call("local coords bad element", m.getLocalCoordinatesInElement, 999999, 0, 0, 0)
if not nobasis:
    call("element by coords outside", m.getElementByCoordinates, 50, 50, 50)
    call("elements by coords outside", m.getElementsByCoordinates, 50, 50, 50)
    try:
        res_any = m.getElementByCoordinates(float(bary[0]), float(bary[1]), float(bary[2]), -1)
        ok_any = int(res_any[0]) > 0 and all(int(t) in all_ntags for t in res_any[2]) and _all_finite(res_any[3:6])
        print(f"element by coords dim -1: {'ok' if ok_any else 'FAIL'}", flush=True)
    except Exception as ex:
        print(f"element by coords dim -1: ERROR {str(ex)[:200]}", flush=True)

for lbl, fn, args in [
    ("edge nodes", m.getElementEdgeNodes, (et,)),
    ("edge nodes primary", m.getElementEdgeNodes, (et, -1, True)),
    ("face nodes 3", m.getElementFaceNodes, (et, 3)),
    ("face nodes 4 primary", m.getElementFaceNodes, (et, 4, -1, True)),
]:
    try:
        en = fn(*args)
        ok_en = (len(en) % n_el == 0) and all(int(t) in all_ntags for t in en)
        print(f"{lbl}: {'ok' if ok_en else 'FAIL'}", flush=True)
    except Exception as ex:
        print(f"{lbl}: ERROR {str(ex)[:200]}", flush=True)

for lbl, args in [("nodes by type", (et,)), ("nodes by type noparam", (et, -1, False))]:
    try:
        nt, co, pr = m.getNodesByElementType(*args)
        ok_nb = (
            len(nt) == n_el * n_nodes_el
            and len(co) == 3 * len(nt)
            and _all_finite(co)
            and all(int(t) in all_ntags for t in nt)
            and (len(pr) == 0 if len(args) == 3 and not args[2] else _all_finite(pr))
        )
        print(f"{lbl}: {'ok' if ok_nb else 'FAIL'}", flush=True)
    except Exception as ex:
        print(f"{lbl}: ERROR {str(ex)[:200]}", flush=True)

for fs in ["IsoParametric", "GradIsoParametric", f"Lagrange{order}", "Lagrange1", "GradLagrange1"]:
    call(f"basis {fs} at Gauss2", m.getBasisFunctions, et, ip, fs)
gmsh.finalize()
