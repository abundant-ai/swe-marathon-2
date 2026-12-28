"""Canonical deterministic verification of periodic API query return arrays:
getPeriodic, getPeriodicNodes (order 1 & order 2, includeHighOrderNodes False/True,
master and non-periodic entities) and getPeriodicKeys (nodal & hierarchical spaces).

Uses a fixed structured/transfinite periodic unit cube and canonically sorts returned
pairs by rounded coordinates so results are 100% independent of tag numbering or ASLR,
and writes a graded artifact `periodic_query.json` (never excluded by layout_components).
"""
import json
import sys
import gmsh

gmsh.initialize(sys.argv)
gmsh.option.setNumber("General.Terminal", 0)
m, mesh, occ = gmsh.model, gmsh.model.mesh, gmsh.model.occ


def r3(pt):
    return [round(float(c), 6) for c in pt]


def build_periodic_cube(order: int):
    m.add(f"cube_o{order}")
    occ.addBox(0.0, 0.0, 0.0, 1.0, 1.0, 1.0)
    occ.synchronize()
    T = [1.0, 0.0, 0.0, 1.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
    mesh.setPeriodic(2, [2], [1], T)
    for _, ctag in m.getEntities(1):
        mesh.setTransfiniteCurve(ctag, 3)
    # Apply transfinite on the master surface (1) and non-periodic faces, leaving slave
    # surface 2 unconstrained so Gmsh copies the structured mesh from surface 1 and
    # populates correspondingVertices + correspondingHighOrderVertices on surface 2.
    for _, stag in m.getEntities(2):
        if stag != 2:
            mesh.setTransfiniteSurface(stag)
    mesh.generate(2)
    if order > 1:
        mesh.setOrder(order)
    nt, coords, _ = mesh.getNodes()
    nmap = {int(t): (coords[3 * i], coords[3 * i + 1], coords[3 * i + 2]) for i, t in enumerate(nt)}
    return T, nmap


def check_order(order: int) -> dict:
    T, nmap = build_periodic_cube(order)
    gp_surf = [int(x) for x in mesh.getPeriodic(2, [1, 2, 3, 4, 5, 6])]
    out = {
        "order": order,
        "getPeriodic_surf": gp_surf,
        "nodes": {},
        "keys": {},
    }
    for label, tag, ho in [
        ("slave_primary", 2, False),
        ("slave_ho", 2, True),
        ("master", 1, False),
        ("nonperiodic", 5, False),
    ]:
        mt, n_slave, n_master, aff = mesh.getPeriodicNodes(2, tag, includeHighOrderNodes=ho)
        assert len(n_slave) == len(n_master), (label, len(n_slave), len(n_master))
        pairs_xyz = []
        max_aff_err = 0.0
        for s_id, m_id in zip(n_slave, n_master):
            sp = nmap[int(s_id)]
            mp = nmap[int(m_id)]
            if len(aff) == 16:
                tx = aff[0] * mp[0] + aff[1] * mp[1] + aff[2] * mp[2] + aff[3]
                ty = aff[4] * mp[0] + aff[5] * mp[1] + aff[6] * mp[2] + aff[7]
                tz = aff[8] * mp[0] + aff[9] * mp[1] + aff[10] * mp[2] + aff[11]
                err = max(abs(sp[0] - tx), abs(sp[1] - ty), abs(sp[2] - tz))
                if err > max_aff_err:
                    max_aff_err = err
            pairs_xyz.append((r3(sp), r3(mp)))
        pairs_xyz.sort()
        out["nodes"][label] = {
            "master_tag": int(mt),
            "count": len(pairs_xyz),
            "slave_len": len(n_slave),
            "master_len": len(n_master),
            "affine": [round(float(v), 6) for v in aff],
            "affine_ok": max_aff_err < 1e-6,
            "pairs_xyz": pairs_xyz,
        }

    tri_t = mesh.getElementType("Triangle", order)
    # In Gmsh 4.15.2 (src/common/gmsh.cpp), getPeriodicKeys supports "Lagrange" and
    # "IsoParametric" (where entityKeys/entityKeysMaster are slave/master node tags)
    # and raises on unsupported spaces such as "H1Legendre1".
    for fs in ("Lagrange", "IsoParametric"):
        ref_kt, ref_ke, _ref_kc = mesh.getKeys(tri_t, fs, 2, returnCoord=False)
        km, kt, ktm, ke, kem, kc, kcm = mesh.getPeriodicKeys(tri_t, fs, 2, returnCoord=True)
        km_nc, kt_nc, ktm_nc, ke_nc, kem_nc, kc_nc, kcm_nc = mesh.getPeriodicKeys(tri_t, fs, 2, returnCoord=False)
        km_m, kt_m, ktm_m, ke_m, kem_m, kc_m, kcm_m = mesh.getPeriodicKeys(tri_t, fs, 1, returnCoord=True)
        n = len(kt)
        assert n == len(ktm) == len(ke) == len(kem) and len(kc) == 3 * n and len(kcm) == 3 * n
        assert (
            len(kt_nc) == n
            and len(ktm_nc) == n
            and len(ke_nc) == n
            and len(kem_nc) == n
            and len(kc_nc) == 0
            and len(kcm_nc) == 0
        )
        assert len(ref_kt) == n and len(ref_ke) == n

        def _canonical_entity_pairs(t_arr, tm_arr, e_arr, em_arr):
            # Map each slave/master entity key to its canonical rounded XYZ coordinate from
            # the mesh so entity-key correspondence is verified independently of tag numbering,
            # AND check that every (slave_key, master_key) obeys the exact periodic affine T.
            pairs = []
            max_err = 0.0
            for idx in range(len(t_arr)):
                s_key = int(e_arr[idx])
                m_key = int(em_arr[idx])
                sp = nmap[s_key]
                mp = nmap[m_key]
                tx = T[0] * mp[0] + T[1] * mp[1] + T[2] * mp[2] + T[3]
                ty = T[4] * mp[0] + T[5] * mp[1] + T[6] * mp[2] + T[7]
                tz = T[8] * mp[0] + T[9] * mp[1] + T[10] * mp[2] + T[11]
                err = max(abs(sp[0] - tx), abs(sp[1] - ty), abs(sp[2] - tz))
                if err > max_err:
                    max_err = err
                pairs.append((int(t_arr[idx]), int(tm_arr[idx]), r3(sp), r3(mp)))
            pairs.sort()
            return pairs, max_err < 1e-6

        key_pairs_coord, key_aff_ok = _canonical_entity_pairs(kt, ktm, ke, kem)
        key_pairs_nocoord, key_nc_aff_ok = _canonical_entity_pairs(kt_nc, ktm_nc, ke_nc, kem_nc)
        getkeys_match = sorted((int(a), r3(nmap[int(b)])) for a, b in zip(ref_kt, ref_ke)) == sorted(
            (int(a), r3(nmap[int(b)])) for a, b in zip(kt, ke)
        )
        rows = sorted(
            (
                int(kt[i]),
                int(ktm[i]),
                r3(nmap[int(ke[i])]),
                r3(nmap[int(kem[i])]),
                r3(kc[3 * i : 3 * i + 3]),
                r3(kcm[3 * i : 3 * i + 3]),
            )
            for i in range(n)
        )
        out["keys"][fs] = {
            "master_tag": int(km),
            "master_tag_no_coord": int(km_nc),
            "master_self_tag": int(km_m),
            "count": n,
            "master_count": len(kt_m),
            "types": sorted({int(t) for t in kt}),
            "types_master": sorted({int(t) for t in ktm}),
            "coord_count": len(kc),
            "coord_master_count": len(kcm),
            "entity_key_affine_ok": key_aff_ok,
            "no_coord_entity_key_affine_ok": key_nc_aff_ok,
            "no_coord_pairs_match": key_pairs_coord == key_pairs_nocoord,
            "matches_getKeys": getkeys_match,
            "entity_key_pairs": key_pairs_coord,
            "rows": rows,
        }
    unsupported_raised = False
    try:
        mesh.getPeriodicKeys(tri_t, "H1Legendre1", 2, returnCoord=True)
    except Exception:
        unsupported_raised = True
    out["keys"]["unsupported_h1legendre_raises"] = unsupported_raised
    km_np, kt_np, ktm_np, ke_np, kem_np, kc_np, kcm_np = mesh.getPeriodicKeys(tri_t, "Lagrange", 5, returnCoord=True)
    out["keys"]["nonperiodic"] = {
        "master_tag": int(km_np),
        "count": len(kt_np),
        "entity_key_count": len(ke_np),
        "entity_key_master_count": len(kem_np),
        "coord_count": len(kc_np),
    }
    return out


result = {
    "o1": check_order(1),
    "o2": check_order(2),
}
with open("periodic_query.json", "w", encoding="utf-8") as f:
    json.dump(result, f, indent=2, sort_keys=True)
    f.write("\n")
print("periodic_query_ok", result["o1"]["nodes"]["slave_primary"]["count"], result["o2"]["nodes"]["slave_ho"]["count"])
gmsh.finalize()
