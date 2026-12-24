"""QA-01: independent clean-room mesher/partitioner equivalence fallback vs strict serialization."""
from __future__ import annotations

import struct
from pathlib import Path

import grade
import mesh_equiv

EMPTY = {"cases": set(), "components": {}, "layout_components": {}}


def _build_msh41(
    nodes: dict[int, tuple[float, float, float]],
    elem_blocks: list[tuple[int, int, int, list[tuple[int, list[int]]]]],
    *,
    entities: str = "",
    physical_names: list[tuple[int, int, str]] | None = None,
    partitioned_entities: str = "",
    periodic: str = "",
) -> str:
    parts = ["$MeshFormat\n4.1 0 8\n$EndMeshFormat"]
    if physical_names:
        lines = ["$PhysicalNames", str(len(physical_names))]
        for d, t, nm in physical_names:
            lines.append(f'{d} {t} "{nm}"')
        lines.append("$EndPhysicalNames")
        parts.append("\n".join(lines))
    if entities:
        parts.append(f"$Entities\n{entities.strip()}\n$EndEntities")
    if partitioned_entities:
        parts.append(f"$PartitionedEntities\n{partitioned_entities.strip()}\n$EndPartitionedEntities")
    nids = sorted(nodes)
    nlines = [
        "$Nodes",
        f"1 {len(nids)} {nids[0]} {nids[-1]}",
        f"3 1 0 {len(nids)}",
        *(str(k) for k in nids),
        *(f"{nodes[k][0]} {nodes[k][1]} {nodes[k][2]}" for k in nids),
        "$EndNodes",
    ]
    parts.append("\n".join(nlines))
    all_etags = [et for _, _, _, rows in elem_blocks for et, _ in rows]
    elines = ["$Elements", f"{len(elem_blocks)} {len(all_etags)} {min(all_etags)} {max(all_etags)}"]
    for edim, etag_ent, etype, rows in elem_blocks:
        elines.append(f"{edim} {etag_ent} {etype} {len(rows)}")
        for et, ns in rows:
            elines.append(" ".join([str(et), *(str(n) for n in ns)]))
    elines.append("$EndElements")
    parts.append("\n".join(elines))
    if periodic:
        parts.append(f"$Periodic\n{periodic.strip()}\n$EndPeriodic")
    return "\n".join(parts) + "\n"


def _cube_5tet_msh(
    *,
    tag_offset: int = 0,
    include_surface: bool = True,
    with_phys: bool = True,
    invert_first: bool = False,
    delete_center: bool = False,
) -> str:
    """Unit cube [0,1]^3 meshed with 5 positive-orientation tetrahedra (corners 1..8)."""
    pts = {
        1 + tag_offset: (0.0, 0.0, 0.0),
        2 + tag_offset: (1.0, 0.0, 0.0),
        3 + tag_offset: (1.0, 1.0, 0.0),
        4 + tag_offset: (0.0, 1.0, 0.0),
        5 + tag_offset: (0.0, 0.0, 1.0),
        6 + tag_offset: (1.0, 0.0, 1.0),
        7 + tag_offset: (1.0, 1.0, 1.0),
        8 + tag_offset: (0.0, 1.0, 1.0),
    }
    o = tag_offset
    # Standard 5-tet triangulation of the unit cube, all positively oriented (det > 0)
    tets = [
        [1 + o, 2 + o, 3 + o, 6 + o],
        [1 + o, 3 + o, 4 + o, 8 + o],
        [1 + o, 5 + o, 6 + o, 8 + o],
        [3 + o, 6 + o, 7 + o, 8 + o],
        [1 + o, 6 + o, 3 + o, 8 + o],
    ]
    if invert_first:
        tets[0] = [tets[0][0], tets[0][2], tets[0][1], tets[0][3]]
    if delete_center:
        tets = tets[:-1]  # removes interior center tet -> exposes 4 internal cavity faces
    # Matching 12 boundary triangles on the 6 faces of [0,1]^3
    tris = [
        [1 + o, 2 + o, 3 + o], [1 + o, 3 + o, 4 + o],  # z=0
        [5 + o, 6 + o, 8 + o], [6 + o, 7 + o, 8 + o],  # z=1
        [1 + o, 2 + o, 6 + o], [1 + o, 6 + o, 5 + o],  # y=0
        [3 + o, 4 + o, 8 + o], [3 + o, 8 + o, 7 + o],  # y=1
        [1 + o, 4 + o, 8 + o], [1 + o, 8 + o, 5 + o],  # x=0
        [2 + o, 3 + o, 6 + o], [3 + o, 7 + o, 6 + o],  # x=1
    ]
    blocks = []
    et = 1 + tag_offset
    if include_surface:
        s_rows = []
        for tr in tris:
            s_rows.append((et, tr))
            et += 1
        blocks.append((2, 1, 2, s_rows))
    v_rows = []
    for tt in tets:
        v_rows.append((et, tt))
        et += 1
    blocks.append((3, 1, 4, v_rows))
    phys = [(2, 10, "boundary"), (3, 20, "solid")] if with_phys else None
    ent = (
        "0 0 1 1\n"
        f"1 0 0 0 1 1 1 {1 if with_phys else 0}{' 10' if with_phys else ''} 0\n"
        f"1 0 0 0 1 1 1 {1 if with_phys else 0}{' 20' if with_phys else ''} 1 1\n"
    )
    return _build_msh41(pts, blocks, entities=ent, physical_names=phys)


