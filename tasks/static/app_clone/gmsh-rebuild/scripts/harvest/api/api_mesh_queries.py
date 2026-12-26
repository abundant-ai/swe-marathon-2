"""Mesh and geometry queries on built-in, OpenCASCADE, and fixed discrete models."""
import math
import gmsh
from _h import call, start


def _as_list(v):
    return list(v.tolist()) if hasattr(v, "tolist") else list(v)


def _coords_bbox(coords):
    xs = [float(coords[k]) for k in range(0, len(coords), 3)]
    ys = [float(coords[k + 1]) for k in range(0, len(coords), 3)]
    zs = [float(coords[k + 2]) for k in range(0, len(coords), 3)]
    return (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))


def _bbox_diag(bb):
    dx, dy, dz = bb[3] - bb[0], bb[4] - bb[1], bb[5] - bb[2]
    return math.sqrt(dx * dx + dy * dy + dz * dz)


def _bbox_close(a, b, tol):
    return all(math.isfinite(x) and math.isfinite(y) and abs(x - y) <= tol for x, y in zip(a, b))


def _bbox_inside(inner, outer, tol):
    return (
        inner[0] >= outer[0] - tol and inner[1] >= outer[1] - tol and inner[2] >= outer[2] - tol
        and inner[3] <= outer[3] + tol and inner[4] <= outer[4] + tol and inner[5] <= outer[5] + tol
    )


def _all_finite(seq):
    return all(math.isfinite(float(v)) for v in seq)


def _check(label, ok, detail=""):
    status = "OK" if ok else "FAIL"
    msg = f"{label}: {status}" + (f" {detail}" if detail else "")
    print(msg, flush=True)


def _build_node_map(ntags, coords):
    nmap = {}
    for idx, t in enumerate(ntags):
        nmap[int(t)] = (float(coords[3 * idx]), float(coords[3 * idx + 1]), float(coords[3 * idx + 2]))
    return nmap


def _total_elems(elems_res):
    return sum(len(_as_list(etags)) for etags in elems_res[1])


start()
gmsh.option.setNumber("General.Terminal", 0)
m = gmsh.model

