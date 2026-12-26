"""Mesh editing API: element removal/reversal/reordering, node reclassification, edges and faces,
embedded entities, constraints, parametric sizes, size callbacks, homology requests."""
import math
import sys
import gmsh
from _h import call, start


def _as_list(v):
    return list(v.tolist()) if hasattr(v, "tolist") else list(v)


def _check(label, ok):
    print(f"{label}: {'OK' if ok else 'FAIL'}", flush=True)


def _tri_area(p0, p1, p2):
    ax, ay, az = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
    bx, by, bz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
    cx = ay * bz - az * by
    cy = az * bx - ax * bz
    cz = ax * by - ay * bx
    return 0.5 * math.sqrt(cx * cx + cy * cy + cz * cz)


def _all_node_map():
    nt_r, nc_r, _ = mesh.getNodes()
    nt_l = [int(t) for t in _as_list(nt_r)]
    nc_l = [float(v) for v in _as_list(nc_r)]
    return {nt_l[i]: (nc_l[3 * i], nc_l[3 * i + 1], nc_l[3 * i + 2]) for i in range(len(nt_l))}


def _surface_tri_area(dim, tag):
    nmap = _all_node_map()
    ets, _, ens = mesh.getElements(dim, tag)
    if len(ets) != 1 or int(ets[0]) != 2:
        return -1.0
    en = [int(x) for x in _as_list(ens[0])]
    if len(en) == 0 or len(en) % 3 != 0 or not all(n in nmap for n in en):
        return -1.0
    return sum(_tri_area(nmap[en[k]], nmap[en[k + 1]], nmap[en[k + 2]]) for k in range(0, len(en), 3))