def _cube_6tet_msh(*, tag_offset: int = 100, with_phys: bool = True) -> str:
    """Independently remeshed unit cube [0,1]^3 with 6 tetrahedra (different connectivity & tags)."""
    o = tag_offset
    pts = {
        1 + o: (0.0, 0.0, 0.0),
        2 + o: (1.0, 0.0, 0.0),
        3 + o: (1.0, 1.0, 0.0),
        4 + o: (0.0, 1.0, 0.0),
        5 + o: (0.0, 0.0, 1.0),
        6 + o: (1.0, 0.0, 1.0),
        7 + o: (1.0, 1.0, 1.0),
        8 + o: (0.0, 1.0, 1.0),
    }
    # Kuhn 6-tet triangulation along main diagonal (1 -> 7), all positively oriented
    raw_tets = [
        [1, 2, 3, 7],
        [1, 3, 4, 7],
        [1, 4, 8, 7],
        [1, 8, 5, 7],
        [1, 5, 6, 7],
        [1, 6, 2, 7],
    ]
    tets = []
    for a, b, c, d in raw_tets:
        ns = [a + o, b + o, c + o, d + o]
        if mesh_equiv._tet_signed_vol(pts[ns[0]], pts[ns[1]], pts[ns[2]], pts[ns[3]]) < 0:
            ns[1], ns[2] = ns[2], ns[1]
        tets.append(ns)
    tris = [
        [1 + o, 2 + o, 3 + o], [1 + o, 3 + o, 4 + o],
        [5 + o, 6 + o, 7 + o], [5 + o, 7 + o, 8 + o],
        [1 + o, 2 + o, 6 + o], [1 + o, 6 + o, 7 + o],  # wait: y=0 faces on (1,2,6,5) -> diagonal (1,6)
    ]
    # Exact boundary faces of the 6-tet Kuhn triangulation:
    # z=0: (1,2,3),(1,3,4); z=1: (5,6,7),(5,7,8); y=0: (1,2,6),(1,6,5)
    # y=1: (3,4,7),(4,8,7); x=0: (1,4,8),(1,8,5); x=1: (2,3,7),(2,7,6)
    tris = [
        [1 + o, 2 + o, 3 + o], [1 + o, 3 + o, 4 + o],
        [5 + o, 6 + o, 7 + o], [5 + o, 7 + o, 8 + o],
        [1 + o, 2 + o, 6 + o], [1 + o, 6 + o, 5 + o],
        [3 + o, 4 + o, 7 + o], [4 + o, 8 + o, 7 + o],
        [1 + o, 4 + o, 8 + o], [1 + o, 8 + o, 5 + o],
        [2 + o, 3 + o, 7 + o], [2 + o, 7 + o, 6 + o],
    ]
    et = 500
    s_rows = []
    for tr in tris:
        s_rows.append((et, tr))
        et += 1
    v_rows = []
    for tt in tets:
        v_rows.append((et, tt))
        et += 1
    phys = [(2, 10, "boundary"), (3, 20, "solid")] if with_phys else None
    ent = (
        "0 0 1 1\n"
        f"1 0 0 0 1 1 1 {1 if with_phys else 0}{' 10' if with_phys else ''} 0\n"
        f"1 0 0 0 1 1 1 {1 if with_phys else 0}{' 20' if with_phys else ''} 1 1\n"
    )
    return _build_msh41(pts, [(2, 1, 2, s_rows), (3, 1, 4, v_rows)], entities=ent, physical_names=phys)


def _grid2d_partitioned_msh(
    nx: int,
    ny: int,
    assign_part,
    n_parts: int,
    *,
    quads: bool = False,
    tag_offset: int = 0,
    periodic: bool = False,
    break_periodic: bool = False,
) -> str:
    """2D [0,1]^2 grid (triangles or quads) with optional partitioning and periodic x=0 <-> x=1."""
    nodes: dict[int, tuple[float, float, float]] = {}
    nid_of: dict[tuple[int, int], int] = {}
    k = 1 + tag_offset
    for j in range(ny + 1):
        for i in range(nx + 1):
            nodes[k] = (i / nx, j / ny, 0.0)
            nid_of[(i, j)] = k
            k += 1
    by_part: dict[int, list[list[int]]] = {p: [] for p in range(1, n_parts + 1)} if n_parts > 0 else {0: []}
    for j in range(ny):
        for i in range(nx):
            n00, n10 = nid_of[(i, j)], nid_of[(i + 1, j)]
            n11, n01 = nid_of[(i + 1, j + 1)], nid_of[(i, j + 1)]
            if quads:
                p = assign_part(i, j, 0) if n_parts > 0 else 0
                by_part.setdefault(p, []).append([n00, n10, n11, n01])
            else:
                p0 = assign_part(i, j, 0) if n_parts > 0 else 0
                p1 = assign_part(i, j, 1) if n_parts > 0 else 0
                by_part.setdefault(p0, []).append([n00, n10, n11])
                by_part.setdefault(p1, []).append([n00, n11, n01])

    etype = 3 if quads else 2
    blocks = []
    et = 1 + tag_offset
    part_ent = ""
    if n_parts > 0:
        plines = [str(n_parts), "0", f"0 0 {n_parts} 0"]
        for pid in range(1, n_parts + 1):
            plines.append(f"{pid} 2 1 1 {pid} 0 0 0 1 1 0 1 5 0")
            rows = []
            for ns in by_part.get(pid, []):
                rows.append((et, ns))
                et += 1
            if rows:
                blocks.append((2, pid, etype, rows))
        part_ent = "\n".join(plines)
    else:
        rows = []
        for ns in by_part[0]:
            rows.append((et, ns))
            et += 1
        blocks.append((2, 1, etype, rows))

    ent = "0 0 1 0\n1 0 0 0 1 1 0 1 5 0\n"
    per_str = ""
    if periodic:
        # Slave x=1 matched to master x=0 by translation (+1, 0, 0)
        pairs = []
        for j in range(ny + 1):
            sn = nid_of[(nx, j)]
            mn = nid_of[(0, ny - j if break_periodic else j)]
            pairs.append(f"{sn} {mn}")
        per_str = (
            "1\n"
            "1 2 4\n"
            "16 1 0 0 1 0 1 0 0 0 0 1 0 0 0 0 1\n"
            f"{len(pairs)}\n"
            + "\n".join(pairs)
        )
    return _build_msh41(
        nodes, blocks, entities=ent, physical_names=[(2, 5, "plate")],
        partitioned_entities=part_ent, periodic=per_str,
    )