for fname, dim in [("t1.geo", 2), ("t5.geo", 3), ("t16.geo", 3), ("t3.geo", 3)]:
    print("=====", fname, flush=True)
    gmsh.clear()
    gmsh.open(fname)
    m.mesh.generate(dim)

    # 1. Deterministic geometry, topology, physical-group, and CAD parametrization queries
    ents = call("getEntities", m.getEntities)
    for d in range(4):
        call(f"getEntities{d}", m.getEntities, d)
    call("getBoundary", m.getBoundary, m.getEntities(dim), True, False, False)
    call("getBoundaryOriented", m.getBoundary, m.getEntities(dim), False, True, True)
    call("getBoundaryRec", m.getBoundary, m.getEntities(dim), False, False, True)
    geom_bb = tuple(float(v) for v in call("getBoundingBoxAll", m.getBoundingBox, -1, -1))
    diag = max(1.0, _bbox_diag(geom_bb))
    bb_tol = 2e-2 * diag
    ent_tol = 1e-2 * diag
    rigid_tol = 1e-5 * diag
    call("getDimension", m.getDimension)
    call("getPhysicalGroups", m.getPhysicalGroups)

    # Snapshot full mesh for cross-query self-consistency checks (never printing private tags)
    all_ntags_r, all_coords_r, _ = m.mesh.getNodes()
    all_ntags = [int(t) for t in _as_list(all_ntags_r)]
    all_coords = [float(v) for v in _as_list(all_coords_r)]
    node_map = _build_node_map(all_ntags, all_coords)
    mesh_bb = _coords_bbox(all_coords) if all_coords else None
    _check(
        "nodesAll",
        len(all_ntags) > 0
        and len(all_coords) == 3 * len(all_ntags)
        and len(node_map) == len(all_ntags)
        and min(all_ntags) > 0
        and _all_finite(all_coords)
        and mesh_bb is not None
        and _bbox_close(mesh_bb, geom_bb, bb_tol),
    )

    all_etypes_r, all_etags_r, all_enodes_r = m.mesh.getElements()
    all_etypes = [int(t) for t in _as_list(all_etypes_r)]
    elem_tags_by_type = {}
    elem_nodes_by_tag = {}
    all_elem_tags = []
    elems_ok = len(all_etypes) == len(all_etags_r) == len(all_enodes_r) and len(all_etypes) > 0
    for et, etags_arr, enodes_arr in zip(all_etypes, all_etags_r, all_enodes_r):
        etags_l = [int(t) for t in _as_list(etags_arr)]
        enodes_l = [int(t) for t in _as_list(enodes_arr)]
        n_per = int(m.mesh.getElementProperties(et)[3])
        if len(enodes_l) != n_per * len(etags_l) or not all(n in node_map for n in enodes_l):
            elems_ok = False
        elem_tags_by_type.setdefault(et, []).extend(etags_l)
        all_elem_tags.extend(etags_l)
        for k, etag in enumerate(etags_l):
            elem_nodes_by_tag[etag] = enodes_l[k * n_per : (k + 1) * n_per]
    all_elem_set = set(all_elem_tags)
    elems_ok = elems_ok and len(all_elem_tags) > 0 and len(all_elem_set) == len(all_elem_tags) and min(all_elem_tags) > 0
    _check("elemsAll", elems_ok)

    max_node = int(m.mesh.getMaxNodeTag())
    max_elem = int(m.mesh.getMaxElementTag())
    _check("maxNode", max_node == max(all_ntags))
    _check("maxElem", max_elem == max(all_elem_tags))

    for d, tg in m.getPhysicalGroups():
        call(f"phys{d},{tg}", m.getEntitiesForPhysicalGroup, d, tg)
        call(f"physname{d},{tg}", m.getPhysicalName, d, tg)
        ptags_r, pcoords_r = m.mesh.getNodesForPhysicalGroup(d, tg)
        ptags = [int(t) for t in _as_list(ptags_r)]
        pcoords = [float(v) for v in _as_list(pcoords_r)]
        p_ok = (
            len(ptags) > 0
            and len(pcoords) == 3 * len(ptags)
            and all(t in node_map for t in ptags)
            and all(
                max(abs(pcoords[3 * k + j] - node_map[ptags[k]][j]) for j in range(3)) <= 1e-9
                for k in range(len(ptags))
            )
        )
        _check(f"physnodes{d},{tg}", p_ok)

    for d, tg in ents[:12]:
        call(f"type{d},{tg}", m.getType, d, tg)
        call(f"parent{d},{tg}", m.getParent, d, tg)
        ebb = tuple(float(v) for v in call(f"bbox{d},{tg}", m.getBoundingBox, d, tg))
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
        ent_nt_r, ent_nc_r, ent_np_r = m.mesh.getNodes(d, tg, True, True)
        ent_nt = [int(t) for t in _as_list(ent_nt_r)]
        ent_nc = [float(v) for v in _as_list(ent_nc_r)]
        ent_np = [float(v) for v in _as_list(ent_np_r)]
        ent_n_ok = (
            (len(ent_nt) > 0 if d <= dim else True)
            and len(ent_nc) == 3 * len(ent_nt)
            and len(set(ent_nt)) == len(ent_nt)
            and all(t in node_map for t in ent_nt)
            and (not ent_nc or _bbox_inside(_coords_bbox(ent_nc), ebb, ent_tol))
            and (len(ent_np) == 0 or (d in (1, 2) and len(ent_np) == d * len(ent_nt) and _all_finite(ent_np)))
        )
        _check(f"nodes{d},{tg}", ent_n_ok)

        e_ts_r, e_tgs_r, e_nds_r = m.mesh.getElements(d, tg)
        e_ts = [int(t) for t in _as_list(e_ts_r)]
        ent_e_ok = len(e_ts) == len(e_tgs_r) == len(e_nds_r)
        for et_i, etgs_i, ends_i in zip(e_ts, e_tgs_r, e_nds_r):
            etgs_l = [int(t) for t in _as_list(etgs_i)]
            ends_l = [int(t) for t in _as_list(ends_i)]
            e_dim_i, n_per_i = int(m.mesh.getElementProperties(et_i)[1]), int(m.mesh.getElementProperties(et_i)[3])
            if e_dim_i != d or len(ends_l) != n_per_i * len(etgs_l) or not all(n in node_map for n in ends_l):
                ent_e_ok = False
        _check(f"elems{d},{tg}", ent_e_ok)

    # 2. Element-type queries: deterministic reference tables exact, mesh-dependent outputs by invariants
    types = [int(t) for t in _as_list(call("elementTypes", m.mesh.getElementTypes))]
    for et in types:
        props = call(f"eprops{et}", m.mesh.getElementProperties, et)
        edim, n_per, n_prim = int(props[1]), int(props[3]), int(props[5])

        etags_r, enodes_r = m.mesh.getElementsByType(et)
        etags = [int(t) for t in _as_list(etags_r)]
        enodes = [int(t) for t in _as_list(enodes_r)]
        _check(
            f"ebytype{et}",
            len(etags) > 0
            and len(enodes) == n_per * len(etags)
            and set(etags) == set(elem_tags_by_type.get(et, []))
            and all(n in node_map for n in enodes),
        )

        nt_r, nc_r, _ = m.mesh.getNodesByElementType(et)
        nt_l = [int(t) for t in _as_list(nt_r)]
        nc_l = [float(v) for v in _as_list(nc_r)]
        _check(
            f"nbytype{et}",
            len(nt_l) == len(enodes)
            and len(nc_l) == 3 * len(nt_l)
            and all(t in node_map for t in nt_l)
            and all(
                max(abs(nc_l[3 * k + j] - node_map[nt_l[k]][j]) for j in range(3)) <= 1e-9
                for k in range(min(len(nt_l), 32))
            ),
        )

        bary = [float(v) for v in _as_list(m.mesh.getBarycenters(et, -1, False, True))]
        first_pts = [node_map[n] for n in enodes[:n_prim]]
        exp_b0 = tuple(sum(p[j] for p in first_pts) / n_prim for j in range(3))
        _check(
            f"bary{et}",
            len(bary) == 3 * len(etags)
            and _all_finite(bary)
            and _bbox_inside(_coords_bbox(bary), geom_bb, bb_tol)
            and max(abs(bary[j] - exp_b0[j]) for j in range(3)) <= 1e-5 * diag,
        )

        en = [int(t) for t in _as_list(m.mesh.getElementEdgeNodes(et))]
        _check(
            f"enodes{et}",
            (len(en) == 0 if edim == 0 else (len(en) > 0 and len(en) % (2 * len(etags)) == 0))
            and all(n in node_map for n in en),
        )
        fn3 = [int(t) for t in _as_list(m.mesh.getElementFaceNodes(et, 3))]
        _check(f"fnodes3_{et}", len(fn3) % (3 * len(etags)) == 0 and all(n in node_map for n in fn3))
        fn4 = [int(t) for t in _as_list(m.mesh.getElementFaceNodes(et, 4))]
        _check(f"fnodes4_{et}", len(fn4) % (4 * len(etags)) == 0 and all(n in node_map for n in fn4))

        for rule in ["Gauss2", "Gauss4", "CompositeGauss3"]:
            ip = call(f"ip{et}{rule}", m.mesh.getIntegrationPoints, et, rule)
            if ip is not None:
                n_ip = len(_as_list(ip[1]))
                try:
                    jac_r, det_r, pts_r = m.mesh.getJacobians(et, ip[0])
                    jac_l = [float(v) for v in _as_list(jac_r)]
                    det_l = [float(v) for v in _as_list(det_r)]
                    pts_l = [float(v) for v in _as_list(pts_r)]
                    _check(
                        f"jac{et}{rule}",
                        len(jac_l) == 9 * n_ip * len(etags)
                        and len(det_l) == n_ip * len(etags)
                        and len(pts_l) == 3 * n_ip * len(etags)
                        and _all_finite(jac_l)
                        and _all_finite(det_l)
                        and _all_finite(pts_l)
                        and (edim == 0 or all(abs(d_val) > 0.0 for d_val in det_l)),
                    )
                except Exception as exc:
                    print(f"jac{et}{rule}: ERROR {str(exc)[:200]}", flush=True)
                for fs in [
                    "Lagrange", "GradLagrange", "H1Legendre3", "GradH1Legendre3",
                    "HcurlLegendre1", "CurlHcurlLegendre1", "HcurlLegendre3", "CurlHcurlLegendre3",
                    "H1Legendre1", "IsoParametric", "Lagrange2",
                ]:
                    call(f"basis{et}{rule}{fs}", m.mesh.getBasisFunctions, et, ip[0], fs)

        nbkeys = call(f"nbkeys{et}", m.mesh.getNumberOfKeys, et, "H1Legendre3")
        nbori = call(f"nbori{et}", m.mesh.getNumberOfOrientations, et, "H1Legendre3")
        try:
            ori = _as_list(m.mesh.getBasisFunctionsOrientation(et, "H1Legendre3"))
            _check(f"orient{et}", len(ori) == len(etags) or (nbori == 0 and len(ori) == 0))
        except Exception as exc:
            print(f"orient{et}: ERROR {str(exc)[:200]}", flush=True)

        try:
            tk, ek, ck = m.mesh.getKeys(et, "H1Legendre3")
            tk_l, ek_l, ck_l = _as_list(tk), _as_list(ek), _as_list(ck)
            _check(
                f"keys{et}",
                len(tk_l) == len(ek_l)
                and len(ck_l) in (0, 3 * len(tk_l))
                and (nbkeys is None or nbkeys == 0 or len(tk_l) == int(nbkeys) * len(etags)),
            )
        except Exception as exc:
            print(f"keys{et}: ERROR {str(exc)[:200]}", flush=True)

        try:
            hc_tk, hc_ek, _ = m.mesh.getKeys(et, "HcurlLegendre1")
            info_keys = m.mesh.getKeysInformation(hc_tk, hc_ek, et, "HcurlLegendre1")
            _check(f"keysinfo{et}", len(_as_list(info_keys)) == len(_as_list(hc_tk)))
        except Exception as exc:
            print(f"keysinfo{et}: ERROR {str(exc)[:200]}", flush=True)

        for q in [
            "minSICN", "minSIGE", "gamma", "innerRadius", "outerRadius",
            "minDetJac", "maxDetJac", "volume", "minEdge", "maxEdge", "angleShape",
        ]:
            try:
                quals = [float(v) for v in _as_list(m.mesh.getElementQualities(etags_r, q))]
                q_ok = len(quals) == len(etags) and _all_finite(quals)
                if q == "minSICN" and edim >= 2:
                    q_ok = q_ok and min(quals) > 0.0
                elif q == "volume" and edim == 3:
                    q_ok = q_ok and sum(quals) > 0.0
                elif q in ("minEdge", "maxEdge") and edim >= 1:
                    q_ok = q_ok and min(quals) > 0.0
                _check(f"qual{et}{q}", q_ok)
            except Exception as exc:
                print(f"qual{et}{q}: ERROR {str(exc)[:200]}", flush=True)

        if hasattr(m.mesh, "getLocalMultipliersForHcurl0"):
            try:
                lm = m.mesh.getLocalMultipliersForHcurl0(et)
                lm_ok = isinstance(lm, tuple) or _all_finite(_as_list(lm))
                _check(f"ldeq{et}", lm_ok)
            except Exception as exc:
                print(f"ldeq{et}: ERROR {str(exc)[:200]}", flush=True)

    # 3. Edges, faces, point lookup, single-node/element access
    m.mesh.createEdges()
    _check("createEdges", True)
    m.mesh.createFaces()
    _check("createFaces", True)

    ae_tags, ae_nodes = m.mesh.getAllEdges()
    ae_t, ae_n = [int(t) for t in _as_list(ae_tags)], [int(t) for t in _as_list(ae_nodes)]
    _check("allEdges", len(ae_t) > 0 and len(ae_n) == 2 * len(ae_t) and all(n in node_map for n in ae_n))

    af_tags, af_nodes = m.mesh.getAllFaces(3)
    af_t, af_n = [int(t) for t in _as_list(af_tags)], [int(t) for t in _as_list(af_nodes)]
    _check(
        "allFaces3",
        (len(af_t) > 0 if dim >= 2 else True) and len(af_n) == 3 * len(af_t) and all(n in node_map for n in af_n),
    )

    if types:
        top_types = [t for t in types if int(m.mesh.getElementProperties(t)[1]) == dim]
        et = top_types[0] if top_types else types[-1]
        en_top = _as_list(m.mesh.getElementEdgeNodes(et))
        edge_tags, edge_oris = m.mesh.getEdges(en_top)
        et_l, eo_l = _as_list(edge_tags), [int(v) for v in _as_list(edge_oris)]
        _check("edges", len(et_l) == len(en_top) // 2 and len(eo_l) == len(et_l) and all(o in (-1, 1) for o in eo_l))

        et_ids = [int(t) for t in _as_list(m.mesh.getElementsByType(et)[0])]
        e0 = et_ids[0]
        bary0 = [float(v) for v in _as_list(m.mesh.getBarycenters(et, -1, False, True))[:3]]
        bx, by, bz = bary0[0], bary0[1], bary0[2]

        found_tag, found_et, found_ns, fu, fv, fw = m.mesh.getElementByCoordinates(bx, by, bz, dim)
        found_ns_l = [int(t) for t in _as_list(found_ns)]
        _check(
            "ebycoord",
            int(found_tag) in all_elem_set
            and int(found_et) == et
            and len(found_ns_l) > 0
            and all(n in node_map for n in found_ns_l)
            and _all_finite((fu, fv, fw)),
        )
        found_list = [int(t) for t in _as_list(m.mesh.getElementsByCoordinates(bx, by, bz, dim))]
        _check("esbycoord", e0 in found_list and all(t in all_elem_set for t in found_list))

        ge_et, ge_ns, ge_edim, ge_etag = m.mesh.getElement(e0)
        ge_ns_l = [int(t) for t in _as_list(ge_ns)]
        _check(
            "getElement",
            int(ge_et) == et
            and int(ge_edim) == dim
            and ge_ns_l == elem_nodes_by_tag[e0]
            and all(n in node_map for n in ge_ns_l),
        )

        n0 = all_ntags[0]
        gn_coord, _gn_param, _gn_dim, _gn_tag = m.mesh.getNode(n0)
        gn_c = [float(v) for v in _as_list(gn_coord)]
        _check("getNode", len(gn_c) == 3 and max(abs(gn_c[j] - node_map[n0][j]) for j in range(3)) <= 1e-9)

        lu, lv, lw = m.mesh.getLocalCoordinatesInElement(e0, bx, by, bz)
        _check("localcoords", _all_finite((lu, lv, lw)))

        call("elemtype", m.mesh.getElementType, "Triangle", 1)
        call("elemtype2", m.mesh.getElementType, "Tetrahedron", 2, True)
        call("evaluateField", m.mesh.getIntegrationPoints, et, "Gauss1")

    # 4. Duplicate checks, renumbering, and mesh sizes
    dup_n = _as_list(m.mesh.getDuplicateNodes())
    _check("dupnodes", all(int(t) in node_map for t in dup_n))
    m.mesh.removeDuplicateNodes()
    n_after_dup = len(_as_list(m.mesh.getNodes()[0]))
    _check("removeDup", 0 < n_after_dup <= len(all_ntags))
    m.mesh.removeDuplicateElements()
    e_after_dup = _total_elems(m.mesh.getElements())
    _check("removeDupEl", 0 < e_after_dup <= len(all_elem_tags))

    cur_ntags = [int(t) for t in _as_list(m.mesh.getNodes()[0])]
    cur_nset = set(cur_ntags)
    for meth in ["RCMK", "Hilbert", "Metis"]:
        old_t, new_t = m.mesh.computeRenumbering(meth)
        old_l, new_l = [int(t) for t in _as_list(old_t)], [int(t) for t in _as_list(new_t)]
        _check(
            f"renum{meth}",
            len(old_l) == len(new_l) == len(cur_nset)
            and set(old_l) == cur_nset
            and len(set(new_l)) == len(cur_nset),
        )

    m.mesh.renumberNodes()
    ren_nt = [int(t) for t in _as_list(m.mesh.getNodes()[0])]
    _check("renumberNodes", len(ren_nt) == len(cur_nset) and set(ren_nt) == set(range(1, len(ren_nt) + 1)))

    m.mesh.renumberElements()
    ren_et = [int(t) for arr in m.mesh.getElements()[1] for t in _as_list(arr)]
    _check("renumberElements", len(ren_et) == e_after_dup and set(ren_et) == set(range(1, len(ren_et) + 1)))

    pts0 = m.getEntities(0)[:5]
    sz = [float(v) for v in _as_list(m.mesh.getSizes(pts0))]
    _check("sizes", len(sz) == len(pts0) and all(math.isfinite(v) and v >= 0.0 for v in sz))

    # 5. Optimizers (preserve non-empty valid nodes & geometry bounding box)
    for meth in [
        "", "Netgen", "HighOrder", "HighOrderElastic", "HighOrderFastCurving",
        "Laplace2D", "Relocate2D", "Relocate3D", "DiskQuadrangulation", "QuadQuasiStructured",
    ]:
        if dim == 3 and meth in ("DiskQuadrangulation", "QuadQuasiStructured"):
            continue
        gmsh.clear()
        gmsh.open(fname)
        m.mesh.generate(dim)
        if meth.startswith("HighOrder"):
            m.mesh.setOrder(2)
        try:
            m.mesh.optimize(meth, False, 2)
            opt_nt_r, opt_nc_r, _ = m.mesh.getNodes()
            opt_nt = _as_list(opt_nt_r)
            opt_nc = [float(v) for v in _as_list(opt_nc_r)]
            opt_ok = (
                len(opt_nt) > 0
                and len(opt_nc) == 3 * len(opt_nt)
                and _all_finite(opt_nc)
                and _bbox_close(_coords_bbox(opt_nc), geom_bb, bb_tol)
            )
            _check(f"optimize{meth or 'default'}", opt_ok)
        except Exception as exc:
            print(f"optimize{meth or 'default'}: ERROR {str(exc)[:200]}", flush=True)

    # 6. Refinement, high-order elevation/reduction, split/recombine
    gmsh.clear()
    gmsh.open(fname)
    m.mesh.generate(dim)
    e_before_ref = _total_elems(m.mesh.getElements())
    m.mesh.refine()
    e_after_ref = _total_elems(m.mesh.getElements())
    ref_nc = [float(v) for v in _as_list(m.mesh.getNodes()[1])]
    _check("refine", e_after_ref > e_before_ref and _bbox_close(_coords_bbox(ref_nc), geom_bb, bb_tol))

    n_before_o3 = len(_as_list(m.mesh.getNodes()[0]))
    m.mesh.setOrder(3)
    n_after_o3 = len(_as_list(m.mesh.getNodes()[0]))
    o3_nc = [float(v) for v in _as_list(m.mesh.getNodes()[1])]
    _check("setOrder3", n_after_o3 > n_before_o3 and _bbox_close(_coords_bbox(o3_nc), geom_bb, bb_tol))

    m.mesh.setOrder(1)
    n_after_o1 = len(_as_list(m.mesh.getNodes()[0]))
    _check("setOrder1", 0 < n_after_o1 < n_after_o3)

    if dim == 2:
        m.mesh.splitQuadrangles()
        _check("splitQuads", _total_elems(m.mesh.getElements()) > 0)
        m.mesh.recombine()
        rec_nc = [float(v) for v in _as_list(m.mesh.getNodes()[1])]
        _check("recombine", _total_elems(m.mesh.getElements()) > 0 and _bbox_close(_coords_bbox(rec_nc), geom_bb, bb_tol))

    # 7. Partitioning, unpartitioning, reversal, affine transform, clear
    gmsh.clear()
    gmsh.open(fname)
    m.mesh.generate(dim)
    m.mesh.partition(3)
    call("nbPart", m.getNumberOfPartitions)
    _check("partEnts", len(m.getEntities()) > len(ents))
    if m.getEntities(dim):
        try:
            g_tags, g_parts = m.mesh.getGhostElements(dim, m.getEntities(dim)[0][1])
            _check("ghosts", len(_as_list(g_tags)) == len(_as_list(g_parts)))
        except Exception as exc:
            print(f"ghosts: ERROR {str(exc)[:200]}", flush=True)
    m.mesh.unpartition()
    call("nbPartAfterUnpart", m.getNumberOfPartitions)

    e_before_rev = _total_elems(m.mesh.getElements())
    m.mesh.reverse()
    _check("reverse", _total_elems(m.mesh.getElements()) == e_before_rev)

    bb_before_aff = _coords_bbox([float(v) for v in _as_list(m.mesh.getNodes()[1])])
    m.mesh.affineTransform([1, 0, 0, 1, 0, 1, 0, 2, 0, 0, 1, 3])
    bb_after_aff = _coords_bbox([float(v) for v in _as_list(m.mesh.getNodes()[1])])
    exp_aff = (
        bb_before_aff[0] + 1.0, bb_before_aff[1] + 2.0, bb_before_aff[2] + 3.0,
        bb_before_aff[3] + 1.0, bb_before_aff[4] + 2.0, bb_before_aff[5] + 3.0,
    )
    _check("affine", _bbox_close(bb_after_aff, exp_aff, rigid_tol))

    call("clear", m.mesh.clear)
    call("afterClear", m.mesh.getNodes)

# 8. Fixed, explicitly-constructed discrete mesh: exact digests for all mesh query APIs
print("===== FIXED_DISCRETE_MESH", flush=True)
gmsh.clear()
m.add("fixed_discrete")
m.addDiscreteEntity(2, 100)
m.mesh.addNodes(
    2, 100,
    [10, 20, 30, 40],
    [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 1.0, 1.0, 0.0, 0.0, 1.0, 0.0],
)
m.mesh.addElements(2, 100, [2], [[101, 102]], [[10, 20, 30, 10, 30, 40]])
m.addDiscreteEntity(3, 200)
m.mesh.addNodes(
    3, 200,
    [50, 60, 70, 80],
    [2.0, 0.0, 0.0, 3.0, 0.0, 0.0, 2.0, 1.0, 0.0, 2.0, 0.0, 1.0],
)
m.mesh.addElements(3, 200, [4], [[201]], [[50, 60, 70, 80]])

call("fixed_nodesAll", m.mesh.getNodes)
call("fixed_elemsAll", m.mesh.getElements)
call("fixed_maxNode", m.mesh.getMaxNodeTag)
call("fixed_maxElem", m.mesh.getMaxElementTag)
call("fixed_elementTypes", m.mesh.getElementTypes)
call("fixed_ebytype2", m.mesh.getElementsByType, 2)
call("fixed_ebytype4", m.mesh.getElementsByType, 4)
call("fixed_nbytype2", m.mesh.getNodesByElementType, 2)
call("fixed_nbytype4", m.mesh.getNodesByElementType, 4)
call("fixed_bary2", m.mesh.getBarycenters, 2, -1, False, True)
call("fixed_bary4", m.mesh.getBarycenters, 4, -1, False, True)
ip2 = m.mesh.getIntegrationPoints(2, "Gauss2")
ip4 = m.mesh.getIntegrationPoints(4, "Gauss2")
call("fixed_jac2", m.mesh.getJacobians, 2, ip2[0])
call("fixed_jac4", m.mesh.getJacobians, 4, ip4[0])
call("fixed_qual2_minSICN", m.mesh.getElementQualities, [101, 102], "minSICN")
call("fixed_qual4_volume", m.mesh.getElementQualities, [201], "volume")
call("fixed_getNode20", m.mesh.getNode, 20)
call("fixed_getNode80", m.mesh.getNode, 80)
call("fixed_getElement101", m.mesh.getElement, 101)
call("fixed_getElement201", m.mesh.getElement, 201)
call("fixed_ebycoord2", m.mesh.getElementByCoordinates, 0.75, 0.25, 0.0, 2)
call("fixed_ebycoord3", m.mesh.getElementByCoordinates, 2.2, 0.2, 0.2, 3)
call("fixed_localcoords101", m.mesh.getLocalCoordinatesInElement, 101, 0.75, 0.25, 0.0)
call("fixed_localcoords201", m.mesh.getLocalCoordinatesInElement, 201, 2.2, 0.2, 0.2)
call("fixed_renumberNodes", m.mesh.renumberNodes)
call("fixed_renumberElements", m.mesh.renumberElements)
call("fixed_nodesAfter", m.mesh.getNodes)
call("fixed_elemsAfter", m.mesh.getElements)
call("fixed_maxNodeAfter", m.mesh.getMaxNodeTag)
call("fixed_maxElemAfter", m.mesh.getMaxElementTag)

gmsh.finalize()
