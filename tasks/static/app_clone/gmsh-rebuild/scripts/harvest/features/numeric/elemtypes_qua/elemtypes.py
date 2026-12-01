"""Element type catalogue for one family: properties, reference nodes, nodal (Lagrange and
serendipity) bases evaluated at their own nodes, and type lookups by name:
python3 elemtypes.py FAMILY."""
import sys, gmsh
from _h import call, start

fam = sys.argv[1]
GROUPS = {
    "pnt": [15], "lin": [1, 8, 26, 27, 28, 62, 63, 64, 65, 66, 84],
    "tri": [2, 9, 20, 21, 22, 23, 24, 25, 42, 43, 44, 45, 46, 52, 53, 54, 55, 56, 85, 138],
    "qua": [3, 10, 16, 36, 37, 38, 39, 40, 41, 47, 48, 49, 50, 51, 57, 58, 59, 60, 61, 86],
    "tet": [4, 11, 29, 30, 31, 32, 33, 71, 72, 73, 74, 75, 79, 80, 81, 82, 83, 87, 137, 139],
    "hex": [5, 12, 17, 92, 93, 94, 95, 96, 97, 98, 99, 100, 101, 102, 103, 104, 105, 88],
    "pri": [6, 13, 18, 90, 91, 106, 107, 108, 109, 110, 111, 112, 113, 114, 115, 116, 117, 89],
    "pyr": [7, 14, 19, 118, 119, 120, 121, 122, 123, 124, 125, 126, 127, 128, 129, 130, 131, 132],
    "misc": [0, -1, 34, 35, 67, 68, 69, 70, 76, 77, 78, 133, 134, 135, 136, 140, 141, 1000],
}
NAMES = {"pnt": "Point", "lin": "Line", "tri": "Triangle", "qua": "Quadrangle",
         "tet": "Tetrahedron", "hex": "Hexahedron", "pri": "Prism", "pyr": "Pyramid",
         "misc": "Polygon"}
start(sys.argv[:1])
m = gmsh.model.mesh
for t in GROUPS[fam]:
    print("===== type", t, flush=True)
    p = call("properties", m.getElementProperties, t)
    if p is None:
        call("basis at origin", m.getBasisFunctions, t, [0.1, 0.1, 0.1], "IsoParametric")
        continue
    name, dim, order, nn, loc, npri = p
    pts = [c for i in range(nn) for c in (list(loc[i * dim:(i + 1) * dim]) + [0.0] * (3 - dim))]
    if nn <= 350:   # keep the run short: evaluating 512+ functions at 512+ nodes is slow
        r = call("basis at nodes", m.getBasisFunctions, t, pts, "IsoParametric")
        if r is not None and len(r[1]) == nn * nn:
            err = max(abs(r[1][i * nn + j] - (1.0 if i == j else 0.0)) for i in range(nn) for j in range(nn))
            print(f"  kronecker error < 1e-8: {err < 1e-8}")
    if nn <= 220:
        call("grad at nodes", m.getBasisFunctions, t, pts, "GradIsoParametric")
    call("basis inside", m.getBasisFunctions, t, [0.15, 0.2, 0.1, 0.05, 0.1, 0.3], "IsoParametric")
    call("grad inside", m.getBasisFunctions, t, [0.15, 0.2, 0.1], "GradIsoParametric")
    for o in (1, 2, order + 1):
        call(f"Lagrange{o}", m.getBasisFunctions, t, [0.15, 0.2, 0.1], f"Lagrange{o}")
    call("gauss3", m.getIntegrationPoints, t, "Gauss3")
for o in range(0, 12):
    for ser in (False, True):
        call(f"type {NAMES[fam]} order {o} serendip {ser}", m.getElementType, NAMES[fam], o, ser)
call("type lowercase", m.getElementType, NAMES[fam].lower(), 1)
call("type unknown", m.getElementType, "Foo", 1)
gmsh.finalize()