def _run_grade(tmp_path: Path, fam: str, cname: str, gold_msh: str | bytes, cand_msh: str | bytes,
               gold_log: str = "Info : Done meshing 3D\n", cand_log: str = "Info : Done meshing 3D\n",
               cmd: str = "$GMSH model.geo -3 -nopopup -o out.msh\n", fname: str = "out.msh") -> dict:
    out = tmp_path / "out"
    cid = f"{fam}__{cname}"
    for tag, msh, lg in (("goldA", gold_msh, gold_log), ("goldB", gold_msh, gold_log), ("cand", cand_msh, cand_log)):
        d = out / tag / cid
        (d / "files").mkdir(parents=True)
        (d / "rc").write_text("0\n")
        (d / "time").write_text("1.0\n")
        (d / "log").write_text(lg)
        if isinstance(msh, bytes):
            (d / "files" / fname).write_bytes(msh)
        else:
            (d / "files" / fname).write_text(msh)
    c = tmp_path / "cases" / fam / cname
    c.mkdir(parents=True)
    (c / "cmd").write_text(cmd)
    return grade.grade_case(c, out, EMPTY)


def test_oracle_exact_match_and_independent_3d_remesh_passes_on_algo(tmp_path):
    gold = _cube_5tet_msh(tag_offset=0)
    # (a) Exact oracle match -> 1.0
    r_oracle = _run_grade(tmp_path / "ora", "algo", "3d_a1_t5", gold, gold)
    assert r_oracle["status"] == "graded" and r_oracle["score"] == 1.0 and r_oracle["failed"] == []

    # (b) Independently remeshed 6-tet cube with different node/element tags & meshing Info log -> 1.0 on algo/f_mesh/suite
    cand_6tet = _cube_6tet_msh(tag_offset=100)
    r_algo = _run_grade(
        tmp_path / "indep", "algo", "3d_a4_t5", gold, cand_6tet,
        gold_log="Info : Meshing 3D...\nInfo : 8 nodes 17 elements\n",
        cand_log="Info : Clean-room 3D Delaunay...\nInfo : 8 nodes 18 elements\n",
    )
    assert r_algo["status"] == "graded" and r_algo["score"] == 1.0 and r_algo["failed"] == []

    r_fmesh = _run_grade(tmp_path / "fm", "f_mesh", "a3d_frontal_hole_netgen", gold, cand_6tet)
    assert r_fmesh["score"] == 1.0

    r_suite = _run_grade(tmp_path / "su", "suite", "tutorials__t5.geo", gold, cand_6tet, fname="t5.case.msh")
    assert r_suite["score"] == 1.0


def test_independent_balanced_contiguous_partitioning_passes_and_bad_partitions_fail(tmp_path):
    # 6x4 triangle grid partitioned into 2 contiguous halves: vertical split (gold) vs horizontal split (cand)
    gold_p = _grid2d_partitioned_msh(6, 4, lambda i, j, k: 1 if i < 3 else 2, n_parts=2)
    cand_horiz = _grid2d_partitioned_msh(6, 4, lambda i, j, k: 1 if j < 2 else 2, n_parts=2, tag_offset=50)
    cand_swapped = _grid2d_partitioned_msh(6, 4, lambda i, j, k: 2 if i < 3 else 1, n_parts=2, tag_offset=20)

    assert _run_grade(tmp_path / "p_horiz", "algo", "part2_def_t5", gold_p, cand_horiz)["score"] == 1.0
    assert _run_grade(tmp_path / "p_swap", "f_mesh", "part_command_and_reread", gold_p, cand_swapped)["score"] == 1.0

    # Unbalanced partition (1 col vs 5 cols -> balance ratio 5.0 > 2.0) -> REJECTED
    cand_unbal = _grid2d_partitioned_msh(6, 4, lambda i, j, k: 1 if i == 0 else 2, n_parts=2)
    assert _run_grade(tmp_path / "p_unbal", "algo", "part2_def_t5", gold_p, cand_unbal)["score"] == 0.0

    # Checkerboard / scattered disconnected partition -> REJECTED
    cand_checker = _grid2d_partitioned_msh(6, 4, lambda i, j, k: 1 if (i + j) % 2 == 0 else 2, n_parts=2)
    assert _run_grade(tmp_path / "p_check", "algo", "part2_def_t5", gold_p, cand_checker)["score"] == 0.0

    # Wrong partition count (3 instead of 2) -> REJECTED
    cand_3p = _grid2d_partitioned_msh(6, 4, lambda i, j, k: 1 if i < 2 else (2 if i < 4 else 3), n_parts=3)
    assert _run_grade(tmp_path / "p_3", "algo", "part2_def_t5", gold_p, cand_3p)["score"] == 0.0


