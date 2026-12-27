"""QA-01: independent clean-room mesher/partitioner equivalence fallback vs strict serialization."""
from __future__ import annotations

import struct
from pathlib import Path

import compare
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
        gold_log="Info : Meshing 3D...\nInfo : Done meshing 3D (Wall 0.01s)\nInfo : 8 nodes 17 elements\n",
        cand_log="Info : Meshing 3D...\nInfo : Clean-room 3D Delaunay\nInfo : Done meshing 3D (Wall 0.02s)\nInfo : 8 nodes 18 elements\n",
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
        ("f_mesh_ren_fixed", "f_mesh", "renumber_fixed", "$GMSH in.msh -0 -nopopup -o out.msh\n"),
        ("cli_0", "cli", "0_t5", "$GMSH t5.geo -0 -nopopup -o out.msh\n"),
    ):
        r = _run_grade(tmp_path / sub, fam, cname, gold, renumbered, cmd=cmd)
        assert r["score"] == 0.0, (fam, cname, r)

    # Fresh unstructured 3D meshing + renumbering cases (`ren_commands`, `ren_api_rcm_hilbert`)
    # allow independent 3D meshes via semantic mesh equivalence
    for sub, cname, cmd in (
        ("f_mesh_ren_cmd", "ren_commands", "$GMSH case.geo -parse_and_exit -nopopup\n"),
        ("f_mesh_ren_api", "ren_api_rcm_hilbert", "python3 case.py -nopopup\n"),
    ):
        r = _run_grade(tmp_path / sub, "f_mesh", cname, gold, _cube_6tet_msh(tag_offset=50), cmd=cmd)
        assert r["score"] == 1.0, (cname, r)

    # Generated mesh format conversion (fmt msh41_t5) with matching step1_rc/step2_rc passes equivalence
    r_fmt_gen = _run_grade(
        tmp_path / "fmt_gen", "fmt", "msh41_t5", gold, _cube_6tet_msh(tag_offset=20),
        gold_log="Info : Meshing 3D...\nstep1_rc=0\nInfo : Reading 'out.msh'\nstep2_rc=0\n",
        cand_log="Info : Meshing 3D...\nInfo : Custom 3D mesher\nstep1_rc=0\nInfo : Reading 'out.msh'\nstep2_rc=0\n",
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
        ("f_mesh", "per3d_transfinite", "$GMSH case.geo -3 -o out.msh\n", None, None),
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


def test_aud001_and_qa03_spatial_domain_moved_hole_and_entities_coords(tmp_path):
    """AUD-001 & QA-03: reject opposite-half triangle, moved hole in plate, altered $Entities point,
    and moved physical group spatial support while accepting valid retriangulations."""
    # 1. Opposite half of unit square (same bbox, area, perimeter, loops, orientation) -> REJECT
    half_a = (
        "$MeshFormat\n2.2 0 8\n$EndMeshFormat\n"
        "$Nodes\n3\n1 0 0 0\n2 1 0 0\n3 0 1 0\n$EndNodes\n"
        "$Elements\n1\n1 2 2 1 1 1 2 3\n$EndElements\n"
    )
    half_b = (
        "$MeshFormat\n2.2 0 8\n$EndMeshFormat\n"
        "$Nodes\n3\n1 1 1 0\n2 1 0 0\n3 0 1 0\n$EndNodes\n"
        "$Elements\n1\n1 2 2 1 1 1 3 2\n$EndElements\n"
    )
    pa, pb = tmp_path / "half_a.msh", tmp_path / "half_b.msh"
    pa.write_text(half_a)
    pb.write_text(half_b)
    assert not mesh_equiv.mesh_equivalent("out.msh", pa, pb)

    # 2. 2x1 plate with square hole centered at x=0.5 vs x=1.5 (identical bbox, area, perimeter, 2 loops) -> REJECT
    def _plate_with_hole(hx: float) -> str:
        # Outer [0,2]x[0,1], square hole [hx-0.2, hx+0.2]x[0.3, 0.7]
        x0, x1 = hx - 0.2, hx + 0.2
        pts = [
            (1, 0.0, 0.0), (2, 2.0, 0.0), (3, 2.0, 1.0), (4, 0.0, 1.0),
            (5, x0, 0.3), (6, x1, 0.3), (7, x1, 0.7), (8, x0, 0.7),
        ]
        tris = [
            (1, 2, 6), (1, 6, 5),
            (2, 3, 7), (2, 7, 6),
            (3, 4, 8), (3, 8, 7),
            (4, 1, 5), (4, 5, 8),
        ]
        lines = ["$MeshFormat", "2.2 0 8", "$EndMeshFormat", "$Nodes", str(len(pts))]
        lines.extend(f"{nid} {x} {y} 0" for nid, x, y in pts)
        lines.extend(["$EndNodes", "$Elements", str(len(tris))])
        lines.extend(f"{k} 2 2 1 1 {a} {b} {c}" for k, (a, b, c) in enumerate(tris, 1))
        lines.append("$EndElements")
        return "\n".join(lines) + "\n"

    pl_left = tmp_path / "hole_left.msh"
    pl_right = tmp_path / "hole_right.msh"
    pl_left.write_text(_plate_with_hole(0.5))
    pl_right.write_text(_plate_with_hole(1.5))
    assert not mesh_equiv.mesh_equivalent("out.msh", pl_left, pl_right)

    # 3. Altered $Entities point coordinate (10, 10, 10) -> REJECT
    gold_ent = (
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$Entities\n1 0 1 0\n"
        "1 0 0 0 0\n"
        "1 0 0 0 1 1 0 0 0\n"
        "$EndEntities\n"
        "$Nodes\n1 4 1 4\n2 1 0 4\n1\n2\n3\n4\n0 0 0\n1 0 0\n1 1 0\n0 1 0\n$EndNodes\n"
        "$Elements\n1 2 1 2\n2 1 2 2\n1 1 2 3\n2 1 3 4\n$EndElements\n"
    )
    bad_ent = gold_ent.replace("1 0 0 0 0\n", "1 10 10 10 0\n")
    ge, be = tmp_path / "ge.msh", tmp_path / "be.msh"
    ge.write_text(gold_ent)
    be.write_text(bad_ent)
    assert not mesh_equiv.mesh_equivalent("out.msh", ge, be)


def test_aud002_and_qa04_data_size_nodedata_and_ghost_elements(tmp_path):
    """AUD-002 & QA-04: reject invalid data_size=0, disable fallback on $NodeData/$InterpolationScheme,
    and validate/reject emptied $GhostElements."""
    base = (
        "$MeshFormat\n2.2 0 8\n$EndMeshFormat\n"
        "$Nodes\n3\n1 0 0 0\n2 1 0 0\n3 0 1 0\n$EndNodes\n"
        "$Elements\n1\n1 2 2 1 1 1 2 3\n$EndElements\n"
    )
    bad_size = base.replace("2.2 0 8", "2.2 0 0")
    with_nd = base + '$NodeData\n1\n"T"\n1\n0\n3\n0\n1\n3\n1 300\n2 310\n3 320\n$EndNodeData\n'
    with_is = base + '$InterpolationScheme\n"S"\n1\n2\n1\n$EndInterpolationScheme\n'

    p_base, p_sz, p_nd, p_is = (tmp_path / n for n in ("b.msh", "sz.msh", "nd.msh", "is.msh"))
    p_base.write_text(base)
    p_sz.write_text(bad_size)
    p_nd.write_text(with_nd)
    p_is.write_text(with_is)

    assert not mesh_equiv.mesh_equivalent("out.msh", p_base, p_sz)
    assert not mesh_equiv.mesh_equivalent("out.msh", p_nd, p_base)
    assert not mesh_equiv.mesh_equivalent("out.msh", p_is, p_base)

    # MSH 4.1 partitioned mesh with $GhostElements: emptying $GhostElements MUST FAIL
    ghost_msh = (
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$PartitionedEntities\n2\n0\n0 0 2 0\n"
        "1 2 1 1 1 0 0 0 1 1 0 0 0\n"
        "2 2 1 1 2 0 0 0 1 1 0 0 0\n"
        "$EndPartitionedEntities\n"
        "$Nodes\n1 4 1 4\n2 1 0 4\n1\n2\n3\n4\n0 0 0\n1 0 0\n1 1 0\n0 1 0\n$EndNodes\n"
        "$Elements\n2 2 1 2\n2 1 2 1\n1 1 2 3\n2 2 2 1\n2 1 3 4\n$EndElements\n"
        "$GhostElements\n2\n1 1 1 2\n2 2 1 1\n$EndGhostElements\n"
    )
    empty_ghost = ghost_msh.replace("$GhostElements\n2\n1 1 1 2\n2 2 1 1\n$EndGhostElements", "$GhostElements\n0\n$EndGhostElements")
    bad_owner_ghost = ghost_msh.replace("1 1 1 2\n", "1 2 1 1\n")  # elem 1 owned by part 1, not 2
    pg, pe, po = tmp_path / "ghost.msh", tmp_path / "empty_ghost.msh", tmp_path / "bad_owner.msh"
    pg.write_text(ghost_msh)
    pe.write_text(empty_ghost)
    po.write_text(bad_owner_ghost)
    assert mesh_equiv.mesh_equivalent("out.msh", pg, pg)
    assert not mesh_equiv.mesh_equivalent("out.msh", pg, pe)
    assert not mesh_equiv.mesh_equivalent("out.msh", pg, po)


def test_aud003_and_qa01_stl_binary_vtk_bdf_msh3_and_provenance(tmp_path):
    """AUD-003 & QA-01: ASCII/binary STL interior diagonal equivalence (and flipped normal rejection),
    binary VTK, BDF, MSH 3.0, and provenance-based allows_mesh_equivalence."""
    import struct

    verts = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0)]

    def _ascii_stl(tris, nrm=(0, 0, 1)) -> str:
        body = "".join(
            f"facet normal {nrm[0]} {nrm[1]} {nrm[2]}\nouter loop\n"
            + "".join(f"vertex {verts[i][0]} {verts[i][1]} {verts[i][2]}\n" for i in tri)
            + "endloop\nendfacet\n"
            for tri in tris
        )
        return f"solid s\n{body}endsolid s\n"

    def _bin_stl(tris, nrm=(0.0, 0.0, 1.0)) -> bytes:
        out = [b"STL".ljust(80, b" "), struct.pack("<I", len(tris))]
        for a, b, c in tris:
            out.append(struct.pack("<12fH", *nrm, *verts[a], *verts[b], *verts[c], 0))
        return b"".join(out)

    sa, sb, sflip = tmp_path / "a.stl", tmp_path / "b.stl", tmp_path / "flip.stl"
    sa.write_text(_ascii_stl([(0, 1, 2), (0, 2, 3)]))
    sb.write_text(_ascii_stl([(0, 1, 3), (1, 2, 3)]))
    sflip.write_text(_ascii_stl([(0, 1, 2), (0, 2, 3)], nrm=(0, 0, -1)))
    assert mesh_equiv.allows_mesh_equivalence(Path("fmt/stl_t1"), "out.stl")
    assert mesh_equiv.mesh_equivalent("out.stl", sa, sb)
    assert not mesh_equiv.mesh_equivalent("out.stl", sa, sflip)

    ba, bb = tmp_path / "ba.stl", tmp_path / "bb.stl"
    ba.write_bytes(_bin_stl([(0, 1, 2), (0, 2, 3)]))
    bb.write_bytes(_bin_stl([(0, 1, 3), (1, 2, 3)]))
    assert mesh_equiv.mesh_equivalent("out.stl", ba, bb)
    # Encoding mismatch (ASCII vs binary) must fail
    assert not mesh_equiv.mesh_equivalent("out.stl", sa, ba)

    # Binary legacy VTK equivalence
    def _bin_vtk(tris) -> bytes:
        hdr = b"# vtk DataFile Version 2.0\ntest\nBINARY\nDATASET UNSTRUCTURED_GRID\nPOINTS 4 double\n"
        pts_b = struct.pack(">12d", *(c for v in verts for c in v))
        c_hdr = f"\nCELLS {len(tris)} {len(tris) * 4}\n".encode()
        cells_b = struct.pack(f">{len(tris) * 4}i", *(x for t in tris for x in (3, *t)))
        t_hdr = f"\nCELL_TYPES {len(tris)}\n".encode()
        types_b = struct.pack(f">{len(tris)}i", *([5] * len(tris)))
        return hdr + pts_b + c_hdr + cells_b + t_hdr + types_b + b"\n"

    va, vb = tmp_path / "a.vtk", tmp_path / "b.vtk"
    va.write_bytes(_bin_vtk([(0, 1, 2), (0, 2, 3)]))
    vb.write_bytes(_bin_vtk([(0, 1, 3), (1, 2, 3)]))
    assert mesh_equiv.mesh_equivalent("out.vtk", va, vb)

    # NASTRAN BDF equivalence
    bdf_a = (
        "$ Created by Gmsh\n"
        "GRID,1,0,0.,0.,0.\nGRID,2,0,1.,0.,0.\nGRID,3,0,1.,1.,0.\nGRID,4,0,0.,1.,0.\n"
        "CTRIA3,1,1,1,2,3\nCTRIA3,2,1,1,3,4\nENDDATA\n"
    )
    bdf_b = (
        "$ Created by Gmsh\n"
        "GRID,10,0,0.,0.,0.\nGRID,20,0,1.,0.,0.\nGRID,30,0,1.,1.,0.\nGRID,40,0,0.,1.,0.\n"
        "CTRIA3,5,1,10,20,40\nCTRIA3,6,1,20,30,40\nENDDATA\n"
    )
    fa, fb = tmp_path / "a.bdf", tmp_path / "b.bdf"
    fa.write_text(bdf_a)
    fb.write_text(bdf_b)
    assert mesh_equiv.allows_mesh_equivalence(Path("fmt/bdf_t1"), "out.bdf")
    assert mesh_equiv.mesh_equivalent("out.bdf", fa, fb)

    # Provenance-based allows_mesh_equivalence on api / f_occ / f_gui
    api_c = tmp_path / "api" / "mesh_box"
    api_c.mkdir(parents=True)
    (api_c / "cmd").write_text("python3 run.py -nopopup\n")
    (api_c / "run.py").write_text("import gmsh\ngmsh.model.mesh.generate(3)\ngmsh.write('out.msh')\n")
    assert mesh_equiv.allows_mesh_equivalence(api_c, "out.msh")
    io_c = tmp_path / "f_io" / "read_msh"
    io_c.mkdir(parents=True)
    (io_c / "cmd").write_text("$GMSH in.msh -0 -nopopup -o out.msh\n")
    assert not mesh_equiv.allows_mesh_equivalence(io_c, "out.msh")


