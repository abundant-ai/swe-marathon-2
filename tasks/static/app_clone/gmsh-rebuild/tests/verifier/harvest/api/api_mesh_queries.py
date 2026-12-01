"""Mesh and geometry queries on built-in and OpenCASCADE models."""
import gmsh
from _h import call, start

start()
m = gmsh.model
for fname, dim in [("t1.geo", 2), ("t5.geo", 3), ("t16.geo", 3), ("t3.geo", 3)]:
    print("=====", fname, flush=True)
    gmsh.clear(); gmsh.open(fname)
    m.mesh.generate(dim)
    ents = call("getEntities", m.getEntities)
    for d in range(4):
        call(f"getEntities{d}", m.getEntities, d)
    call("getBoundary", m.getBoundary, m.getEntities(dim), True, False, False)
    call("getBoundaryOriented", m.getBoundary, m.getEntities(dim), False, True, True)
    call("getBoundaryRec", m.getBoundary, m.getEntities(dim), False, False, True)
    call("getBoundingBoxAll", m.getBoundingBox, -1, -1)
    call("getDimension", m.getDimension)
    call("getPhysicalGroups", m.getPhysicalGroups)
    for d, tg in m.getPhysicalGroups():
        call(f"phys{d},{tg}", m.getEntitiesForPhysicalGroup, d, tg)
        call(f"physname{d},{tg}", m.getPhysicalName, d, tg)
        call(f"physnodes{d},{tg}", m.mesh.getNodesForPhysicalGroup, d, tg)
    for d, tg in ents[:12]:
        call(f"type{d},{tg}", m.getType, d, tg)
        call(f"parent{d},{tg}", m.getParent, d, tg)
        call(f"bbox{d},{tg}", m.getBoundingBox, d, tg)
        call(f"adj{d},{tg}", m.getAdjacencies, d, tg)
        call(f"physof{d},{tg}", m.getPhysicalGroupsForEntity, d, tg)
        call(f"name{d},{tg}", m.getEntityName, d, tg)
        call(f"props{d},{tg}", m.getEntityProperties, d, tg) if hasattr(m, "getEntityProperties") else None
        call(f"partitions{d},{tg}", m.getPartitions, d, tg)
        if d in (1, 2):
            b = call(f"parbounds{d},{tg}", m.getParametrizationBounds, d, tg)
            if b is not None:
                par = [0.5 * (b[0][i] + b[1][i]) for i in range(d)]
                call(f"value{d},{tg}", m.getValue, d, tg, par)
                call(f"deriv{d},{tg}", m.getDerivative, d, tg, par)
                call(f"second{d},{tg}", m.getSecondDerivative, d, tg, par)
                call(f"curv{d},{tg}", m.getCurvature, d, tg, par)
                if d == 2:
                    call(f"pcurv{d},{tg}", m.getPrincipalCurvatures, tg, par)
                    call(f"normal{d},{tg}", m.getNormal, tg, par)
                    p = m.getValue(d, tg, par)
                    call(f"closest{d},{tg}", m.getClosestPoint, d, tg, p)
                    call(f"isinside{d},{tg}", m.isInside, d, tg, par, True)
                    call(f"paramof{d},{tg}", m.getParametrization, d, tg, p)
                else:
                    p = m.getValue(d, tg, par)
                    call(f"closest{d},{tg}", m.getClosestPoint, d, tg, p)
                    sb = m.getAdjacencies(d, tg)[0]
                    if len(sb):
                        call(f"reparam{d},{tg}", m.reparametrizeOnSurface, d, tg, par, int(sb[0]), 0)
        call(f"nodes{d},{tg}", m.mesh.getNodes, d, tg, True, True)
        call(f"elems{d},{tg}", m.mesh.getElements, d, tg)
    call("nodesAll", m.mesh.getNodes)
    call("elemsAll", m.mesh.getElements)
    call("maxNode", m.mesh.getMaxNodeTag)
    call("maxElem", m.mesh.getMaxElementTag)
    types = list(call("elementTypes", m.mesh.getElementTypes))
    for et in types:
        call(f"eprops{et}", m.mesh.getElementProperties, et)
        call(f"ebytype{et}", m.mesh.getElementsByType, et)
        call(f"nbytype{et}", m.mesh.getNodesByElementType, et)
        call(f"bary{et}", m.mesh.getBarycenters, et, -1, False, True)
        call(f"enodes{et}", m.mesh.getElementEdgeNodes, et)
        call(f"fnodes3_{et}", m.mesh.getElementFaceNodes, et, 3)
        call(f"fnodes4_{et}", m.mesh.getElementFaceNodes, et, 4)
        for rule in ["Gauss2", "Gauss4", "CompositeGauss3"]:
            ip = call(f"ip{et}{rule}", m.mesh.getIntegrationPoints, et, rule)
            if ip is not None:
                call(f"jac{et}{rule}", m.mesh.getJacobians, et, ip[0])
                for fs in ["Lagrange", "GradLagrange", "H1Legendre3", "GradH1Legendre3", "HcurlLegendre1", "CurlHcurlLegendre1", "HcurlLegendre3", "CurlHcurlLegendre3", "H1Legendre1", "IsoParametric", "Lagrange2"]:
                    call(f"basis{et}{rule}{fs}", m.mesh.getBasisFunctions, et, ip[0], fs)
        call(f"orient{et}", m.mesh.getBasisFunctionsOrientation, et, "H1Legendre3")
        call(f"keys{et}", m.mesh.getKeys, et, "H1Legendre3")
        call(f"keysinfo{et}", lambda: m.mesh.getKeysInformation(*m.mesh.getKeys(et, "HcurlLegendre1")[:2], et, "HcurlLegendre1"))
        call(f"nbkeys{et}", m.mesh.getNumberOfKeys, et, "H1Legendre3")
        call(f"nbori{et}", m.mesh.getNumberOfOrientations, et, "H1Legendre3")
        for q in ["minSICN", "minSIGE", "gamma", "innerRadius", "outerRadius", "minDetJac", "maxDetJac", "volume", "minEdge", "maxEdge", "angleShape"]:
            e = m.mesh.getElementsByType(et)[0]
            call(f"qual{et}{q}", m.mesh.getElementQualities, e, q)
        call(f"ldeq{et}", m.mesh.getLocalMultipliersForHcurl0, et) if hasattr(m.mesh, "getLocalMultipliersForHcurl0") else None
    call("createEdges", m.mesh.createEdges)
    call("createFaces", m.mesh.createFaces)
    call("allEdges", m.mesh.getAllEdges)
    call("allFaces3", m.mesh.getAllFaces, 3)
    if types:
        et = types[-1]
        en = m.mesh.getElementEdgeNodes(et)
        call("edges", m.mesh.getEdges, en)
        x, y, z = [float(v) for v in m.mesh.getNodes()[1][:3]]
        call("ebycoord", m.mesh.getElementByCoordinates, x + 1e-3, y + 1e-3, z, dim)
        call("esbycoord", m.mesh.getElementsByCoordinates, x, y, z, dim)
        e0 = int(m.mesh.getElementsByType(et)[0][0])
        call("getElement", m.mesh.getElement, e0)
        n0 = int(m.mesh.getNodes()[0][0])
        call("getNode", m.mesh.getNode, n0)
        call("localcoords", m.mesh.getLocalCoordinatesInElement, e0, x, y, z)
        call("elemtype", m.mesh.getElementType, "Triangle", 1)
        call("elemtype2", m.mesh.getElementType, "Tetrahedron", 2, True)
        call("evaluateField", m.mesh.getIntegrationPoints, et, "Gauss1")
    call("dupnodes", m.mesh.getDuplicateNodes)
    call("removeDup", m.mesh.removeDuplicateNodes)
    call("removeDupEl", m.mesh.removeDuplicateElements)
    for meth in ["RCMK", "Hilbert", "Metis"]:
        call(f"renum{meth}", m.mesh.computeRenumbering, meth)
    call("renumberNodes", m.mesh.renumberNodes)
    call("renumberElements", m.mesh.renumberElements)
    call("sizes", m.mesh.getSizes, m.getEntities(0)[:5])
    call("nodesAfter", m.mesh.getNodes)
    for meth in ["", "Netgen", "HighOrder", "HighOrderElastic", "HighOrderFastCurving", "Laplace2D", "Relocate2D", "Relocate3D", "DiskQuadrangulation", "QuadQuasiStructured"]:   # UntangleMeshGeometry corrupts the heap on amd64
        if dim == 3 and meth in ("DiskQuadrangulation", "QuadQuasiStructured"):
            continue   # quad optimisers on a 3D mesh leave it inconsistent and Gmsh aborts on clear
        gmsh.clear(); gmsh.open(fname); m.mesh.generate(dim)
        if meth.startswith("HighOrder"):
            m.mesh.setOrder(2)
        call(f"optimize{meth or 'default'}", m.mesh.optimize, meth, False, 2)
        call(f"after{meth or 'default'}", m.mesh.getNodes)
    gmsh.clear(); gmsh.open(fname); m.mesh.generate(dim)
    call("refine", m.mesh.refine); call("afterRefine", m.mesh.getElements)
    call("setOrder3", m.mesh.setOrder, 3); call("afterOrder", m.mesh.getElements)
    call("setOrder1", m.mesh.setOrder, 1)
    if dim == 2:   # recombining a 3D mesh's surfaces leaves it inconsistent and Gmsh aborts on clear
        call("splitQuads", m.mesh.splitQuadrangles)
        call("recombine", m.mesh.recombine); call("afterRecombine", m.mesh.getElements)
    gmsh.clear(); gmsh.open(fname); m.mesh.generate(dim)   # partitioning a refined+recombined mesh crashes Gmsh
    call("partition", m.mesh.partition, 3); call("nbPart", m.getNumberOfPartitions)
    call("partEnts", m.getEntities)
    call("ghosts", m.mesh.getGhostElements, dim, m.getEntities(dim)[0][1]) if m.getEntities(dim) else None
    call("unpartition", m.mesh.unpartition)
    call("reverse", m.mesh.reverse); call("afterReverse", m.mesh.getElements)
    call("affine", m.mesh.affineTransform, [1, 0, 0, 1, 0, 1, 0, 2, 0, 0, 1, 3])
    call("afterAffine", m.mesh.getNodes)
    call("clear", m.mesh.clear)
    call("afterClear", m.mesh.getNodes)
gmsh.finalize()