def test_broken_meshes_are_rejected_by_equivalence_verifier(tmp_path):
    gold = _cube_5tet_msh(tag_offset=0)
    gp = tmp_path / "gold.msh"
    gp.write_text(gold)

    # 1. Deleted interior tet (undeclared cavity) -> REJECTED
    cav = tmp_path / "cavity.msh"
    cav.write_text(_cube_5tet_msh(tag_offset=10, delete_center=True))
    assert not mesh_equiv.mesh_equivalent("out.msh", gp, cav)

    # 2. Inverted tetrahedron -> REJECTED
    inv = tmp_path / "inverted.msh"
    inv.write_text(_cube_5tet_msh(tag_offset=10, invert_first=True))
    assert not mesh_equiv.mesh_equivalent("out.msh", gp, inv)

    # 3. Missing 2D boundary surfaces (wrong present dimensions) -> REJECTED
    nobnd = tmp_path / "nobnd.msh"
    nobnd.write_text(_cube_5tet_msh(tag_offset=10, include_surface=False))
    assert not mesh_equiv.mesh_equivalent("out.msh", gp, nobnd)

    # 4. Missing physical group -> REJECTED
    nophys = tmp_path / "nophys.msh"
    nophys.write_text(_cube_6tet_msh(tag_offset=10, with_phys=False))
    assert not mesh_equiv.mesh_equivalent("out.msh", gp, nophys)

    # 5. Wrong dimension (2D mesh when 3D expected) -> REJECTED
    m2d = tmp_path / "only2d.msh"
    m2d.write_text(_grid2d_partitioned_msh(4, 4, lambda i, j, k: 0, n_parts=0))
    assert not mesh_equiv.mesh_equivalent("out.msh", gp, m2d)

    # 6. Wrong element family (triangles instead of quads on recombined 2D mesh) -> REJECTED
    g_quad = tmp_path / "g_quad.msh"
    c_tri = tmp_path / "c_tri.msh"
    g_quad.write_text(_grid2d_partitioned_msh(4, 4, lambda i, j, k: 0, n_parts=0, quads=True))
    c_tri.write_text(_grid2d_partitioned_msh(4, 4, lambda i, j, k: 0, n_parts=0, quads=False))
    assert not mesh_equiv.mesh_equivalent("out.msh", g_quad, c_tri)

    # 7. Periodic constraints: valid independent periodic mesh passes; broken periodic pair fails
    g_per = tmp_path / "g_per.msh"
    c_per_ok = tmp_path / "c_per_ok.msh"
    c_per_bad = tmp_path / "c_per_bad.msh"
    g_per.write_text(_grid2d_partitioned_msh(4, 4, lambda i, j, k: 0, n_parts=0, periodic=True))
    c_per_ok.write_text(_grid2d_partitioned_msh(4, 4, lambda i, j, k: 0, n_parts=0, tag_offset=50, periodic=True))
    c_per_bad.write_text(_grid2d_partitioned_msh(4, 4, lambda i, j, k: 0, n_parts=0, tag_offset=50, periodic=True, break_periodic=True))
    assert mesh_equiv.mesh_equivalent("out.msh", g_per, c_per_ok)
    assert not mesh_equiv.mesh_equivalent("out.msh", g_per, c_per_bad)

    # 8. Wildly wrong density (2x2 vs 12x12 -> 8 vs 288 triangles) -> REJECTED
    g_fine = tmp_path / "g_fine.msh"
    c_coarse = tmp_path / "c_coarse.msh"
    g_fine.write_text(_grid2d_partitioned_msh(12, 12, lambda i, j, k: 0, n_parts=0))
    c_coarse.write_text(_grid2d_partitioned_msh(2, 2, lambda i, j, k: 0, n_parts=0))
    assert not mesh_equiv.mesh_equivalent("out.msh", g_fine, c_coarse)