def test_qa05_mesh_gen_log_requires_stages_and_warnings(tmp_path):
    """QA-05: mesh_gen_log_equivalent rejects minimal 'Info : Loaded' logs and dropped warnings,
    and applies consistently whether the mesh passed strictly or via mesh_equivalent."""
    gold_log = (
        "Info : Reading 't1.geo'\n"
        "Info : Meshing 1D...\n"
        "Info : Done meshing 1D (Wall 0.01s)\n"
        "Info : Meshing 2D...\n"
        "Warning : Skipping curve 7\n"
        "Info : Done meshing 2D (Wall 0.02s)\n"
        "Info : Writing 'out.msh'\n"
        "step1_rc=0\n"
    )
    stub_log = "Info : Loaded\nstep1_rc=0\n"
    no_warn_log = gold_log.replace("Warning : Skipping curve 7\n", "")
    valid_alt_log = (
        "Info : Reading 't1.geo'\n"
        "Info : Meshing 1D...\n"
        "Info : Clean-room 1D complete\n"
        "Info : Done meshing 1D (Wall 0.03s)\n"
        "Info : Meshing 2D...\n"
        "Warning : Skipping curve 7\n"
        "Info : Clean-room 2D 512 tris\n"
        "Info : Done meshing 2D (Wall 0.04s)\n"
        "Info : Writing 'out.msh'\n"
        "Info : Done writing 'out.msh'\n"
        "Info : 8 nodes 17 elements\n"
        "step1_rc=0\n"
    )
    gold_log_full = gold_log.replace(
        "Info : Writing 'out.msh'\n",
        "Info : Writing 'out.msh'\nInfo : Done writing 'out.msh'\nInfo : 8 nodes 17 elements\n",
    )
    bad_warn_arg = valid_alt_log.replace("Warning : Skipping curve 7\n", "Warning : Skipping curve 9\n")
    not_writing = valid_alt_log.replace("Info : Done writing 'out.msh'\n", "Info : Not writing 'out.msh'\n")
    zero_counts = valid_alt_log.replace("Info : 8 nodes 17 elements\n", "Info : 0 nodes 0 elements\n")

    gl, sl, nw, va, bwa, nw_io, zc = (
        tmp_path / n for n in ("g.log", "s.log", "nw.log", "va.log", "bwa.log", "nw_io.log", "zc.log")
    )
    gl.write_text(gold_log_full)
    sl.write_text(stub_log)
    nw.write_text(no_warn_log)
    va.write_text(valid_alt_log)
    bwa.write_text(bad_warn_arg)
    nw_io.write_text(not_writing)
    zc.write_text(zero_counts)

    assert not mesh_equiv.mesh_gen_log_equivalent(gl, sl, compare.mask)
    assert not mesh_equiv.mesh_gen_log_equivalent(gl, nw, compare.mask)
    assert not mesh_equiv.mesh_gen_log_equivalent(gl, bwa, compare.mask)
    assert not mesh_equiv.mesh_gen_log_equivalent(gl, nw_io, compare.mask)
    assert not mesh_equiv.mesh_gen_log_equivalent(gl, zc, compare.mask, cand_mesh_counts=(8, 17))
    assert mesh_equiv.mesh_gen_log_equivalent(gl, va, compare.mask, cand_mesh_counts=(8, 17))

    # Symmetry check: even when candidate mesh is byte-identical (passes strict same_file),
    # valid clean-room stage-equivalent log passes on eligible mesh-generation case!
    gold = _cube_5tet_msh(tag_offset=0)
    r_sym = _run_grade(
        tmp_path / "sym", "algo", "3d_a1_t5", gold, gold,
        gold_log=gold_log_full, cand_log=valid_alt_log,
    )
    assert r_sym["score"] == 1.0 and r_sym["failed"] == []


def test_aud004_and_aud006_strict_ascii_stl_state_machine_and_orientation(tmp_path):
    """AUD-004 & AUD-006: ASCII STL parser enforces strict solid/facet/outer loop/3 vertex/endloop/
    endfacet/endsolid grammar, and STL equivalence rejects flipped surface normals/winding vs gold."""
    verts = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0)]

    def _ascii_stl(tris, nrm=(0, 0, 1)) -> str:
        body = "".join(
            f"facet normal {nrm[0]} {nrm[1]} {nrm[2]}\nouter loop\n"
            + "".join(f"vertex {verts[i][0]} {verts[i][1]} {verts[i][2]}\n" for i in tri)
            + "endloop\nendfacet\n"
            for tri in tris
        )
        return f"solid s\n{body}endsolid s\n"

    gold_txt = _ascii_stl([(0, 1, 2), (0, 2, 3)], nrm=(0, 0, 1))
    p_gold = tmp_path / "gold.stl"
    p_gold.write_text(gold_txt)

    # 1. Missing `outer loop` / `endloop` -> REJECT
    p_no_loop = tmp_path / "no_loop.stl"
    p_no_loop.write_text(gold_txt.replace("outer loop\n", "").replace("endloop\n", ""))
    assert not mesh_equiv.mesh_equivalent("out.stl", p_gold, p_no_loop)

    # 2. Facet outside `solid .. endsolid` -> REJECT
    p_outside = tmp_path / "outside.stl"
    p_outside.write_text(
        "solid s\nendsolid s\n"
        "facet normal 0 0 1\nouter loop\n"
        "vertex 0 0 0\nvertex 1 0 0\nvertex 1 1 0\n"
        "endloop\nendfacet\n"
    )
    assert not mesh_equiv.mesh_equivalent("out.stl", p_gold, p_outside)

    # 3. Stray/unknown line inside solid -> REJECT
    p_stray = tmp_path / "stray.stl"
    p_stray.write_text(gold_txt.replace("solid s\n", "solid s\nbogus line\n"))
    assert not mesh_equiv.mesh_equivalent("out.stl", p_gold, p_stray)

    # 4. Unterminated solid (missing endsolid) -> REJECT
    p_unterm = tmp_path / "unterm.stl"
    p_unterm.write_text(gold_txt.replace("endsolid s\n", ""))
    assert not mesh_equiv.mesh_equivalent("out.stl", p_gold, p_unterm)

    # 5. AUD-006: all STL normals & winding consistently flipped (0, 0, -1) vs gold (0, 0, +1) -> REJECT
    p_flipped_all = tmp_path / "flipped_all.stl"
    p_flipped_all.write_text(_ascii_stl([(0, 2, 1), (0, 3, 2)], nrm=(0, 0, -1)))
    assert not mesh_equiv.mesh_equivalent("out.stl", p_gold, p_flipped_all)

    # 6. Closed unit-cube STL with all normals consistently inverted -> REJECT
    cube_pts = [
        (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0),
        (0.0, 0.0, 1.0), (1.0, 0.0, 1.0), (1.0, 1.0, 1.0), (0.0, 1.0, 1.0),
    ]
    outward_faces = [
        ((0, 0, -1), (0, 2, 1)), ((0, 0, -1), (0, 3, 2)),
        ((0, 0, 1), (4, 5, 6)), ((0, 0, 1), (4, 6, 7)),
        ((0, -1, 0), (0, 1, 5)), ((0, -1, 0), (0, 5, 4)),
        ((0, 1, 0), (3, 7, 6)), ((0, 1, 0), (3, 6, 2)),
        ((-1, 0, 0), (0, 4, 7)), ((-1, 0, 0), (0, 7, 3)),
        ((1, 0, 0), (1, 2, 6)), ((1, 0, 0), (1, 6, 5)),
    ]

    def _cube_stl(flip: bool) -> str:
        parts = ["solid cube"]
        for nrm, (a, b, c) in outward_faces:
            if flip:
                nrm = (-nrm[0], -nrm[1], -nrm[2])
                a, b, c = a, c, b
            parts.append(f"facet normal {nrm[0]} {nrm[1]} {nrm[2]}")
            parts.append("outer loop")
            for idx in (a, b, c):
                x, y, z = cube_pts[idx]
                parts.append(f"vertex {x} {y} {z}")
            parts.append("endloop")
            parts.append("endfacet")
        parts.append("endsolid cube")
        return "\n".join(parts) + "\n"

    pc_out = tmp_path / "cube_out.stl"
    pc_in = tmp_path / "cube_in.stl"
    pc_out.write_text(_cube_stl(flip=False))
    pc_in.write_text(_cube_stl(flip=True))
    assert mesh_equiv.mesh_equivalent("out.stl", pc_out, pc_out)
    assert not mesh_equiv.mesh_equivalent("out.stl", pc_out, pc_in)


def test_qa13_partition_lower_dim_edge_sharing_and_qa04_ghost_uniqueness(tmp_path):
    """QA-13 & QA-04: allow distinct lower-dim partitioned interface curves sharing an edge with
    different parents/owners, reject duplicate top-dim cells, and reject duplicate/incomplete ghosts."""
    # Two adjacent partitioned 2D triangles (part 1 & part 2) plus two distinct curve entities
    # (curve 45 with parent (1,8) and curve 102 with parent (2,2)) sharing edge (1, 3)
    part_shared_edge = (
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$PartitionedEntities\n2\n0\n0 2 2 0\n"
        "45 1 8 1 1 0 0 0 1 1 0 0 0\n"
        "102 2 2 2 1 2 0 0 0 1 1 0 0 0\n"
        "1 2 1 1 1 0 0 0 1 1 0 0 0\n"
        "2 2 1 1 2 0 0 0 1 1 0 0 0\n"
        "$EndPartitionedEntities\n"
        "$Nodes\n1 4 1 4\n2 1 0 4\n1\n2\n3\n4\n0 0 0\n1 0 0\n1 1 0\n0 1 0\n$EndNodes\n"
        "$Elements\n4 4 1 4\n"
        "1 45 1 1\n1 1 3\n"
        "1 102 1 1\n2 1 3\n"
        "2 1 2 1\n3 1 2 3\n"
        "2 2 2 1\n4 1 3 4\n"
        "$EndElements\n"
        "$GhostElements\n2\n3 1 1 2\n4 2 1 1\n$EndGhostElements\n"
    )
    p_ok = tmp_path / "part_ok.msh"
    p_ok.write_text(part_shared_edge)
    pm_ok = mesh_equiv.parse_mesh("out.msh", p_ok)
    assert pm_ok is not None and pm_ok.valid is True, pm_ok.errors if pm_ok else None
    assert mesh_equiv.mesh_equivalent("out.msh", p_ok, p_ok)

    # Duplicate ghost element tag (two copies of '3 1 1 2' omitting '4 2 1 1') -> MUST FAIL (QA-04)
    p_dup_ghost = tmp_path / "dup_ghost.msh"
    p_dup_ghost.write_text(part_shared_edge.replace("4 2 1 1\n", "3 1 1 2\n"))
    pm_dg = mesh_equiv.parse_mesh("out.msh", p_dup_ghost)
    assert pm_dg is not None and pm_dg.valid is False
    assert not mesh_equiv.mesh_equivalent("out.msh", p_ok, p_dup_ghost)

    # Duplicate top-dim element MUST still fail
    dup_top = part_shared_edge.replace(
        "2 2 2 1\n4 1 3 4\n",
        "2 2 2 1\n4 1 2 3\n",
    )
    p_dup_top = tmp_path / "dup_top.msh"
    p_dup_top.write_text(dup_top)
    pm_dt = mesh_equiv.parse_mesh("out.msh", p_dup_top)
    assert pm_dt is not None and pm_dt.valid is False


def test_qa11_periodic_primary_highorder_and_omitted_interior_pair(tmp_path):
    """QA-11: accept valid primary-only periodic pairs on order-2 curves (hoSavePeriodic=0),
    reject omitting even one required interior primary pair, and enforce high-order policy parity."""
    # Order-2 mesh with two parallel curves: master curve 1 (x=0, nodes 1-2-3 with midnodes 4,5)
    # and slave curve 2 (x=1, nodes 6-7-8 with midnodes 9,10).
    nodes_blk = (
        "$Nodes\n2 10 1 10\n"
        "1 1 0 5\n1\n2\n3\n4\n5\n"
        "0 0 0\n0 0.5 0\n0 1 0\n0 0.25 0\n0 0.75 0\n"
        "1 2 0 5\n6\n7\n8\n9\n10\n"
        "1 0 0\n1 0.5 0\n1 1 0\n1 0.25 0\n1 0.75 0\n"
        "$EndNodes\n"
    )
    elems_blk = (
        "$Elements\n2 4 1 4\n"
        "1 1 8 2\n1 1 2 4\n2 2 3 5\n"
        "1 2 8 2\n3 6 7 9\n4 7 8 10\n"
        "$EndElements\n"
    )
    hdr = "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
    aff = "16 1 0 0 1 0 1 0 0 0 0 1 0 0 0 0 1\n"

    # 1. Valid primary-only periodic link (3 primary pairs: 6-1, 7-2, 8-3; 5 total nodes on slave curve 2)
    per_prim_only = hdr + nodes_blk + elems_blk + f"$Periodic\n1\n1 2 1\n{aff}3\n6 1\n7 2\n8 3\n$EndPeriodic\n"
    # 2. Omitting 1 interior primary pair (7 2 removed -> only 2 pairs) -> MUST FAIL!
    per_omitted = hdr + nodes_blk + elems_blk + f"$Periodic\n1\n1 2 1\n{aff}2\n6 1\n8 3\n$EndPeriodic\n"
    # 3. High-order periodic link (all 5 nodes paired: 3 primary + 2 midnodes)
    per_ho_full = hdr + nodes_blk + elems_blk + f"$Periodic\n1\n1 2 1\n{aff}5\n6 1\n7 2\n8 3\n9 4\n10 5\n$EndPeriodic\n"
    # 4. Partial high-order (1 of 2 midnodes omitted) -> MUST FAIL!
    per_ho_partial = hdr + nodes_blk + elems_blk + f"$Periodic\n1\n1 2 1\n{aff}4\n6 1\n7 2\n8 3\n9 4\n$EndPeriodic\n"

    p_prim, p_omit, p_ho, p_hop = (tmp_path / n for n in ("p.msh", "o.msh", "ho.msh", "hop.msh"))
    p_prim.write_text(per_prim_only)
    p_omit.write_text(per_omitted)
    p_ho.write_text(per_ho_full)
    p_hop.write_text(per_ho_partial)

    assert mesh_equiv.mesh_equivalent("out.msh", p_prim, p_prim)
    assert not mesh_equiv.mesh_equivalent("out.msh", p_prim, p_omit)
    assert mesh_equiv.mesh_equivalent("out.msh", p_ho, p_ho)
    assert not mesh_equiv.mesh_equivalent("out.msh", p_ho, p_prim)
    assert not mesh_equiv.mesh_equivalent("out.msh", p_ho, p_hop)


def test_aud001_generated_off_mesh_equivalence_and_fixed_conversion_strict(tmp_path):
    """AUD-001: generated OFF meshes allow semantic mesh equivalence while fixed-input conversions stay strict."""
    off_a = "OFF\n4 2 0\n0 0 0\n1 0 0\n1 1 0\n0 1 0\n3 0 1 2\n3 0 2 3\n"
    off_b = "OFF 4 2 0\n0 0 0\n1 0 0\n1 1 0\n0 1 0\n3 0 1 3\n3 1 2 3\n"
    log = "Info : Done meshing 2D\n"
    res = _run_grade(
        tmp_path, "fmt", "off_t1", off_a, off_b, log, log,
        "$GMSH t1.geo -2 -format off -o out.off", "out.off",
    )
    assert res["failed"] == [] and res["score"] == 1.0, res

    # Fixed-input f_io conversion stays strict
    res_io = _run_grade(
        tmp_path / "io", "f_io", "conv_off", off_a, off_b, "", "",
        "$GMSH in.msh -0 -format off -o out.off", "out.off",
    )
    assert res_io["score"] == 0.0 and "out.off" in res_io["failed"]


def test_aud002_geo_roundtrip_back_msh_allows_renumbering_while_geo_export_strict(tmp_path):
    """AUD-002: fmt/geo_* allows semantic mesh equivalence on remeshed back.msh (-2) while keeping -0 exports strict."""
    def _sq(off: int) -> str:
        return _build_msh41(
            {1 + off: (0, 0, 0), 2 + off: (1, 0, 0), 3 + off: (1, 1, 0), 4 + off: (0, 1, 0)},
            [(2, 1, 2, [(1, [1 + off, 2 + off, 3 + off]), (2, [1 + off, 3 + off, 4 + off])])],
            entities="0 0 1 0\n1 0 0 0 1 1 0 0 0",
        ).replace("3 1 0 4", "2 1 0 4")

    cmd = "$GMSH t16.geo -0 -nopopup -o out.brep ; $GMSH out.brep -2 -nopopup -o back.msh"
    log = "Info : Done meshing 2D\n"
    res = _run_grade(tmp_path, "fmt", "geo_brep_t16", _sq(0), _sq(10), log, log, cmd, "back.msh")
    assert res["failed"] == [] and res["score"] == 1.0, res

    # The -0 geometry STL export step must stay strict
    c_dir = tmp_path / "cases" / "fmt" / "geo_stl_t16"
    c_dir.mkdir(parents=True)
    (c_dir / "cmd").write_text("$GMSH t16.geo -0 -nopopup -o out.stl ; $GMSH out.stl -2 -nopopup -o back.msh\n")
    assert not mesh_equiv.allows_mesh_equivalence(c_dir, "out.stl")
    assert mesh_equiv.allows_mesh_equivalence(c_dir, "back.msh")


