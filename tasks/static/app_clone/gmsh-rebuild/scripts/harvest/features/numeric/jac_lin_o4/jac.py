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
gmsh.option.setNumber("General.Terminal", 1)
props = call("properties", m.getElementProperties, et)   # fails for prisms of order >= 3
tags, ntags = m.getElementsByType(et)
tag_list = [int(t) for t in tags]
tag_set = set(tag_list)
n_el = len(tag_list)
all_ntags = {int(t) for t in m.getNodes()[0]}
if props is None:
    props = (None, DIM[fam], order, len(ntags) // max(1, n_el), None)
n_nodes_el = int(props[3])
print("element type", et, props[0], "dim", props[1], "order", props[2], "nodes", n_nodes_el, flush=True)
print("has_mesh", n_el > 0 and len(all_ntags) > 0, flush=True)
sel = [tag_list[k] for k in range(0, n_el, max(1, n_el // 4))][:4]
tag_idx = {t: i for i, t in enumerate(tag_list)}


def _all_finite(seq):
    return all(math.isfinite(float(v)) for v in seq)


def _check_jac_tuple(r, expect_el, n_q):
    j, det, pts = r
    return (
        len(j) == 9 * expect_el * n_q
        and len(det) == expect_el * n_q
        and len(pts) == 3 * expect_el * n_q
        and _all_finite(j)
        and _all_finite(det)
        and _all_finite(pts)
    )


gauss2_det = None
for rule in ["Gauss1", "Gauss2", "Gauss5", "CompositeGauss2"]:
    ip, w = m.getIntegrationPoints(et, rule)
    n_q = len(w)
    try:
        r = m.getJacobians(et, ip)
        ok = _check_jac_tuple(r, n_el, n_q)
        vol = sum(float(w[i % n_q]) * float(r[1][i]) for i in range(len(r[1])))
        ok = ok and math.isfinite(vol) and (vol > 0.0 if props[1] > 0 else True)
        print(f"jacobians {rule}: {'ok' if ok else 'FAIL'}", flush=True)
        if rule == "Gauss2":
            gauss2_det = [float(v) for v in r[1]]
    except Exception as ex:
        print(f"jacobians {rule}: ERROR {str(ex)[:200]}", flush=True)

ip, w = m.getIntegrationPoints(et, "Gauss2")
n_q = len(w)
if props[4] is not None:
    d = props[1]
    loc = [c for i in range(n_nodes_el) for c in (list(props[4][i * d:(i + 1) * d]) + [0.0] * (3 - d))]
    try:
        r = m.getJacobians(et, loc)
        print(f"jacobians at nodes: {'ok' if _check_jac_tuple(r, n_el, n_nodes_el) else 'FAIL'}", flush=True)
    except Exception as ex:
        print(f"jacobians at nodes: ERROR {str(ex)[:200]}", flush=True)
call("jacobians no points", m.getJacobians, et, [])
ent0 = gmsh.model.getEntities(props[1])[0][1]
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
        and _all_finite(r0[1])
        and _all_finite(r1[1])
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
for q in qn:
    try:
        vals = m.getElementQualities(tag_list, q)
        ok_q = len(vals) == n_el and _all_finite(vals)
        print(f"quality {q}: {'ok' if ok_q else 'FAIL'}", flush=True)
    except Exception as ex:
        print(f"quality {q}: ERROR {str(ex)[:200]}", flush=True)
try:
    vals = m.getElementQualities(sel)
    print(f"quality default: {'ok' if len(vals) == len(sel) and _all_finite(vals) else 'FAIL'}", flush=True)
except Exception as ex:
    print(f"quality default: ERROR {str(ex)[:200]}", flush=True)
try:
    q0 = m.getElementQualities(tag_list, "gamma", 0, 2)
    q1 = m.getElementQualities(tag_list, "gamma", 1, 2)
    print(f"quality task: {'ok' if len(q0) + len(q1) == n_el and _all_finite(q0) and _all_finite(q1) else 'FAIL'}", flush=True)
except Exception as ex:
    print(f"quality task: ERROR {str(ex)[:200]}", flush=True)
call("quality bad tag", m.getElementQualities, [999999], "gamma")
call("quality empty", m.getElementQualities, [], "gamma")
call("quality bad numTasks", m.getElementQualities, sel, "gamma", 0, 0)

for fast in (False, True):
    for prim in (False, True):
        try:
            bc = m.getBarycenters(et, -1, fast, prim)
            print(f"barycenters fast={fast} primary={prim}: {'ok' if len(bc) == 3 * n_el and _all_finite(bc) else 'FAIL'}",
                  flush=True)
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
            res = m.getElementByCoordinates(x, y, z, props[1], strict)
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
            res_l = m.getElementsByCoordinates(x, y, z, props[1], strict)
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