def test_wrong_order_and_binary_vs_ascii_rejected(tmp_path):
    # Order-1 triangle vs Order-2 6-node triangle -> REJECTED
    m1 = _build_msh41(
        {1: (0.0, 0.0, 0.0), 2: (1.0, 0.0, 0.0), 3: (0.0, 1.0, 0.0)},
        [(2, 1, 2, [(1, [1, 2, 3])])],
    )
    m2 = _build_msh41(
        {
            1: (0.0, 0.0, 0.0), 2: (1.0, 0.0, 0.0), 3: (0.0, 1.0, 0.0),
            4: (0.5, 0.0, 0.0), 5: (0.5, 0.5, 0.0), 6: (0.0, 0.5, 0.0),
        },
        [(2, 1, 9, [(1, [1, 2, 3, 4, 5, 6])])],
    )
    p1, p2 = tmp_path / "o1.msh", tmp_path / "o2.msh"
    p1.write_text(m1)
    p2.write_text(m2)
    assert not mesh_equiv.mesh_equivalent("out.msh", p1, p2)

    # Binary MSH 2.2 vs ASCII MSH 2.2 -> REJECTED (format/binary flag must match)
    m2_ascii = (
        b"$MeshFormat\n2.2 0 8\n$EndMeshFormat\n"
        b"$Nodes\n3\n1 0 0 0\n2 1 0 0\n3 0 1 0\n$EndNodes\n"
        b"$Elements\n1\n1 2 2 1 1 1 2 3\n$EndElements\n"
    )
    m2_bin = (
        b"$MeshFormat\n2.2 1 8\n" + struct.pack("<i", 1) + b"\n$EndMeshFormat\n"
        b"$Nodes\n3\n"
        + struct.pack("<i3d", 1, 0.0, 0.0, 0.0)
        + struct.pack("<i3d", 2, 1.0, 0.0, 0.0)
        + struct.pack("<i3d", 3, 0.0, 1.0, 0.0)
        + b"\n$EndNodes\n$Elements\n1\n"
        + struct.pack("<3i", 2, 1, 2) + struct.pack("<6i", 1, 1, 1, 1, 2, 3)
        + b"\n$EndElements\n"
    )
    pa, pb = tmp_path / "a2.msh", tmp_path / "b2.msh"
    pa.write_bytes(m2_ascii)
    pb.write_bytes(m2_bin)
    assert not mesh_equiv.mesh_equivalent("out.msh", pa, pb)
    # Same binary format with renumbered tags passes
    m2_bin_ren = (
        b"$MeshFormat\n2.2 1 8\n" + struct.pack("<i", 1) + b"\n$EndMeshFormat\n"
        b"$Nodes\n3\n"
        + struct.pack("<i3d", 10, 0.0, 0.0, 0.0)
        + struct.pack("<i3d", 20, 1.0, 0.0, 0.0)
        + struct.pack("<i3d", 30, 0.0, 1.0, 0.0)
        + b"\n$EndNodes\n$Elements\n1\n"
        + struct.pack("<3i", 2, 1, 2) + struct.pack("<6i", 5, 1, 1, 10, 20, 30)
        + b"\n$EndElements\n"
    )
    pbr = tmp_path / "b2r.msh"
    pbr.write_bytes(m2_bin_ren)
    assert mesh_equiv.mesh_equivalent("out.msh", pb, pbr)


def test_fixed_input_serialization_and_structured_grids_remain_strict(tmp_path):
    """Fixed-input I/O conversions, transfinite structured grids, and renumbering stay strict."""
    gold = _cube_5tet_msh(tag_offset=0)
    renumbered = _cube_5tet_msh(tag_offset=50)

    # Fixed-input conversion (f_io, fmt read_*, fmt geo_*) -> MUST FAIL when node tags differ
    for sub, fam, cname, cmd in (
        ("f_io", "f_io", "msh41_roundtrip", "$GMSH in.msh -0 -nopopup -o out.msh\n"),
        ("fmt_read", "fmt", "read_med_t5_msh", "$GMSH in.med -0 -nopopup -o out.msh\n"),
        ("f_mesh_tf", "f_mesh", "tf_hex_volumes", "$GMSH case.geo -3 -nopopup -o out.msh\n"),
        ("f_mesh_ren", "f_mesh", "ren_commands", "$GMSH case.geo -3 -nopopup -o out.msh\n"),
        ("cli_0", "cli", "0_t5", "$GMSH t5.geo -0 -nopopup -o out.msh\n"),
    ):
        r = _run_grade(tmp_path / sub, fam, cname, gold, renumbered, cmd=cmd)
        assert r["score"] == 0.0, (fam, cname, r)

    # Generated mesh format conversion (fmt msh41_t5) with matching step1_rc/step2_rc passes equivalence
    r_fmt_gen = _run_grade(
        tmp_path / "fmt_gen", "fmt", "msh41_t5", gold, _cube_6tet_msh(tag_offset=20),
        gold_log="Info : Meshing 3D...\nstep1_rc=0\nInfo : Reading out.msh\nstep2_rc=0\n",
        cand_log="Info : Custom 3D mesher...\nstep1_rc=0\nInfo : Reading out.msh\nstep2_rc=0\n",
        cmd="$GMSH t5.geo -3 -nopopup -format msh41 -o out.msh ; echo step1_rc=0\n",
    )
    assert r_fmt_gen["score"] == 1.0

    # If candidate log has an unexpected Error or mismatched step1_rc -> log component still fails
    r_fmt_err = _run_grade(
        tmp_path / "fmt_err", "fmt", "msh41_t5", gold, _cube_6tet_msh(tag_offset=20),
        gold_log="Info : Meshing 3D...\nstep1_rc=0\nstep2_rc=0\n",
        cand_log="Error : failed check\nstep1_rc=0\nstep2_rc=0\n",
        cmd="$GMSH t5.geo -3 -nopopup -format msh41 -o out.msh\n",
    )
    assert "<log>" in r_fmt_err["failed"] and r_fmt_err["score"] < 1.0