def test_aud003_and_qa03_cubic_quartic_collapsed_jacobian_and_shared_edge_swap(tmp_path):
    """AUD-003 & QA-03: reject collapsed cubic/quartic higher-order nodes and swapped shared edge/interior nodes."""
    p = (
        (0, 0, 0), (3, 0, 0), (0, 3, 0),
        (1, 0, 0), (2, 0, 0), (2, 1, 0), (1, 2, 0), (0, 2, 0), (0, 1, 0),
        (1, 1, 0),
    )

    def _tri21(pts):
        return _build_msh41(
            dict(enumerate(pts, 1)),
            [(2, 1, 21, [(1, list(range(1, 11)))])],
        ).replace("3 1 0 10", "2 1 0 10")

    good_msh = _tri21(p)
    collapsed_msh = _tri21(p[:3] + (p[0],) * 7)
    res = _run_grade(tmp_path / "aud3", "algo", "ho_o3_h0_t1", good_msh, collapsed_msh, cmd="$GMSH t1.geo -2 -order 3")
    assert res["score"] == 0.0 and "out.msh" in res["failed"], res

    # Two adjacent valid cubic triangles forming [0,3]x[0,3], sharing diagonal (2, 3)
    # Tri 1: corners 1(0,0), 2(3,0), 3(0,3); edges 1-2:(4,5), 2-3:(6,7), 3-1:(8,9); int 10(1,1)
    # Tri 2: corners 2(3,0), 11(3,3), 3(0,3); edges 2-11:(12,13), 11-3:(14,15), 3-2:(7,6); int 16(2,2)
    nodes2 = {
        1: (0, 0, 0), 2: (3, 0, 0), 3: (0, 3, 0),
        4: (1, 0, 0), 5: (2, 0, 0), 6: (2, 1, 0), 7: (1, 2, 0), 8: (0, 2, 0), 9: (0, 1, 0), 10: (1, 1, 0),
        11: (3, 3, 0), 12: (3, 1, 0), 13: (3, 2, 0), 14: (2, 3, 0), 15: (1, 3, 0), 16: (2, 2, 0),
    }
    valid2 = _build_msh41(
        nodes2,
        [(2, 1, 21, [
            (1, [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]),
            (2, [2, 11, 3, 12, 13, 14, 15, 7, 6, 16]),
        ])],
    ).replace("3 1 0 16", "2 1 0 16")
    # Swap last edge node (index 8) with interior node (index 9) on both triangles (reproduces QA-03!)
    swapped2 = _build_msh41(
        nodes2,
        [(2, 1, 21, [
            (1, [1, 2, 3, 4, 5, 6, 7, 8, 10, 9]),
            (2, [2, 11, 3, 12, 13, 14, 15, 7, 16, 6]),
        ])],
    ).replace("3 1 0 16", "2 1 0 16")
    p_v, p_s = tmp_path / "v21.msh", tmp_path / "s21.msh"
    p_v.write_text(valid2)
    p_s.write_text(swapped2)
    assert mesh_equiv.mesh_equivalent("out.msh", p_v, p_v)
    assert not mesh_equiv.mesh_equivalent("out.msh", p_v, p_s)


def test_aud004_inverted_hex_prism_pyramid_rejected(tmp_path):
    """AUD-004: inverted hexahedron, prism, and pyramid elements fail 3D validity checks."""
    # Hexahedron (Probe #10)
    hex_pts = dict(enumerate(
        ((0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)), 1
    ))
    hex_good = _build_msh41(hex_pts, [(3, 1, 5, [(1, [1, 2, 3, 4, 5, 6, 7, 8])])])
    hex_inv = _build_msh41(hex_pts, [(3, 1, 5, [(1, [2, 1, 4, 3, 6, 5, 8, 7])])])
    res_h = _run_grade(tmp_path / "hex", "algo", "hex", hex_good, hex_inv)
    assert res_h["score"] == 0.0 and "out.msh" in res_h["failed"], res_h

    # Prism
    pri_pts = dict(enumerate(((0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (0, 1, 1)), 1))
    pri_good = _build_msh41(pri_pts, [(3, 1, 6, [(1, [1, 2, 3, 4, 5, 6])])])
    pri_inv = _build_msh41(pri_pts, [(3, 1, 6, [(1, [1, 3, 2, 4, 6, 5])])])
    p_pg, p_pi = tmp_path / "pg.msh", tmp_path / "pi.msh"
    p_pg.write_text(pri_good)
    p_pi.write_text(pri_inv)
    assert mesh_equiv.mesh_equivalent("out.msh", p_pg, p_pg)
    assert not mesh_equiv.mesh_equivalent("out.msh", p_pg, p_pi)

    # Pyramid
    pyr_pts = dict(enumerate(((0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0.5, 0.5, 1.0)), 1))
    pyr_good = _build_msh41(pyr_pts, [(3, 1, 7, [(1, [1, 2, 3, 4, 5])])])
    pyr_inv = _build_msh41(pyr_pts, [(3, 1, 7, [(1, [1, 4, 3, 2, 5])])])
    p_yg, p_yi = tmp_path / "yg.msh", tmp_path / "yi.msh"
    p_yg.write_text(pyr_good)
    p_yi.write_text(pyr_inv)
    assert mesh_equiv.mesh_equivalent("out.msh", p_yg, p_yg)
    assert not mesh_equiv.mesh_equivalent("out.msh", p_yg, p_yi)


def test_aud005_explicit_1d_boundary_lines_replaced_by_interior_diagonal_rejected(tmp_path):
    """AUD-005: replacing explicit 1D boundary lines with 1 interior diagonal fails, while valid curve subdivision passes."""
    pts = {1: (0, 0, 0), 2: (1, 0, 0), 3: (1, 1, 0), 4: (0, 1, 0)}
    good = _build_msh41(
        pts,
        [
            (1, 1, 1, [(1, [1, 2]), (2, [2, 3]), (3, [3, 4]), (4, [4, 1])]),
            (2, 1, 2, [(5, [1, 2, 3]), (6, [1, 3, 4])]),
        ],
    ).replace("3 1 0 4", "2 1 0 4")
    bad_diag = _build_msh41(
        pts,
        [
            (1, 1, 1, [(1, [1, 3])]),
            (2, 1, 2, [(2, [1, 2, 3]), (3, [1, 3, 4])]),
        ],
    ).replace("3 1 0 4", "2 1 0 4")
    res = _run_grade(tmp_path / "aud5", "algo", "boundary", good, bad_diag, cmd="$GMSH m.geo -2")
    assert res["score"] == 0.0 and "out.msh" in res["failed"], res

    # Subdivided boundary (8 segments along same 4 exterior edges) -> PASSES
    pts_sub = {
        1: (0, 0, 0), 2: (1, 0, 0), 3: (1, 1, 0), 4: (0, 1, 0),
        5: (0.5, 0, 0), 6: (1, 0.5, 0), 7: (0.5, 1, 0), 8: (0, 0.5, 0), 9: (0.5, 0.5, 0),
    }
    subdiv = _build_msh41(
        pts_sub,
        [
            (1, 1, 1, [
                (1, [1, 5]), (2, [5, 2]), (3, [2, 6]), (4, [6, 3]),
                (5, [3, 7]), (6, [7, 4]), (7, [4, 8]), (8, [8, 1]),
            ]),
            (2, 1, 2, [
                (9, [1, 5, 9]), (10, [5, 2, 9]), (11, [2, 6, 9]), (12, [6, 3, 9]),
                (13, [3, 7, 9]), (14, [7, 4, 9]), (15, [4, 8, 9]), (16, [8, 1, 9]),
            ]),
        ],
    ).replace("3 1 0 9", "2 1 0 9")
    p_g, p_s = tmp_path / "g1d.msh", tmp_path / "s1d.msh"
    p_g.write_text(good)
    p_s.write_text(subdiv)
    assert mesh_equiv.mesh_equivalent("out.msh", p_g, p_s)


def test_aud006_msh41_parametric_missing_uv_and_entity_coverage(tmp_path):
    """AUD-006: MSH 4.1 blocks flagged parametric=1 must carry exact 3+entityDim finite coords and entity parity."""
    base = _build_msh41(
        {1: (0, 0, 0), 2: (1, 0, 0), 3: (1, 1, 0), 4: (0, 1, 0)},
        [(2, 1, 2, [(1, [1, 2, 3]), (2, [1, 3, 4])])],
        entities="0 0 1 0\n1 0 0 0 1 1 0 0 0",
    ).replace("3 1 0 4", "2 1 1 4")
    with_uv = base
    for uv in ("0 0", "1 0", "1 1", "0 1"):
        with_uv = with_uv.replace(f"\n{uv} 0\n", f"\n{uv} 0 {uv}\n")
    res = _run_grade(
        tmp_path / "aud6", "algo", "param", with_uv, base,
        cmd="$GMSH model.geo -2 -save_parametric",
    )
    assert res["score"] == 0.0 and "out.msh" in res["failed"], res

    p_uv = tmp_path / "uv.msh"
    p_uv.write_text(with_uv)
    pm = mesh_equiv.parse_mesh("out.msh", p_uv)
    assert pm is not None and pm.valid and pm.has_parametric and (2, 1) in pm.parametric_entities


def test_qa01_msh1_su2_and_generated_mesh_eligibility(tmp_path):
    """QA-01: MSH 1.0 and SU2 parsers support mesh equivalence; generated mutate/post/f_post/f_mesh cases are eligible."""
    msh1_a = (
        "$NOD\n4\n1 0 0 0\n2 1 0 0\n3 1 1 0\n4 0 1 0\n$ENDNOD\n"
        "$ELM\n2\n1 2 0 1 3 1 2 3\n2 2 0 1 3 1 3 4\n$ENDELM\n"
    )
    msh1_b = (
        "$NOD\n4\n1 0 0 0\n2 1 0 0\n3 1 1 0\n4 0 1 0\n$ENDNOD\n"
        "$ELM\n2\n1 2 0 1 3 1 2 4\n2 2 0 1 3 2 3 4\n$ENDELM\n"
    )
    p1a, p1b = tmp_path / "a.msh", tmp_path / "b.msh"
    p1a.write_text(msh1_a)
    p1b.write_text(msh1_b)
    assert mesh_equiv.mesh_equivalent("out.msh", p1a, p1b)

    su2_a = (
        "NDIME= 2\nNELEM= 2\n5 0 1 2 0\n5 0 2 3 1\n"
        "NPOIN= 4\n0 0 0\n1 0 1\n1 1 2\n0 1 3\n"
        "NMARK= 1\nMARKER_TAG= bot\nMARKER_ELEMS= 1\n3 0 1\n"
    )
    su2_b = (
        "NDIME= 2\nNELEM= 2\n5 0 1 3 0\n5 1 2 3 1\n"
        "NPOIN= 4\n0 0 0\n1 0 1\n1 1 2\n0 1 3\n"
        "NMARK= 1\nMARKER_TAG= bot\nMARKER_ELEMS= 1\n3 0 1\n"
    )
    ps1, ps2 = tmp_path / "a.su2", tmp_path / "b.su2"
    ps1.write_text(su2_a)
    ps2.write_text(su2_b)
    assert mesh_equiv.mesh_equivalent("out.su2", ps1, ps2)

    # Eligibility checks for mutate, post, f_mesh/per_api_getperiodic, f_mesh/emb_api_getembedded
    c_mut = tmp_path / "cases" / "mutate" / "t1_undefvar"
    c_mut.mkdir(parents=True)
    (c_mut / "cmd").write_text("$GMSH t1.geo -3 -nopopup -o out.msh\n")
    assert mesh_equiv.allows_mesh_equivalence(c_mut, "out.msh")

    c_per = tmp_path / "cases" / "f_mesh" / "per_api_getperiodic"
    c_per.mkdir(parents=True)
    (c_per / "cmd").write_text("python3 case.py -nopopup\n")
    assert mesh_equiv.allows_mesh_equivalence(c_per, "out.msh")

    c_tf = tmp_path / "cases" / "f_mesh" / "per3d_transfinite"
    c_tf.mkdir(parents=True)
    (c_tf / "cmd").write_text("python3 case.py -nopopup\n")
    assert not mesh_equiv.allows_mesh_equivalence(c_tf, "out.msh")


def test_qa02_spatial_density_rejects_shifted_refinement_ball(tmp_path):
    """QA-02: identical global counts with refinement moved from X=0.2 to X=0.8 must fail mesh_equivalent."""
    def _grid_with_refined_strip(fine_x_range: tuple[float, float]) -> str:
        # Build a valid conforming structured-like 2D triangulation on [0,1]x[0,1] where
        # one x-strip has fine columns and the rest is coarse -> identical total counts!
        if fine_x_range[0] < 0.5:
            xs = [0.0 + i * 0.02 for i in range(11)] + [0.4, 0.7, 1.0]  # 13 cols: 10 in [0,0.2]
        else:
            xs = [0.0, 0.3, 0.6] + [0.8 + i * 0.02 for i in range(11)]  # 13 cols: 10 in [0.8,1.0]
        ys = [0.0 + j * 0.1 for j in range(11)]  # 10 rows -> 13*10*2 = 260 tris
        nodes = {}
        nx = len(xs)
        for j, y in enumerate(ys):
            for i, x in enumerate(xs):
                nodes[j * nx + i + 1] = (x, y, 0.0)
        tris = []
        tid = 1
        for j in range(len(ys) - 1):
            for i in range(nx - 1):
                n00 = j * nx + i + 1
                n10 = n00 + 1
                n01 = (j + 1) * nx + i + 1
                n11 = n01 + 1
                tris.append((tid, [n00, n10, n11]))
                tid += 1
                tris.append((tid, [n00, n11, n01]))
                tid += 1
        return _build_msh41(nodes, [(2, 1, 2, tris)]).replace(f"3 1 0 {len(nodes)}", f"2 1 0 {len(nodes)}")

    p_left = tmp_path / "left.msh"
    p_right = tmp_path / "right.msh"
    p_left.write_text(_grid_with_refined_strip((0.0, 0.2)))
    p_right.write_text(_grid_with_refined_strip((0.8, 1.0)))
    assert mesh_equiv.mesh_equivalent("out.msh", p_left, p_left)
    assert not mesh_equiv.mesh_equivalent("out.msh", p_left, p_right)


def test_qa05_and_aud008_log_requires_banners_summary_and_plausible_counts(tmp_path):
    """QA-05 & AUD-008: deleting Running/Started/Stopped/count summary or inflating counts must fail."""
    gold_log_txt = (
        "Info    : Running '/opt/gold/bin/gmsh case.geo -3 -nopopup -o out.msh' [Gmsh 4.15.2, 1 node, max. 1 thread]\n"
        "Info    : Started on Wed Dec 24 10:00:00 2026\n"
        "Info    : Reading 'case.geo'...\n"
        "Info    : Done reading 'case.geo'\n"
        "Info    : Meshing 1D...\n"
        "Info    : Done meshing 1D (Wall 0.001s, CPU 0.001s)\n"
        "Info    : Meshing 2D...\n"
        "Info    : Done meshing 2D (Wall 0.002s, CPU 0.002s)\n"
        "Info    : Meshing 3D...\n"
        "Info    : Done meshing 3D (Wall 0.003s, CPU 0.003s)\n"
        "Info    : 8 nodes 17 elements\n"
        "Info    : Writing 'out.msh'...\n"
        "Info    : Done writing 'out.msh'\n"
        "Info    : Stopped on Wed Dec 24 10:00:01 2026 (From start: Wall 0.01s, CPU 0.01s)\n"
    )
    cube = _cube_5tet_msh()
    # Valid independent mesher log with slightly different counts -> PASSES
    cand_ok = gold_log_txt.replace("8 nodes 17 elements", "9 nodes 19 elements")
    res_ok = _run_grade(tmp_path / "log_ok", "algo", "t5", cube, cube, gold_log_txt, cand_ok)
    assert res_ok["score"] == 1.0 and res_ok["failed"] == [], res_ok

    # Deleting each required line -> MUST FAIL
    for drop_sub in ("Running '", "Started on", "Stopped on", "8 nodes 17 elements"):
        cand_drop = "\n".join(ln for ln in gold_log_txt.splitlines() if drop_sub not in ln) + "\n"
        res_d = _run_grade(tmp_path / f"drop_{abs(hash(drop_sub))}", "algo", "t5", cube, cube, gold_log_txt, cand_drop)
        assert "<log>" in res_d["failed"] and res_d["score"] < 1.0, (drop_sub, res_d)

    # Arbitrarily inflated counts (AUD-008 Probe #16) -> MUST FAIL
    cand_inf = gold_log_txt.replace("8 nodes 17 elements", "8000000 nodes 17000000 elements")
    res_i = _run_grade(tmp_path / "log_inf", "algo", "t5", cube, cube, gold_log_txt, cand_inf)
    assert "<log>" in res_i["failed"] and res_i["score"] < 1.0, res_i


def test_v6_aud001_surface_orientation_inconsistent_flip_rejected(tmp_path):
    """v6 AUD-001: reversing every second triangle on a planar MSH surface must fail mesh_equivalent."""
    p = Path(__file__).resolve().parents[1] / "tests/verifier/harvest/features/io/mshread_sp_41a/in.msh"
    s = p.read_text()
    a, b = s.split("2 1 2 186\n", 1)
    lines = b.splitlines(True)
    for idx in range(0, 186, 2):
        t, u, v, w = lines[idx].split()
        lines[idx] = f"{t} {u} {w} {v}\n"
    q = tmp_path / "flipped.msh"
    q.write_text(a + "2 1 2 186\n" + "".join(lines))
    assert mesh_equiv.mesh_equivalent("out.msh", p, p)
    assert not mesh_equiv.mesh_equivalent("out.msh", p, q)


def test_v6_aud002_swapped_opposite_cad_boundary_curves_rejected(tmp_path):
    """v6 AUD-002: swapping opposite CAD curve element blocks sharing a physical tag must fail."""
    p = Path(__file__).resolve().parents[1] / "tests/verifier/harvest/features/io/mshread_sp_41a/in.msh"
    s = p.read_text()
    swapped = s.replace("1 2 1 15\n", "1 4 1 15\n").replace("1 4 1 15\n21 ", "1 2 1 15\n21 ")
    q = tmp_path / "swapped_curves.msh"
    q.write_text(swapped)
    assert not mesh_equiv.mesh_equivalent("out.msh", p, q)


def test_v6_aud003_zero_filled_parametric_uv_rejected(tmp_path):
    """v6 AUD-003: zeroing curve/surface UV parameters (or surface UVs alone) must fail."""
    p = Path(__file__).resolve().parents[1] / "tests/verifier/harvest/features/io/mshread_sp_41a/in.msh"
    lines = p.read_text().splitlines(True)
    # 1. Zero all parametric curve & surface coords
    l_all = list(lines)
    i = l_all.index("$Nodes\n") + 2
    for _ in range(9):
        d, _tag, param, k = map(int, l_all[i].split())
        i += 1 + k
        if param:
            for j in range(i, i + k):
                l_all[j] = " ".join(l_all[j].split()[:3] + ["0"] * d) + "\n"
        i += k
    q_all = tmp_path / "zero_all.msh"
    q_all.write_text("".join(l_all))
    assert not mesh_equiv.mesh_equivalent("out.msh", p, q_all)

    # 2. Zero ONLY the 2D surface UV pairs (Probe #20)
    l_surf = list(lines)
    i = l_surf.index("$Nodes\n") + 2
    for _ in range(9):
        d, _tag, param, k = map(int, l_surf[i].split())
        i += 1 + k
        if param and d == 2:
            for j in range(i, i + k):
                l_surf[j] = " ".join(l_surf[j].split()[:3] + ["0", "0"]) + "\n"
        i += k
    q_surf = tmp_path / "zero_surf.msh"
    q_surf.write_text("".join(l_surf))
    assert not mesh_equiv.mesh_equivalent("out.msh", p, q_surf)


def test_v6_aud004_binary_msh3_renumbering_and_medit_mesh(tmp_path):
    """v6 AUD-004 & coverage/AUD-02: binary MSH 3 parses and accepts permitted element renumbering,
    rejects corrupted connectivity, and Medit .mesh supports semantic equivalence."""
    p = Path(__file__).resolve().parents[1] / "tests/verifier/harvest/features/io/mshread_sp_3b/in.msh"
    raw = p.read_bytes()
    idx = raw.index(b"$Elements\n221\n") + len(b"$Elements\n221\n")
    # Reverse element IDs of the first 186 28-byte triangles (Probe #21)
    renum = (
        raw[:idx]
        + b"".join((221 - k).to_bytes(4, "little") + raw[idx + 28 * k + 4 : idx + 28 * k + 28] for k in range(186))
        + raw[idx + 5208 :]
    )
    q = tmp_path / "renum_3b.msh"
    q.write_bytes(renum)
    pm = mesh_equiv.parse_mesh("out.msh", p)
    assert pm is not None and pm.valid, pm.errors if pm else None
    assert mesh_equiv.mesh_equivalent("out.msh", p, q)

    # Corrupted node ref in binary MSH 3 must fail
    bad = bytearray(raw)
    bad[idx + 16 : idx + 20] = (999999).to_bytes(4, "little")
    q_bad = tmp_path / "bad_3b.msh"
    q_bad.write_bytes(bytes(bad))
    assert not mesh_equiv.mesh_equivalent("out.msh", p, q_bad)

    # Medit .mesh diagonal flip passes
    med_a = (
        "MeshVersionFormatted 2\nDimension 3\nVertices\n4\n"
        "0 0 0 1\n1 0 0 2\n1 1 0 3\n0 1 0 4\n"
        "Triangles\n2\n1 2 3 1\n1 3 4 1\nEnd\n"
    )
    med_b = (
        "MeshVersionFormatted 2\nDimension 3\nVertices\n4\n"
        "0 0 0 1\n1 0 0 2\n1 1 0 3\n0 1 0 4\n"
        "Triangles\n2\n1 2 4 1\n2 3 4 1\nEnd\n"
    )
    ma, mb = tmp_path / "a.mesh", tmp_path / "b.mesh"
    ma.write_text(med_a)
    mb.write_text(med_b)
    assert mesh_equiv.mesh_equivalent("out.mesh", ma, mb)


def test_v6_aud005_per_output_transfinite_and_mixed_transfinite_and_svg_render(tmp_path):
    """v6 AUD-005, coverage/AUD-02, coverage/AUD-03: per-output transfinite scoping, mixed
    structured/unstructured eligibility, f_io generated mesh eligibility, and SVG mesh render equivalence."""
    import shutil

    task = Path(__file__).resolve().parents[1]
    c_cmp = tmp_path / "f_mesh" / "cmp_curve"
    shutil.copytree(task / "tests/verifier/harvest/features/mesh/cmp_curve", c_cmp)
    assert mesh_equiv.allows_mesh_equivalence(c_cmp, "v_cmp_curve.msh")
    assert mesh_equiv.allows_mesh_equivalence(c_cmp, "v_cmp_naca_curves.msh")

    c_mix = tmp_path / "f_mesh" / "qqs_geo_kernel_transfinite_mix"
    shutil.copytree(task / "tests/verifier/harvest/features/mesh/qqs_geo_kernel_transfinite_mix", c_mix)
    assert mesh_equiv.allows_mesh_equivalence(c_mix, "out.msh")

    c_med_ho = tmp_path / "f_io" / "med_highorder_readback"
    shutil.copytree(task / "tests/verifier/harvest/features/io/med_highorder_readback", c_med_ho)
    assert mesh_equiv.allows_mesh_equivalence(c_med_ho, "out.msh")

    # Pure transfinite cases still stay strictly False
    c_tf = tmp_path / "f_mesh" / "tf_box"
    c_tf.mkdir(parents=True)
    (c_tf / "cmd").write_text("$GMSH box.geo -2 -o out.msh\n")
    (c_tf / "box.geo").write_text("Plane Surface(1) = {1};\nTransfinite Surface {1};\n")
    assert not mesh_equiv.allows_mesh_equivalence(c_tf, "out.msh")

    # SVG generated-mesh render equivalence: different interior diagonal passes, changed label or blank fails
    from compare import same_mesh_render_image

    svg_a = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="600pt" height="500pt" viewBox="0 0 600 500">'
        '<polygon fill="#ffffff" points="0,0 600,0 600,500 0,500"/>'
        '<polygon fill="#cccccc" stroke="#000000" points="100,100 500,100 500,400"/>'
        '<polygon fill="#cccccc" stroke="#000000" points="100,100 500,400 100,400"/>'
        '<text x="20" y="20">Mesh</text></svg>'
    )
    svg_b = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="600pt" height="500pt" viewBox="0 0 600 500">'
        '<polygon fill="#ffffff" points="0,0 600,0 600,500 0,500"/>'
        '<polygon fill="#cccccc" stroke="#000000" points="100,100 500,100 100,400"/>'
        '<polygon fill="#cccccc" stroke="#000000" points="500,100 500,400 100,400"/>'
        '<text x="20" y="20">Mesh</text></svg>'
    )
    svg_bad_lbl = svg_b.replace(">Mesh<", ">Wrong<")
    sa, sb, sbad = tmp_path / "a.svg", tmp_path / "b.svg", tmp_path / "bad.svg"
    sa.write_text(svg_a)
    sb.write_text(svg_b)
    sbad.write_text(svg_bad_lbl)
    assert same_mesh_render_image(sa, sb, ext=".svg")
    assert not same_mesh_render_image(sa, sbad, ext=".svg")

    # Visibility, opacity, white-on-white, and color palette tampering must all FAIL
    svg_opacity_zero = svg_b.replace('<polygon fill="#cccccc"', '<polygon opacity="0" fill="#cccccc"')
    svg_group_opacity_zero = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="600pt" height="500pt" viewBox="0 0 600 500">'
        '<polygon fill="#ffffff" points="0,0 600,0 600,500 0,500"/>'
        '<g opacity="0">'
        '<polygon fill="#cccccc" stroke="#000000" points="100,100 500,100 500,400"/>'
        '<polygon fill="#cccccc" stroke="#000000" points="500,100 500,400 100,400"/>'
        '</g><text x="20" y="20">Mesh</text></svg>'
    )
    svg_fill_stroke_op0 = svg_b.replace(
        'fill="#cccccc" stroke="#000000"',
        'style="fill:#cccccc;fill-opacity:0;stroke:#000000;stroke-opacity:0"',
    )
    svg_hidden = svg_b.replace('<polygon fill="#cccccc"', '<polygon visibility="hidden" fill="#cccccc"')
    svg_display_none = svg_b.replace('<polygon fill="#cccccc"', '<polygon display="none" fill="#cccccc"')
    svg_white_on_white = svg_b.replace('fill="#cccccc" stroke="#000000"', 'fill="white" stroke="#ffffff"')
    svg_wrong_color = svg_b.replace('fill="#cccccc" stroke="#000000"', 'fill="red" stroke="#ff0000"')
    for name, bad_svg in (
        ("op0", svg_opacity_zero),
        ("gop0", svg_group_opacity_zero),
        ("fsop0", svg_fill_stroke_op0),
        ("hidden", svg_hidden),
        ("dnone", svg_display_none),
        ("wow", svg_white_on_white),
        ("red", svg_wrong_color),
    ):
        p_bad = tmp_path / f"bad_{name}.svg"
        p_bad.write_text(bad_svg)
        assert not same_mesh_render_image(sa, p_bad, ext=".svg"), f"SVG tamper {name} unexpectedly passed!"