start(sys.argv[:1])
gmsh.option.setNumber("General.Terminal", 0)
m, mesh, occ = gmsh.model, gmsh.model.mesh, gmsh.model.occ
occ.addBox(0, 0, 0, 1, 1, 1)
occ.addRectangle(2, 0, 0, 1, 1)
p = occ.addPoint(0.5, 0.5, 0.5)
c = occ.addLine(occ.addPoint(2.2, 0.2, 0), occ.addPoint(2.8, 0.7, 0))
occ.synchronize()
mesh.embed(0, [p], 3, 1)
mesh.embed(1, [c], 2, 7)
call("embedded in volume", mesh.getEmbedded, 3, 1)
call("embedded in surface", mesh.getEmbedded, 2, 7)
call("embedded bad", mesh.getEmbedded, 2, 9999)
call("embedded wrong dim", mesh.getEmbedded, 5, 1)
gmsh.option.setNumber("Mesh.MeshSizeMax", 0.4)
mesh.generate(3)
pt_tags_r, pt_coords_r, _ = mesh.getNodes(0, p)
pt_tags = [int(t) for t in _as_list(pt_tags_r)]
pt_coords = [float(v) for v in _as_list(pt_coords_r)]
vol1_elems = mesh.getElements(3, 1)
vol1_nodes = {int(x) for arr in vol1_elems[2] for x in _as_list(arr)}
_check(
    "nodes of embedded point",
    len(pt_tags) == 1
    and len(pt_coords) == 3
    and max(abs(pt_coords[0] - 0.5), abs(pt_coords[1] - 0.5), abs(pt_coords[2] - 0.5)) <= 1e-6
    and pt_tags[0] in vol1_nodes,
)
s7_types, s7_tags, s7_nodes = mesh.getElements(2, 7)
s7_tl = [int(t) for t in _as_list(s7_tags[0])] if s7_tags else []
s7_nl = [int(x) for x in _as_list(s7_nodes[0])] if s7_nodes else []
c_nodes = {int(t) for t in _as_list(mesh.getNodes(1, c, True)[0])}
_check(
    "elements of surface 7",
    len(s7_types) == 1
    and int(s7_types[0]) == 2
    and len(s7_tl) > 0
    and len(s7_nl) == 3 * len(s7_tl)
    and len(c_nodes) > 0
    and c_nodes.issubset(set(s7_nl))
    and abs(_surface_tri_area(2, 7) - 1.0) <= 1e-4,
)
call("remove embedded all", mesh.removeEmbedded, [(2, 7)])
call("remove embedded dim 0", mesh.removeEmbedded, [(3, 1)], 0)
call("remove embedded bad", mesh.removeEmbedded, [(3, 99)])
call("embedded after remove", mesh.getEmbedded, 2, 7)
mesh.clear([(2, 7)])
mesh.generate(2)
r_types, r_tags, r_nodes = mesh.getElements(2, 7)
r_tl = [int(t) for t in _as_list(r_tags[0])] if r_tags else []
r_nl = [int(x) for x in _as_list(r_nodes[0])] if r_nodes else []
_check(
    "surface 7 elements after remesh",
    len(r_types) == 1
    and int(r_types[0]) == 2
    and len(r_tl) > 0
    and len(r_nl) == 3 * len(r_tl)
    and abs(_surface_tri_area(2, 7) - 1.0) <= 1e-4,
)
# edges and faces
call("create edges", mesh.createEdges)
call("create faces", mesh.createFaces)
tri = mesh.getElementsByType(2)
nt = [int(x) for x in _as_list(tri[1])[:9]]
ftags_r, foris_r = mesh.getFaces(3, nt)
ftags = [int(t) for t in _as_list(ftags_r)]
foris = [int(o) for o in _as_list(foris_r)]
_check(
    "faces of 3 triangles",
    len(ftags) == 3 and len(foris) == 3 and all(t > 0 for t in ftags) and all(o in (-1, 1) for o in foris),
)
call("faces wrong size", mesh.getFaces, 3, nt[:4])
call("faces quad type", mesh.getFaces, 4, nt[:8])
call("faces bad type", mesh.getFaces, 5, nt)
call("edges odd", mesh.getEdges, nt[:3])
call("edges unknown nodes", mesh.getEdges, [99999, 99998])
call("add edges", mesh.addEdges, [100000, 100001], [int(nt[0]), int(nt[1]), int(nt[1]), int(nt[2])])
call("add edges mismatch", mesh.addEdges, [100002], [1])
call("add faces", mesh.addFaces, 3, [200000], nt[:3])
call("add faces mismatch", mesh.addFaces, 3, [200001], nt[:2])
call("add faces bad type", mesh.addFaces, 7, [200002], nt[:3])
ae_t, ae_n = mesh.getAllEdges()
ae_tl, ae_nl = [int(t) for t in _as_list(ae_t)], [int(x) for x in _as_list(ae_n)]
_check("all edges", len(ae_tl) > 0 and len(ae_nl) == 2 * len(ae_tl) and len(set(ae_tl)) == len(ae_tl))
af3_t, af3_n = mesh.getAllFaces(3)
af3_tl, af3_nl = [int(t) for t in _as_list(af3_t)], [int(x) for x in _as_list(af3_n)]
_check("all faces 3", len(af3_tl) > 0 and len(af3_nl) == 3 * len(af3_tl) and len(set(af3_tl)) == len(af3_tl))
call("all faces 4", mesh.getAllFaces, 4)
# reversing / removing / reordering elements
et = mesh.getElementsByType(2, 7)
et_tags = [int(t) for t in _as_list(et[0])]
sel = et_tags[:3]
b_type, b_nodes_r, b_dim, b_ent = mesh.getElement(sel[0])
b_nodes = [int(x) for x in _as_list(b_nodes_r)]
_check("element before", int(b_type) == 2 and int(b_dim) == 2 and int(b_ent) == 7 and len(b_nodes) == 3)
call("reverse elements", mesh.reverseElements, sel)
a_type, a_nodes_r, a_dim, a_ent = mesh.getElement(sel[0])
a_nodes = [int(x) for x in _as_list(a_nodes_r)]
_check(
    "element after reverse",
    int(a_type) == int(b_type)
    and int(a_dim) == int(b_dim)
    and int(a_ent) == int(b_ent)
    and a_nodes in (
        [b_nodes[0], b_nodes[2], b_nodes[1]],
        [b_nodes[2], b_nodes[1], b_nodes[0]],
        [b_nodes[1], b_nodes[0], b_nodes[2]],
    ),
)
call("reverse unknown", mesh.reverseElements, [999999])
call("reverse empty", mesh.reverseElements, [])
n = len(et_tags)
perm = list(range(n - 1, -1, -1))
call("reorder elements", mesh.reorderElements, 2, 7, perm)
reord_tags = [int(t) for t in _as_list(mesh.getElementsByType(2, 7)[0])]
_check("after reorder", reord_tags == [et_tags[i] for i in perm])
call("reorder wrong size", mesh.reorderElements, 2, 7, [1, 2])
call("reorder out of range", mesh.reorderElements, 2, 7, [n] * n)
call("reorder bad entity", mesh.reorderElements, 2, 9999, [1])
call("reorder bad type", mesh.reorderElements, 99, 7, [1])
call("remove some elements", mesh.removeElements, 2, 7, sel[:2])
rem_types, rem_tags, rem_nodes = mesh.getElements(2, 7)
rem_tl = [int(t) for t in _as_list(rem_tags[0])] if rem_tags else []
rem_nl = [int(x) for x in _as_list(rem_nodes[0])] if rem_nodes else []
_check(
    "after removal",
    len(rem_types) == 1
    and int(rem_types[0]) == 2
    and len(rem_tl) == n - 2
    and len(rem_nl) == 3 * len(rem_tl)
    and all(t not in rem_tl for t in sel[:2])
    and set(rem_tl) == set(et_tags) - set(sel[:2]),
)
call("remove from bad entity", mesh.removeElements, 2, 9999)
call("remove all on surface 1", mesh.removeElements, 2, 1)
call("surface 1 after removal", mesh.getElements, 2, 1)
call("reclassify nodes", mesh.reclassifyNodes)
v_nt, v_nc, _ = mesh.getNodes(3, 1)
v_nt_b, _, _ = mesh.getNodes(3, 1, True)
v_ntl = [int(t) for t in _as_list(v_nt)]
_check(
    "nodes of volume",
    len(_as_list(v_nc)) == 3 * len(v_ntl)
    and len(set(v_ntl)) == len(v_ntl)
    and len(_as_list(v_nt_b)) > 0,
)
s7_nt, s7_nc, _ = mesh.getNodes(2, 7, True)
s7_ntl = [int(t) for t in _as_list(s7_nt)]
_check("nodes of surface 7", len(s7_ntl) > 0 and len(_as_list(s7_nc)) == 3 * len(s7_ntl) and len(set(s7_ntl)) == len(s7_ntl))
call("last entity error", mesh.getLastEntityError)
call("last node error", mesh.getLastNodeError)
# constraints
gmsh.clear()
occ.addBox(0, 0, 0, 1, 1, 1)
occ.addCylinder(3, 0, 0, 0, 0, 1, 0.5)
occ.synchronize()
call("transfinite automatic", mesh.setTransfiniteAutomatic)
call("transfinite automatic box no recombine", mesh.setTransfiniteAutomatic, [(3, 1)], 2.35, False)
call("transfinite automatic small angle", mesh.setTransfiniteAutomatic, [(3, 2)], 0.5, True)
call("transfinite automatic bad", mesh.setTransfiniteAutomatic, [(3, 99)])
gmsh.option.setNumber("Mesh.MeshSizeMax", 0.3)
mesh.generate(3)
call("types after automatic transfinite", mesh.getElementTypes)
hex_all = [int(t) for t in _as_list(mesh.getElementsByType(5)[0])]
_check("hexes", len(hex_all) > 0)
hex_before = [int(t) for t in _as_list(mesh.getElementsByType(5, 1)[0])]
nh = len(hex_before)
step = 7 if math.gcd(7, nh) == 1 else (5 if math.gcd(5, nh) == 1 else 1)
hex_perm = [(step * i) % nh for i in range(nh)]
call("reorder hexes", mesh.reorderElements, 5, 1, hex_perm)
hex_after = [int(t) for t in _as_list(mesh.getElementsByType(5, 1)[0])]
hex_fwd = [hex_before[i] for i in hex_perm]
hex_inv = [0] * nh
for idx, dst in enumerate(hex_perm):
    hex_inv[dst] = hex_before[idx]
