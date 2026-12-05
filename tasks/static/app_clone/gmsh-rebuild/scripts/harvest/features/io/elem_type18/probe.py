# Read a hand-written mesh and print element-level quantities computed by the MElement classes.
import gmsh, sys
fn = sys.argv[1] if len(sys.argv) > 1 else "in.msh"
gmsh.initialize()
gmsh.option.setNumber("General.Terminal", 1)
gmsh.open(fn)
f = lambda v: " ".join("%.6g" % x for x in v)
types, tags, nodes = gmsh.model.mesh.getElements()
alltags = [int(x) for tt in tags for x in tt]
for q in ["minSICN", "minSIGE", "minSJ", "gamma", "eta", "minIsotropy", "angleShape", "volume",
          "minEdge", "maxEdge", "outerRadius", "innerRadius", "minDetJac", "maxDetJac"]:
    print(q, f(gmsh.model.mesh.getElementQualities(alltags, q)))
for t in types:
    name, dim, order, nn, lc, npr = gmsh.model.mesh.getElementProperties(t)
    print("type", t, name, dim, order, nn, npr)
    print("bary", f(gmsh.model.mesh.getBarycenters(t, -1, False, True)))
    print("baryP", f(gmsh.model.mesh.getBarycenters(t, -1, True, True)))
    lp, w = gmsh.model.mesh.getIntegrationPoints(t, "Gauss2")
    jac, det, pts = gmsh.model.mesh.getJacobians(t, lp)
    print("det", f(det))
    print("pts", f(pts))
    for primary in (True, False):
        try:
            print("edges", primary, [int(x) for x in gmsh.model.mesh.getElementEdgeNodes(t, -1, primary)])
        except Exception as e:
            print("edges err", e)
        for ft in (3, 4):
            try:
                print("faces", ft, primary, [int(x) for x in gmsh.model.mesh.getElementFaceNodes(t, ft, -1, primary)])
            except Exception as e:
                print("faces err", ft)
    for e in gmsh.model.mesh.getElementsByType(t)[0]:
        et, en, edim, etag = gmsh.model.mesh.getElement(e)
        c = [gmsh.model.mesh.getNode(n)[0] for n in en[:npr]]
        x = [sum(p[i] for p in c) / len(c) for i in range(3)]
        try:
            print("locate", e, int(gmsh.model.mesh.getElementByCoordinates(x[0], x[1], x[2], dim, True)[0]),
                  f(gmsh.model.mesh.getLocalCoordinatesInElement(e, x[0], x[1], x[2])))
        except Exception as ex:
            print("locate err", e)
        for p in ([2.0, 0.3, 0.2], [0.3, 0.2, 0.1], [9, 9, 9]):
            try:
                print("search", p, [int(v) for v in gmsh.model.mesh.getElementsByCoordinates(p[0], p[1], p[2], dim, False)])
            except Exception as ex:
                print("search err")
gmsh.model.mesh.createEdges(); gmsh.model.mesh.createFaces()
et, en = gmsh.model.mesh.getAllEdges(); print("nedges", len(et))
for ft in (3, 4):
    ft_, fn_ = gmsh.model.mesh.getAllFaces(ft); print("nfaces", ft, len(ft_))
if "norev" not in sys.argv:
    gmsh.model.mesh.reverse()
for t in types:
    print("rev", [int(v) for v in gmsh.model.mesh.getElementsByType(t)[1]])
print("volume after reverse", f(gmsh.model.mesh.getElementQualities(alltags, "volume")))
gmsh.write("rev.msh")
gmsh.finalize()