def test_v6_svg_full_canvas_triangles_not_background(tmp_path):
    """Two full-canvas stroke-free triangles spanning 0..600 x 0..500 must be treated as
    foreground mesh geometry (area <= 0.5 * canvas), not full-canvas background rects."""
    from compare import same_mesh_render_image

    tri_diag1 = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="600pt" height="500pt" viewBox="0 0 600 500">'
        '<rect x="0" y="0" width="600" height="500" fill="#ffffff"/>'
        '<polygon fill="#0000ff" stroke="none" points="0,0 600,0 600,500"/>'
        '<polygon fill="#0000ff" stroke="none" points="0,0 600,500 0,500"/>'
        '</svg>'
    )
    tri_diag2 = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="600pt" height="500pt" viewBox="0 0 600 500">'
        '<rect x="0" y="0" width="600" height="500" fill="#ffffff"/>'
        '<polygon fill="#0000ff" stroke="none" points="0,0 600,0 0,500"/>'
        '<polygon fill="#0000ff" stroke="none" points="600,0 600,500 0,500"/>'
        '</svg>'
    )
    tri_white = tri_diag2.replace('#0000ff', '#ffffff')
    tri_red = tri_diag2.replace('#0000ff', '#ff0000')
    p1, p2, pw, pr = tmp_path / "t1.svg", tmp_path / "t2.svg", tmp_path / "tw.svg", tmp_path / "tr.svg"
    p1.write_text(tri_diag1)
    p2.write_text(tri_diag2)
    pw.write_text(tri_white)
    pr.write_text(tri_red)
    assert same_mesh_render_image(p1, p2, ext=".svg")
    assert not same_mesh_render_image(p1, pw, ext=".svg")
    assert not same_mesh_render_image(p1, pr, ext=".svg")


def test_v6_final_aud002_msh22_swapped_curves(tmp_path):
    """AUD-002: MSH 2.2 without $Entities must still compare per-elementary-entity geometry."""
    task = Path(__file__).resolve().parents[1]
    p22 = task / "tests/verifier/harvest/features/io/mshread_sp_22a/in.msh"
    q22 = tmp_path / "swapped.msh"
    a, b = p22.read_text().split("$Elements\n")
    q22.write_text(
        a + "$Elements\n"
        + b.replace(" 1 2 5 2 ", " 1 2 5 X ").replace(" 1 2 5 4 ", " 1 2 5 2 ").replace(" 1 2 5 X ", " 1 2 5 4 ")
    )
    assert mesh_equiv.mesh_equivalent("out.msh", p22, p22)
    assert not mesh_equiv.mesh_equivalent("out.msh", p22, q22)


def test_v6_final_aud003_parametric_uv_permutation(tmp_path):
    """AUD-003: Save-parametric must pair UV values to XYZ coordinates, rejecting reversed/permuted UV."""
    task = Path(__file__).resolve().parents[1]
    p41 = task / "tests/verifier/harvest/features/io/mshread_sp_41a/in.msh"
    q41 = tmp_path / "rev_uv.msh"
    s = p41.read_text()
    i = s.index("2 1 1 74\n")
    a, bl = s[:i], s[i:].splitlines(True)
    rows = [x.split() for x in bl[75:149]]
    bl[75:149] = [" ".join(x[:3] + y[3:]) + "\n" for x, y in zip(rows, rows[::-1])]
    q41.write_text(a + "".join(bl))
    assert mesh_equiv.mesh_equivalent("out.msh", p41, p41)
    assert not mesh_equiv.mesh_equivalent("out.msh", p41, q41)


