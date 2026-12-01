"""Quadrature rules for one element family: Gauss<n> and CompositeGauss<n> at every order,
plus malformed rule names: python3 intpts.py FAMILY."""
import sys, gmsh
from _h import call, start
from _m import build

fam = sys.argv[1]
start(sys.argv[:1])
gmsh.option.setNumber("General.Terminal", 0)
m = gmsh.model.mesh
et = build(fam, 1)
gmsh.option.setNumber("General.Terminal", 1)
print("element type", et)


def f(v):
    return f"{0.0 if abs(v) < 1e-12 else v:.12g}"


def mono(ip, w, a, b, c):
    return f(sum(w[i] * ip[3 * i] ** a * ip[3 * i + 1] ** b * ip[3 * i + 2] ** c for i in range(len(w))))


for rule in ["Gauss", "CompositeGauss"]:
    for o in range(0, 30 if fam == "tet" else 31):   # Gauss30 on tetrahedra segfaults the gold
        r = call(f"{rule}{o}", m.getIntegrationPoints, et, f"{rule}{o}")
        if r is not None and len(r[1]):
            ip, w = r
            print(f"  n={len(w)} sumw={f(sum(w))} x2={mono(ip, w, 2, 0, 0)} "
                  f"xy={mono(ip, w, 1, 1, 0)} z3={mono(ip, w, 0, 0, 3)} "
                  f"x{o}={mono(ip, w, o, 0, 0)}", flush=True)
for bad in ["Gauss", "gauss2", "Foo", "", "Gauss2x", "CompositeGaussX", "Gauss 3", "Gauss+4"]:
    call(f"rule[{bad}]", m.getIntegrationPoints, et, bad)
ip, w = m.getIntegrationPoints(et, "Gauss4")
call("jacobiansGauss4", m.getJacobians, et, ip)
call("jacobiansTask", m.getJacobians, et, ip, -1, 1, 3)
call("jacobiansBadTag", m.getJacobians, et, ip, 12345)
call("basisGauss4", m.getBasisFunctions, et, ip, "Lagrange")
call("gradBasisGauss4", m.getBasisFunctions, et, ip, "GradLagrange")
call("badType", m.getIntegrationPoints, 12345, "Gauss2")
gmsh.finalize()