def test_structured_transfinite_and_renumber_cases_stay_strict(tmp_path):
    """Safety item 1: t6/transfinite structured grids and Mesh.Renumber stay 100% strict."""
    for fam, cname, cmd, geo_text, glog_text in (
        ("algo", "2d_a1_t6", '$GMSH t6.geo -2 -string "Mesh.Algorithm=1;" -o out.msh\n', None, None),
        ("suite", "tutorials__t6.geo", "cd tutorials && $GMSH t6.geo -3 -o t6.case.msh\n", None, None),
        ("opt", "Mesh.Renumber_2_t1", '$GMSH t1.geo -2 -string "Mesh.Renumber=2;" -o out.msh\n', None, None),
        ("f_mesh", "qqs_geo_kernel_transfinite_mix", "$GMSH case.geo -2 -o out.msh\n", None, None),
        ("algo", "2d_custom", "$GMSH c.geo -2 -o out.msh\n", "Transfinite Surface {1};\n", None),
        (
            "suite", "benchmarks__grid.geo", "cd b && $GMSH grid.geo -2 -o grid.case.msh\n", None,
            "Info : Meshing surface 1 (transfinite)\nInfo : Done meshing 2D\n",
        ),
    ):
        cdir = tmp_path / f"{fam}_{cname}" / fam / cname
        cdir.mkdir(parents=True)
        (cdir / "cmd").write_text(cmd)
        if geo_text:
            (cdir / "c.geo").write_text(geo_text)
        glog = None
        if glog_text:
            glog = cdir / "_gold.log"
            glog.write_text(glog_text)
        assert not mesh_equiv.allows_mesh_equivalence(cdir, "out.msh", gold_log=glog), (fam, cname)


def test_invalid_2d_topology_overlapping_and_interior_hole_rejected(tmp_path):
    """Safety item 2: overlapping triangles and deleted interior triangles are rejected."""
    nodes = {1: (0.0, 0.0, 0.0), 2: (1.0, 0.0, 0.0), 3: (1.0, 1.0, 0.0), 4: (0.0, 1.0, 0.0)}
    good_sq = _build_msh41(nodes, [(2, 1, 2, [(1, [1, 2, 3]), (2, [1, 3, 4])])])
    overlap_sq = _build_msh41(nodes, [(2, 1, 2, [(1, [1, 2, 3]), (2, [1, 2, 4])])])
    pg, po = tmp_path / "good_sq.msh", tmp_path / "overlap_sq.msh"
    pg.write_text(good_sq)
    po.write_text(overlap_sq)
    assert not mesh_equiv.mesh_equivalent("out.msh", pg, po)

    # 8x8 grid (128 triangles) vs 127 triangles with 1 interior triangle removed -> extra hole loop
    g8 = _grid2d_partitioned_msh(8, 8, lambda i, j, k: 0, n_parts=0)
    lines = g8.splitlines()
    # Drop one interior triangle row and fix $Elements header counts (128 -> 127)
    ei = lines.index("$Elements")
    lines[ei + 1] = "1 127 1 128"
    lines[ei + 2] = "2 1 2 127"
    drop_idx = ei + 3 + 50  # interior triangle in middle of 8x8 grid
    del lines[drop_idx]
    hole_8 = "\n".join(lines) + "\n"
    p8g, p8h = tmp_path / "g8.msh", tmp_path / "h8.msh"
    p8g.write_text(g8)
    p8h.write_text(hole_8)
    assert not mesh_equiv.mesh_equivalent("out.msh", p8g, p8h)


def test_disconnected_partitions_strictly_rejected(tmp_path):
    """Safety item 3: {0,1,5} vs {2,3,4} produces {1:2, 2:1} components vs gold {1:1, 2:1} -> rejected."""
    gold_p = _grid2d_partitioned_msh(6, 4, lambda i, j, k: 1 if i < 3 else 2, n_parts=2)
    cand_split = _grid2d_partitioned_msh(6, 4, lambda i, j, k: 1 if i in (0, 1, 5) else 2, n_parts=2)
    pg, pc = tmp_path / "gp.msh", tmp_path / "cp.msh"
    pg.write_text(gold_p)
    pc.write_text(cand_split)
    assert not mesh_equiv.mesh_equivalent("out.msh", pg, pc)


def test_broken_periodic_constraints_and_binary_msh2_periodic_enforced(tmp_path):
    """Safety item 4: truncated periodic pairs, NaN affine, and missing binary MSH 2.2 $Periodic rejected."""
    g_per = _grid2d_partitioned_msh(4, 4, lambda i, j, k: 0, n_parts=0, periodic=True)
    pg = tmp_path / "gp.msh"
    pg.write_text(g_per)

    # 1. Reduce 5 periodic pairs to 1 -> rejected
    lines = g_per.splitlines()
    pi = lines.index("$Periodic")
    # $Periodic / 1 / 1 2 4 / 16 ... / 5 / pair0..pair4 / $EndPeriodic
    truncated = lines[:pi + 4] + ["1", lines[pi + 5], "$EndPeriodic"]
    pt = tmp_path / "trunc_per.msh"
    pt.write_text("\n".join(truncated) + "\n")
    assert not mesh_equiv.mesh_equivalent("out.msh", pg, pt)

    # 2. NaN in affine transform -> rejected
    nan_per = g_per.replace("16 1 0 0 1 ", "16 1 0 0 nan ")
    pn = tmp_path / "nan_per.msh"
    pn.write_text(nan_per)
    assert not mesh_equiv.mesh_equivalent("out.msh", pg, pn)

    # 3. Binary MSH 2.2 $Periodic parsed and enforced
    def _bin_msh2_per(with_per: bool, offset: int = 0) -> bytes:
        n1, n2, n3, n4 = 1 + offset, 2 + offset, 3 + offset, 4 + offset
        base = (
            b"$MeshFormat\n2.2 1 8\n" + struct.pack("<i", 1) + b"\n$EndMeshFormat\n"
            b"$Nodes\n4\n"
            + struct.pack("<i3d", n1, 0.0, 0.0, 0.0)
            + struct.pack("<i3d", n2, 1.0, 0.0, 0.0)
            + struct.pack("<i3d", n3, 1.0, 1.0, 0.0)
            + struct.pack("<i3d", n4, 0.0, 1.0, 0.0)
            + b"\n$EndNodes\n$Elements\n2\n"
            + struct.pack("<3i", 2, 2, 2)
            + struct.pack("<6i", 1 + offset, 1, 1, n1, n2, n3)
            + struct.pack("<6i", 2 + offset, 1, 1, n1, n3, n4)
            + b"\n$EndElements\n"
        )
        if with_per:
            base += (
                b"$Periodic\n1\n1 2 4\n"
                b"Affine 1 0 0 1 0 1 0 0 0 0 1 0 0 0 0 1\n"
                b"2\n"
                + f"{n2} {n1}\n{n3} {n4}\n".encode()
                + b"$EndPeriodic\n"
            )
        return base

    pb_g = tmp_path / "b2_per_g.msh"
    pb_ok = tmp_path / "b2_per_ok.msh"
    pb_no = tmp_path / "b2_per_no.msh"
    pb_g.write_bytes(_bin_msh2_per(True, offset=0))
    pb_ok.write_bytes(_bin_msh2_per(True, offset=20))
    pb_no.write_bytes(_bin_msh2_per(False, offset=20))
    assert mesh_equiv.mesh_equivalent("out.msh", pb_g, pb_ok)
    assert not mesh_equiv.mesh_equivalent("out.msh", pb_g, pb_no)