def test_v6_final_aud004_aud006_msh3_partitions_topo_and_physicals(tmp_path):
    """AUD-004 & AUD-006: MSH 3 ASCII/binary parse boundary lists before physicals, handle exclusive
    owners + positive ghost partition IDs, and pass ID-only renumbering on partitioned & 3D fixtures."""
    import struct

    base = Path(__file__).resolve().parents[1] / "tests/verifier/harvest/features/io"

    # AUD-004 positive: ID-only swap on partitioned binary MSH 3 (mshread_part2d_3b)
    p_p2d = base / "mshread_part2d_3b/in.msh"
    x = p_p2d.read_bytes()
    idx = x.index(b"$Elements\n221\n") + 14
    q_p2d = tmp_path / "part2d_swap.msh"
    q_p2d.write_bytes(x[:idx] + x[idx + 36:idx + 40] + x[idx + 4:idx + 36] + x[idx:idx + 4] + x[idx + 40:])
    pm_p2d = mesh_equiv.parse_mesh("out.msh", p_p2d)
    assert pm_p2d is not None and pm_p2d.valid, pm_p2d.errors if pm_p2d else None
    assert mesh_equiv.mesh_equivalent("out.msh", p_p2d, q_p2d)

    # AUD-004 positive + negative on multi-volume binary MSH 3 (mshread_topo_3b)
    p_topo = base / "mshread_topo_3b/in.msh"
    pm_topo = mesh_equiv.parse_mesh("out.msh", p_topo)
    assert pm_topo is not None and pm_topo.valid, pm_topo.errors if pm_topo else None
    xt = p_topo.read_bytes()
    el_pos = xt.index(b"$Elements\n")
    nl = xt.index(b"\n", el_pos + 10)
    pos = nl + 1
    # Locate first two tet records (type 4) and swap their element IDs (positive) vs corrupt a node (negative)
    tet_offsets: list[int] = []
    ne = int(xt[el_pos + 10:nl])
    for _ in range(ne):
        etag, etype, _ent, ndata = struct.unpack("<4i", xt[pos:pos + 16])
        if etype == 4:
            tet_offsets.append(pos)
            if len(tet_offsets) == 2:
                break
        pos += 16 + 4 * ndata
    assert len(tet_offsets) == 2
    o0, o1 = tet_offsets
    ba_swap = bytearray(xt)
    ba_swap[o0:o0 + 4], ba_swap[o1:o1 + 4] = xt[o1:o1 + 4], xt[o0:o0 + 4]
    q_topo_ok = tmp_path / "topo_swap.msh"
    q_topo_ok.write_bytes(bytes(ba_swap))
    assert mesh_equiv.mesh_equivalent("out.msh", p_topo, q_topo_ok)

    ba_bad = bytearray(xt)
    # Invert first tet by swapping its first two node IDs
    ba_bad[o0 + 16:o0 + 20], ba_bad[o0 + 20:o0 + 24] = xt[o0 + 20:o0 + 24], xt[o0 + 16:o0 + 20]
    q_topo_bad = tmp_path / "topo_bad.msh"
    q_topo_bad.write_bytes(bytes(ba_bad))
    assert not mesh_equiv.mesh_equivalent("out.msh", p_topo, q_topo_bad)

    # AUD-006: MSH 3 ASCII & binary physical group parsing & reassignment rejection
    for v in ("3a", "3b"):
        p3 = base / f"mshread_sp_{v}/in.msh"
        pm3 = mesh_equiv.parse_mesh("out.msh", p3)
        assert pm3 is not None and pm3.valid
        assert pm3.physical_stats[(2, 6)][0] == 186
        assert pm3.physical_stats[(1, 5)][0] == 35
        q3 = tmp_path / f"sp_{v}_reassigned.msh"
        q3.write_bytes(p3.read_bytes().replace(b" 1 5 \n", b" 1 8 \n"))
        assert not mesh_equiv.mesh_equivalent("out.msh", p3, q3)


def test_v6_final_aud007_obj_and_ply2_equivalence(tmp_path):
    """AUD-007: Generated OBJ and PLY2 meshes tolerate node renumbering & face reordering while
    rejecting corrupted connectivity / missing groups; fixed-input conversions remain strict."""
    p22 = Path(__file__).resolve().parents[1] / "tests/verifier/harvest/features/io/mshread_sp_22a/in.msh"
    x22 = p22.read_text()
    v_list = [" ".join(ln.split()[1:4]) for ln in x22.split("$ParametricNodes\n114\n")[1].splitlines()[:114]]
    f_list = [ln.split()[-3:] for ln in x22.split("$Elements\n221\n")[1].splitlines()[35:221]]
    for ext in ("obj", "ply2"):
        is_obj = ext == "obj"
        p_fwd = tmp_path / f"fwd.{ext}"
        p_rev = tmp_path / f"rev.{ext}"
        p_bad = tmp_path / f"bad.{ext}"
        for k, out_p in ((1, p_fwd), (-1, p_rev)):
            grp = "g Surface1\n" if is_obj else ""
            out_p.write_text(
                ("" if is_obj else "114\n186\n")
                + "".join(("v " if is_obj else "") + sv + "\n" for sv in v_list[::k])
                + grp
                + "".join(
                    ("f " if is_obj else "3 ")
                    + " ".join(str((int(vi) - 1 if k == 1 else 114 - int(vi)) + (1 if is_obj else 0)) for vi in tf)
                    + "\n"
                    for tf in (f_list if k == 1 else f_list[::-1])
                )
            )
        # Drop last face (corrupted connectivity / missing triangle)
        bad_lines = p_fwd.read_text().splitlines()[:-1]
        if not is_obj:
            bad_lines[1] = "185"
        p_bad.write_text("\n".join(bad_lines) + "\n")

        c_fmt = tmp_path / "fmt" / f"{ext}_t1"
        c_fmt.mkdir(parents=True, exist_ok=True)
        c_io = tmp_path / "f_io" / f"read_{ext}"
        c_io.mkdir(parents=True, exist_ok=True)
        assert mesh_equiv.allows_mesh_equivalence(c_fmt, f"out.{ext}")
        assert not mesh_equiv.allows_mesh_equivalence(c_io, f"out.{ext}")
        assert mesh_equiv.mesh_equivalent(f"out.{ext}", p_fwd, p_rev)
        assert not mesh_equiv.mesh_equivalent(f"out.{ext}", p_fwd, p_bad)

    # OBJ group rename must fail
    p_obj_grp = tmp_path / "bad_grp.obj"
    p_obj_grp.write_text((tmp_path / "fwd.obj").read_text().replace("g Surface1", "g OtherGroup"))
    assert not mesh_equiv.mesh_equivalent("out.obj", tmp_path / "fwd.obj", p_obj_grp)


def _make_grade_case_fixture(
    root: Path,
    family: str,
    name: str,
    gold_files: dict[str, bytes],
    cand_files: dict[str, bytes],
    *,
    gold_b_files: dict[str, bytes] | None = None,
    gold_c_files: dict[str, bytes] | None = None,
    rc: str = "0",
) -> Path:
    case_dir = root / "cases" / family / name
    case_dir.mkdir(parents=True, exist_ok=True)
    case_id = f"{family}__{name}"
    out = root / "out"
    for phase, files in (
        ("goldA", gold_files),
        ("goldB", gold_b_files if gold_b_files is not None else gold_files),
        ("goldC", gold_c_files if gold_c_files is not None else gold_files),
        ("cand", cand_files),
    ):
        pdir = out / phase / case_id
        (pdir / "files").mkdir(parents=True, exist_ok=True)
        (pdir / "rc").write_text(rc)
        (pdir / "time").write_text("0.1")
        (pdir / "log").write_bytes(b"")
        for fname, data in files.items():
            (pdir / "files" / fname).write_bytes(data)
    return case_dir


def test_grade_deduplicates_identical_gold_outputs(tmp_path, monkeypatch):
    """Identical goldA/goldB/goldC files are compared once, while distinct gold files are all tried."""
    import grade

    p22 = Path(__file__).resolve().parents[1] / "tests/verifier/harvest/features/io/mshread_sp_22a/in.msh"
    gold_bytes = p22.read_bytes()
    bad_cand = b"$MeshFormat\n2.2 0 8\n$EndMeshFormat\n$Nodes\n0\n$EndNodes\n$Elements\n0\n$EndElements\n"

    case_same = _make_grade_case_fixture(
        tmp_path, "fmt", "msh_dedup_same",
        {"out.msh": gold_bytes}, {"out.msh": bad_cand},
    )
    calls: list[Path] = []

    def fake_mesh_equiv(_name: str, gp: Path, _cp: Path) -> bool:
        calls.append(gp)
        return False

    monkeypatch.setattr(grade, "mesh_equivalent", fake_mesh_equiv)
    excluded = {"cases": set(), "components": {}}
    res_same = grade.grade_case(case_same, tmp_path / "out", excluded)
    assert res_same["status"] == "graded"
    assert res_same["score"] == 0.0
    assert len(calls) == 1

    # When goldB differs by a tiny numeric representation (still stable vs goldA via numbers_close),
    # both distinct gold outputs are checked while identical goldC is still deduplicated.
    alt_gold = gold_bytes.replace(b"\n2 0.1 ", b"\n2 0.10000000000001 ", 1)
    assert alt_gold != gold_bytes
    case_diff = _make_grade_case_fixture(
        tmp_path, "fmt", "msh_dedup_diff",
        {"out.msh": gold_bytes}, {"out.msh": bad_cand},
        gold_b_files={"out.msh": alt_gold},
        gold_c_files={"out.msh": gold_bytes},
    )
    calls.clear()
    res_diff = grade.grade_case(case_diff, tmp_path / "out", excluded)
    assert res_diff["status"] == "graded"
    assert res_diff["score"] == 0.0
    assert len(calls) == 2


def test_grade_compare_timeout_guard():
    """A hanging comparison trips SIGALRM and returns False cleanly without wedging grade.py."""
    import signal
    import time

    import grade

    prev = signal.getsignal(signal.SIGALRM)
    assert grade._run_with_alarm(1, lambda: (time.sleep(3), True)[1]) is False
    assert signal.getsignal(signal.SIGALRM) == prev
    assert grade._run_with_alarm(5, lambda: True) is True


def test_grade_all_cases_multiprocess_matches_serial(tmp_path):
    """ProcessPoolExecutor grading produces identical results to serial grade_case()."""
    import grade

    c1 = _make_grade_case_fixture(tmp_path, "cli", "ok_case", {"out.txt": b"hello\n"}, {"out.txt": b"hello\n"})
    c2 = _make_grade_case_fixture(tmp_path, "cli", "bad_case", {"out.txt": b"hello\n"}, {"out.txt": b"wrong\n"})
    c3 = _make_grade_case_fixture(tmp_path, "cli", "excl_case", {"out.txt": b"hello\n"}, {"out.txt": b"wrong\n"})
    todo = [c1, c2, c3]
    excluded = {"cases": {"cli__excl_case"}, "components": {}}
    serial = [grade.grade_case(c, tmp_path / "out", excluded) for c in todo]
    parallel = grade._grade_all_cases(todo, tmp_path / "out", excluded, jobs=2)
    assert parallel == serial