_check("hexes after reorder", len(hex_after) == nh and hex_after in (hex_fwd, hex_inv))
quad_before = [int(t) for t in _as_list(mesh.getElementsByType(3, 1)[0])]
nq = len(quad_before)
call("reorder quads", mesh.reorderElements, 3, 1, list(range(nq - 1, -1, -1)))
quad_after = [int(t) for t in _as_list(mesh.getElementsByType(3, 1)[0])]
_check("quads after reorder", quad_after == list(reversed(quad_before)))
tet_before = [int(t) for t in _as_list(mesh.getElementsByType(4, 2)[0])]
nt_v = len(tet_before)
call("reorder tets", mesh.reorderElements, 4, 2, list(range(nt_v - 1, -1, -1)))
tet_after = [int(t) for t in _as_list(mesh.getElementsByType(4, 2)[0])]
_check("tets after reorder", tet_after == list(reversed(tet_before)))
line_before = [int(t) for t in _as_list(mesh.getElementsByType(1, 1)[0])]
nl = len(line_before)
line_perm = ([1, 0] + list(range(2, nl))) if nl >= 2 else list(range(nl))
call("reorder lines", mesh.reorderElements, 1, 1, line_perm)
line_after = [int(t) for t in _as_list(mesh.getElementsByType(1, 1)[0])]
_check("lines after reorder", line_after == [line_before[i] for i in line_perm])
call("reorder points", mesh.reorderElements, 15, 1, [0])
call("remove constraints box", mesh.removeConstraints, [(3, 1)])
call("remove constraints all", mesh.removeConstraints)
call("remove constraints bad", mesh.removeConstraints, [(3, 99)])
mesh.clear()
mesh.generate(3)
call("types after removing constraints", mesh.getElementTypes)
# parametric sizes
gmsh.clear()
occ.addCircle(0, 0, 0, 1)
occ.addRectangle(3, 0, 0, 1, 1)
occ.synchronize()
call("size at parametric points", mesh.setSizeAtParametricPoints, 1, 1, [0, 3.14159, 6.28318], [0.05, 0.5, 0.05])
call("size at parametric points mismatch", mesh.setSizeAtParametricPoints, 1, 1, [0, 1], [0.1])
call("size at parametric points bad curve", mesh.setSizeAtParametricPoints, 1, 99, [0], [0.1])
call("size at parametric points on surface", mesh.setSizeAtParametricPoints, 2, 1, [0], [0.1])
mesh.generate(1)
_check("circle nodes", len(_as_list(mesh.getNodes(1, 1)[0])) > 0)
mesh.clear()
calls = []
def cb(dim, tag, x, y, z, lc):
    calls.append(dim)
    return min(lc, 0.02 + 0.2 * abs(x - 3.5))