def test_inverted_quadratic_tri6_rejected(tmp_path):
    """Safety item 5: tri6 with midpoint pushed to x=0.1 (Jacobian -0.6 at origin) is rejected."""
    valid_tri6 = _build_msh41(
        {
            1: (0.0, 0.0, 0.0), 2: (1.0, 0.0, 0.0), 3: (0.0, 1.0, 0.0),
            4: (0.5, 0.0, 0.0), 5: (0.5, 0.5, 0.0), 6: (0.0, 0.5, 0.0),
        },
        [(2, 1, 9, [(1, [1, 2, 3, 4, 5, 6])])],
    )
    inv_tri6 = _build_msh41(
        {
            1: (0.0, 0.0, 0.0), 2: (1.0, 0.0, 0.0), 3: (0.0, 1.0, 0.0),
            4: (0.1, 0.0, 0.0), 5: (0.5, 0.5, 0.0), 6: (0.0, 0.5, 0.0),
        },
        [(2, 1, 9, [(1, [1, 2, 3, 4, 5, 6])])],
    )
    pg, pi = tmp_path / "t6_ok.msh", tmp_path / "t6_inv.msh"
    pg.write_text(valid_tri6)
    pi.write_text(inv_tri6)
    assert not mesh_equiv.mesh_equivalent("out.msh", pg, pi)


def test_inp_elset_nset_and_vtk_cell_entity_ids_enforced(tmp_path):
    """Safety item 6: removing INP *ELSET/*NSET or VTK CellEntityIds is rejected."""
    inp_gold = (
        "*NODE\n1, 0, 0, 0\n2, 1, 0, 0\n3, 1, 1, 0\n4, 0, 1, 0\n"
        "*ELEMENT, type=CPS3, ELSET=Surface1\n1, 1, 2, 3\n2, 1, 3, 4\n"
        "*ELSET, ELSET=PlatePhys\n1, 2\n"
        "*NSET, NSET=LeftNodes\n1, 4\n"
    )
    inp_ok = (
        "*NODE\n10, 0, 0, 0\n20, 1, 0, 0\n30, 1, 1, 0\n40, 0, 1, 0\n"
        "*ELEMENT, type=CPS3, ELSET=Surface1\n5, 10, 20, 30\n6, 10, 30, 40\n"
        "*ELSET, ELSET=PlatePhys\n5, 6\n"
        "*NSET, NSET=LeftNodes\n10, 40\n"
    )
    inp_no_elset = inp_ok.replace("*ELSET, ELSET=PlatePhys\n5, 6\n", "")
    inp_no_nset = inp_ok.replace("*NSET, NSET=LeftNodes\n10, 40\n", "")
    pg, pok, pne, pnn = tmp_path / "g.inp", tmp_path / "ok.inp", tmp_path / "ne.inp", tmp_path / "nn.inp"
    pg.write_text(inp_gold)
    pok.write_text(inp_ok)
    pne.write_text(inp_no_elset)
    pnn.write_text(inp_no_nset)
    assert mesh_equiv.mesh_equivalent("out.inp", pg, pok)
    assert not mesh_equiv.mesh_equivalent("out.inp", pg, pne)
    assert not mesh_equiv.mesh_equivalent("out.inp", pg, pnn)

    vtk_gold = (
        "# vtk DataFile Version 2.0\ntest\nASCII\nDATASET UNSTRUCTURED_GRID\n"
        "POINTS 4 double\n0 0 0\n1 0 0\n1 1 0\n0 1 0\n"
        "CELLS 2 8\n3 0 1 2\n3 0 2 3\nCELL_TYPES 2\n5\n5\n"
        "CELL_DATA 2\nSCALARS CellEntityIds int 1\nLOOKUP_TABLE default\n10\n10\n"
    )
    vtk_ok = (
        "# vtk DataFile Version 2.0\ntest\nASCII\nDATASET UNSTRUCTURED_GRID\n"
        "POINTS 4 double\n0 1 0\n0 0 0\n1 0 0\n1 1 0\n"
        "CELLS 2 8\n3 1 2 3\n3 1 3 0\nCELL_TYPES 2\n5\n5\n"
        "CELL_DATA 2\nSCALARS CellEntityIds int 1\nLOOKUP_TABLE default\n10\n10\n"
    )
    vtk_no_cd = vtk_ok.split("CELL_DATA")[0]
    vg, vok, vno = tmp_path / "g.vtk", tmp_path / "ok.vtk", tmp_path / "no.vtk"
    vg.write_text(vtk_gold)
    vok.write_text(vtk_ok)
    vno.write_text(vtk_no_cd)
    assert mesh_equiv.mesh_equivalent("out.vtk", vg, vok)
    assert not mesh_equiv.mesh_equivalent("out.vtk", vg, vno)