def test_wrl_x3d_key_vtu_pvtu_and_ascii_export_equivalence(tmp_path):
    """Blocker 2: native parsers for .wrl, .x3d, .key, .vtu (ASCII & binary), .pvtu, .m/.matlab,
    .tochnog, .rad, .neu, and .celum accept renumbered/permuted meshes and reject corrupted ones."""
    import base64

    # 1. VRML97 (.wrl)
    wrl_gold = (
        "#VRML V2.0 utf8\n"
        "Shape { geometry IndexedFaceSet {\n"
        "  coord Coordinate { point [\n"
        "    0 0 0, 1 0 0, 1 1 0, 0 1 0\n"
        "  ] }\n"
        "  coordIndex [ 0, 1, 2, -1, 0, 2, 3, -1 ]\n"
        "} }\n"
    )
    wrl_perm = (
        "#VRML V2.0 utf8\n"
        "Shape { geometry IndexedFaceSet {\n"
        "  coord Coordinate { point [\n"
        "    0 1 0, 1 1 0, 1 0 0, 0 0 0\n"
        "  ] }\n"
        "  coordIndex [ 3, 1, 0, -1, 3, 2, 1, -1 ]\n"
        "} }\n"
    )
    wrl_bad = wrl_gold.replace("0, 2, 3, -1", "")  # missing second triangle
    wg, wp, wb = tmp_path / "g.wrl", tmp_path / "p.wrl", tmp_path / "b.wrl"
    wg.write_text(wrl_gold)
    wp.write_text(wrl_perm)
    wb.write_text(wrl_bad)
    assert mesh_equiv.mesh_equivalent("out.wrl", wg, wp)
    assert not mesh_equiv.mesh_equivalent("out.wrl", wg, wb)

    # 2. X3D (.x3d)
    x3d_gold = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<X3D profile="Interchange" version="3.3"><Scene><Shape>\n'
        '  <IndexedFaceSet coordIndex="0 1 2 -1 0 2 3 -1">\n'
        '    <Coordinate point="0 0 0 1 0 0 1 1 0 0 1 0"/>\n'
        '  </IndexedFaceSet>\n'
        '</Shape></Scene></X3D>\n'
    )
    x3d_perm = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<X3D profile="Interchange" version="3.3"><Scene><Shape>\n'
        '  <IndexedFaceSet coordIndex="3 1 0 -1 3 2 1 -1">\n'
        '    <Coordinate point="0 1 0 1 1 0 1 0 0 0 0 0"/>\n'
        '  </IndexedFaceSet>\n'
        '</Shape></Scene></X3D>\n'
    )
    x3d_bad = x3d_gold.replace("1 1 0", "2 1 0")
    x3d_xxe = '<!DOCTYPE foo [<!ENTITY xxe "bad">]>\n' + x3d_gold
    xg, xp, xb, xxe = tmp_path / "g.x3d", tmp_path / "p.x3d", tmp_path / "b.x3d", tmp_path / "xxe.x3d"
    xg.write_text(x3d_gold)
    xp.write_text(x3d_perm)
    xb.write_text(x3d_bad)
    xxe.write_text(x3d_xxe)
    assert mesh_equiv.mesh_equivalent("out.x3d", xg, xp)
    assert not mesh_equiv.mesh_equivalent("out.x3d", xg, xb)
    assert not mesh_equiv.mesh_equivalent("out.x3d", xg, xxe)

    # 3. LS-DYNA (.key) with degenerate-hex tet4 + shell tris
    key_gold = (
        "*KEYWORD\n*NODE\n"
        "1, 0, 0, 0\n2, 1, 0, 0\n3, 0, 1, 0\n4, 0, 0, 1\n"
        "*ELEMENT_SOLID\n1, 10, 1, 2, 3, 3, 4, 4, 4, 4\n"
        "*END\n"
    )
    key_perm = (
        "*KEYWORD\n*NODE\n"
        "10, 0, 0, 1\n20, 0, 1, 0\n30, 1, 0, 0\n40, 0, 0, 0\n"
        "*ELEMENT_SOLID\n5, 10, 40, 30, 20, 20, 10, 10, 10, 10\n"
        "*END\n"
    )
    key_inv = key_perm.replace("40, 30, 20, 20", "40, 20, 30, 30")  # inverted tet
    kg, kp, ki = tmp_path / "g.key", tmp_path / "p.key", tmp_path / "i.key"
    kg.write_text(key_gold)
    kp.write_text(key_perm)
    ki.write_text(key_inv)
    assert mesh_equiv.mesh_equivalent("out.key", kg, kp)
    assert not mesh_equiv.mesh_equivalent("out.key", kg, ki)

    # 4. VTU ASCII & Binary + PVTU
    vtu_gold = (
        '<VTKFile type="UnstructuredGrid" version="0.1" byte_order="LittleEndian">\n'
        '<UnstructuredGrid><Piece NumberOfPoints="4" NumberOfCells="2">\n'
        '  <Points><DataArray type="Float64" NumberOfComponents="3" format="ascii">'
        '0 0 0 1 0 0 1 1 0 0 1 0</DataArray></Points>\n'
        '  <Cells>\n'
        '    <DataArray type="Int32" Name="connectivity" format="ascii">0 1 2 0 2 3</DataArray>\n'
        '    <DataArray type="Int32" Name="offsets" format="ascii">3 6</DataArray>\n'
        '    <DataArray type="UInt8" Name="types" format="ascii">5 5</DataArray>\n'
        '  </Cells>\n'
        '</Piece></UnstructuredGrid></VTKFile>\n'
    )
    # Binary base64 VTU with split 4-byte header and reversed vertex order
    def _b64_arr(fmt: str, vals: list) -> str:
        payload = struct.pack(f"<{len(vals)}{fmt}", *vals)
        hdr = struct.pack("<I", len(payload))
        return base64.b64encode(hdr).decode() + base64.b64encode(payload).decode()

    vtu_bin = (
        '<VTKFile type="UnstructuredGrid" version="0.1" byte_order="LittleEndian">\n'
        '<UnstructuredGrid><Piece NumberOfPoints="4" NumberOfCells="2">\n'
        f'  <Points><DataArray type="Float64" NumberOfComponents="3" format="binary">'
        f'{_b64_arr("d", [0.0, 1.0, 0.0, 1.0, 1.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0])}</DataArray></Points>\n'
        '  <Cells>\n'
        f'    <DataArray type="Int32" Name="connectivity" format="binary">{_b64_arr("i", [3, 2, 1, 3, 1, 0])}</DataArray>\n'
        f'    <DataArray type="Int32" Name="offsets" format="binary">{_b64_arr("i", [3, 6])}</DataArray>\n'
        f'    <DataArray type="UInt8" Name="types" format="binary">{_b64_arr("B", [5, 5])}</DataArray>\n'
        '  </Cells>\n'
        '</Piece></UnstructuredGrid></VTKFile>\n'
    )
    vtu_bad = vtu_gold.replace("1 1 0", "5 5 0")
    vg, vb_ok, vb_bad = tmp_path / "g.vtu", tmp_path / "ok.vtu", tmp_path / "bad.vtu"
    vg.write_text(vtu_gold)
    vb_ok.write_text(vtu_bin)
    vb_bad.write_text(vtu_bad)
    assert mesh_equiv.mesh_equivalent("out.vtu", vg, vb_ok)
    assert not mesh_equiv.mesh_equivalent("out.vtu", vg, vb_bad)

    # PVTU combining sibling pieces
    pdir_g, pdir_c = tmp_path / "pvtu_g", tmp_path / "pvtu_c"
    pdir_g.mkdir()
    pdir_c.mkdir()
    (pdir_g / "p0.vtu").write_text(vtu_gold)
    (pdir_c / "p0.vtu").write_text(vtu_bin)
    pvtu_xml = '<VTKFile type="PUnstructuredGrid"><PUnstructuredGrid><Piece Source="p0.vtu"/></PUnstructuredGrid></VTKFile>\n'
    (pdir_g / "out.pvtu").write_text(pvtu_xml)
    (pdir_c / "out.pvtu").write_text(pvtu_xml)
    assert mesh_equiv.mesh_equivalent("out.pvtu", pdir_g / "out.pvtu", pdir_c / "out.pvtu")
    # Unsafe traversal piece path rejected
    (pdir_c / "evil.pvtu").write_text(pvtu_xml.replace("p0.vtu", "../g.vtu"))
    assert not mesh_equiv.mesh_equivalent("out.pvtu", pdir_g / "out.pvtu", pdir_c / "evil.pvtu")

    # 5. MATLAB (.m), Tochnog (.tochnog), Radioss (.rad), Gambit Neutral (.neu), CELUM (.celum_f/.celum_s)
    mat_g = "msh.POS = [\n0 0 0\n1 0 0\n1 1 0\n0 1 0\n];\nmsh.TRIANGLES = [\n1 2 3 1\n1 3 4 1\n];\n"
    mat_p = "msh.POS = [\n0 1 0\n1 1 0\n1 0 0\n0 0 0\n];\nmsh.TRIANGLES = [\n4 3 2 1\n4 2 1 1\n];\n"
    mg, mp = tmp_path / "g.m", tmp_path / "p.m"
    mg.write_text(mat_g)
    mp.write_text(mat_p)
    assert mesh_equiv.mesh_equivalent("out.m", mg, mp)

    toc_g = "node 1 0 0 0\nnode 2 1 0 0\nnode 3 1 1 0\nnode 4 0 1 0\nelement 1 -tria3 1 2 3\nelement 2 -tria3 1 3 4\n"
    toc_p = "node 10 0 1 0\nnode 20 1 1 0\nnode 30 1 0 0\nnode 40 0 0 0\nelement 5 -tria3 40 30 20\nelement 6 -tria3 40 20 10\n"
    tg, tp = tmp_path / "g.tochnog", tmp_path / "p.tochnog"
    tg.write_text(toc_g)
    tp.write_text(toc_p)
    assert mesh_equiv.mesh_equivalent("out.tochnog", tg, tp)

    rad_g = "#RADIOSS\n/NODE\n1 0 0 0\n2 1 0 0\n3 1 1 0\n4 0 1 0\n/SH3N/1\n1 1 2 3\n2 1 3 4\n/END\n"
    rad_p = "#RADIOSS\n/NODE\n11 0 1 0\n12 1 1 0\n13 1 0 0\n14 0 0 0\n/SH3N/1\n5 14 13 12\n6 14 12 11\n/END\n"
    rg, rp = tmp_path / "g.rad", tmp_path / "p.rad"
    rg.write_text(rad_g)
    rp.write_text(rad_p)
    assert mesh_equiv.mesh_equivalent("out.rad", rg, rp)

    neu_g = (
        "        CONTROL INFO 2.4.6\nENDOFSECTION\n"
        "   NODAL COORDINATES 2.4.6\n1 0 0 0\n2 1 0 0\n3 1 1 0\n4 0 1 0\nENDOFSECTION\n"
        "      ELEMENTS/CELLS 2.4.6\n1 3 3 1 2 3\n2 3 3 1 3 4\nENDOFSECTION\n"
    )
    neu_p = (
        "        CONTROL INFO 2.4.6\nENDOFSECTION\n"
        "   NODAL COORDINATES 2.4.6\n10 0 1 0\n20 1 1 0\n30 1 0 0\n40 0 0 0\nENDOFSECTION\n"
        "      ELEMENTS/CELLS 2.4.6\n5 3 3 40 30 20\n6 3 3 40 20 10\nENDOFSECTION\n"
    )
    ng, np_ = tmp_path / "g.neu", tmp_path / "p.neu"
    ng.write_text(neu_g)
    np_.write_text(neu_p)
    assert mesh_equiv.mesh_equivalent("out.neu", ng, np_)

    cdir_g, cdir_p = tmp_path / "cel_g", tmp_path / "cel_p"
    cdir_g.mkdir()
    cdir_p.mkdir()
    (cdir_g / "out.celum_s").write_text("4\n\n1 0 0 0\n2 1 0 0\n3 1 1 0\n4 0 1 0\n")
    (cdir_g / "out.celum_f").write_text("2\n\n1 3 1 2 3 0 0 0 0 0 0 0 0 0 0 0 0\n2 3 1 3 4 0 0 0 0 0 0 0 0 0 0 0 0\n")
    (cdir_p / "out.celum_s").write_text("4\n\n1 0 1 0\n2 1 1 0\n3 1 0 0\n4 0 0 0\n")
    (cdir_p / "out.celum_f").write_text("2\n\n1 3 4 3 2 0 0 0 0 0 0 0 0 0 0 0 0\n2 3 4 2 1 0 0 0 0 0 0 0 0 0 0 0 0\n")
    assert mesh_equiv.mesh_equivalent("out.celum_f", cdir_g / "out.celum_f", cdir_p / "out.celum_f")
    assert mesh_equiv.mesh_equivalent("out.celum_s", cdir_g / "out.celum_s", cdir_p / "out.celum_s")


def test_med_cgns_converter_routing_and_equivalence(tmp_path, monkeypatch):
    """Blocker 2: .med/.cgns/.wrl route through allows_mesh_equivalence for generated fmt cases,
    stay strict for read_*/renumber*, reject smuggled raw MSH, and validate via sandboxed Gmsh converter."""
    import os
    import sys

    # 1. Routing checks
    for cname, ext in (
        ("med_t1", ".med"), ("cgns_t1", ".cgns"), ("wrl_t1", ".wrl"),
        ("x3d_t1", ".x3d"), ("key_t1", ".key"), ("vtu_t1", ".vtu"),
    ):
        c_gen = tmp_path / "cases" / "fmt" / cname
        c_gen.mkdir(parents=True, exist_ok=True)
        assert mesh_equiv.allows_mesh_equivalence(c_gen, f"out{ext}"), (cname, ext)

    for fam, cname, ext in (
        ("fmt", "read_med_t1_msh", ".msh"),
        ("fmt", "read_cgns_t1_msh", ".msh"),
        ("f_io", "med_plain_readback", ".med"),
        ("opt", "Mesh.Renumber_2_t1", ".med"),
    ):
        c_strict = tmp_path / "cases" / fam / cname
        c_strict.mkdir(parents=True, exist_ok=True)
        assert not mesh_equiv.allows_mesh_equivalence(c_strict, f"out{ext}"), (fam, cname)

    # 2. Fake gold Gmsh converter script that unwraps HDF5 magic + MSH4.1 payload into -o out.msh
    fake_gmsh = tmp_path / "fake_gmsh.py"
    fake_gmsh.write_text(
        f"#!{sys.executable}\n"
        "import pathlib, sys\n"
        "args = sys.argv[1:]\n"
        "inp = pathlib.Path(args[0]).read_bytes()\n"
        "out_p = pathlib.Path(args[args.index('-o') + 1])\n"
        "hdr = b'\\x89HDF\\r\\n\\x1a\\n'\n"
        "if not inp.startswith(hdr):\n"
        "    sys.exit(2)\n"
        "out_p.write_bytes(inp[len(hdr):])\n"
    )
    os.chmod(fake_gmsh, 0o755)
    monkeypatch.setenv("GMSH_GOLD_BIN", str(fake_gmsh))

    hdf_magic = b"\x89HDF\r\n\x1a\n"
    m5 = _cube_5tet_msh(tag_offset=0).encode()
    m6 = _cube_6tet_msh(tag_offset=100).encode()
    m_cav = _cube_5tet_msh(tag_offset=10, delete_center=True).encode()

    for ext in (".med", ".cgns"):
        pg = tmp_path / f"gold{ext}"
        pc_ok = tmp_path / f"cand_ok{ext}"
        pc_bad = tmp_path / f"cand_bad{ext}"
        pc_smuggle = tmp_path / f"cand_smuggle{ext}"
        pg.write_bytes(hdf_magic + m5)
        pc_ok.write_bytes(hdf_magic + m6)
        pc_bad.write_bytes(hdf_magic + m_cav)
        pc_smuggle.write_bytes(m5)  # raw MSH without HDF5 magic -> must fail!

        assert mesh_equiv.mesh_equivalent(f"out{ext}", pg, pc_ok), ext
        assert not mesh_equiv.mesh_equivalent(f"out{ext}", pg, pc_bad), ext
        assert not mesh_equiv.mesh_equivalent(f"out{ext}", pg, pc_smuggle), ext

    # 3. Missing gold Gmsh binary fails closed cleanly (returns None, no exception)
    monkeypatch.setenv("GMSH_GOLD_BIN", str(tmp_path / "nonexistent_gmsh"))
    assert mesh_equiv.parse_mesh("out.med", tmp_path / "gold.med") is None


def test_v48_cgns_saveall_and_entity_zone_order_invariance(tmp_path, monkeypatch):
    """v48: _convert_via_gmsh passes Mesh.SaveAll=1; and ignores MSH-synthetic $Entities/parametric
    zone tags across ASLR-reordered CGNS conversions while still rejecting shifted/corrupted meshes."""
    import os
    import sys

    fake_gmsh = tmp_path / "fake_gmsh_cgns.py"
    fake_gmsh.write_text(
        f"#!{sys.executable}\n"
        "import pathlib, sys\n"
        "args = sys.argv[1:]\n"
        "assert '-string' in args and 'Mesh.SaveAll=1;' in args, args\n"
        "inp = pathlib.Path(args[0]).read_bytes()\n"
        "out_p = pathlib.Path(args[args.index('-o') + 1])\n"
        "hdr = b'\\x89HDF\\r\\n\\x1a\\n'\n"
        "if not inp.startswith(hdr):\n"
        "    sys.exit(2)\n"
        "out_p.write_bytes(inp[len(hdr):])\n"
    )
    os.chmod(fake_gmsh, 0o755)
    monkeypatch.setenv("GMSH_GOLD_BIN", str(fake_gmsh))

    def _msh_with_entities(surf_tag: int, pt_order: list[tuple[int, float, float, float]], dx: float = 0.0) -> bytes:
        p_lines = "\n".join(f"{tag} {x + dx} {y} {z} 0" for tag, x, y, z in pt_order)
        return (
            "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
            "$Entities\n"
            f"4 0 1 0\n"
            f"{p_lines}\n"
            f"{surf_tag} {0.0 + dx} 0 0 {1.0 + dx} 1 0 0 0\n"
            "$EndEntities\n"
            "$Nodes\n"
            "1 4 1 4\n"
            f"2 {surf_tag} 0 4\n"
            "1\n2\n3\n4\n"
            f"{0.0 + dx} 0 0\n{1.0 + dx} 0 0\n{1.0 + dx} 1 0\n{0.0 + dx} 1 0\n"
            "$EndNodes\n"
            "$Elements\n"
            "1 2 1 2\n"
            f"2 {surf_tag} 2 2\n"
            "1 1 2 3\n"
            "2 1 3 4\n"
            "$EndElements\n"
        ).encode()

    hdf = b"\x89HDF\r\n\x1a\n"
    gold_msh = _msh_with_entities(
        surf_tag=1,
        pt_order=[(1, 0, 0, 0), (2, 1, 0, 0), (3, 1, 1, 0), (4, 0, 1, 0)],
    )
    cand_reordered_msh = _msh_with_entities(
        surf_tag=42,
        pt_order=[(1, 1, 1, 0), (2, 0, 1, 0), (3, 0, 0, 0), (4, 1, 0, 0)],
    )
    cand_shifted_msh = _msh_with_entities(
        surf_tag=42,
        pt_order=[(1, 1, 1, 0), (2, 0, 1, 0), (3, 0, 0, 0), (4, 1, 0, 0)],
        dx=0.5,
    )

    pg = tmp_path / "gold.cgns"
    pc_ok = tmp_path / "cand_ok.cgns"
    pc_bad = tmp_path / "cand_bad.cgns"
    pg.write_bytes(hdf + gold_msh)
    pc_ok.write_bytes(hdf + cand_reordered_msh)
    pc_bad.write_bytes(hdf + cand_shifted_msh)

    # Different discrete entity tags & point ordering must pass for .cgns
    assert mesh_equiv.mesh_equivalent("out.cgns", pg, pc_ok)
    # Shifted geometry must still fail!
    assert not mesh_equiv.mesh_equivalent("out.cgns", pg, pc_bad)
    # Raw .msh (without conversion) still enforces strict CAD $Entities matching!
    pg_m = tmp_path / "gold.msh"
    pc_m = tmp_path / "cand.msh"
    pg_m.write_bytes(gold_msh)
    pc_m.write_bytes(cand_reordered_msh)
    assert not mesh_equiv.mesh_equivalent("out.msh", pg_m, pc_m)


