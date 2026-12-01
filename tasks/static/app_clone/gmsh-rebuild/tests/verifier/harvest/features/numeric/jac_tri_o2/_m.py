"""Build small curved meshes made of one element family, optionally of high order."""
import gmsh

FAMS = ["pnt", "lin", "tri", "qua", "tet", "hex", "pri", "pyr"]
DIM = {"pnt": 0, "lin": 1, "tri": 2, "qua": 2, "tet": 3, "hex": 3, "pri": 3, "pyr": 3}
GMSH_NAME = {"pnt": "Point", "lin": "Line", "tri": "Triangle", "qua": "Quadrangle",
             "tet": "Tetrahedron", "hex": "Hexahedron", "pri": "Prism", "pyr": "Pyramid"}


def build(fam, order=1, lc=0.6, incomplete=False):
    """Mesh a small curved model whose top-dimensional elements belong to `fam`; return the
    element type of those elements."""
    m, occ = gmsh.model, gmsh.model.occ
    gmsh.clear()
    m.add(fam)
    gmsh.option.setNumber("Mesh.MeshSizeMax", lc)
    gmsh.option.setNumber("Mesh.MeshSizeMin", lc)
    gmsh.option.setNumber("Mesh.SecondOrderIncomplete", 1 if incomplete else 0)
    if fam == "pnt":
        occ.addPoint(0, 0, 0); occ.addPoint(1, 0.5, 0)
    elif fam == "lin":
        occ.addCircle(0, 0, 0, 1, angle1=0, angle2=2.5)
    elif fam in ("tri", "qua"):
        occ.addDisk(0, 0, 0, 1, 0.7)
    elif fam == "tet":
        occ.addCylinder(0, 0, 0, 0, 0, 0.8, 0.7)
    elif fam in ("hex", "pri"):
        s = occ.addDisk(0, 0, 0, 1, 0.7)
        occ.extrude([(2, s)], 0, 0, 0.6, numElements=[2], recombine=True)
    elif fam == "pyr":
        occ.addCylinder(0, 0, 0, 0, 0, 0.8, 0.7)
    occ.synchronize()
    if fam == "qua" or fam == "hex":
        m.mesh.setRecombine(2, 1)
    if fam == "pyr":
        for _, t in m.getEntities(2):
            m.mesh.setRecombine(2, t)
        lc = max(lc, 0.7)
        gmsh.option.setNumber("Mesh.MeshSizeMax", lc); gmsh.option.setNumber("Mesh.MeshSizeMin", lc)
    m.mesh.generate(max(1, DIM[fam]))
    if order > 1:
        m.mesh.setOrder(order)
    if fam == "pnt":
        return 15
    if order > 1 and incomplete and fam in ("lin", "pyr"):
        return gmsh.model.mesh.getElementTypes(DIM[fam])[-1]
    return gmsh.model.mesh.getElementType(GMSH_NAME[fam], order, incomplete)