def test_malformed_msh_missing_end_tag_or_header_count_mismatch_rejected(tmp_path):
    """Safety item 7: missing $EndElements or bogus declared total count is rejected."""
    g = _grid2d_partitioned_msh(6, 4, lambda i, j, k: 0, n_parts=0)
    pg = tmp_path / "g.msh"
    pg.write_text(g)

    no_end = g.replace("$EndElements\n", "")
    pne = tmp_path / "no_end.msh"
    pne.write_text(no_end)
    assert not mesh_equiv.mesh_equivalent("out.msh", pg, pne)

    bad_hdr = g.replace("1 48 1 48\n", "1 1 1 48\n")
    pbh = tmp_path / "bad_hdr.msh"
    pbh.write_text(bad_hdr)
    assert not mesh_equiv.mesh_equivalent("out.msh", pg, pbh)


def test_mesh_gen_log_equivalent_rejects_failure_keywords_in_info_or_warning(tmp_path):
    """Safety item 8: failure messages hidden inside Info/Warning lines are rejected."""
    import compare

    gl = tmp_path / "gold.log"
    gl.write_text("Info : Meshing 3D...\nInfo : Done meshing 3D (Wall 0.1s)\n")
    for bad_text in (
        "Warning : mesh generation failed\n",
        "Info : fatal error during tetrahedralization\n",
        "Info : Meshing 3D...\nWarning : cannot recover boundary\n",
    ):
        cl = tmp_path / "cand.log"
        cl.write_text(bad_text)
        assert not mesh_equiv.mesh_gen_log_equivalent(gl, cl, compare.mask), bad_text


def test_valid_quadratic_unv_tri6_and_inp_t3d3_canonicalized_and_accepted(tmp_path):
    """Safety item 9: solver-native quadratic permutations (UNV tri6, INP T3D3) canonicalize cleanly."""
    # UNV FE 42 (tri6) uses interleaved ordering [c0, m01, c1, m12, c2, m20]
    unv_gold = (
        "    -1\n  2411\n"
        "1 1 1 11\n0.0 0.0 0.0\n"
        "2 1 1 11\n1.0 0.0 0.0\n"
        "3 1 1 11\n0.0 1.0 0.0\n"
        "4 1 1 11\n0.5 0.0 0.0\n"
        "5 1 1 11\n0.5 0.5 0.0\n"
        "6 1 1 11\n0.0 0.5 0.0\n"
        "    -1\n    -1\n  2412\n"
        "1 42 1 1 7 6\n1 4 2 5 3 6\n"
        "    -1\n"
    )
    unv_renum = (
        "    -1\n  2411\n"
        "11 1 1 11\n0.0 0.0 0.0\n"
        "12 1 1 11\n1.0 0.0 0.0\n"
        "13 1 1 11\n0.0 1.0 0.0\n"
        "14 1 1 11\n0.5 0.0 0.0\n"
        "15 1 1 11\n0.5 0.5 0.0\n"
        "16 1 1 11\n0.0 0.5 0.0\n"
        "    -1\n    -1\n  2412\n"
        "9 42 1 1 7 6\n11 14 12 15 13 16\n"
        "    -1\n"
    )
    unv_inv = unv_renum.replace("14 1 1 11\n0.5 0.0 0.0\n", "14 1 1 11\n0.1 0.0 0.0\n")
    ug, ur, ui = tmp_path / "g.unv", tmp_path / "r.unv", tmp_path / "i.unv"
    ug.write_text(unv_gold)
    ur.write_text(unv_renum)
    ui.write_text(unv_inv)
    assert mesh_equiv.mesh_equivalent("out.unv", ug, ur)
    assert not mesh_equiv.mesh_equivalent("out.unv", ug, ui)

    # INP T3D3 uses [n0, n_mid, n1]
    inp_line_gold = (
        "*NODE\n1, 0, 0, 0\n2, 1, 0, 0\n3, 0.5, 0, 0\n"
        "*ELEMENT, type=T3D3\n1, 1, 3, 2\n"
    )
    inp_line_renum = (
        "*NODE\n10, 0, 0, 0\n20, 1, 0, 0\n30, 0.5, 0, 0\n"
        "*ELEMENT, type=T3D3\n5, 10, 30, 20\n"
    )
    lg, lr = tmp_path / "gl.inp", tmp_path / "rl.inp"
    lg.write_text(inp_line_gold)
    lr.write_text(inp_line_renum)
    assert mesh_equiv.mesh_equivalent("out.inp", lg, lr)