def test_v48_first_tags_exact_start_and_f_io_createtopologymsh2_routing(tmp_path):
    """cf_d95af8d4: v_ren_first_tags.msh requires exact min_node_tag/min_elem_tag match (not >=);
    f_io partitioned CreateTopologyMsh2 case allows mesh equivalence while unpartitioned stays strict."""
    def _square_with_starts(n0: int, e0: int, perm_interior: bool = False) -> str:
        ntags = [n0, n0 + 1, n0 + 2, n0 + 3] if not perm_interior else [n0, n0 + 3, n0 + 1, n0 + 2]
        coords = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)]
        etags = [e0, e0 + 1] if not perm_interior else [e0 + 1, e0]
        return (
            "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
            f"$Nodes\n1 4 {min(ntags)} {max(ntags)}\n2 1 0 4\n"
            + "\n".join(str(t) for t in ntags) + "\n"
            + "\n".join(f"{x} {y} {z}" for x, y, z in coords) + "\n"
            "$EndNodes\n"
            f"$Elements\n1 2 {min(etags)} {max(etags)}\n2 1 2 2\n"
            f"{etags[0]} {ntags[0]} {ntags[1]} {ntags[2]}\n"
            f"{etags[1]} {ntags[0]} {ntags[2]} {ntags[3]}\n"
            "$EndElements\n"
        )

    pg = tmp_path / "g.msh"
    pc_exact = tmp_path / "c_exact.msh"
    pc_high_node = tmp_path / "c_high_node.msh"
    pc_high_elem = tmp_path / "c_high_elem.msh"
    pc_low_node = tmp_path / "c_low_node.msh"
    pg.write_text(_square_with_starts(1000, 500, perm_interior=False))
    pc_exact.write_text(_square_with_starts(1000, 500, perm_interior=True))
    pc_high_node.write_text(_square_with_starts(1001, 500))
    pc_high_elem.write_text(_square_with_starts(1000, 501))
    pc_low_node.write_text(_square_with_starts(999, 500))

    assert mesh_equiv.mesh_equivalent("v_ren_first_tags.msh", pg, pc_exact)
    assert not mesh_equiv.mesh_equivalent("v_ren_first_tags.msh", pg, pc_high_node)
    assert not mesh_equiv.mesh_equivalent("v_ren_first_tags.msh", pg, pc_high_elem)
    assert not mesh_equiv.mesh_equivalent("v_ren_first_tags.msh", pg, pc_low_node)

    # Routing check for f_io__mshopt_part2d_22a_createtopologymsh2_1 vs unpartitioned t1
    c_part = tmp_path / "cases" / "f_io" / "mshopt_part2d_22a_createtopologymsh2_1"
    c_part.mkdir(parents=True)
    (c_part / "cmd").write_text("$GMSH in.msh -0 -nopopup -setnumber Mesh.CreateTopologyMsh2 1 -format msh41 -o out_msh41.msh")
    assert mesh_equiv.allows_mesh_equivalence(c_part, "out_msh41.msh")

    c_unpart = tmp_path / "cases" / "f_io" / "mshopt_t1_22a_createtopologymsh2_1"
    c_unpart.mkdir(parents=True)
    (c_unpart / "cmd").write_text("$GMSH in.msh -0 -nopopup -setnumber Mesh.CreateTopologyMsh2 1 -format msh41 -o out_msh41.msh")
    assert not mesh_equiv.allows_mesh_equivalence(c_unpart, "out_msh41.msh")


def test_v49_mixed_structured_unstructured_rc3d_hybrid_pyramids(tmp_path):
    """cf_2f497cf1fba2: mixed structured/unstructured cases (like rc3d_hybrid_pyramids,
    ho3d_incomplete_mixed, opt_netgen_hybrid, ref_refine_hex_prism_pyr, hom_pyramid_hom) must
    allow mesh_equivalent while pure transfinite cases stay strict, and hybrid hex+pyr+tet
    equivalence must pass interior renumbering in the unstructured volume while rejecting broken
    hexes or broken quad-to-pyramid interfaces."""
    harvest = Path(__file__).resolve().parents[1] / "tests" / "verifier" / "harvest" / "features"

    # Mixed structured/unstructured shipped cases -> eligible for mesh_equivalent
    mixed_cases = [
        ("f_mesh", harvest / "mesh" / "rc3d_hybrid_pyramids", "out.msh"),
        ("f_mesh", harvest / "mesh" / "ho3d_incomplete_mixed", "out.msh"),
        ("f_mesh", harvest / "mesh" / "opt_netgen_hybrid", "out.msh"),
        ("f_mesh", harvest / "mesh" / "ref_refine_hex_prism_pyr", "out.msh"),
        ("f_occ", harvest / "occ" / "hom_pyramid_hom", "out.msh"),
        ("f_mesh", harvest / "mesh" / "vis_only_empty", "first.msh"),
        ("f_mesh", harvest / "mesh" / "vis_only_empty_api", "out.msh"),
    ]
    for fam, src_dir, comp in mixed_cases:
        c = tmp_path / "mixed" / fam / src_dir.name
        c.parent.mkdir(parents=True, exist_ok=True)
        import shutil

        shutil.copytree(src_dir, c)
        assert mesh_equiv.allows_mesh_equivalence(c, comp), f"{fam}__{src_dir.name} should allow mesh_equiv"

    # Purely structured/transfinite shipped cases -> stay strict
    strict_cases = [
        ("f_mesh", harvest / "mesh" / "tf_occ_auto", "out.msh"),
        ("f_mesh", harvest / "mesh" / "per3d_transfinite", "out.msh"),
        ("f_occ", harvest / "occ" / "transfinite_occ_box", "out.msh"),
        ("f_occ", harvest / "occ" / "hom_boxhole_hom_hex", "out.msh"),
    ]
    for fam, src_dir, comp in strict_cases:
        c = tmp_path / "strict" / fam / src_dir.name
        c.parent.mkdir(parents=True, exist_ok=True)
        import shutil

        shutil.copytree(src_dir, c)
        assert not mesh_equiv.allows_mesh_equivalence(c, comp), f"{fam}__{src_dir.name} must stay strict"

    # Single-.geo log override: if gold_log reports a non-transfinite mesher alongside Transfinite,
    # _case_has_transfinite_input returns False even if a .geo has Transfinite directives.
    c_log = tmp_path / "log_mixed" / "f_mesh" / "custom_hybrid"
    c_log.mkdir(parents=True)
    (c_log / "case.geo").write_text("Box(1)={0,0,0,1,1,1};\nTransfinite Surface{:};\nTransfinite Volume{:};\n")
    (c_log / "cmd").write_text("$GMSH case.geo -3 -nopopup -o out.msh\n")
    glog = tmp_path / "gold.log"
    glog.write_text(
        "Info    : Meshing surface 1 (Transfinite)\n"
        "Info    : Meshing volume 1 (Transfinite)\n"
        "Info    : Meshing volume 2 (Delaunay)\n"
    )
    assert not mesh_equiv._case_has_transfinite_input(c_log, glog, cmd=(c_log / "cmd").read_text(), comp_name="out.msh")

    # Build a conforming two-volume hybrid MSH 4.1 mesh matching rc3d_hybrid_pyramids:
    # Vol 1: [0,1]^3 single hex (type 5)
    # Vol 2: [1,2]x[0,1]^2 with 1 pyramid (type 7) on the x=1 quad interface + 10 tets (type 4)
    #        meeting at interior apex node (1.5, 0.5, 0.5).
    def _build_hybrid_msh(apex_tag: int = 13, vol2_elem_offset: int = 0, break_vol1_hex: bool = False, drop_pyramid: bool = False) -> str:
        # 12 box corners + 1 interior apex
        coords = {
            1: (0.0, 0.0, 0.0), 2: (1.0, 0.0, 0.0), 3: (1.0, 1.0, 0.0), 4: (0.0, 1.0, 0.0),
            5: (0.0, 0.0, 1.0), 6: (1.0, 0.0, 1.0), 7: (1.0, 1.0, 1.0), 8: (0.0, 1.0, 1.0),
            9: (2.0, 0.0, 0.0), 10: (2.0, 1.0, 0.0), 11: (2.0, 0.0, 1.0), 12: (2.0, 1.0, 1.0),
            apex_tag: (1.5, 0.5, 0.5),
        }
        ntags = sorted(coords)
        # 5 outer quad faces of Vol 1 + shared quad face at x=1 -> 6 quads on surf 1..6;
        # 5 outer faces of Vol 2 split into 10 triangles on surf 7..11 (for clean conformity with tets)
        surf_quads = [
            (1, (1, 4, 3, 2)),
            (2, (5, 6, 7, 8)),
            (3, (1, 2, 6, 5)),
            (4, (4, 8, 7, 3)),
            (5, (1, 5, 8, 4)),
            (6, (2, 3, 7, 6)),  # shared quad interface at x=1
        ]
        # 5 outer faces of Box 2 as outward-oriented triangles (10 tris)
        vol2_tris = [
            (2, 10, 9), (2, 3, 10),    # z=0
            (6, 11, 12), (6, 12, 7),   # z=1
            (2, 9, 11), (2, 11, 6),    # y=0
            (3, 7, 12), (3, 12, 10),   # y=1
            (9, 10, 12), (9, 12, 11),  # x=2
        ]
        blocks: list[tuple[int, int, int, list[tuple[int, tuple[int, ...]]]]] = []
        eid = 1
        # 2D quad boundary faces on surface entity 1
        q_elems = []
        for _, qn in surf_quads:
            q_elems.append((eid, qn))
            eid += 1
        blocks.append((2, 1, 3, q_elems))
        # 2D tri boundary faces on surface entity 2
        t_elems = []
        for tn in vol2_tris:
            t_elems.append((eid, tn))
            eid += 1
        blocks.append((2, 2, 2, t_elems))

        # Vol 1: 1 hex (or broken into 6 tets when break_vol1_hex=True)
        if not break_vol1_hex:
            blocks.append((3, 1, 5, [(eid, (1, 2, 3, 4, 5, 6, 7, 8))]))
            eid += 1
        else:
            # Replace hex with 6 tets (violating Vol 1 structured hex family)
            hex_tets = [
                (1, 2, 3, 7), (1, 3, 4, 7), (1, 4, 8, 7),
                (1, 8, 5, 7), (1, 5, 6, 7), (1, 6, 2, 7),
            ]
            blocks.append((3, 1, 4, [(eid + k, tn) for k, tn in enumerate(hex_tets)]))
            eid += len(hex_tets)

        # Vol 2: 1 pyramid on x=1 quad face (base (2,3,7,6), apex apex_tag) + 10 tets
        v2_eid = eid + vol2_elem_offset
        if not drop_pyramid:
            blocks.append((3, 2, 7, [(v2_eid, (2, 3, 7, 6, apex_tag))]))
            v2_eid += 1
        tet_list = []
        raw_tets = list(vol2_tris)
        if drop_pyramid:
            # Split the x=1 quad face into 2 tets instead of a pyramid -> breaks quad-hex conformity!
            raw_tets.extend([(2, 3, 7), (2, 7, 6)])
        for k, (a, b, c) in enumerate(raw_tets):
            if mesh_equiv._tet_signed_vol(coords[a], coords[b], coords[c], coords[apex_tag]) < 0.0:
                a, b = b, a
            tet_list.append((v2_eid + k, (a, b, c, apex_tag)))
        blocks.append((3, 2, 4, tet_list))

        all_eids = [e for _, _, _, elist in blocks for e, _ in elist]
        ebody = []
        for dim, etag, etype, elist in blocks:
            ebody.append(f"{dim} {etag} {etype} {len(elist)}")
            for e, ns in elist:
                ebody.append(f"{e} " + " ".join(str(n) for n in ns))

        return (
            "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
            f"$Nodes\n1 {len(ntags)} {min(ntags)} {max(ntags)}\n3 1 0 {len(ntags)}\n"
            + "\n".join(str(n) for n in ntags) + "\n"
            + "\n".join(f"{coords[n][0]} {coords[n][1]} {coords[n][2]}" for n in ntags) + "\n"
            "$EndNodes\n"
            f"$Elements\n{len(blocks)} {len(all_eids)} {min(all_eids)} {max(all_eids)}\n"
            + "\n".join(ebody) + "\n"
            "$EndElements\n"
        )

    pg = tmp_path / "hybrid_gold.msh"
    pc_renum = tmp_path / "hybrid_renum.msh"
    pc_nohex = tmp_path / "hybrid_nohex.msh"
    pc_nopyr = tmp_path / "hybrid_nopyr.msh"
    pg.write_text(_build_hybrid_msh(apex_tag=13, vol2_elem_offset=0))
    pc_renum.write_text(_build_hybrid_msh(apex_tag=99, vol2_elem_offset=500))
    pc_nohex.write_text(_build_hybrid_msh(apex_tag=13, break_vol1_hex=True))
    pc_nopyr.write_text(_build_hybrid_msh(apex_tag=13, drop_pyramid=True))

    assert mesh_equiv.mesh_equivalent("out.msh", pg, pc_renum)
    assert not mesh_equiv.mesh_equivalent("out.msh", pg, pc_nohex)
    assert not mesh_equiv.mesh_equivalent("out.msh", pg, pc_nopyr)


def test_v49_harvest_scripts_invariant_and_mirrored():
    """cf_ad702b4040d8 & full sweep: optimizer/mesh-metric scripts must not print raw
    1e-6-sensitive unstructured quality floats or raw unstructured node/element counts, and
    scripts/harvest must stay byte-identical to tests/verifier/harvest."""
    root = Path(__file__).resolve().parents[1]
    src_h = root / "scripts" / "harvest"
    dst_h = root / "tests" / "verifier" / "harvest"

    checked = [
        "features/mesh/opt_api_force_niter/case.py",
        "features/mesh/ho_api_optimize/case.py",
        "features/mesh/blext_api_second/case.py",
        "features/mesh/ref_api_split_quads/case.py",
        "features/mesh/vis_only_empty_api/case.py",
        "features/mesh/bl2d_api_naca/case.py",
        "features/occ/api_occ_mesh_setsize_sync/case.py",
        "features/occ/api_physicals_and_mesh_on_occ/case.py",
        "features/numeric/api_entities/api_entities.py",
        "features/numeric/api_misc_extra/api_misc_extra.py",
        "features/numeric/distance_pde_2d/distance.py",
        "features/numeric/distance_pde_3d/distance.py",
        "features/io/cgns_view_write_read/case.py",
        "features/io/med_fields_write_read/case.py",
        "api/api_fields.py",
        "api/api_misc.py",
        "api/api_view.py",
        "gen_cases.py",
    ]
    for rel in checked:
        assert (src_h / rel).read_bytes() == (dst_h / rel).read_bytes(), f"mirror drift in {rel}"

    opt_txt = (dst_h / "features/mesh/opt_api_force_niter/case.py").read_text()
    assert '"General.Terminal", 0' in opt_txt
    assert "%.5f" not in opt_txt
    ho_txt = (dst_h / "features/mesh/ho_api_optimize/case.py").read_text()
    assert '"General.Terminal", 0' in ho_txt
    assert "%.6f" not in ho_txt
    fields_txt = (dst_h / "api/api_fields.py").read_text()
    assert 'call("nodes", m.mesh.getNodes)' not in fields_txt


