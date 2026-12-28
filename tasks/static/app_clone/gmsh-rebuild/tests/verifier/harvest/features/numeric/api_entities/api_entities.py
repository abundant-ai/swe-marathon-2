"""Model-entity queries not covered elsewhere, with valid and invalid arguments."""
import sys, gmsh
from _h import call, start

start(sys.argv[:1])
m, occ = gmsh.model, gmsh.model.occ
occ.addBox(0, 0, 0, 1, 1, 1)
occ.addSphere(2.5, 0, 0, 0.5)
occ.addPoint(5, 5, 5)                       # orphan point
occ.addCircle(4, 0, 0, 0.3)
occ.addRectangle(0, 3, 0, 1, 0.5)
occ.synchronize()
m.addPhysicalGroup(3, [1, 2], 10, "solids")
m.addPhysicalGroup(2, [1, 2, 3], 20, "faces")
m.addPhysicalGroup(2, [7], -1, "faces")       # same name twice
m.addPhysicalGroup(0, [m.getEntities(0)[-1][1]], 30)
for d in (-1, 0, 1, 2, 3, 4):
    call(f"physical groups entities dim {d}", m.getPhysicalGroupsEntities, d)
for n in ["solids", "faces", "nosuch", ""]:
    call(f"entities for name {n!r}", m.getEntitiesForPhysicalName, n)
for dt in m.getEntities() + [(3, 99), (5, 1), (-1, 1)]:
    call(f"type {dt}", m.getEntityType, *dt)
    call(f"orphan {dt}", m.isEntityOrphan, *dt)
    call(f"properties {dt}", m.getEntityProperties, *dt)
p = m.getEntities(0)[-1][1]
call("set coordinates", m.setCoordinates, p, 6, 6, 6)
call("bbox after set coordinates", m.getBoundingBox, 0, p)
call("set coordinates bad", m.setCoordinates, 9999, 0, 0, 0)
gmsh.option.setNumber("General.Terminal", 0)
m.mesh.generate(2)
gmsh.option.setNumber("General.Terminal", 1)
call("set coordinates on meshed point", m.setCoordinates, 1, -1, -1, -1)


def _node_of_point_1():
    nt, coords, param = m.mesh.getNodes(0, 1)
    return (len(nt) == 1 and int(nt[0]) > 0, [float(x) for x in coords], [float(x) for x in param])


call("node of point 1", _node_of_point_1)
for dt in [(2, 9999), (4, 1), (1, -1)]:
    call(f"entity name {dt}", m.getEntityName, *dt)
    call(f"physical name {dt}", m.getPhysicalName, *dt)
    call(f"entities for group {dt}", m.getEntitiesForPhysicalGroup, *dt)
    call(f"groups for entity {dt}", m.getPhysicalGroupsForEntity, *dt)
    call(f"adjacencies {dt}", m.getAdjacencies, *dt)
    call(f"parent {dt}", m.getParent, *dt)
    call(f"partitions {dt}", m.getPartitions, *dt)
    call(f"bbox {dt}", m.getBoundingBox, *dt)
    call(f"value {dt}", m.getValue, dt[0], dt[1], [0.5, 0.5])
    call(f"derivative {dt}", m.getDerivative, dt[0], dt[1], [0.5, 0.5])
    call(f"curvature {dt}", m.getCurvature, dt[0], dt[1], [0.5])
    call(f"closest {dt}", m.getClosestPoint, dt[0], dt[1], [0, 0, 0])
    call(f"param bounds {dt}", m.getParametrizationBounds, *dt)
    call(f"is inside {dt}", m.isInside, dt[0], dt[1], [0.1, 0.1, 0.1])
    call(f"color {dt}", m.getColor, *dt)
    call(f"visibility {dt}", m.getVisibility, *dt)
    call(f"type {dt}", m.getType, *dt)
call("boundary of bad", m.getBoundary, [(3, 9999)])
call("boundary of point", m.getBoundary, [(0, 1)])
call("boundary empty", m.getBoundary, [])
call("in bbox dim 7", m.getEntitiesInBoundingBox, -1, -1, -1, 9, 9, 9, 7)
call("in bbox inverted", m.getEntitiesInBoundingBox, 1, 1, 1, 0, 0, 0)
call("value curve many", m.getValue, 1, 1, [0, 0.25, 0.5, 0.75])
call("value curve empty", m.getValue, 1, 1, [])
call("second derivative surface", m.getSecondDerivative, 2, 1, [0.1, 0.2, 0.3, 0.4])
call("principal curvatures sphere", m.getPrincipalCurvatures, 7, [0.1, 0.2])
call("normal sphere", m.getNormal, 7, [0.1, 0.2, 0.3, 0.4])
call("normal on curve", m.getNormal, 1, [0.1, 0.2])
call("parametrization of far point", m.getParametrization, 2, 1, [10, 10, 10])
call("reparametrize bad surface", m.reparametrizeOnSurface, 1, 1, [0.5], 99, 0)
call("reparametrize point", m.reparametrizeOnSurface, 0, 1, [0], 1, 1)
call("remove physical bad", m.removePhysicalGroups, [(3, 9999)])
call("set physical name bad dim", m.setPhysicalName, 9, 1, "x")
call("remove entity name none", m.removeEntityName, "nosuch")
call("set tag bad", m.setTag, 3, 9999, 1)
call("set tag existing", m.setTag, 3, 1, 2)
call("set current missing", m.setCurrent, "nosuch")
call("attribute missing", m.getAttribute, "nosuch")
call("remove attribute missing", m.removeAttribute, "nosuch")
call("number of partitions", m.getNumberOfPartitions)
call("dimension", m.getDimension)
gmsh.finalize()
