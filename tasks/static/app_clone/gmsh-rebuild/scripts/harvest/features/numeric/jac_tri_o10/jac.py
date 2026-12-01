"""Jacobians, qualities and point location on a curved mesh of one element family and order:
python3 jac.py FAMILY ORDER [incomplete]."""
import sys, gmsh
from _h import call, start
from _m import build

fam, order = sys.argv[1], int(sys.argv[2])
inc = len(sys.argv) > 3 and sys.argv[3] == "incomplete"
start(sys.argv[:1])
gmsh.option.setNumber("General.Terminal", 0)
m = gmsh.model.mesh
et = build(fam, order, incomplete=inc)
gmsh.option.setNumber("General.Terminal", 1)
from _m import DIM
props = call("properties", m.getElementProperties, et)   # fails for prisms of order >= 3
tags, ntags = m.getElementsByType(et)
if props is None:
    props = (None, DIM[fam], order, len(ntags) // len(tags), None)
print("element type", et, props[0], "dim", props[1], "order", props[2], "nodes", props[3], flush=True)
print("elements", len(tags), "nodes", len(m.getNodes()[0]))
sel = [int(t) for t in tags[:: max(1, len(tags) // 4)]][:4]
for rule in ["Gauss1", "Gauss2", "Gauss5", "CompositeGauss2"]:
    ip, w = m.getIntegrationPoints(et, rule)
    r = call(f"jacobians {rule}", m.getJacobians, et, ip)
    if r is not None:
        vol = sum(w[i % len(w)] * r[1][i] for i in range(len(r[1])))
        print(f"  integrated measure {vol:.10g}")
ip, w = m.getIntegrationPoints(et, "Gauss2")
if props[4] is not None:
    d = props[1]
    call("jacobians at nodes", m.getJacobians, et,
         [c for i in range(props[3]) for c in (list(props[4][i * d:(i + 1) * d]) + [0.0] * (3 - d))])
call("jacobians no points", m.getJacobians, et, [])
call("jacobians tag", m.getJacobians, et, ip, gmsh.model.getEntities(props[1])[0][1])
call("jacobians task 2/2", m.getJacobians, et, ip, -1, 1, 2)
for e in sel:
    call(f"jacobian {e}", m.getJacobian, e, ip)
    call(f"jacobian {e} centre", m.getJacobian, e, [0.2, 0.2, 0.2])
call("jacobian bad element", m.getJacobian, 999999, ip)
call("jacobian no points", m.getJacobian, sel[0], [])
qn = ["minSICN", "minSIGE", "minSJ", "gamma", "eta", "minIsotropy", "angleShape", "volume",
      "minEdge", "maxEdge", "outerRadius", "innerRadius", "minDetJac", "maxDetJac", "Foo"]
for q in qn:
    call(f"quality {q}", m.getElementQualities, list(tags), q)
call("quality default", m.getElementQualities, sel)
call("quality task", m.getElementQualities, list(tags), "gamma", 1, 2)
call("quality bad tag", m.getElementQualities, [999999], "gamma")
call("quality empty", m.getElementQualities, [], "gamma")
call("quality bad numTasks", m.getElementQualities, sel, "gamma", 0, 0)
for fast in (False, True):
    for prim in (False, True):
        call(f"barycenters fast={fast} primary={prim}", m.getBarycenters, et, -1, fast, prim)
bary = m.getBarycenters(et, -1, False, True)
# complete prisms of order >= 3 have no nodal basis in the gold: point location throws an
# uncaught C++ exception there (abort), so only their error message is recorded
nobasis = fam == "pri" and order >= 3 and not inc
if nobasis:
    call("local coords (no basis)", m.getLocalCoordinatesInElement, sel[0], *bary[:3])
    sel = []
for k, e in enumerate(sel):
    i = list(tags).index(e)
    x, y, z = bary[3 * i: 3 * i + 3]
    call(f"local coords {e}", m.getLocalCoordinatesInElement, e, x, y, z)
    call(f"local coords {e} far", m.getLocalCoordinatesInElement, e, x + 5, y - 3, z + 1)
    r = call(f"element by coords {e}", m.getElementByCoordinates, x, y, z, props[1])
    call(f"element by coords {e} strict", m.getElementByCoordinates, x, y, z, props[1], True)
    call(f"elements by coords {e}", m.getElementsByCoordinates, x, y, z, props[1])
    call(f"elements by coords {e} strict", m.getElementsByCoordinates, x, y, z, props[1], True)
call("local coords bad element", m.getLocalCoordinatesInElement, 999999, 0, 0, 0)
if not nobasis:
    call("element by coords outside", m.getElementByCoordinates, 50, 50, 50)
    call("elements by coords outside", m.getElementsByCoordinates, 50, 50, 50)
    call("element by coords dim -1", m.getElementByCoordinates, bary[0], bary[1], bary[2], -1)
call("edge nodes", m.getElementEdgeNodes, et)
call("edge nodes primary", m.getElementEdgeNodes, et, -1, True)
call("face nodes 3", m.getElementFaceNodes, et, 3)
call("face nodes 4 primary", m.getElementFaceNodes, et, 4, -1, True)
call("nodes by type", m.getNodesByElementType, et)
call("nodes by type noparam", m.getNodesByElementType, et, -1, False)
for fs in ["IsoParametric", "GradIsoParametric", f"Lagrange{order}", "Lagrange1", "GradLagrange1"]:
    call(f"basis {fs} at Gauss2", m.getBasisFunctions, et, ip, fs)
gmsh.finalize()