def _build_msh40_binary(
    node_tags: list[int],
    coords: list[tuple[float, float, float]],
    tris: list[tuple[int, int, int, int]],
    *,
    ver_str: str = "4.0",
    phys_tag: int = 10,
) -> bytes:
    """Build a valid binary MSH 4.0 file matching `compare.py:290-330`."""
    import struct

    out = bytearray()
    out += f"$MeshFormat\n{ver_str} 1 8\n".encode("ascii")
    out += struct.pack("<i", 1) + b"\n$EndMeshFormat\n"
    out += f'$PhysicalNames\n1\n2 {phys_tag} "surf"\n$EndPhysicalNames\n'.encode("ascii")

    # $Entities: 4 points, 0 curves, 1 surface, 0 volumes (6 doubles even on dim 0 in MSH 4.0)
    out += b"$Entities\n"
    out += struct.pack("<4Q", 0, 0, 1, 0)
    out += struct.pack("<i6dQ", 1, 0.0, 0.0, 0.0, 1.0, 1.0, 0.0, 1)
    out += struct.pack("<i", phys_tag)
    out += struct.pack("<Q", 0)
    out += b"\n$EndEntities\n"

    # $Nodes: 2 size_t (numBlocks, totalNodes), block (entityTag, entityDim, param, numNodes),
    # interleaved (int32 tag, 3 doubles)
    out += b"$Nodes\n"
    out += struct.pack("<2Q", 1, len(node_tags))
    out += struct.pack("<3iQ", 1, 2, 0, len(node_tags))
    for tag, (x, y, z) in zip(node_tags, coords):
        out += struct.pack("<i3d", tag, x, y, z)
    out += b"\n$EndNodes\n"

    # $Elements: 2 size_t (numBlocks, totalElems), block (entityTag, entityDim, elemType, numElems),
    # (1 + 3) int32 per triangle
    out += b"$Elements\n"
    out += struct.pack("<2Q", 1, len(tris))
    out += struct.pack("<3iQ", 1, 2, 2, len(tris))
    for etag, n0, n1, n2 in tris:
        out += struct.pack("<4i", etag, n0, n1, n2)
    out += b"\n$EndElements\n"
    return bytes(out)


def test_v50_msh40_binary_renumbered_equivalence(tmp_path):
    """cf_88ead1e85a11: binary MSH 4.0 parser handles permitted node/element renumbering and
    independent triangulation while strictly enforcing format version, physical groups, and geometry."""
    sq_coords = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0)]
    gold_b = _build_msh40_binary([1, 2, 3, 4], sq_coords, [(1, 1, 2, 3), (2, 1, 3, 4)])
    # Renumbered node tags + element tags + flipped interior diagonal of the same unit square
    cand_b = _build_msh40_binary([101, 102, 103, 104], sq_coords, [(501, 101, 102, 104), (502, 102, 103, 104)])
    # Wrong physical tag
    bad_phys_b = _build_msh40_binary([101, 102, 103, 104], sq_coords, [(501, 101, 102, 104), (502, 102, 103, 104)], phys_tag=99)
    # Wrong geometry (2x1 rectangle)
    bad_geo_b = _build_msh40_binary(
        [1, 2, 3, 4], [(0.0, 0.0, 0.0), (2.0, 0.0, 0.0), (2.0, 1.0, 0.0), (0.0, 1.0, 0.0)],
        [(1, 1, 2, 3), (2, 1, 3, 4)],
    )

    p_gold = tmp_path / "gold.msh"
    p_cand = tmp_path / "cand.msh"
    p_bad_phys = tmp_path / "bad_phys.msh"
    p_bad_geo = tmp_path / "bad_geo.msh"
    p_gold.write_bytes(gold_b)
    p_cand.write_bytes(cand_b)
    p_bad_phys.write_bytes(bad_phys_b)
    p_bad_geo.write_bytes(bad_geo_b)

    pm_g = mesh_equiv.parse_mesh("out.msh", p_gold)
    assert pm_g is not None and pm_g.valid
    assert pm_g.fmt_key == ("msh", "4.0", 1, 8)
    assert compare.msh_close(gold_b, cand_b) is False
    assert mesh_equiv.mesh_equivalent("out.msh", p_gold, p_cand) is True
    assert mesh_equiv.mesh_equivalent("out.msh", p_gold, p_bad_phys) is False
    assert mesh_equiv.mesh_equivalent("out.msh", p_gold, p_bad_geo) is False


def test_v50_all_img_fmts_render_equivalence_allowed(tmp_path):
    """cf_445f4e342d51: every scored raster/vector image format in IMG_FMTS enables mesh-aware
    render equivalence on freshly meshed unstructured scenes (`t5mesh`, `t16mesh`) and stays strict
    on pure-geometry scenes (`t1geo`)."""
    render_fmts = [
        "png", "jpg", "ppm", "gif", "svg", "pdf", "eps", "ps", "pgf", "yuv",
        "bmp", "tga", "pnm", "pgm", "svgz", "epsz",
    ]
    gui_dir = tmp_path / "gui"
    for fmt in render_fmts:
        c_mesh = gui_dir / f"print_{fmt}_t5mesh"
        c_geo = gui_dir / f"print_{fmt}_t1geo"
        c_mesh.mkdir(parents=True, exist_ok=True)
        c_geo.mkdir(parents=True, exist_ok=True)
        assert mesh_equiv.allows_mesh_render_equivalence(c_mesh, f"out.{fmt}") is True, fmt
        assert mesh_equiv.allows_mesh_render_equivalence(c_geo, f"out.{fmt}") is False, fmt


def test_v51_suffixless_cli_formats_mesh_equivalence(tmp_path):
    """cf_08ec979c52cd: suffix-less `-format <fmt> -o out_<fmt>` outputs in `f_geo/cli_formats`
    enable mesh equivalence and parse cleanly for renumbered meshes while rejecting wrong formats."""
    c_cli = tmp_path / "f_geo" / "cli_formats"
    c_cli.mkdir(parents=True)
    (c_cli / "cmd").write_text(
        'for f in auto msh1 msh2 msh22 msh3 msh40 msh41 msh unv vtk stl off obj; do '
        '$GMSH t1.geo -2 -format $f -nopopup -o out_$f > /dev/null 2>&1; done\n'
    )
    for out_name in ("out_msh41", "out_msh22", "out_auto", "out_vtk", "out_stl", "out_off"):
        assert mesh_equiv.allows_mesh_equivalence(c_cli, out_name) is True, out_name
    assert mesh_equiv.allows_mesh_equivalence(c_cli, "notes") is False

    msh_gold = (
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$Entities\n0 0 1 0\n1 0 0 0 1 1 0 0 0\n$EndEntities\n"
        "$Nodes\n1 4 1 4\n2 1 0 4\n1\n2\n3\n4\n"
        "0 0 0\n1 0 0\n1 1 0\n0 1 0\n$EndNodes\n"
        "$Elements\n1 2 1 2\n2 1 2 2\n1 1 2 3\n2 1 3 4\n$EndElements\n"
    )
    msh_renum = (
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$Entities\n0 0 1 0\n1 0 0 0 1 1 0 0 0\n$EndEntities\n"
        "$Nodes\n1 4 101 104\n2 1 0 4\n101\n102\n103\n104\n"
        "0 0 0\n1 0 0\n1 1 0\n0 1 0\n$EndNodes\n"
        "$Elements\n1 2 501 502\n2 1 2 2\n501 101 102 104\n502 102 103 104\n$EndElements\n"
    )
    p_gold = tmp_path / "out_msh41_g"
    p_renum = tmp_path / "out_msh41_c"
    p_bad = tmp_path / "out_msh41_bad"
    p_gold.write_text(msh_gold)
    p_renum.write_text(msh_renum)
    p_bad.write_text("not a mesh\n")

    pm = mesh_equiv.parse_mesh("out_msh41", p_gold)
    assert pm is not None and pm.valid and pm.fmt_key == ("msh", "4.1", 0, 8)
    assert mesh_equiv.mesh_equivalent("out_msh41", p_gold, p_renum) is True
    assert mesh_equiv.mesh_equivalent("out_msh41", p_gold, p_bad) is False


def test_v51_numeric_jac_tag_and_count_invariant(tmp_path):
    """cf_aafff16e88a9: `jac.py` (and sibling numeric scripts) produce identical stdout when
    element/node tags are shifted and element count varies, while still flagging bad Jacobians."""
    import os
    import subprocess
    import sys

    root = Path(__file__).resolve().parents[1]
    src_h = root / "scripts/harvest/features/numeric"
    dst_h = root / "tests/verifier/harvest/features/numeric"
    for case_dir, fn in [
        ("jac_tri_o3", "jac.py"),
        ("amq_tri_o2", "amq.py"),
        ("basis_tri_h1_o2", "basis.py"),
        ("intpts_tri", "intpts.py"),
        ("api_periodic_o1", "api_periodic.py"),
        ("capi_prealloc", "capi_prealloc.py"),
    ]:
        assert (src_h / case_dir / fn).read_bytes() == (dst_h / case_dir / fn).read_bytes()

    mock_dir = tmp_path / "mock_gmsh"
    mock_dir.mkdir()
    (mock_dir / "gmsh.py").write_text(
        "import os\n"
        "SHIFT = int(os.environ.get('TAG_SHIFT', '0'))\n"
        "NEL = int(os.environ.get('N_ELEMS', '4'))\n"
        "BAD_JAC = os.environ.get('BAD_JAC', '0') == '1'\n"
        "ZERO_J = os.environ.get('ZERO_J', '0') == '1'\n"
        "ZERO_PTS = os.environ.get('ZERO_PTS', '0') == '1'\n"
        "ZERO_QUAL = os.environ.get('ZERO_QUAL', '0') == '1'\n"
        "def initialize(argv=None): pass\n"
        "def finalize(): pass\n"
        "def clear(): pass\n"
        "class option:\n"
        "    @staticmethod\n"
        "    def setNumber(k, v): pass\n"
        "class _Occ:\n"
        "    def addDisk(self, *a, **k): return 1\n"
        "    def synchronize(self): pass\n"
        "class _Mesh:\n"
        "    def generate(self, d): pass\n"
        "    def setOrder(self, o): pass\n"
        "    def getElementType(self, name, order, inc=False): return 21\n"
        "    def getElementProperties(self, et): return ('Triangle 10', 2, 3, 10, [0.0]*20, 3)\n"
        "    def getElementsByType(self, et, tag=-1):\n"
        "        tags = [SHIFT + i + 1 for i in range(NEL)]\n"
        "        ntags = [SHIFT + 100 + (k % 12) + 1 for k in range(NEL * 10)]\n"
        "        return tags, ntags\n"
        "    def getNodes(self):\n"
        "        nt = [SHIFT + 100 + i + 1 for i in range(12)]\n"
        "        co = [0.5 * (i % 3) for i in range(3 * len(nt))]\n"
        "        return nt, co, []\n"
        "    def getIntegrationPoints(self, et, rule): return [0.1, 0.2, 0.0, 0.3, 0.4, 0.0], [0.5, 0.5]\n"
        "    def _jmat(self):\n"
        "        if ZERO_J: return [0.0]*9\n"
        "        return [0.5, 0.0, 0.0,  0.0, 1.0, 0.0,  0.0, 0.0, 1.0]\n"
        "    def getJacobians(self, et, ip, tag=-1, task=0, numTasks=1):\n"
        "        if not ip: return [], [], []\n"
        "        n_q = len(ip)//3\n"
        "        cnt = (NEL // 2) if numTasks == 2 and task == 0 else (NEL - NEL // 2 if numTasks == 2 else NEL)\n"
        "        pts = [0.0]*(3*cnt*n_q) if ZERO_PTS else [0.25]*(3*cnt*n_q)\n"
        "        return self._jmat()*(cnt*n_q), [0.5]*(cnt*n_q), pts\n"
        "    def getJacobian(self, e, ip):\n"
        "        if e == 999999: raise RuntimeError('Element 999999 does not exist')\n"
        "        if not ip: return [], [], []\n"
        "        n_q = len(ip)//3\n"
        "        det = [9.9]*n_q if BAD_JAC else [0.5]*n_q\n"
        "        pts = [0.0]*(3*n_q) if ZERO_PTS else [0.25]*(3*n_q)\n"
        "        return self._jmat()*n_q, det, pts\n"
        "    def getElementQualities(self, tags, q='minSICN', task=0, numTasks=1):\n"
        "        if q == 'Foo': raise RuntimeError('Unknown quality')\n"
        "        if numTasks == 0: raise RuntimeError('Bad numTasks')\n"
        "        if 999999 in tags: raise RuntimeError('Bad tag')\n"
        "        n = len(tags)\n"
        "        cnt = (n // 2) if numTasks == 2 and task == 0 else (n - n // 2 if numTasks == 2 else n)\n"
        "        return [0.0]*cnt if ZERO_QUAL else [0.8]*cnt\n"
        "    def getBarycenters(self, et, tag=-1, fast=False, primary=True): return [0.2, 0.3, 0.0]*NEL\n"
        "    def getLocalCoordinatesInElement(self, e, x, y, z):\n"
        "        if e == 999999: raise RuntimeError('Bad element')\n"
        "        return 0.25, 0.25, 0.0\n"
        "    def getElementByCoordinates(self, x, y, z, dim=-1, strict=False):\n"
        "        if x > 10: raise RuntimeError('Not found')\n"
        "        return SHIFT + 1, 21, [SHIFT + 101], 0.25, 0.25, 0.0\n"
        "    def getElementsByCoordinates(self, x, y, z, dim=-1, strict=False):\n"
        "        return [] if x > 10 else [SHIFT + 1]\n"
        "    def getElementEdgeNodes(self, et, tag=-1, primary=False): return [SHIFT + 101, SHIFT + 102]*NEL\n"
        "    def getElementFaceNodes(self, et, nf, tag=-1, primary=False): return [SHIFT + 101]*3*NEL\n"
        "    def getNodesByElementType(self, et, tag=-1, param=True):\n"
        "        nt = [SHIFT + 101]*10*NEL\n"
        "        return nt, [0.0]*3*len(nt), ([0.0]*2*len(nt) if param else [])\n"
        "    def getBasisFunctions(self, et, ip, fs): return 1, [0.5, 0.5], 0\n"
        "class model:\n"
        "    occ = _Occ()\n"
        "    mesh = _Mesh()\n"
        "    @staticmethod\n"
        "    def add(name): pass\n"
        "    @staticmethod\n"
        "    def getEntities(dim=-1): return [(2, 1)]\n"
    )
    script = dst_h / "jac_tri_o3/jac.py"
    base_env = {**os.environ, "PYTHONPATH": f"{mock_dir}:{script.parent}"}
    r1 = subprocess.run([sys.executable, str(script), "tri", "3"], env={**base_env, "TAG_SHIFT": "0", "N_ELEMS": "4"},
                        capture_output=True, text=True, timeout=15)
    r2 = subprocess.run([sys.executable, str(script), "tri", "3"], env={**base_env, "TAG_SHIFT": "5000", "N_ELEMS": "7"},
                        capture_output=True, text=True, timeout=15)
    r_bad = subprocess.run([sys.executable, str(script), "tri", "3"],
                           env={**base_env, "TAG_SHIFT": "0", "N_ELEMS": "4", "BAD_JAC": "1"},
                           capture_output=True, text=True, timeout=15)
    r_zero_j = subprocess.run([sys.executable, str(script), "tri", "3"],
                              env={**base_env, "TAG_SHIFT": "0", "N_ELEMS": "4", "ZERO_J": "1"},
                              capture_output=True, text=True, timeout=15)
    r_zero_pts = subprocess.run([sys.executable, str(script), "tri", "3"],
                                env={**base_env, "TAG_SHIFT": "0", "N_ELEMS": "4", "ZERO_PTS": "1"},
                                capture_output=True, text=True, timeout=15)
    r_zero_q = subprocess.run([sys.executable, str(script), "tri", "3"],
                              env={**base_env, "TAG_SHIFT": "0", "N_ELEMS": "4", "ZERO_QUAL": "1"},
                              capture_output=True, text=True, timeout=15)
    assert r1.returncode == 0 and r2.returncode == 0, (r1.stderr, r2.stderr)
    assert ": FAIL" not in r1.stdout, r1.stdout
    assert r1.stdout == r2.stdout
    assert "jacobian #0: FAIL" in r_bad.stdout
    assert "jacobians Gauss2: FAIL" in r_zero_j.stdout
    assert "jacobians Gauss2: FAIL" in r_zero_pts.stdout
    assert "quality gamma: FAIL" in r_zero_q.stdout
    assert '"General.Terminal", 1' not in (dst_h / "amq_tri_o2/amq.py").read_text()