call("size callback", mesh.setSizeCallback, cb)
mesh.generate(2)
n_with_cb = len(_as_list(mesh.getNodes()[0]))
_check("nodes with callback", n_with_cb > 0)
call("callback called", lambda: len(calls) > 0)
call("remove size callback", mesh.removeSizeCallback)
mesh.clear()
mesh.generate(2)
n_without_cb = len(_as_list(mesh.getNodes()[0]))
_check("nodes without callback", n_without_cb > 0 and n_with_cb > n_without_cb)
call("remove size callback twice", mesh.removeSizeCallback)
# homology requests
call("homology request", mesh.addHomologyRequest, "Homology", [2], [], [1])
call("cohomology request", mesh.addHomologyRequest, "Cohomology", [], [], [0, 1, 2])
call("bad homology request", mesh.addHomologyRequest, "Foo")
call("clear homology requests", mesh.clearHomologyRequests)
call("compute after clear", mesh.computeHomology)
call("homology request again", mesh.addHomologyRequest, "Homology", [], [], [0, 1])
call("compute homology", mesh.computeHomology)
call("physicals", m.getPhysicalGroups)
# fields
f = mesh.field.add("Distance")
call("set numbers", mesh.field.setNumbers, f, "CurvesList", [1, 2])
call("get numbers", mesh.field.getNumbers, f, "CurvesList")
call("get numbers bad option", mesh.field.getNumbers, f, "Foo")
call("get numbers bad field", mesh.field.getNumbers, 99, "CurvesList")
call("get number", mesh.field.getNumber, f, "Sampling")
call("get string bad", mesh.field.getString, f, "CurvesList")
call("field type", mesh.field.getType, f)
call("field list", mesh.field.list)
call("field remove bad", mesh.field.remove, 99)
# fixed discrete mesh: exact tag-level edit digests
print("===== FIXED_DISCRETE_MESH", flush=True)
gmsh.clear()
m.add("fixed_edit")
m.addDiscreteEntity(2, 100)
mesh.addNodes(
    2, 100,
    [10, 20, 30, 40, 50],
    [
        0.0, 0.0, 0.0,
        1.0, 0.0, 0.0,
        1.0, 1.0, 0.0,
        0.0, 1.0, 0.0,
        0.5, 0.5, 0.0,
    ],
)
mesh.addElements(
    2, 100,
    [2],
    [[101, 102, 103]],
    [[10, 20, 50, 20, 30, 50, 30, 40, 50]],
)
call("fixed_elems_before", mesh.getElements, 2, 100)
call("fixed_reverse", mesh.reverseElements, [101])
call("fixed_after_reverse", mesh.getElement, 101)
call("fixed_reorder", mesh.reorderElements, 2, 100, [2, 0, 1])
call("fixed_after_reorder", mesh.getElements, 2, 100)
call("fixed_remove", mesh.removeElements, 2, 100, [102])
call("fixed_after_remove", mesh.getElements, 2, 100)
gmsh.finalize()
