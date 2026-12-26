"""tests/cua/inspect_tool.py: confinement, symlink refusal, ls /cua/ref, and full-file numdiff."""
import importlib.util
from pathlib import Path

TOOL_PATH = Path(__file__).resolve().parents[1] / "tests/cua/inspect_tool.py"
_spec = importlib.util.spec_from_file_location("inspect_tool", TOOL_PATH)
inspect_tool = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(inspect_tool)


def _setup_sandbox(tmp_path, monkeypatch):
    sub = tmp_path / "sub"
    ref = tmp_path / "ref"
    models = tmp_path / "models"
    insp = tmp_path / "inspect"
    for d in (sub, ref, models, insp):
        d.mkdir()
    monkeypatch.setattr(
        inspect_tool, "ALLOWED_ROOTS", {"sub": str(sub), "ref": str(ref), "models": str(models)}
    )
    monkeypatch.setattr(inspect_tool, "INSPECT_DIR", str(insp))
    return sub, ref, models


def test_inspect_blocks_symlinks_and_outside_paths(tmp_path, monkeypatch, capsys):
    sub, ref, _ = _setup_sandbox(tmp_path, monkeypatch)
    (ref / "secret.msh").write_text("gold\n")
    (sub / "link.msh").symlink_to(ref / "secret.msh")
    (sub / "dirlink").symlink_to(ref)

    assert inspect_tool.main(["cat", str(sub / "link.msh")]) != 0
    assert inspect_tool.main(["cat", str(sub / "dirlink" / "secret.msh")]) != 0
    assert inspect_tool.main(["cat", "/etc/passwd"]) != 0
    assert inspect_tool.main(["cat", str(tmp_path / "outside.txt")]) != 0


def test_inspect_ls_works_on_ref_and_sub_without_following_symlinks(tmp_path, monkeypatch, capsys):
    sub, ref, _ = _setup_sandbox(tmp_path, monkeypatch)
    (ref / "bracket.step").write_text("STEP\n")
    (sub / "out.msh").write_text("MSH\n")
    (sub / "sneaky").symlink_to(ref / "bracket.step")

    assert inspect_tool.main(["ls", str(ref)]) == 0
    assert "bracket.step" in capsys.readouterr().out

    assert inspect_tool.main(["ls", "-l", str(sub)]) == 0
    out = capsys.readouterr().out
    assert "out.msh" in out and "sneaky -> [symlink]" in out


def test_numdiff_catches_interior_coordinate_and_connectivity_errors(tmp_path):
    # Build a synthetic MSH 4.1 order-2 file with 1000 nodes and a valid non-degenerate 10-node tet
    lines = ["$MeshFormat", "4.1 0 8", "$EndMeshFormat", "$PhysicalNames", "1", '3 1 "sink"', "$EndPhysicalNames"]
    lines += ["$Nodes", "1 1000 1 1000", "3 1 0 1000"]
    lines += [str(i) for i in range(1, 1001)]
    tet_coords = [
        (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0),
        (0.5, 0.0, 0.0), (0.5, 0.5, 0.0), (0.0, 0.5, 0.0),
        (0.0, 0.0, 0.5), (0.0, 0.5, 0.5), (0.5, 0.0, 0.5),
    ]
    for x, y, z in tet_coords:
        lines.append(f"{x:.16f} {y:.16f} {z:.16f}")
    for i in range(11, 1001):
        lines.append(f"{i * 0.001:.16f} {i * 0.002:.16f} {i * 0.003:.16f}")
    lines += ["$EndNodes", "$Elements", "1 1 1 1", "3 1 11 1", "1 1 2 3 4 5 6 7 8 9 10", "$EndElements"]
    ref_text = "\n".join(lines) + "\n"

    ref_f = tmp_path / "ref.msh"
    ref_f.write_text(ref_text)

    # Last-digit float differences across all 1000 nodes -> PASSES
    sub_tol_lines = list(lines)
    node_start = sub_tol_lines.index("1000") + 1
    for k in range(1000):
        x, y, z = map(float, sub_tol_lines[node_start + k].split())
        sub_tol_lines[node_start + k] = f"{x + 1e-13:.16f} {y:.16f} {z:.16f}"
    sub_tol = tmp_path / "sub_tol.msh"
    sub_tol.write_text("\n".join(sub_tol_lines) + "\n")
    rc, msg = inspect_tool.numdiff_files(sub_tol, ref_f)
    assert rc == 0 and "within numeric tolerance" in msg

    # One interior coordinate error hidden in the middle -> FAILS
    sub_bad_coord = list(sub_tol_lines)
    sub_bad_coord[node_start + 500] = "9.5000000000000000 1.0020000000000000 1.5030000000000000"
    p_bad_coord = tmp_path / "sub_bad_coord.msh"
    p_bad_coord.write_text("\n".join(sub_bad_coord) + "\n")
    rc, msg = inspect_tool.numdiff_files(p_bad_coord, ref_f)
    assert rc == 1 and "float out of tolerance" in msg and "msh_summary sub:" in msg

    # One connectivity integer error at the end -> FAILS
    sub_bad_conn = list(sub_tol_lines)
    sub_bad_conn[-2] = "1 1 2 3 4 5 6 7 8 9 11"
    p_bad_conn = tmp_path / "sub_bad_conn.msh"
    p_bad_conn.write_text("\n".join(sub_bad_conn) + "\n")
    rc, msg = inspect_tool.numdiff_files(p_bad_conn, ref_f)
    assert rc == 1 and "integer mismatch" in msg


def test_numdiff_opt_ignores_volatile_window_and_cputime_keys(tmp_path):
    a = tmp_path / "a.opt"
    b = tmp_path / "b.opt"
    a.write_text(
        "General.GraphicsWidth = 800;\nGeneral.PositionX = 50;\nMesh.CpuTime = 0.289;\n"
        "Mesh.NbNodes = 1200;\nMesh.NbTriangles = 500;\nMesh.MinQuality = 0.41;\nMesh.AvgQuality = 0.85;\n"
        'General.BuildOptions = "64Bit OCC";\nGeneral.OptionsFileName = ".gmsh-options";\n'
        "Mesh.LineWidth = 1;\nMesh.Algorithm = 6;\n"
    )
    b.write_text(
        "General.GraphicsWidth = 810;\nGeneral.PositionX = 900;\nMesh.CpuTime = 0.512;\n"
        "Mesh.NbNodes = 1200;\nMesh.NbTriangles = 500;\nMesh.MinQuality = 0.41;\nMesh.AvgQuality = 0.85;\n"
        'General.BuildOptions = "64Bit Clean";\nGeneral.OptionsFileName = ".gmsh-options";\n'
        "Mesh.LineWidth = 1;\nMesh.Algorithm = 6;\n"
    )
    rc, msg = inspect_tool.numdiff_files(a, b, opt_mode=True)
    assert rc == 0 and msg.startswith("OK:")

    # Mesh stats differences are explicitly surfaced as mesh-stats-only (exempt only on clean-room branch)
    b_stats = tmp_path / "b_stats.opt"
    b_stats.write_text(b.read_text().replace("Mesh.NbNodes = 1200;", "Mesh.NbNodes = 1280;"))
    rc_st, msg_st = inspect_tool.numdiff_files(a, b_stats, opt_mode=True)
    assert rc_st == 1 and "DIFF (mesh-stats-only):" in msg_st

    # Nonvolatile keys (Mesh.LineWidth, General.OptionsFileName, Mesh.Algorithm) must NEVER be dropped
    for old, new in [
        ("Mesh.Algorithm = 6;", "Mesh.Algorithm = 5;"),
        ("Mesh.LineWidth = 1;", "Mesh.LineWidth = 8;"),
        ('General.OptionsFileName = ".gmsh-options";', 'General.OptionsFileName = "other.cfg";'),
    ]:
        c = tmp_path / f"c_{abs(hash(new))}.opt"
        c.write_text(b.read_text().replace(old, new))
        rc2, msg2 = inspect_tool.numdiff_files(a, c, opt_mode=True)
        assert rc2 == 1 and msg2.startswith("DIFF:") and "mesh-stats-only" not in msg2


def test_resolve_confined_ignores_non_path_args_even_under_cua_cwd(tmp_path, monkeypatch, capsys):
    sub, _, _ = _setup_sandbox(tmp_path, monkeypatch)
    # Non-path tokens like grep patterns or ImageMagick args must never resolve via cwd
    for token in ("sub", "ref", "models", "AE", "8%", "20", "null:"):
        assert inspect_tool._resolve_confined(token, str(tmp_path)) is None
        assert inspect_tool._resolve_confined(token, str(sub)) is None
    # Explicit '.' / '..' are still treated as paths and confined
    assert inspect_tool._resolve_confined(".", str(sub)) == ("sub", [])
    # End-to-end: `inspect grep sub /cua/sub/heatsink.geo` works when cwd is parent of sub
    (sub / "heatsink.geo").write_text("// sub mesh\nPoint(1) = {0,0,0};\n")
    monkeypatch.chdir(tmp_path)
    assert inspect_tool.main(["grep", "sub", str(sub / "heatsink.geo")]) == 0
    assert "sub mesh" in capsys.readouterr().out


def test_msh41_summary_flags_corrupt_elements_and_partitions():
    def build_msh(elem_row="1 1 2 3 4", total_elems=1, part_section=""):
        parts = [
            "$MeshFormat", "4.1 0 8", "$EndMeshFormat",
            *(part_section.splitlines() if part_section else []),
            "$Nodes", "1 4 1 4", "3 1 0 4", "1", "2", "3", "4",
            "0 0 0", "1 0 0", "0 1 0", "0 0 1", "$EndNodes",
            "$Elements", f"1 {total_elems} 1 1", "3 1 4 1", elem_row, "$EndElements",
        ]
        return ("\n".join(parts) + "\n").encode()

    good = inspect_tool._msh41_summary(build_msh())
    assert good is not None and good["valid"] is True and good["status"] == "VALID"

    bad_ref = inspect_tool._msh41_summary(build_msh(elem_row="1 1 2 3 999999999"))
    assert bad_ref is not None and bad_ref["valid"] is False and bad_ref["status"] == "INVALID"
    assert any("999999999" in e for e in bad_ref["errors"])

    bad_arity = inspect_tool._msh41_summary(build_msh(elem_row="1 1 2 3"))
    assert bad_arity is not None and bad_arity["valid"] is False and bad_arity["status"] == "INVALID"

    bad_count = inspect_tool._msh41_summary(build_msh(total_elems=5))
    assert bad_count is not None and bad_count["valid"] is False and bad_count["status"] == "INVALID"

    bad_part = inspect_tool._msh41_summary(build_msh(
        part_section="$PartitionedEntities\n3\n0\n0 0 0 1\n1 3 1 1 99 0 0 0 1 1 1 0 0\n$EndPartitionedEntities"
    ))
    assert bad_part is not None and bad_part["valid"] is False and bad_part["status"] == "INVALID"
    assert any("partition id 99" in e for e in bad_part["errors"])


def test_numdiff_opt_preserves_recent_and_default_file_names(tmp_path):
    a = tmp_path / "a.opt"
    b = tmp_path / "b.opt"
    a.write_text(
        'General.DefaultFileName = "/cua/sub/heatsink.geo";\n'
        'General.RecentFile0 = "/cua/sub/heatsink.geo";\n'
        'General.RecentFile1 = "/cua/sub/bracket.step";\n'
    )
    b.write_text(
        'General.DefaultFileName = "/cua/ref/heatsink.geo";\n'
        'General.RecentFile0 = "/cua/ref/heatsink.geo";\n'
        'General.RecentFile1 = "/cua/ref/bracket.step";\n'
    )
    rc, _ = inspect_tool.numdiff_files(a, b, opt_mode=True)
    assert rc == 0

    swapped = tmp_path / "swapped.opt"
    swapped.write_text(
        'General.DefaultFileName = "/cua/ref/heatsink.geo";\n'
        'General.RecentFile0 = "/cua/ref/bracket.step";\n'
        'General.RecentFile1 = "/cua/ref/heatsink.geo";\n'
    )
    rc2, _ = inspect_tool.numdiff_files(a, swapped, opt_mode=True)
    assert rc2 == 1

    wrong_default = tmp_path / "wrong_default.opt"
    wrong_default.write_text(b.read_text().replace("heatsink.geo", "other.geo", 1))
    rc3, _ = inspect_tool.numdiff_files(a, wrong_default, opt_mode=True)
    assert rc3 == 1


def test_numdiff_pos_quotes_literal_and_rejects_fortran_d(tmp_path):
    p1 = tmp_path / "a.pos"
    p2 = tmp_path / "b.pos"
    p1.write_text('View "step 1.0" {\nSP(0,0,0){1.0};\n};\n')
    p2.write_text('View "step 1.0000001" {\nSP(0,0,0){1.0};\n};\n')
    rc, _ = inspect_tool.numdiff_files(p1, p2)
    assert rc == 1

    p3 = tmp_path / "fortran.pos"
    p3.write_text('View "step 1.0" {\nSP(0,0,0){1.0D+00};\n};\n')
    rc2, _ = inspect_tool.numdiff_files(p1, p3)
    assert rc2 == 1

    # Fortran D exponents remain supported on .unv files
    u1, u2 = tmp_path / "a.unv", tmp_path / "b.unv"
    u1.write_text("  1.0000000000000000D+00\n")
    u2.write_text("  1.0000000001000000D+00\n")
    rc3, _ = inspect_tool.numdiff_files(u1, u2)
    assert rc3 == 0


def test_numdiff_accepts_float_roundoff_near_integers(tmp_path):
    # .pos file (e.g. iso.pos): 0 vs 1e-16 / 1.3877787807814457e-17 and 1 vs 0.9999999999999999
    pos_sub, pos_ref = tmp_path / "sub.pos", tmp_path / "ref.pos"
    pos_ref.write_text('View "iso" {\nST(0,0,1,1,0,0,0,1,0){0,1,1};\n};\n')
    pos_sub.write_text(
        'View "iso" {\nST(1.3877787807814457e-17,1e-16,0.9999999999999999,1,0,0,0,1,0){1e-16,0.9999999999999999,1};\n};\n'
    )
    rc, msg = inspect_tool.numdiff_files(pos_sub, pos_ref)
    assert rc == 0 and msg.startswith("OK:")

    # .opt file: float round-off near 0 and 1 passes, but exact nonzero int vs float ("2" vs "2.0") fails
    opt_sub, opt_ref = tmp_path / "sub.opt", tmp_path / "ref.opt"
    opt_ref.write_text("General.TranslationX = 0;\nGeneral.ScaleX = 1;\nMesh.Algorithm = 2;\n")
    opt_sub.write_text("General.TranslationX = 1e-16;\nGeneral.ScaleX = 0.9999999999999999;\nMesh.Algorithm = 2;\n")
    rc_opt, _ = inspect_tool.numdiff_files(opt_sub, opt_ref, opt_mode=True)
    assert rc_opt == 0

    opt_fmt = tmp_path / "fmt.opt"
    opt_fmt.write_text("General.TranslationX = 0;\nGeneral.ScaleX = 1;\nMesh.Algorithm = 2.0;\n")
    rc_fmt, msg_fmt = inspect_tool.numdiff_files(opt_fmt, opt_ref, opt_mode=True)
    assert rc_fmt == 1 and "integer/float format mismatch" in msg_fmt

    # MSH 4.1 coordinate lines: 0 vs 1e-16 and 1 vs 0.9999999999999999 pass
    msh_ref = (
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$Entities\n1 0 0 1\n1 0 0 0 0\n1 0 0 0 1 1 1 0 0\n$EndEntities\n"
        "$Nodes\n1 4 1 4\n3 1 0 4\n1\n2\n3\n4\n"
        "0 0 0\n1 0 0\n0 1 0\n0 0 1\n$EndNodes\n"
        "$Elements\n1 1 1 1\n3 1 4 1\n1 1 2 3 4\n$EndElements\n"
    )
    msh_sub = (
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$Entities\n1 0 0 1\n1 1e-16 0 0 0\n1 1.3877787807814457e-17 0 0 0.9999999999999999 1 1 0 0\n$EndEntities\n"
        "$Nodes\n1 4 1 4\n3 1 0 4\n1\n2\n3\n4\n"
        "1e-16 0 0\n0.9999999999999999 0 0\n0 1 0\n0 0 1\n$EndNodes\n"
        "$Elements\n1 1 1 1\n3 1 4 1\n1 1 2 3 4\n$EndElements\n"
    )
    f_sub, f_ref = tmp_path / "coord_sub.msh", tmp_path / "coord_ref.msh"
    f_sub.write_text(msh_sub)
    f_ref.write_text(msh_ref)
    rc_msh, msg_msh = inspect_tool.numdiff_files(f_sub, f_ref)
    assert rc_msh == 0 and msg_msh.startswith("OK:")


def test_numdiff_rejects_float_for_int_and_validates_inp_unv_and_msh_dups(tmp_path):
    a, b = tmp_path / "a.msh", tmp_path / "b.msh"
    good = (
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$Nodes\n1 4 1 1431\n3 1 0 4\n1431\n2\n3\n4\n"
        "0 0 0\n1 0 0\n0 1 0\n0 0 1\n$EndNodes\n"
        "$Elements\n1 1 1 1\n3 1 4 1\n1 1431 2 3 4\n$EndElements\n"
    )
    a.write_text(good.replace("1 1431 2 3 4", "1 1431.00001 2 3 4"))
    b.write_text(good)
    rc, msg = inspect_tool.numdiff_files(a, b)
    assert rc == 1 and "msh_summary sub:" in msg

    # Float-for-int in $Entities tag also fails cleanly
    ent_good = (
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$Entities\n1 0 0 0\n1431 0 0 0 0\n$EndEntities\n"
        "$Nodes\n1 4 1 4\n3 1 0 4\n1\n2\n3\n4\n"
        "0 0 0\n1 0 0\n0 1 0\n0 0 1\n$EndNodes\n"
        "$Elements\n1 1 1 1\n3 1 4 1\n1 1 2 3 4\n$EndElements\n"
    )
    ea, eb = tmp_path / "ent_a.msh", tmp_path / "ent_b.msh"
    ea.write_text(ent_good.replace("1431 0 0 0 0", "1431.00001 0 0 0 0"))
    eb.write_text(ent_good)
    rc_ent, _ = inspect_tool.numdiff_files(ea, eb)
    assert rc_ent == 1

    # Repeated node tags in MSH, INP, and UNV are rejected
    dup = tmp_path / "dup.msh"
    dup.write_text(good.replace("1 1431 2 3 4", "1 1431 1431 3 4"))
    s = inspect_tool._msh41_summary(dup.read_bytes())
    assert s is not None and not s["valid"] and any("repeated" in e for e in s["errors"])

    inp_bad = tmp_path / "bad.inp"
    inp_bad.write_text("*NODE\n1, 0, 0, 0\n2, 1, 0, 0\n*ELEMENT, type=T3D2\n1, 1, 999\n")
    assert not inspect_tool._inp_summary(inp_bad)["valid"]

    inp_dup = tmp_path / "dup.inp"
    inp_dup.write_text("*NODE\n1, 0, 0, 0\n2, 1, 0, 0\n*ELEMENT, type=T3D2\n1, 1, 1\n")
    s_inp = inspect_tool._inp_summary(inp_dup)
    assert not s_inp["valid"] and any("repeated" in e for e in s_inp["errors"])

    inp_ref = tmp_path / "ref.inp"
    inp_ref.write_text("*NODE\n1431, 0, 0, 0\n2, 1, 0, 0\n*ELEMENT, type=T3D2\n1, 1431, 2\n")
    inp_flt = tmp_path / "flt.inp"
    inp_flt.write_text("*NODE\n1431, 0, 0, 0\n2, 1, 0, 0\n*ELEMENT, type=T3D2\n1, 1431.00001, 2\n")
    rc_inp, _ = inspect_tool.numdiff_files(inp_flt, inp_ref)
    assert rc_inp == 1

    unv_bad = tmp_path / "bad.unv"
    unv_bad.write_text("    -1\n  2411\n1 1 1 11\n0 0 0\n    -1\n    -1\n  2412\n1 91 1 1 1 3\n1 2 999\n    -1\n")
    assert not inspect_tool._unv_summary(unv_bad)["valid"]

    unv_dup = tmp_path / "dup.unv"
    unv_dup.write_text(
        "    -1\n  2411\n1 1 1 11\n0 0 0\n2 1 1 11\n1 0 0\n    -1\n"
        "    -1\n  2412\n1 91 1 1 1 3\n1 1 2\n    -1\n"
    )
    s_unv = inspect_tool._unv_summary(unv_dup)
    assert not s_unv["valid"] and any("repeated" in e for e in s_unv["errors"])

    unv_ref = tmp_path / "ref.unv"
    unv_ref.write_text(
        "    -1\n  2411\n1431 1 1 11\n0 0 0\n2 1 1 11\n1 0 0\n3 1 1 11\n0 1 0\n    -1\n"
        "    -1\n  2412\n1 91 1 1 1 3\n1431 2 3\n    -1\n"
    )
    unv_flt = tmp_path / "flt.unv"
    unv_flt.write_text(unv_ref.read_text().replace("1431 2 3", "1431.00001 2 3"))
    rc_unv, _ = inspect_tool.numdiff_files(unv_flt, unv_ref)
    assert rc_unv == 1


def _make_o2_tet_msh(swap_last_two=False, swap_5_6=False, curve_boundary=False, include_tri=True):
    nodes = [
        (1, 0.0, 0.0, 0.0), (2, 1.0, 0.0, 0.0), (3, 0.0, 1.0, 0.0), (4, 0.0, 0.0, 1.0),
        (5, 0.5, 0.0, 0.0 if not curve_boundary else -0.05),  # edge (1,2)
        (6, 0.5, 0.5, 0.0),  # edge (2,3)
        (7, 0.0, 0.5, 0.0),  # edge (3,1)
        (8, 0.0, 0.0, 0.5),  # edge (4,1)
        (9, 0.0, 0.5, 0.5),  # edge (3,4)
        (10, 0.5, 0.0, 0.5),  # edge (4,2)
    ]
    tet = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
    if swap_last_two:
        tet[8], tet[9] = tet[9], tet[8]
    if swap_5_6:
        tet[4], tet[5] = tet[5], tet[4]
    parts = [
        "$MeshFormat", "4.1 0 8", "$EndMeshFormat",
        "$Nodes", f"1 {len(nodes)} 1 {len(nodes)}", f"3 1 0 {len(nodes)}",
        *[str(nid) for nid, *_ in nodes],
        *[f"{x} {y} {z}" for _, x, y, z in nodes],
        "$EndNodes",
    ]
    if include_tri:
        parts += [
            "$Elements", "2 2 1 2",
            "2 1 9 1", "1 1 2 3 5 6 7",
            "3 1 11 1", "2 " + " ".join(map(str, tet)),
            "$EndElements",
        ]
    else:
        parts += [
            "$Elements", "1 1 1 1",
            "3 1 11 1", "1 " + " ".join(map(str, tet)),
            "$EndElements",
        ]
    return ("\n".join(parts) + "\n").encode()


def test_msh41_type11_swapped_midedge_and_surface_curvature():
    # Valid linear order-2 mesh
    lin = inspect_tool._msh41_summary(_make_o2_tet_msh())
    assert lin["valid"] is True and lin["curved_mid_edges"] == 0

    # Valid curved surface mesh reports curved_mid_edges == 1
    curv = inspect_tool._msh41_summary(_make_o2_tet_msh(curve_boundary=True))
    assert curv["valid"] is True and curv["curved_mid_edges"] == 1

    # Swapping last two mid-edge nodes of type-11 tet (e2e-msh-order2) -> INVALID
    bad_tail = inspect_tool._msh41_summary(_make_o2_tet_msh(swap_last_two=True, include_tri=False))
    assert bad_tail["valid"] is False and any("misplaced" in e for e in bad_tail["errors"])

    # Swapping tokens 5 & 6 of interior tet while keeping surface triangle linear (mesh3d-mid-edge-validation)
    # -> INVALID (inconsistent shared edge) AND curved_mid_edges stays 0!
    bad_inner = inspect_tool._msh41_summary(_make_o2_tet_msh(swap_5_6=True, include_tri=True))
    assert bad_inner["valid"] is False and bad_inner["curved_mid_edges"] == 0
    assert any("inconsistent" in e for e in bad_inner["errors"])


def test_msh41_degenerate_duplicate_and_truncated_partition_checks():
    # Zero-volume tet (coincident coordinates)
    degen = (
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$Nodes\n1 4 1 4\n3 1 0 4\n1\n2\n3\n4\n"
        "0 0 0\n0 0 0\n0 0 0\n0 0 0\n$EndNodes\n"
        "$Elements\n1 1 1 1\n3 1 4 1\n1 1 2 3 4\n$EndElements\n"
    ).encode()
    s_deg = inspect_tool._msh41_summary(degen)
    assert s_deg["valid"] is False and any("degenerate tetrahedron" in e for e in s_deg["errors"])

    # Duplicate element connectivity
    dup_el = (
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$Nodes\n1 4 1 4\n3 1 0 4\n1\n2\n3\n4\n"
        "0 0 0\n1 0 0\n0 1 0\n0 0 1\n$EndNodes\n"
        "$Elements\n1 2 1 2\n3 1 4 2\n1 1 2 3 4\n2 1 2 3 4\n$EndElements\n"
    ).encode()
    s_dup = inspect_tool._msh41_summary(dup_el)
    assert s_dup["valid"] is False and any("duplicate element connectivity" in e for e in s_dup["errors"])

    # Truncated $PartitionedEntities row
    trunc_part = (
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$PartitionedEntities\n1\n0\n0 0 0 1\n1 3 1 1 1\n$EndPartitionedEntities\n"
        "$Nodes\n1 4 1 4\n3 1 0 4\n1\n2\n3\n4\n"
        "0 0 0\n1 0 0\n0 1 0\n0 0 1\n$EndNodes\n"
        "$Elements\n1 1 1 1\n3 1 4 1\n1 1 2 3 4\n$EndElements\n"
    ).encode()
    s_tp = inspect_tool._msh41_summary(trunc_part)
    assert s_tp["valid"] is False and any("truncated $PartitionedEntities" in e for e in s_tp["errors"])


def test_msh41_physical_group_membership_and_partition_ownership():
    # Physical groups: sink (tet vol=1/6), contact (z=0 tri area=0.5), convection (empty when reassigned!)
    def make_phys_msh(contact_ptag=2):
        return (
            "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
            '$PhysicalNames\n3\n2 2 "contact"\n2 3 "convection"\n3 1 "sink"\n$EndPhysicalNames\n'
            "$Entities\n0 0 2 1\n"
            f"1 0 0 0 1 1 0 1 {contact_ptag} 0\n"
            "2 0 0 0 1 1 1 1 3 0\n"
            "1 0 0 0 1 1 1 1 1 0\n"
            "$EndEntities\n"
            "$Nodes\n1 4 1 4\n3 1 0 4\n1\n2\n3\n4\n"
            "0 0 0\n1 0 0\n0 1 0\n0 0 1\n$EndNodes\n"
            "$Elements\n3 3 1 3\n"
            "2 1 2 1\n1 1 2 3\n"
            "2 2 2 1\n2 1 2 4\n"
            "3 1 4 1\n3 1 2 3 4\n"
            "$EndElements\n"
        ).encode()

    ok_s = inspect_tool._msh41_summary(make_phys_msh(2))
    assert ok_s["valid"] is True
    assert ok_s["physical_groups"]["contact"]["elements"] == 1
    assert abs(ok_s["physical_groups"]["contact"]["measure"] - 0.5) < 1e-6
    assert ok_s["physical_groups"]["contact"]["bbox"][2] == 0.0 and ok_s["physical_groups"]["contact"]["bbox"][5] == 0.0
    assert abs(ok_s["physical_groups"]["sink"]["measure"] - (1.0 / 6.0)) < 1e-6

    empty_contact = inspect_tool._msh41_summary(make_phys_msh(3))
    assert empty_contact["physical_groups"]["contact"]["elements"] == 0
    assert empty_contact["physical_groups"]["contact"]["measure"] == 0.0

    # Partition ownership: 5-part header with all tets assigned to partition 1 -> INVALID
    part_bad = (
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$PartitionedEntities\n5\n0\n0 0 0 2\n"
        "1 3 1 1 1 0 0 0 1 1 1 0 0\n"
        "2 3 1 1 1 0 0 0 1 1 1 0 0\n"
        "$EndPartitionedEntities\n"
        "$Nodes\n1 5 1 5\n3 1 0 5\n1\n2\n3\n4\n5\n"
        "0 0 0\n1 0 0\n0 1 0\n0 0 1\n0 0 -1\n$EndNodes\n"
        "$Elements\n2 2 1 2\n"
        "3 1 4 1\n1 1 2 3 4\n"
        "3 2 4 1\n2 1 3 2 5\n"
        "$EndElements\n"
    ).encode()
    s_pb = inspect_tool._msh41_summary(part_bad)
    assert s_pb["valid"] is False and any("own 0 dim-3 elements" in e for e in s_pb["errors"])

    # Valid 2-part balanced mesh -> VALID with counts, balance=1.0, and 1 component per partition
    part_ok = part_bad.replace(b"$PartitionedEntities\n5\n", b"$PartitionedEntities\n2\n").replace(
        b"2 3 1 1 1 0 0 0 1 1 1 0 0", b"2 3 1 1 2 0 0 0 1 1 1 0 0"
    )
    s_po = inspect_tool._msh41_summary(part_ok)
    assert s_po["valid"] is True
    assert s_po["partition_elem_counts"] == {1: 1, 2: 1}
    assert s_po["partition_balance_ratio"] == 1.0
    assert s_po["partition_components"] == {1: 1, 2: 1}


def test_inp_unv_strict_validation_and_xcheck(tmp_path):
    # 1-node C3D4 and malformed *NODE in INP must be rejected
    bad_c3d4 = tmp_path / "bad_c3d4.inp"
    bad_c3d4.write_text("*NODE\n1, 0, 0, 0\n*ELEMENT, type=C3D4\n1, 1\n")
    assert not inspect_tool._inp_summary(bad_c3d4)["valid"]

    bad_node = tmp_path / "bad_node.inp"
    bad_node.write_text("*NODE\n1, 0\n2, 1, 0, 0\n3, 0, 1, 0\n*ELEMENT, type=S3\n1, 1, 2, 3\n")
    assert not inspect_tool._inp_summary(bad_node)["valid"]

    # Valid MSH + renumbered INP + UNV pass xcheck; 10x scaled fails xcheck
    msh_p = tmp_path / "mesh.msh"
    msh_p.write_text(
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$Nodes\n1 4 1 4\n3 1 0 4\n1\n2\n3\n4\n"
        "0 0 0\n1 0 0\n0 1 0\n0 0 1\n$EndNodes\n"
        "$Elements\n1 1 1 1\n3 1 4 1\n1 1 2 3 4\n$EndElements\n"
    )
    inp_ok = tmp_path / "mesh.inp"
    inp_ok.write_text(
        "*NODE\n10, 0, 0, 0\n20, 1, 0, 0\n30, 0, 1, 0\n40, 0, 0, 1\n"
        "*ELEMENT, type=C3D4\n1, 10, 20, 30, 40\n"
    )
    rc_inp, msg_inp = inspect_tool.xcheck_files(msh_p, inp_ok)
    assert rc_inp == 0 and "OK: xcheck passed" in msg_inp

    inp_scaled = tmp_path / "scaled.inp"
    inp_scaled.write_text(
        "*NODE\n10, 0, 0, 0\n20, 10, 0, 0\n30, 0, 10, 0\n40, 0, 0, 10\n"
        "*ELEMENT, type=C3D4\n1, 10, 20, 30, 40\n"
    )
    rc_sc, msg_sc = inspect_tool.xcheck_files(msh_p, inp_scaled)
    assert rc_sc == 1 and "bbox mismatch" in msg_sc

    unv_ok = tmp_path / "mesh.unv"
    unv_ok.write_text(
        "    -1\n  2411\n"
        "1 1 1 11\n0.0D+00 0.0D+00 0.0D+00\n"
        "2 1 1 11\n1.0D+00 0.0D+00 0.0D+00\n"
        "3 1 1 11\n0.0D+00 1.0D+00 0.0D+00\n"
        "4 1 1 11\n0.0D+00 0.0D+00 1.0D+00\n"
        "    -1\n    -1\n  2412\n1 111 1 1 1 4\n1 2 3 4\n    -1\n"
    )
    rc_unv, msg_unv = inspect_tool.xcheck_files(msh_p, unv_ok)
    assert rc_unv == 0 and "OK: xcheck passed" in msg_unv


def _write_rgb_png(path: Path, w: int, h: int, pixel_fn) -> None:
    import struct
    import zlib

    def chunk(ctype: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", len(payload)) + ctype + payload + struct.pack(">I", zlib.crc32(ctype + payload) & 0xFFFFFFFF)

    rows = bytearray()
    for y in range(h):
        rows.append(0)
        for x in range(w):
            r, g, b = pixel_fn(x, y)
            rows.extend((r, g, b))
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(rows))) + chunk(b"IEND", b"")
    path.write_bytes(data)


def test_imgcheck_validates_dimensions_blank_and_silhouette(tmp_path):
    ref_p = tmp_path / "ref.png"
    sub_ok = tmp_path / "sub_ok.png"
    sub_blank = tmp_path / "sub_blank.png"
    sub_shift = tmp_path / "sub_shift.png"
    sub_small = tmp_path / "sub_small.png"

    _write_rgb_png(ref_p, 64, 64, lambda x, y: (40, 120, 200) if (16 <= x < 48 and 16 <= y < 48) else (255, 255, 255))
    # Same silhouette with slightly different interior shading (simulating independent mesh lines) -> PASS
    _write_rgb_png(
        sub_ok, 64, 64,
        lambda x, y: (30, 110, 190) if (16 <= x < 48 and 16 <= y < 48 and (x + y) % 5 == 0)
        else ((40, 120, 200) if (16 <= x < 48 and 16 <= y < 48) else (255, 255, 255)),
    )
    _write_rgb_png(sub_blank, 64, 64, lambda x, y: (255, 255, 255))
    _write_rgb_png(sub_shift, 64, 64, lambda x, y: (40, 120, 200) if (2 <= x < 34 and 2 <= y < 34) else (255, 255, 255))
    _write_rgb_png(sub_small, 32, 32, lambda x, y: (40, 120, 200))

    rc0, msg0 = inspect_tool.imgcheck_files(sub_ok, ref_p)
    assert rc0 == 0 and "OK: imgcheck passed" in msg0
    assert inspect_tool.imgcheck_files(sub_blank, ref_p)[0] == 1
    assert inspect_tool.imgcheck_files(sub_shift, ref_p)[0] == 1
    assert inspect_tool.imgcheck_files(sub_small, ref_p)[0] == 1


def test_numdiff_handles_5000_digit_integer_without_crashing(tmp_path):
    a, b = tmp_path / "a.txt", tmp_path / "b.txt"
    a.write_text("1\n")
    b.write_text("9" * 5000 + "\n")
    rc, msg = inspect_tool.numdiff_files(a, b)
    assert rc == 1 and "integer mismatch" in msg


def test_msh41_rejects_overlapping_and_unowned_partitions():
    # Single dim-3 entity assigned to BOTH partition 1 and partition 2 -> INVALID
    overlap = (
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$PartitionedEntities\n2\n0\n0 0 0 1\n"
        "1 3 1 2 1 2 0 0 0 1 1 1 0 0\n"
        "$EndPartitionedEntities\n"
        "$Nodes\n1 4 1 4\n3 1 0 4\n1\n2\n3\n4\n"
        "0 0 0\n1 0 0\n0 1 0\n0 0 1\n$EndNodes\n"
        "$Elements\n1 1 1 1\n3 1 4 1\n1 1 2 3 4\n$EndElements\n"
    ).encode()
    s_ov = inspect_tool._msh41_summary(overlap)
    assert s_ov["valid"] is False
    assert any("overlapping" in e or "element sum" in e for e in s_ov["errors"])

    # Unowned dim-3 element alongside valid partitioned elements -> INVALID
    unowned = (
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$PartitionedEntities\n2\n0\n0 0 0 2\n"
        "1 3 1 1 1 0 0 0 1 1 1 0 0\n"
        "2 3 1 1 2 0 0 0 1 1 1 0 0\n"
        "$EndPartitionedEntities\n"
        "$Nodes\n1 6 1 6\n3 1 0 6\n1\n2\n3\n4\n5\n6\n"
        "0 0 0\n1 0 0\n0 1 0\n0 0 1\n0 0 -1\n1 1 1\n$EndNodes\n"
        "$Elements\n3 3 1 3\n"
        "3 1 4 1\n1 1 2 3 4\n"
        "3 2 4 1\n2 1 3 2 5\n"
        "3 99 4 1\n3 2 3 4 6\n"
        "$EndElements\n"
    ).encode()
    s_un = inspect_tool._msh41_summary(unowned)
    assert s_un["valid"] is False
    assert any("no partition owner" in e for e in s_un["errors"])


def test_xcheck_rejects_duplicate_element_type_hiding_missing_tet(tmp_path):
    msh_p = tmp_path / "two_tets.msh"
    msh_p.write_text(
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$Nodes\n1 5 1 5\n3 1 0 5\n1\n2\n3\n4\n5\n"
        "0 0 0\n1 0 0\n0 1 0\n0 0 1\n0 0 -1\n$EndNodes\n"
        "$Elements\n1 2 1 2\n3 1 4 2\n1 1 2 3 4\n2 1 3 2 5\n$EndElements\n"
    )
    # Cheat: repeat tet 1 under two different Abaqus type names (C3D4 and DC3D4) and omit tet 2!
    inp_cheat = tmp_path / "cheat.inp"
    inp_cheat.write_text(
        "*NODE\n1, 0, 0, 0\n2, 1, 0, 0\n3, 0, 1, 0\n4, 0, 0, 1\n5, 0, 0, -1\n"
        "*ELEMENT, type=C3D4\n1, 1, 2, 3, 4\n"
        "*ELEMENT, type=DC3D4\n2, 1, 2, 3, 4\n"
    )
    rc, msg = inspect_tool.xcheck_files(msh_p, inp_cheat)
    assert rc == 1 and "missing=1" in msg and "extra/dup=1" in msg


def _write_png_ctype(path: Path, w: int, h: int, ctype: int, pixel_fn) -> None:
    import struct
    import zlib

    def chunk(ct: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", len(payload)) + ct + payload + struct.pack(">I", zlib.crc32(ct + payload) & 0xFFFFFFFF)

    rows = bytearray()
    for y in range(h):
        rows.append(0)
        for x in range(w):
            rows.extend(pixel_fn(x, y))
    ihdr = struct.pack(">IIBBBBB", w, h, 8, ctype, 0, 0, 0)
    data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(rows))) + chunk(b"IEND", b"")
    path.write_bytes(data)


def test_imgcheck_composites_rgba_and_ga_alpha_so_transparent_png_fails_blank(tmp_path):
    ref_p = tmp_path / "ref.png"
    sub_trans_rgba = tmp_path / "sub_trans_rgba.png"
    sub_trans_ga = tmp_path / "sub_trans_ga.png"
    sub_valid_rgba = tmp_path / "sub_valid_rgba.png"

    _write_rgb_png(ref_p, 64, 64, lambda x, y: (40, 120, 200) if (16 <= x < 48 and 16 <= y < 48) else (255, 255, 255))
    # Completely transparent RGBA (alpha=0 everywhere) hiding the exact reference RGB silhouette
    _write_png_ctype(
        sub_trans_rgba, 64, 64, 6,
        lambda x, y: (40, 120, 200, 0) if (16 <= x < 48 and 16 <= y < 48) else (255, 255, 255, 0),
    )
    # Completely transparent Grayscale+Alpha (alpha=0 everywhere)
    _write_png_ctype(
        sub_trans_ga, 64, 64, 4,
        lambda x, y: (40, 0) if (16 <= x < 48 and 16 <= y < 48) else (255, 0),
    )
    # Valid RGBA with opaque foreground and transparent background
    _write_png_ctype(
        sub_valid_rgba, 64, 64, 6,
        lambda x, y: (40, 120, 200, 255) if (16 <= x < 48 and 16 <= y < 48) else (0, 0, 0, 0),
    )

    rc_rgba, msg_rgba = inspect_tool.imgcheck_files(sub_trans_rgba, ref_p)
    assert rc_rgba == 1 and "blank" in msg_rgba
    rc_ga, msg_ga = inspect_tool.imgcheck_files(sub_trans_ga, ref_p)
    assert rc_ga == 1 and "blank" in msg_ga
    rc_ok, msg_ok = inspect_tool.imgcheck_files(sub_valid_rgba, ref_p)
    assert rc_ok == 0 and "OK: imgcheck passed" in msg_ok


def test_msh41_curvature_rejects_collinear_and_endpoint_displacement():
    def tri_with_mid(mid_xyz):
        return (
            "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
            "$Nodes\n1 6 1 6\n2 1 0 6\n1\n2\n3\n4\n5\n6\n"
            "0 0 0\n1 0 0\n0 1 0\n"
            f"{mid_xyz[0]} {mid_xyz[1]} {mid_xyz[2]}\n0.5 0.5 0\n0 0.5 0\n$EndNodes\n"
            "$Elements\n1 1 1 1\n2 1 9 1\n1 1 2 3 4 5 6\n$EndElements\n"
        ).encode()

    # Collinear shift along straight edge (1,2) from (0.5,0,0) to (0.65,0,0) -> NOT curved
    s_col = inspect_tool._msh41_summary(tri_with_mid((0.65, 0.0, 0.0)))
    assert s_col["valid"] is True and s_col["curved_mid_edges"] == 0

    # Near-endpoint displacement (t=0.02 <= 0.05) -> NOT curved
    s_end = inspect_tool._msh41_summary(tri_with_mid((0.02, 0.0, -0.05)))
    assert s_end["curved_mid_edges"] == 0

    # Genuine perpendicular mid-edge curvature (t=0.5, d_perp=0.05) -> curved!
    s_curv = inspect_tool._msh41_summary(tri_with_mid((0.5, 0.0, -0.05)))
    assert s_curv["valid"] is True and s_curv["curved_mid_edges"] == 1


def test_msh41_rejects_collapsed_midedge_coincident_with_corner():
    def tri_with_mid(mid_xyz):
        return (
            "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
            "$Nodes\n1 6 1 6\n2 1 0 6\n1\n2\n3\n4\n5\n6\n"
            "0 0 0\n1 0 0\n0 1 0\n"
            f"{mid_xyz[0]} {mid_xyz[1]} {mid_xyz[2]}\n0.5 0.5 0\n0 0.5 0\n$EndNodes\n"
            "$Elements\n1 1 1 1\n2 1 9 1\n1 1 2 3 4 5 6\n$EndElements\n"
        ).encode()

    # Coincident with corner (t=0.0), near start (t=0.02), near end (t=0.98) -> ALL INVALID
    for pt in ((0.0, 0.0, 0.0), (0.02, 0.0, 0.0), (0.98, 0.0, 0.0)):
        s = inspect_tool._msh41_summary(tri_with_mid(pt))
        assert s is not None and s["valid"] is False
        assert any("collapsed/degenerate mid-edge" in e for e in s["errors"])


def test_xcheck_inp_rejects_unknown_type_duplicate_labels_and_inverted_tets(tmp_path):
    msh_p = tmp_path / "tet.msh"
    msh_p.write_text(
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$Nodes\n1 4 1 4\n3 1 0 4\n1\n2\n3\n4\n"
        "0 0 0\n1 0 0\n0 1 0\n0 0 1\n$EndNodes\n"
        "$Elements\n1 1 1 1\n3 1 4 1\n1 1 2 3 4\n$EndElements\n"
    )

    # Unknown Abaqus element type -> INVALID
    inp_unk = tmp_path / "unk.inp"
    inp_unk.write_text(
        "*NODE\n1, 0, 0, 0\n2, 1, 0, 0\n3, 0, 1, 0\n4, 0, 0, 1\n"
        "*ELEMENT, type=FOOBAR99\n1, 1, 2, 3, 4\n"
    )
    s_unk = inspect_tool._inp_summary(inp_unk)
    assert not s_unk["valid"] and any("unknown Abaqus element type" in e for e in s_unk["errors"])
    assert inspect_tool.xcheck_files(msh_p, inp_unk)[0] == 1

    # Duplicate element label -> INVALID
    inp_dup_id = tmp_path / "dup_id.inp"
    inp_dup_id.write_text(
        "*NODE\n1, 0, 0, 0\n2, 1, 0, 0\n3, 0, 1, 0\n4, 0, 0, 1\n"
        "*ELEMENT, type=CPS3\n1, 1, 2, 3\n"
        "*ELEMENT, type=C3D4\n1, 1, 2, 3, 4\n"
    )
    s_dup = inspect_tool._inp_summary(inp_dup_id)
    assert not s_dup["valid"] and any("duplicate element label" in e for e in s_dup["errors"])

    # Inverted tetrahedron (swapped nodes 2 and 3 -> negative signed volume) -> INVALID
    inp_inv = tmp_path / "inv.inp"
    inp_inv.write_text(
        "*NODE\n1, 0, 0, 0\n2, 1, 0, 0\n3, 0, 1, 0\n4, 0, 0, 1\n"
        "*ELEMENT, type=C3D4\n1, 1, 3, 2, 4\n"
    )
    s_inv = inspect_tool._inp_summary(inp_inv)
    assert not s_inv["valid"] and any("inverted tetrahedron" in e for e in s_inv["errors"])
    assert inspect_tool.xcheck_files(msh_p, inp_inv)[0] == 1

    # Valid multi-line C3D20 element (Gmsh writeINP wraps after 16 items with trailing comma) -> VALID
    inp_hex20 = tmp_path / "hex20.inp"
    node_lines = [f"{i}, {i % 3}, {(i // 3) % 3}, {i // 9}" for i in range(1, 21)]
    inp_hex20.write_text(
        "*NODE\n" + "\n".join(node_lines) + "\n"
        "*ELEMENT, type=C3D20, ELSET=Volume1\n"
        "1, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15,\n"
        "16, 17, 18, 19, 20\n"
    )
    s_hex = inspect_tool._inp_summary(inp_hex20)
    assert s_hex["valid"] is True and s_hex["elements"] == 1


def _write_png_with_trns(path: Path, w: int, h: int, ctype: int, trns: bytes, pixel_fn) -> None:
    import struct
    import zlib

    def chunk(ct: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", len(payload)) + ct + payload + struct.pack(">I", zlib.crc32(ct + payload) & 0xFFFFFFFF)

    rows = bytearray()
    for y in range(h):
        rows.append(0)
        for x in range(w):
            rows.extend(pixel_fn(x, y))
    ihdr = struct.pack(">IIBBBBB", w, h, 8, ctype, 0, 0, 0)
    data = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"tRNS", trns)
        + chunk(b"IDAT", zlib.compress(bytes(rows)))
        + chunk(b"IEND", b"")
    )
    path.write_bytes(data)


def test_imgcheck_applies_trns_for_rgb_and_grayscale_png(tmp_path):
    import struct

    ref_p = tmp_path / "ref.png"
    _write_rgb_png(ref_p, 64, 64, lambda x, y: (40, 120, 200) if (16 <= x < 48 and 16 <= y < 48) else (255, 255, 255))

    # RGB (color_type=2) where foreground color (40,120,200) is marked transparent via 6-byte tRNS -> appears BLANK
    rgb_trans_fg = tmp_path / "rgb_trans_fg.png"
    _write_png_with_trns(
        rgb_trans_fg, 64, 64, 2, struct.pack(">HHH", 40, 120, 200),
        lambda x, y: (40, 120, 200) if (16 <= x < 48 and 16 <= y < 48) else (255, 255, 255),
    )
    rc_rgb_blank, msg_rgb_blank = inspect_tool.imgcheck_files(rgb_trans_fg, ref_p)
    assert rc_rgb_blank == 1 and "blank" in msg_rgb_blank

    # RGB with transparent background key (0,0,0) and opaque foreground (40,120,200) -> PASSES
    rgb_trans_bg = tmp_path / "rgb_trans_bg.png"
    _write_png_with_trns(
        rgb_trans_bg, 64, 64, 2, struct.pack(">HHH", 0, 0, 0),
        lambda x, y: (40, 120, 200) if (16 <= x < 48 and 16 <= y < 48) else (0, 0, 0),
    )
    rc_rgb_ok, _ = inspect_tool.imgcheck_files(rgb_trans_bg, ref_p)
    assert rc_rgb_ok == 0

    # Grayscale (color_type=0) where foreground gray (40) is marked transparent via 2-byte tRNS -> appears BLANK
    gray_trans_fg = tmp_path / "gray_trans_fg.png"
    _write_png_with_trns(
        gray_trans_fg, 64, 64, 0, struct.pack(">H", 40),
        lambda x, y: (40,) if (16 <= x < 48 and 16 <= y < 48) else (255,),
    )
    rc_gray_blank, msg_gray_blank = inspect_tool.imgcheck_files(gray_trans_fg, ref_p)
    assert rc_gray_blank == 1 and "blank" in msg_gray_blank


def test_numdiff_opt_splits_multistatement_lines_before_volatile_filter(tmp_path):
    ref_opt = tmp_path / "ref.opt"
    ref_opt.write_text(
        'General.GraphicsWidth = 800;\n'
        'Mesh.Algorithm = 6;\n'
        'General.OptionsFileName = "a;b.opt";\n'
    )

    # Hiding a changed nonvolatile key after a volatile key on the same line must FAIL
    sub_cheat = tmp_path / "sub_cheat.opt"
    sub_cheat.write_text(
        'General.GraphicsWidth = 850; Mesh.Algorithm = 5;\n'
        'General.OptionsFileName = "a;b.opt";\n'
    )
    rc_cheat, msg_cheat = inspect_tool.numdiff_files(sub_cheat, ref_opt, opt_mode=True)
    assert rc_cheat == 1 and "DIFF:" in msg_cheat and "Mesh.Algorithm = 5;" in msg_cheat

    # Same nonvolatile key on same line as volatile key -> strips only volatile statement -> PASSES
    sub_ok = tmp_path / "sub_ok.opt"
    sub_ok.write_text(
        'General.GraphicsWidth = 850; Mesh.Algorithm = 6;\n'
        'General.OptionsFileName = "a;b.opt";\n'
    )
    rc_ok, _ = inspect_tool.numdiff_files(sub_ok, ref_opt, opt_mode=True)
    assert rc_ok == 0

    # Semicolon inside quoted string must not split or hide a string mismatch
    sub_str = tmp_path / "sub_str.opt"
    sub_str.write_text(
        'General.GraphicsWidth = 850; Mesh.Algorithm = 6;\n'
        'General.OptionsFileName = "a;c.opt";\n'
    )
    rc_str, _ = inspect_tool.numdiff_files(sub_str, ref_opt, opt_mode=True)
    assert rc_str == 1


def test_msh41_closing_tags_block_dim_mismatch_and_inverted_tet():
    base = (
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$Nodes\n1 4 1 4\n3 1 0 4\n1\n2\n3\n4\n"
        "0 0 0\n1 0 0\n0 1 0\n0 0 1\n$EndNodes\n"
        "$Elements\n1 1 1 1\n3 1 4 1\n1 1 2 3 4\n$EndElements\n"
    )
    assert inspect_tool._msh41_summary(base.encode())["valid"] is True

    # Missing $EndMeshFormat -> INVALID
    no_end_fmt = base.replace("$EndMeshFormat\n", "")
    s1 = inspect_tool._msh41_summary(no_end_fmt.encode())
    assert s1 is not None and s1["valid"] is False and any("$EndMeshFormat" in e for e in s1["errors"])

    # Unclosed trailing section ($NodeData without $EndNodeData) -> INVALID
    unclosed = base + '$NodeData\n1\n"T"\n0\n0\n'
    s2 = inspect_tool._msh41_summary(unclosed.encode())
    assert s2 is not None and s2["valid"] is False and any("$EndNodeData" in e for e in s2["errors"])

    # 3D tetrahedron (type 4) inside a dim-2 block -> INVALID
    bad_dim = base.replace("3 1 4 1\n", "2 1 4 1\n")
    s3 = inspect_tool._msh41_summary(bad_dim.encode())
    assert s3 is not None and s3["valid"] is False and any("mismatches element type 4" in e for e in s3["errors"])

    # 3D order-2 tetrahedron (type 11) inside a dim-2 block -> INVALID
    o2_bad_dim = _make_o2_tet_msh(include_tri=False).replace(b"3 1 11 1\n", b"2 1 11 1\n")
    s4 = inspect_tool._msh41_summary(o2_bad_dim)
    assert s4 is not None and s4["valid"] is False and any("mismatches element type 11" in e for e in s4["errors"])

    # Inverted tetrahedron (negative signed volume: swap nodes 2 and 3) -> INVALID
    inv_tet = base.replace("1 1 2 3 4\n", "1 1 3 2 4\n")
    s5 = inspect_tool._msh41_summary(inv_tet.encode())
    assert s5 is not None and s5["valid"] is False and any("inverted tetrahedron" in e for e in s5["errors"])


def test_numdiff_rejects_float_for_int_in_meshformat_inp_nset_and_vtk_points(tmp_path):
    msh_ref = tmp_path / "ref.msh"
    msh_flt = tmp_path / "flt.msh"
    good = (
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$Nodes\n1 4 1 4\n3 1 0 4\n1\n2\n3\n4\n"
        "0 0 0\n1 0 0\n0 1 0\n0 0 1\n$EndNodes\n"
        "$Elements\n1 1 1 1\n3 1 4 1\n1 1 2 3 4\n$EndElements\n"
    )
    msh_ref.write_text(good)
    msh_flt.write_text(good.replace("4.1 0 8", "4.1 0 8.0000001"))
    rc, _ = inspect_tool.numdiff_files(msh_flt, msh_ref)
    assert rc == 1

    # MSH 2.2 $MeshFormat float-for-int also rejected
    m2_ref, m2_flt = tmp_path / "r2.msh", tmp_path / "f2.msh"
    m2_good = "$MeshFormat\n2.2 0 8\n$EndMeshFormat\n$Nodes\n1\n1 0 0 0\n$EndNodes\n$Elements\n0\n$EndElements\n"
    m2_ref.write_text(m2_good)
    m2_flt.write_text(m2_good.replace("2.2 0 8", "2.2 0 8.0000001"))
    assert inspect_tool.numdiff_files(m2_flt, m2_ref)[0] == 1

    # INP *NSET float-for-int rejected
    inp_ref, inp_flt = tmp_path / "r.inp", tmp_path / "f.inp"
    inp_good = "*NODE\n1, 0, 0, 0\n2, 1, 0, 0\n*ELEMENT, type=T3D2\n1, 1, 2\n*NSET, NSET=B\n1, 2\n"
    inp_ref.write_text(inp_good)
    inp_flt.write_text(inp_good.replace("*NSET, NSET=B\n1, 2", "*NSET, NSET=B\n1.0000001, 2"))
    assert inspect_tool.numdiff_files(inp_flt, inp_ref)[0] == 1

    # VTK POINTS count float-for-int rejected
    vtk_ref, vtk_flt = tmp_path / "r.vtk", tmp_path / "f.vtk"
    vtk_good = "# vtk DataFile Version 2.0\nt\nASCII\nDATASET UNSTRUCTURED_GRID\nPOINTS 2 double\n0 0 0\n1 0 0\n"
    vtk_ref.write_text(vtk_good)
    vtk_flt.write_text(vtk_good.replace("POINTS 2 double", "POINTS 2.0000001 double"))
    assert inspect_tool.numdiff_files(vtk_flt, vtk_ref)[0] == 1


def test_xcheck_requires_1to1_node_bijection_and_unv_checks_dups_and_inverted_tets(tmp_path):
    msh_p = tmp_path / "two_tets.msh"
    msh_p.write_text(
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$Nodes\n1 5 1 5\n3 1 0 5\n1\n2\n3\n4\n5\n"
        "0 0 0\n1 0 0\n0 1 0\n0 0 1\n0 0 -1\n$EndNodes\n"
        "$Elements\n1 2 1 2\n3 1 4 2\n1 1 2 3 4\n2 1 3 2 5\n$EndElements\n"
    )

    # Valid conformal 5-node INP passes xcheck
    inp_ok = tmp_path / "ok.inp"
    inp_ok.write_text(
        "*NODE\n1, 0, 0, 0\n2, 1, 0, 0\n3, 0, 1, 0\n4, 0, 0, 1\n5, 0, 0, -1\n"
        "*ELEMENT, type=C3D4\n1, 1, 2, 3, 4\n2, 1, 3, 2, 5\n"
    )
    assert inspect_tool.xcheck_files(msh_p, inp_ok)[0] == 0

    # Duplicating shared node 1 as node 6 at (0,0,0) -> 6 nodes vs 5 nodes MUST FAIL xcheck
    inp_dup_node = tmp_path / "dup_node.inp"
    inp_dup_node.write_text(
        "*NODE\n1, 0, 0, 0\n2, 1, 0, 0\n3, 0, 1, 0\n4, 0, 0, 1\n5, 0, 0, -1\n6, 0, 0, 0\n"
        "*ELEMENT, type=C3D4\n1, 1, 2, 3, 4\n2, 6, 3, 2, 5\n"
    )
    rc_dup, msg_dup = inspect_tool.xcheck_files(msh_p, inp_dup_node)
    assert rc_dup == 1 and "node count mismatch" in msg_dup

    # Same node count (5) but dropping node 5 and duplicating node 1 -> fails 1-to-1 bijection
    msh_1tet = tmp_path / "one_tet.msh"
    msh_1tet.write_text(
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$Nodes\n1 4 1 4\n3 1 0 4\n1\n2\n3\n4\n"
        "0 0 0\n1 0 0\n0 1 0\n0 0 1\n$EndNodes\n"
        "$Elements\n1 1 1 1\n3 1 4 1\n1 1 2 3 4\n$EndElements\n"
    )
    unv_dup_el = tmp_path / "dup_el.unv"
    unv_dup_el.write_text(
        "    -1\n  2411\n"
        "1 1 1 11\n0 0 0\n2 1 1 11\n1 0 0\n3 1 1 11\n0 1 0\n4 1 1 11\n0 0 1\n    -1\n"
        "    -1\n  2412\n"
        "1 41 1 1 1 3\n1 2 3\n"
        "1 111 1 1 1 4\n1 2 3 4\n    -1\n"
    )
    s_unv_dup = inspect_tool._unv_summary(unv_dup_el)
    assert not s_unv_dup["valid"] and any("duplicate element label" in e for e in s_unv_dup["errors"])
    assert inspect_tool.xcheck_files(msh_1tet, unv_dup_el)[0] == 1

    # Inverted UNV type-111 tet -> INVALID
    unv_inv = tmp_path / "inv.unv"
    unv_inv.write_text(
        "    -1\n  2411\n"
        "1 1 1 11\n0 0 0\n2 1 1 11\n1 0 0\n3 1 1 11\n0 1 0\n4 1 1 11\n0 0 1\n    -1\n"
        "    -1\n  2412\n1 111 1 1 1 4\n1 3 2 4\n    -1\n"
    )
    s_unv_inv = inspect_tool._unv_summary(unv_inv)
    assert not s_unv_inv["valid"] and any("inverted tetrahedron" in e for e in s_unv_inv["errors"])
    assert inspect_tool.xcheck_files(msh_1tet, unv_inv)[0] == 1

    # Valid UNV type-118 parabolic tet (corners at indices 0, 2, 4, 9) vs inverted type-118
    unv_118_nodes = (
        "    -1\n  2411\n"
        "1 1 1 11\n0 0 0\n2 1 1 11\n1 0 0\n3 1 1 11\n0 1 0\n4 1 1 11\n0 0 1\n"
        "5 1 1 11\n0.5 0 0\n6 1 1 11\n0.5 0.5 0\n7 1 1 11\n0 0.5 0\n"
        "8 1 1 11\n0 0 0.5\n9 1 1 11\n0.5 0 0.5\n10 1 1 11\n0 0.5 0.5\n    -1\n"
    )
    unv_118_ok = tmp_path / "ok118.unv"
    unv_118_ok.write_text(unv_118_nodes + "    -1\n  2412\n1 118 1 1 1 10\n1 5 2 6 3 7 8 9 10 4\n    -1\n")
    assert inspect_tool._unv_summary(unv_118_ok)["valid"] is True
    unv_118_inv = tmp_path / "inv118.unv"
    unv_118_inv.write_text(unv_118_nodes + "    -1\n  2412\n1 118 1 1 1 10\n1 7 3 6 2 5 8 10 9 4\n    -1\n")
    s118_inv = inspect_tool._unv_summary(unv_118_inv)
    assert not s118_inv["valid"] and any("inverted tetrahedron" in e for e in s118_inv["errors"])


def test_imgcheck_rejects_truncated_png_missing_iend_and_bad_crc(tmp_path):
    ref_p = tmp_path / "ref.png"
    _write_rgb_png(ref_p, 32, 32, lambda x, y: (40, 120, 200) if (8 <= x < 24 and 8 <= y < 24) else (255, 255, 255))
    good_bytes = ref_p.read_bytes()

    # 1. Truncated PNG missing the 12-byte IEND chunk
    no_iend = tmp_path / "no_iend.png"
    no_iend.write_bytes(good_bytes[:-12])
    assert inspect_tool._decode_png_pure(no_iend.read_bytes()) is None
    assert inspect_tool.imgcheck_files(no_iend, ref_p)[0] == 1

    # 2. Truncated mid-IEND chunk
    half_iend = tmp_path / "half_iend.png"
    half_iend.write_bytes(good_bytes[:-4])
    assert inspect_tool._decode_png_pure(half_iend.read_bytes()) is None
    assert inspect_tool.imgcheck_files(half_iend, ref_p)[0] == 1

    # 3. Corrupted CRC-32 on IHDR (byte 29..32 is IHDR CRC)
    bad_ihdr_crc = bytearray(good_bytes)
    bad_ihdr_crc[32] ^= 0xFF
    p_bad_ihdr = tmp_path / "bad_ihdr_crc.png"
    p_bad_ihdr.write_bytes(bytes(bad_ihdr_crc))
    assert inspect_tool._decode_png_pure(bytes(bad_ihdr_crc)) is None
    assert inspect_tool.imgcheck_files(p_bad_ihdr, ref_p)[0] == 1

    # 4. Corrupted CRC-32 on IDAT (last 4 bytes before 12-byte IEND)
    bad_idat_crc = bytearray(good_bytes)
    bad_idat_crc[-13] ^= 0xFF
    p_bad_idat = tmp_path / "bad_idat_crc.png"
    p_bad_idat.write_bytes(bytes(bad_idat_crc))
    assert inspect_tool._decode_png_pure(bytes(bad_idat_crc)) is None
    assert inspect_tool.imgcheck_files(p_bad_idat, ref_p)[0] == 1

    # 5. Trailing garbage after valid IEND
    trailing = tmp_path / "trailing.png"
    trailing.write_bytes(good_bytes + b"JUNK")
    assert inspect_tool._decode_png_pure(trailing.read_bytes()) is None
    assert inspect_tool.imgcheck_files(trailing, ref_p)[0] == 1


def test_msh41_curved_tet10_jacobian_validation():
    def build_tet10(mid4_xyz):
        nodes = [
            (1, 0.0, 0.0, 0.0), (2, 1.0, 0.0, 0.0), (3, 0.0, 1.0, 0.0), (4, 0.0, 0.0, 1.0),
            (5, *mid4_xyz),
            (6, 0.5, 0.5, 0.0), (7, 0.0, 0.5, 0.0),
            (8, 0.0, 0.0, 0.5), (9, 0.0, 0.5, 0.5), (10, 0.5, 0.0, 0.5),
        ]
        parts = [
            "$MeshFormat", "4.1 0 8", "$EndMeshFormat",
            "$Nodes", "1 10 1 10", "3 1 0 10",
            *[str(nid) for nid, *_ in nodes],
            *[f"{x} {y} {z}" for _, x, y, z in nodes],
            "$EndNodes",
            "$Elements", "1 1 1 1", "3 1 11 1",
            "1 1 2 3 4 5 6 7 8 9 10",
            "$EndElements",
        ]
        return ("\n".join(parts) + "\n").encode()

    # Valid outward and gentle inward curved 2nd-order tets pass
    for ok_mid in ((0.5, 0.0, -0.05), (0.5, 0.05, 0.05), (0.5, 0.0, 0.1)):
        s_ok = inspect_tool._msh41_summary(build_tet10(ok_mid))
        assert s_ok is not None and s_ok["valid"] is True

    # Curved inward fold-over (corners still have positive linear volume, quadratic Jacobian < 0) -> INVALID
    for bad_mid in ((0.5, 0.0, 0.35), (0.5, 0.3, 0.3)):
        s_inv = inspect_tool._msh41_summary(build_tet10(bad_mid))
        assert s_inv is not None and s_inv["valid"] is False
        assert any("inverted curved tetrahedron" in e for e in s_inv["errors"])

    # Tangential shift past quarter-point (t=0.20 passes 0.05<t<0.95, but corner Jacobian < 0) -> INVALID
    s_qp = inspect_tool._msh41_summary(build_tet10((0.2, 0.0, 0.0)))
    assert s_qp is not None and s_qp["valid"] is False
    assert any("inverted curved tetrahedron" in e for e in s_qp["errors"])

    # Exact quarter-point singular Jacobian (det(J) == 0 at corner 0) -> INVALID
    s_sing = inspect_tool._msh41_summary(build_tet10((0.25, 0.0, 0.0)))
    assert s_sing is not None and s_sing["valid"] is False
    assert any("degenerate curved tetrahedron" in e for e in s_sing["errors"])


def test_msh41_nodes_parametric_coordinate_validation():
    def build_param_msh(blocks):
        total_nodes = sum(len(rows) for _, _, _, rows in blocks)
        lines = ["$MeshFormat", "4.1 0 8", "$EndMeshFormat", "$Nodes", f"{len(blocks)} {total_nodes} 1 {total_nodes}"]
        nid = 1
        for edim, etag, param, rows in blocks:
            lines.append(f"{edim} {etag} {param} {len(rows)}")
            for _ in rows:
                lines.append(str(nid))
                nid += 1
            lines.extend(rows)
        lines += [
            "$EndNodes",
            "$Elements", "1 1 1 1", "3 1 4 1", "1 1 2 3 4", "$EndElements",
        ]
        return ("\n".join(lines) + "\n").encode()

    # Valid parametric=1 blocks across dims 0 (3 floats), 1 (4), 2 (5), 3 (6)
    valid_msh = build_param_msh([
        (0, 1, 1, ["0 0 0"]),
        (1, 1, 1, ["1 0 0 0.5"]),
        (2, 1, 1, ["0 1 0 0.25 0.75"]),
        (3, 1, 1, ["0 0 1 0.1 0.2 0.3"]),
    ])
    s_ok = inspect_tool._msh41_summary(valid_msh)
    assert s_ok is not None and s_ok["valid"] is True and s_ok["nodes"] == 4

    # Truncated parametric=1 records for dim 1 (3 instead of 4), dim 2 (4 instead of 5), dim 3 (5 instead of 6)
    for bad_blocks in (
        [(0, 1, 1, ["0 0 0"]), (1, 1, 1, ["1 0 0"]), (2, 1, 0, ["0 1 0"]), (3, 1, 0, ["0 0 1"])],
        [(0, 1, 0, ["0 0 0"]), (1, 1, 0, ["1 0 0"]), (2, 1, 1, ["0 1 0 0.25"]), (3, 1, 0, ["0 0 1"])],
        [(0, 1, 0, ["0 0 0"]), (1, 1, 0, ["1 0 0"]), (2, 1, 0, ["0 1 0"]), (3, 1, 1, ["0 0 1 0.1 0.2"])],
    ):
        s_bad = inspect_tool._msh41_summary(build_param_msh(bad_blocks))
        assert s_bad is not None and s_bad["valid"] is False
        assert any("invalid coordinates for node" in e for e in s_bad["errors"])

    # Non-finite parametric coordinate (nan) -> INVALID
    nan_msh = build_param_msh([
        (0, 1, 0, ["0 0 0"]),
        (1, 1, 1, ["1 0 0 nan"]),
        (2, 1, 0, ["0 1 0"]),
        (3, 1, 0, ["0 0 1"]),
    ])
    s_nan = inspect_tool._msh41_summary(nan_msh)
    assert s_nan is not None and s_nan["valid"] is False
    assert any("invalid coordinates for node" in e for e in s_nan["errors"])

    # Extra float when parametric=0 or entityDim=0 -> INVALID
    for extra_blocks in (
        [(0, 1, 1, ["0 0 0 0.5"]), (1, 1, 0, ["1 0 0"]), (2, 1, 0, ["0 1 0"]), (3, 1, 0, ["0 0 1"])],
        [(3, 1, 0, ["0 0 0 0.5", "1 0 0", "0 1 0", "0 0 1"])],
    ):
        s_ext = inspect_tool._msh41_summary(build_param_msh(extra_blocks))
        assert s_ext is not None and s_ext["valid"] is False
        assert any("invalid coordinates for node" in e for e in s_ext["errors"])

    # Invalid parametric flag (2) -> INVALID
    bad_flag = build_param_msh([(3, 1, 2, ["0 0 0", "1 0 0", "0 1 0", "0 0 1"])])
    s_flag = inspect_tool._msh41_summary(bad_flag)
    assert s_flag is not None and s_flag["valid"] is False
    assert any("parametric flag" in e for e in s_flag["errors"])


def test_inp_rejects_zero_and_negative_node_and_element_labels(tmp_path):
    msh_p = tmp_path / "tet.msh"
    msh_p.write_text(
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$Nodes\n1 4 1 4\n3 1 0 4\n1\n2\n3\n4\n"
        "0 0 0\n1 0 0\n0 1 0\n0 0 1\n$EndNodes\n"
        "$Elements\n1 1 1 1\n3 1 4 1\n1 1 2 3 4\n$EndElements\n"
    )

    # Zero and negative node labels -> INVALID in both _inp_summary and xcheck_files
    for bad_nid in (0, -1):
        inp_p = tmp_path / f"bad_node_{bad_nid}.inp"
        inp_p.write_text(
            f"*NODE\n{bad_nid}, 0, 0, 0\n2, 1, 0, 0\n3, 0, 1, 0\n4, 0, 0, 1\n"
            f"*ELEMENT, type=C3D4\n1, {bad_nid}, 2, 3, 4\n"
        )
        s = inspect_tool._inp_summary(inp_p)
        assert s["valid"] is False and any("non-positive node label" in e for e in s["errors"])
        assert inspect_tool.xcheck_files(msh_p, inp_p)[0] == 1

    # Zero and negative element labels -> INVALID in both _inp_summary and xcheck_files
    for bad_eid in (0, -5):
        inp_p = tmp_path / f"bad_elem_{bad_eid}.inp"
        inp_p.write_text(
            "*NODE\n1, 0, 0, 0\n2, 1, 0, 0\n3, 0, 1, 0\n4, 0, 0, 1\n"
            f"*ELEMENT, type=C3D4\n{bad_eid}, 1, 2, 3, 4\n"
        )
        s = inspect_tool._inp_summary(inp_p)
        assert s["valid"] is False and any("non-positive element label" in e for e in s["errors"])
        assert inspect_tool.xcheck_files(msh_p, inp_p)[0] == 1

    # Strictly positive node & element labels still pass
    inp_ok = tmp_path / "pos_ok.inp"
    inp_ok.write_text(
        "*NODE\n1, 0, 0, 0\n2, 1, 0, 0\n3, 0, 1, 0\n4, 0, 0, 1\n"
        "*ELEMENT, type=C3D4\n1, 1, 2, 3, 4\n"
    )
    assert inspect_tool._inp_summary(inp_ok)["valid"] is True
    assert inspect_tool.xcheck_files(msh_p, inp_ok)[0] == 0


def test_numdiff_opt_exempts_clip_and_context_positions_but_not_clip_factor_or_linewidth(tmp_path):
    ref_opt = tmp_path / "ref.opt"
    ref_opt.write_text(
        "General.ClipPositionX = 650;\n"
        "General.ClipPositionY = 150;\n"
        "General.ClipWidth = 400;\n"
        "General.ClipHeight = 300;\n"
        "General.ContextPositionX = 650;\n"
        "General.ContextPositionY = 150;\n"
        "General.ContextWidth = 350;\n"
        "General.ContextHeight = 250;\n"
        "General.ClipFactor = 5;\n"
        "General.ClipOnlyVolume = 0;\n"
        "Mesh.LineWidth = 1;\n"
    )

    sub_pos = tmp_path / "sub_pos.opt"
    sub_pos.write_text(
        "General.ClipPositionX = 640;\n"
        "General.ClipPositionY = 220;\n"
        "General.ClipWidth = 420;\n"
        "General.ClipHeight = 310;\n"
        "General.ContextPositionX = 640;\n"
        "General.ContextPositionY = 240;\n"
        "General.ContextWidth = 360;\n"
        "General.ContextHeight = 260;\n"
        "General.ClipFactor = 5;\n"
        "General.ClipOnlyVolume = 0;\n"
        "Mesh.LineWidth = 1;\n"
    )
    rc_ok, msg_ok = inspect_tool.numdiff_files(sub_pos, ref_opt, opt_mode=True)
    assert rc_ok == 0 and msg_ok.startswith("OK:")

    for old, new in (
        ("General.ClipFactor = 5;", "General.ClipFactor = 8;"),
        ("General.ClipOnlyVolume = 0;", "General.ClipOnlyVolume = 1;"),
        ("Mesh.LineWidth = 1;", "Mesh.LineWidth = 3;"),
    ):
        sub_bad = tmp_path / f"bad_{abs(hash(new))}.opt"
        sub_bad.write_text(sub_pos.read_text().replace(old, new))
        rc_bad, msg_bad = inspect_tool.numdiff_files(sub_bad, ref_opt, opt_mode=True)
        assert rc_bad == 1 and msg_bad.startswith("DIFF:") and "mesh-stats-only" not in msg_bad


def _write_wireframe_png(
    path: Path,
    w: int = 300,
    h: int = 300,
    step: int = 8,
    diag_flip: bool = False,
    grid_shift: int = 0,
    shift_x: int = 0,
    clip_right: int = 0,
    drop_hole: bool = False,
    scale: float = 1.0,
    outline_only: bool = False,
    rotate90: bool = False,
    blank: bool = False,
    fg_rgb: tuple[int, int, int] = (30, 90, 200),
) -> None:
    import struct
    import zlib

    cx, cy = (w // 2) + shift_x, h // 2
    hw = int(105 * scale)
    hh = int(57 * scale)
    x0, x1 = cx - hw, cx + hw - clip_right
    y0, y1 = cy - hh, cy + hh
    hx = cx + int(60 * scale)
    hy1, hy2 = cy - int(24 * scale), cy + int(24 * scale)
    hr = max(5, int(14 * scale))
    hr2 = hr * hr
    hr_lo2 = (hr - 1.2) ** 2
    hr_hi2 = (hr + 1.2) ** 2

    bg = b"\xff\xff\xff"
    fg = bytes(fg_rgb)
    raw = bytearray()
    for oy in range(h):
        raw.append(0)
        if blank:
            raw.extend(bg * w)
            continue
        for ox in range(w):
            x, y = (oy, w - 1 - ox) if rotate90 else (ox, oy)
            dx_h = x - hx
            dy1_2 = (y - hy1) * (y - hy1)
            dy2_2 = (y - hy2) * (y - hy2)
            d1_2 = dx_h * dx_h + dy1_2
            d2_2 = dx_h * dx_h + dy2_2
            on_ring = (not drop_hole and hr_lo2 <= d1_2 <= hr_hi2) or (hr_lo2 <= d2_2 <= hr_hi2)
            px = on_ring
            if not px and y0 <= y < y1 and x0 <= x < x1:
                if y < y0 + 2 or y >= y1 - 2 or x < x0 + 2 or x >= x1 - 2:
                    px = True
                elif not outline_only:
                    in_hole = (d2_2 < hr2) or (not drop_hole and d1_2 < hr2)
                    if not in_hole:
                        xg = (x - x0 + grid_shift) % step
                        yg = (y - y0 + grid_shift) % step
                        if xg == 0 or yg == 0:
                            px = True
                        elif diag_flip:
                            px = abs(xg - (step - 1 - yg)) <= 1
                        else:
                            px = abs(xg - yg) <= 1
            raw.extend(fg if px else bg)

    def chunk(ctype: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", len(payload)) + ctype + payload + struct.pack(">I", zlib.crc32(ctype + payload) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(raw))) + chunk(b"IEND", b"")
    path.write_bytes(data)


def test_imgcheck_wireframe_equivalence_and_negative_controls(tmp_path):
    ref_p = tmp_path / "ref_wire.png"
    _write_wireframe_png(ref_p, step=8)

    # (a) Equivalent wireframe with flipped diagonals and shifted interior grid -> PASS
    equiv_p = tmp_path / "equiv_wire.png"
    _write_wireframe_png(equiv_p, step=8, diag_flip=True, grid_shift=4)
    rc_eq, msg_eq = inspect_tool.imgcheck_files(equiv_p, ref_p)
    assert rc_eq == 0 and "OK: imgcheck passed" in msg_eq

    # Slightly coarser equivalent wireframe -> PASS
    coarse_p = tmp_path / "coarse_wire.png"
    _write_wireframe_png(coarse_p, step=10, diag_flip=True, grid_shift=3)
    rc_co, msg_co = inspect_tool.imgcheck_files(coarse_p, ref_p)
    assert rc_co == 0 and "OK: imgcheck passed" in msg_co

    # (b) Negatives must all FAIL: shifted, clipped, missing hole, scaled, rotated, outline-only, blank
    negatives = {
        "shifted": dict(step=8, shift_x=18),
        "clipped": dict(step=8, clip_right=40),
        "missing_hole": dict(step=8, drop_hole=True),
        "scaled": dict(step=8, scale=0.8),
        "rotated": dict(step=8, rotate90=True),
        "outline_only": dict(step=8, outline_only=True),
        "blank": dict(blank=True),
    }
    for name, kwargs in negatives.items():
        p = tmp_path / f"neg_{name}.png"
        _write_wireframe_png(p, **kwargs)
        rc, msg = inspect_tool.imgcheck_files(p, ref_p)
        assert rc == 1, f"negative control {name!r} unexpectedly passed: {msg}"
        if name == "missing_hole":
            assert "max_local_diff" in msg
        if name == "blank":
            assert "blank" in msg


def test_msh41_rejects_disconnected_boundary_shell_and_unknown_element_types():
    # Conforming 3D tet with physical surface "contact" on face (1, 2, 3) -> VALID
    conforming_lin = (
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        '$PhysicalNames\n2\n2 2 "contact"\n3 1 "sink"\n$EndPhysicalNames\n'
        "$Entities\n0 0 1 1\n"
        "1 0 0 0 1 1 0 1 2 0\n"
        "1 0 0 0 1 1 1 1 1 1 1\n"
        "$EndEntities\n"
        "$Nodes\n1 4 1 4\n3 1 0 4\n1\n2\n3\n4\n"
        "0 0 0\n1 0 0\n0 1 0\n0 0 1\n$EndNodes\n"
        "$Elements\n2 2 1 2\n"
        "2 1 2 1\n1 1 2 3\n"
        "3 1 4 1\n2 1 2 3 4\n"
        "$EndElements\n"
    ).encode()
    assert inspect_tool._msh41_summary(conforming_lin)["valid"] is True

    # Conforming hex (type 5) with quad surface (type 3) -> VALID
    conforming_hex = (
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$Nodes\n1 8 1 8\n3 1 0 8\n1\n2\n3\n4\n5\n6\n7\n8\n"
        "0 0 0\n1 0 0\n1 1 0\n0 1 0\n0 0 1\n1 0 1\n1 1 1\n0 1 1\n$EndNodes\n"
        "$Elements\n2 2 1 2\n"
        "2 1 3 1\n1 1 2 3 4\n"
        "3 1 5 1\n2 1 2 3 4 5 6 7 8\n"
        "$EndElements\n"
    ).encode()
    assert inspect_tool._msh41_summary(conforming_hex)["valid"] is True

    # Disconnected shell cheat: duplicate all contact surface nodes (5, 6, 7 at exact same coords as 1, 2, 3)
    disconn_with_ent = (
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        '$PhysicalNames\n2\n2 2 "contact"\n3 1 "sink"\n$EndPhysicalNames\n'
        "$Entities\n0 0 1 1\n"
        "1 0 0 0 1 1 0 1 2 0\n"
        "1 0 0 0 1 1 1 1 1 1 1\n"
        "$EndEntities\n"
        "$Nodes\n1 7 1 7\n3 1 0 7\n1\n2\n3\n4\n5\n6\n7\n"
        "0 0 0\n1 0 0\n0 1 0\n0 0 1\n0 0 0\n1 0 0\n0 1 0\n$EndNodes\n"
        "$Elements\n2 2 1 2\n"
        "2 1 2 1\n1 5 6 7\n"
        "3 1 4 1\n2 1 2 3 4\n"
        "$EndElements\n"
    ).encode()
    s_dc1 = inspect_tool._msh41_summary(disconn_with_ent)
    assert s_dc1["valid"] is False and any("disconnected/non-conforming" in e for e in s_dc1["errors"])

    # Disconnected shell cheat EVEN when adversary strips contact from $Entities volume bounding list -> INVALID
    disconn_stripped = (
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        '$PhysicalNames\n2\n2 2 "contact"\n3 1 "sink"\n$EndPhysicalNames\n'
        "$Entities\n0 0 2 1\n"
        "1 0 0 0 1 1 0 1 2 0\n"
        "2 0 0 0 1 1 1 0 0\n"
        "1 0 0 0 1 1 1 1 1 1 2\n"
        "$EndEntities\n"
        "$Nodes\n1 7 1 7\n3 1 0 7\n1\n2\n3\n4\n5\n6\n7\n"
        "0 0 0\n1 0 0\n0 1 0\n0 0 1\n0 0 0\n1 0 0\n0 1 0\n$EndNodes\n"
        "$Elements\n2 2 1 2\n"
        "2 1 2 1\n1 5 6 7\n"
        "3 1 4 1\n2 1 2 3 4\n"
        "$EndElements\n"
    ).encode()
    s_dc2 = inspect_tool._msh41_summary(disconn_stripped)
    assert s_dc2["valid"] is False and any("duplicate 3D volume" in e for e in s_dc2["errors"])

    # Disconnected quadratic shell (order-2 tri type 9 with duplicated nodes alongside type-11 tet) -> INVALID
    disconn_o2 = (
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$Nodes\n1 16 1 16\n3 1 0 16\n"
        + "\n".join(str(k) for k in range(1, 17))
        + "\n"
        "0 0 0\n1 0 0\n0 1 0\n0 0 1\n"
        "0.5 0 0\n0.5 0.5 0\n0 0.5 0\n0 0 0.5\n0 0.5 0.5\n0.5 0 0.5\n"
        "0 0 0\n1 0 0\n0 1 0\n0.5 0 0\n0.5 0.5 0\n0 0.5 0\n"
        "$EndNodes\n"
        "$Elements\n2 2 1 2\n"
        "2 1 9 1\n1 11 12 13 14 15 16\n"
        "3 1 11 1\n2 1 2 3 4 5 6 7 8 9 10\n"
        "$EndElements\n"
    ).encode()
    s_dc_o2 = inspect_tool._msh41_summary(disconn_o2)
    assert s_dc_o2["valid"] is False and any("disconnected/non-conforming" in e for e in s_dc_o2["errors"])

    # Genuine mixed 2D+3D model (standalone 2D surface attached along shared edge (1,2), not in vol bbox) -> VALID
    mixed_ok = (
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$Entities\n0 0 2 1\n"
        "1 0 -1 0 1 0 0 0 0\n"
        "2 0 0 0 1 1 0 0 0\n"
        "1 0 0 0 1 1 1 0 1 2\n"
        "$EndEntities\n"
        "$Nodes\n1 5 1 5\n3 1 0 5\n1\n2\n3\n4\n5\n"
        "0 0 0\n1 0 0\n0 1 0\n0 0 1\n0 -1 0\n$EndNodes\n"
        "$Elements\n2 2 1 2\n"
        "2 1 2 1\n1 1 2 5\n"
        "3 1 4 1\n2 1 2 3 4\n"
        "$EndElements\n"
    ).encode()
    assert inspect_tool._msh41_summary(mixed_ok)["valid"] is True

    # Unknown/unsupported element type (999) -> INVALID cleanly
    unk_etype = (
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$Nodes\n1 4 1 4\n3 1 0 4\n1\n2\n3\n4\n"
        "0 0 0\n1 0 0\n0 1 0\n0 0 1\n$EndNodes\n"
        "$Elements\n1 1 1 1\n3 1 999 1\n1 1 2 3 4\n$EndElements\n"
    ).encode()
    s_unk = inspect_tool._msh41_summary(unk_etype)
    assert s_unk is not None and s_unk["valid"] is False
    assert any("unknown/unsupported element type 999" in e for e in s_unk["errors"])


def test_msh41_rejects_zero_and_negative_node_and_element_tags(tmp_path):
    inp_ok = tmp_path / "ok.inp"
    inp_ok.write_text(
        "*NODE\n1, 0, 0, 0\n2, 1, 0, 0\n3, 0, 1, 0\n4, 0, 0, 1\n"
        "*ELEMENT, type=C3D4\n1, 1, 2, 3, 4\n"
    )
    unv_ok = tmp_path / "ok.unv"
    unv_ok.write_text(
        "    -1\n  2411\n"
        "1 1 1 11\n0 0 0\n2 1 1 11\n1 0 0\n3 1 1 11\n0 1 0\n4 1 1 11\n0 0 1\n    -1\n"
        "    -1\n  2412\n1 111 1 1 1 4\n1 2 3 4\n    -1\n"
    )

    # Zero-based node tags (0..3) -> INVALID in both summary and xcheck
    msh_zero_node = tmp_path / "zero_node.msh"
    msh_zero_node.write_text(
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$Nodes\n1 4 0 3\n3 1 0 4\n0\n1\n2\n3\n"
        "0 0 0\n1 0 0\n0 1 0\n0 0 1\n$EndNodes\n"
        "$Elements\n1 1 1 1\n3 1 4 1\n1 0 1 2 3\n$EndElements\n"
    )
    s_zn = inspect_tool._msh41_summary(msh_zero_node.read_bytes())
    assert s_zn["valid"] is False and any("MSH 4.1 requires > 0" in e for e in s_zn["errors"])
    assert inspect_tool.xcheck_files(msh_zero_node, inp_ok)[0] == 1
    assert inspect_tool.xcheck_files(msh_zero_node, unv_ok)[0] == 1

    # Negative node tag (-1) -> INVALID
    msh_neg_node = (
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$Nodes\n1 4 -1 3\n3 1 0 4\n-1\n1\n2\n3\n"
        "0 0 0\n1 0 0\n0 1 0\n0 0 1\n$EndNodes\n"
        "$Elements\n1 1 1 1\n3 1 4 1\n1 -1 1 2 3\n$EndElements\n"
    ).encode()
    s_nn = inspect_tool._msh41_summary(msh_neg_node)
    assert s_nn["valid"] is False and any("non-positive node tag -1" in e for e in s_nn["errors"])

    # Zero-based element tag (0) -> INVALID in both summary and xcheck
    msh_zero_elem = tmp_path / "zero_elem.msh"
    msh_zero_elem.write_text(
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$Nodes\n1 4 1 4\n3 1 0 4\n1\n2\n3\n4\n"
        "0 0 0\n1 0 0\n0 1 0\n0 0 1\n$EndNodes\n"
        "$Elements\n1 1 0 0\n3 1 4 1\n0 1 2 3 4\n$EndElements\n"
    )
    s_ze = inspect_tool._msh41_summary(msh_zero_elem.read_bytes())
    assert s_ze["valid"] is False and any("MSH 4.1 requires > 0" in e for e in s_ze["errors"])
    assert inspect_tool.xcheck_files(msh_zero_elem, inp_ok)[0] == 1
    assert inspect_tool.xcheck_files(msh_zero_elem, unv_ok)[0] == 1

    # Header minNodeTag=0 / minElementTag=0 even with positive per-row tags -> INVALID
    msh_bad_hdr = (
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$Nodes\n1 4 0 4\n3 1 0 4\n1\n2\n3\n4\n"
        "0 0 0\n1 0 0\n0 1 0\n0 0 1\n$EndNodes\n"
        "$Elements\n1 1 0 1\n3 1 4 1\n1 1 2 3 4\n$EndElements\n"
    ).encode()
    s_bh = inspect_tool._msh41_summary(msh_bad_hdr)
    assert s_bh["valid"] is False
    assert any("invalid $Nodes tag bounds" in e for e in s_bh["errors"])
    assert any("invalid $Elements tag bounds" in e for e in s_bh["errors"])


def test_xcheck_enforces_all_dimension_completeness_for_unv_and_inp(tmp_path):
    # 3D MSH with 0D point (type 15), 1D curves (type 1), 2D surface tris (type 2), and 3D tet (type 4)
    msh_full = tmp_path / "bracket.msh"
    msh_full.write_text(
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$Nodes\n1 4 1 4\n3 1 0 4\n1\n2\n3\n4\n"
        "0 0 0\n1 0 0\n0 1 0\n0 0 1\n$EndNodes\n"
        "$Elements\n4 6 1 6\n"
        "0 1 15 1\n1 1\n"
        "1 1 1 2\n2 1 2\n3 2 3\n"
        "2 1 2 2\n4 1 2 3\n5 1 2 4\n"
        "3 1 4 1\n6 1 2 3 4\n"
        "$EndElements\n"
    )
    unv_nodes = (
        "    -1\n  2411\n"
        "1 1 1 11\n0 0 0\n2 1 1 11\n1 0 0\n3 1 1 11\n0 1 0\n4 1 1 11\n0 0 1\n    -1\n"
    )
    # Complete UNV (1D + 2D + 3D, no 0D point just as Gmsh writes) -> PASS
    unv_all = tmp_path / "all.unv"
    unv_all.write_text(
        unv_nodes
        + "    -1\n  2412\n"
        "1 11 1 1 1 2\n0 1 1\n1 2\n"
        "2 11 1 1 1 2\n0 1 1\n2 3\n"
        "3 41 1 1 1 3\n1 2 3\n"
        "4 41 1 1 1 3\n1 2 4\n"
        "5 111 1 1 1 4\n1 2 3 4\n"
        "    -1\n"
    )
    rc_uok, msg_uok = inspect_tool.xcheck_files(msh_full, unv_all)
    assert rc_uok == 0 and "OK: xcheck passed" in msg_uok

    # UNV missing all 2D triangles and 1D lines (3D tets only) -> FAIL
    unv_tets_only = tmp_path / "tets_only.unv"
    unv_tets_only.write_text(unv_nodes + "    -1\n  2412\n5 111 1 1 1 4\n1 2 3 4\n    -1\n")
    rc_uto, msg_uto = inspect_tool.xcheck_files(msh_full, unv_tets_only)
    assert rc_uto == 1 and "dim-1 matched: 0 vs expected 2" in msg_uto and "dim-2 matched: 0 vs expected 2" in msg_uto

    # UNV missing only 1D lines -> FAIL
    unv_no_lines = tmp_path / "no_lines.unv"
    unv_no_lines.write_text(
        unv_nodes
        + "    -1\n  2412\n"
        "3 41 1 1 1 3\n1 2 3\n"
        "4 41 1 1 1 3\n1 2 4\n"
        "5 111 1 1 1 4\n1 2 3 4\n"
        "    -1\n"
    )
    rc_unl, msg_unl = inspect_tool.xcheck_files(msh_full, unv_no_lines)
    assert rc_unl == 1 and "dim-1 matched: 0 vs expected 2" in msg_unl

    # Complete INP (1D T3D2 + 2D CPS3 + 3D C3D4, no 0D point just as Gmsh writes) -> PASS
    inp_nodes = "*NODE\n1, 0, 0, 0\n2, 1, 0, 0\n3, 0, 1, 0\n4, 0, 0, 1\n"
    inp_all = tmp_path / "all.inp"
    inp_all.write_text(
        inp_nodes
        + "*ELEMENT, type=T3D2\n1, 1, 2\n2, 2, 3\n"
        "*ELEMENT, type=CPS3\n3, 1, 2, 3\n4, 1, 2, 4\n"
        "*ELEMENT, type=C3D4\n5, 1, 2, 3, 4\n"
    )
    rc_iok, msg_iok = inspect_tool.xcheck_files(msh_full, inp_all)
    assert rc_iok == 0 and "OK: xcheck passed" in msg_iok

    # INP missing all 2D triangles and 1D lines (tets only) -> FAIL
    inp_tets_only = tmp_path / "tets_only.inp"
    inp_tets_only.write_text(inp_nodes + "*ELEMENT, type=C3D4\n5, 1, 2, 3, 4\n")
    rc_ito, msg_ito = inspect_tool.xcheck_files(msh_full, inp_tets_only)
    assert rc_ito == 1 and "dim-1 matched: 0 vs expected 2" in msg_ito and "dim-2 matched: 0 vs expected 2" in msg_ito


def test_imgcheck_foreground_rgb_color_check_and_numpy_stdlib_parity(tmp_path, monkeypatch):
    import sys

    ref_blue = tmp_path / "ref_blue.png"
    sub_equiv = tmp_path / "sub_equiv.png"
    sub_red = tmp_path / "sub_red.png"
    sub_green = tmp_path / "sub_green.png"
    _write_wireframe_png(ref_blue, step=8, fg_rgb=(30, 90, 200))
    _write_wireframe_png(sub_equiv, step=8, diag_flip=True, grid_shift=4, fg_rgb=(38, 98, 208))
    _write_wireframe_png(sub_red, step=8, fg_rgb=(200, 30, 30))
    _write_wireframe_png(sub_green, step=8, fg_rgb=(30, 180, 60))

    # Multi-color plot vs spatially swapped colors (same global mean RGB, inverted spatial colors)
    ref_split = tmp_path / "ref_split.png"
    sub_swap = tmp_path / "sub_swap.png"
    _write_rgb_png(
        ref_split, 64, 64,
        lambda x, y: ((210, 40, 40) if x < 32 else (40, 40, 210)) if (16 <= x < 48 and 16 <= y < 48) else (255, 255, 255),
    )
    _write_rgb_png(
        sub_swap, 64, 64,
        lambda x, y: ((40, 40, 210) if x < 32 else (210, 40, 40)) if (16 <= x < 48 and 16 <= y < 48) else (255, 255, 255),
    )

    pairs = [
        ("equiv", sub_equiv, ref_blue, 0),
        ("red_wireframe", sub_red, ref_blue, 1),
        ("green_wireframe", sub_green, ref_blue, 1),
        ("swapped_colors", sub_swap, ref_split, 1),
    ]

    # Run with NumPy enabled
    np_results = {}
    for name, sub_p, ref_p, exp_rc in pairs:
        rc, msg = inspect_tool.imgcheck_files(sub_p, ref_p)
        assert rc == exp_rc, f"{name} (numpy): unexpected rc={rc}, msg={msg}"
        assert "fg_rgb_mae=" in msg
        if exp_rc == 1:
            assert "> 28.0" in msg
        np_results[name] = (rc, msg)

    # Run with stdlib fallback (numpy disabled) and verify exact parity with NumPy path
    monkeypatch.setitem(sys.modules, "numpy", None)
    for name, sub_p, ref_p, _exp_rc in pairs:
        rc_std, msg_std = inspect_tool.imgcheck_files(sub_p, ref_p)
        assert (rc_std, msg_std) == np_results[name], f"{name}: stdlib {(rc_std, msg_std)} != numpy {np_results[name]}"


def test_xcheck_enforces_inp_quad9_and_hex27_completeness(tmp_path):
    # Gmsh 27-node hex (type 12) + conforming 9-node bottom face quad (type 10)
    hex27_coords = [
        # 8 corners
        (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0),
        (0.0, 0.0, 1.0), (1.0, 0.0, 1.0), (1.0, 1.0, 1.0), (0.0, 1.0, 1.0),
        # 12 edge midpoints
        (0.5, 0.0, 0.0), (0.0, 0.5, 0.0), (0.0, 0.0, 0.5), (1.0, 0.5, 0.0),
        (1.0, 0.0, 0.5), (0.5, 1.0, 0.0), (1.0, 1.0, 0.5), (0.0, 1.0, 0.5),
        (0.5, 0.0, 1.0), (0.0, 0.5, 1.0), (1.0, 0.5, 1.0), (0.5, 1.0, 1.0),
        # 6 face centers + 1 volume center
        (0.5, 0.5, 0.0), (0.5, 0.0, 0.5), (0.0, 0.5, 0.5),
        (1.0, 0.5, 0.5), (0.5, 1.0, 0.5), (0.5, 0.5, 1.0), (0.5, 0.5, 0.5),
    ]
    node_ids = "\n".join(str(k) for k in range(1, 28))
    node_xyz = "\n".join(f"{x} {y} {z}" for x, y, z in hex27_coords)
    # Bottom face quad9 uses corners 1..4, edge mids 9, 12, 14, 10, face center 21
    q9_nodes = "1 2 3 4 9 12 14 10 21"
    h27_nodes = " ".join(str(k) for k in range(1, 28))
    msh_p = tmp_path / "hex27.msh"
    msh_p.write_text(
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        f"$Nodes\n1 27 1 27\n3 1 0 27\n{node_ids}\n{node_xyz}\n$EndNodes\n"
        "$Elements\n2 2 1 2\n"
        f"2 1 10 1\n1 {q9_nodes}\n"
        f"3 1 12 1\n2 {h27_nodes}\n"
        "$EndElements\n"
    )
    assert inspect_tool._msh41_summary(msh_p.read_bytes())["valid"] is True

    inp_nodes = "*NODE\n" + "\n".join(f"{k}, {x}, {y}, {z}" for k, (x, y, z) in enumerate(hex27_coords, 1)) + "\n"
    inp_q9 = "*ELEMENT, type=M3D9\n1, 1, 2, 3, 4, 9, 12, 14, 10, 21\n"
    # Gmsh wraps long *ELEMENT rows at 16 entries with a trailing comma
    inp_h27 = (
        "*ELEMENT, type=C3D27\n"
        "2, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15,\n"
        "16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27\n"
    )

    # Complete INP (both M3D9 and C3D27) -> PASS
    inp_ok = tmp_path / "hex27_ok.inp"
    inp_ok.write_text(inp_nodes + inp_q9 + inp_h27)
    rc_ok, msg_ok = inspect_tool.xcheck_files(msh_p, inp_ok)
    assert rc_ok == 0 and "OK: xcheck passed" in msg_ok

    # INP missing 3D C3D27 element (only M3D9 written) -> FAIL
    inp_no_hex = tmp_path / "hex27_no_hex.inp"
    inp_no_hex.write_text(inp_nodes + inp_q9)
    rc_nh, msg_nh = inspect_tool.xcheck_files(msh_p, inp_no_hex)
    assert rc_nh == 1 and "dim-3 matched: 0 vs expected 1" in msg_nh

    # INP missing 2D M3D9 element (only C3D27 written) -> FAIL
    inp_no_quad = tmp_path / "hex27_no_quad.inp"
    inp_no_quad.write_text(inp_nodes + inp_h27)
    rc_nq, msg_nq = inspect_tool.xcheck_files(msh_p, inp_no_quad)
    assert rc_nq == 1 and "dim-2 matched: 0 vs expected 1" in msg_nq


def test_msh41_supports_complete_official_element_table_and_rejects_bogus_types():
    def _single_elem_msh(dim: int, etype: int, arity: int) -> bytes:
        nids = "\n".join(str(k) for k in range(1, arity + 1))
        coords = "\n".join(f"{k * 0.1:.3f} {(k % 7) * 0.1:.3f} {(k // 7) * 0.1:.3f}" for k in range(1, arity + 1))
        conn = " ".join(str(k) for k in range(1, arity + 1))
        return (
            "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
            f"$Nodes\n1 {arity} 1 {arity}\n{dim} 1 0 {arity}\n{nids}\n{coords}\n$EndNodes\n"
            f"$Elements\n1 1 1 1\n{dim} 1 {etype} 1\n1 {conn}\n$EndElements\n"
        ).encode()

    # Representative higher-order official Gmsh MSH 4.1 element types across all dims
    for dim, etype, arity in [
        (1, 62, 7),    # MSH_LIN_7
        (2, 36, 16),   # MSH_QUA_16
        (2, 42, 28),   # MSH_TRI_28
        (3, 71, 84),   # MSH_TET_84
        (3, 90, 40),   # MSH_PRI_40
        (3, 92, 64),   # MSH_HEX_64
        (3, 118, 30),  # MSH_PYR_30
        (3, 137, 16),  # MSH_TET_16
    ]:
        s_ok = inspect_tool._msh41_summary(_single_elem_msh(dim, etype, arity))
        assert s_ok is not None and s_ok["valid"] is True, f"type {etype} failed: {s_ok}"
        # Wrong arity for a known high-order type must still fail
        s_bad_ar = inspect_tool._msh41_summary(_single_elem_msh(dim, etype, arity - 1))
        assert s_bad_ar is not None and s_bad_ar["valid"] is False
        assert any(f"type {etype} arity" in e for e in s_bad_ar["errors"])

    # Bogus/unallocated MSH element type codes must still be rejected cleanly
    for bad_type in (0, 76, 999, 9999):
        s_unk = inspect_tool._msh41_summary(_single_elem_msh(3, bad_type, 4))
        assert s_unk is not None and s_unk["valid"] is False
        assert any(f"unknown/unsupported element type {bad_type}" in e for e in s_unk["errors"])


def test_msh41_rejects_nonconforming_physical_surface_omitted_from_entities():
    # Independently triangulated non-conforming contact surface on z=0 omitted from $Entities volume
    # bounding list, with distinct vertex positions (zero shared tags and zero coincident vol nodes) -> INVALID
    indep_contact = (
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        '$PhysicalNames\n2\n2 2 "contact"\n3 1 "sink"\n$EndPhysicalNames\n'
        "$Entities\n0 0 2 1\n"
        "1 0 0 0 1 1 0 1 2 0\n"
        "2 0 0 0 1 1 1 0 0\n"
        "1 0 0 0 1 1 1 1 1 1 2\n"
        "$EndEntities\n"
        "$Nodes\n1 7 1 7\n3 1 0 7\n1\n2\n3\n4\n5\n6\n7\n"
        "0 0 0\n1 0 0\n0 1 0\n0 0 1\n"
        "0.1 0.1 0\n0.8 0.1 0\n0.1 0.8 0\n"
        "$EndNodes\n"
        "$Elements\n2 2 1 2\n"
        "2 1 2 1\n1 5 6 7\n"
        "3 1 4 1\n2 1 2 3 4\n"
        "$EndElements\n"
    ).encode()
    s_indep = inspect_tool._msh41_summary(indep_contact)
    assert s_indep is not None and s_indep["valid"] is False
    assert any("disconnected/non-conforming" in e for e in s_indep["errors"])

    # Coarse non-conforming cap reusing ONLY 3D volume node tags (no extra_surf_nodes), omitted from $Entities -> INVALID
    # Two tets split the z=0 face (1,2,3) along interior node 5=(0.5, 0.5, 0), so (1,2,3) is NOT in vol_faces.
    reused_corner_cap = (
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        '$PhysicalNames\n2\n2 2 "contact"\n3 1 "sink"\n$EndPhysicalNames\n'
        "$Entities\n0 0 2 1\n"
        "1 0 0 0 1 1 0 1 2 0\n"
        "2 0 0 0 1 1 1 0 0\n"
        "1 0 0 0 1 1 1 1 1 1 2\n"
        "$EndEntities\n"
        "$Nodes\n1 5 1 5\n3 1 0 5\n1\n2\n3\n4\n5\n"
        "0 0 0\n1 0 0\n0 1 0\n0 0 1\n0.5 0.5 0\n"
        "$EndNodes\n"
        "$Elements\n2 3 1 3\n"
        "2 1 2 1\n1 1 2 3\n"
        "3 1 4 2\n2 1 2 5 4\n3 1 5 3 4\n"
        "$EndElements\n"
    ).encode()
    s_cap = inspect_tool._msh41_summary(reused_corner_cap)
    assert s_cap is not None and s_cap["valid"] is False
    assert any("disconnected/non-conforming" in e for e in s_cap["errors"])

    # All valid harvest ASCII MSH 4.1 files (including mixed 2D+3D t2.geo meshes) must still pass 100%
    harvest_root = Path(__file__).resolve().parents[1] / "scripts/harvest"
    if harvest_root.is_dir():
        invalid_names = {"msh41_bad_entities", "msh41_truncated_nodes", "msh41_unknown_node"}
        checked = 0
        for p in sorted(harvest_root.rglob("*.msh")):
            data = p.read_bytes()
            if not data.startswith((b"$MeshFormat\n4.1 0 ", b"$MeshFormat\r\n4.1 0 ")):
                continue
            s = inspect_tool._msh41_summary(data)
            if p.parent.name in invalid_names:
                assert s is not None and s["valid"] is False
            else:
                assert s is not None and s["valid"] is True, f"{p}: {s}"
                checked += 1
        assert checked >= 24


def test_msh41_boundary_conformity_is_rotation_invariant():
    import math

    def _rot_z(pts: list[tuple[float, float, float]], deg: float) -> list[tuple[float, float, float]]:
        rad = math.radians(deg)
        c, s = math.cos(rad), math.sin(rad)
        return [(x * c - y * s, x * s + y * c, z) for x, y, z in pts]

    def _rot_3d(pts: list[tuple[float, float, float]], deg_z: float, deg_x: float) -> list[tuple[float, float, float]]:
        rz = _rot_z(pts, deg_z)
        rad = math.radians(deg_x)
        c, s = math.cos(rad), math.sin(rad)
        return [(x, y * c - z * s, y * s + z * c) for x, y, z in rz]

    def _bbox_str(pts: list[tuple[float, float, float]]) -> str:
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        zs = [p[2] for p in pts]
        return f"{min(xs):.12g} {min(ys):.12g} {min(zs):.12g} {max(xs):.12g} {max(ys):.12g} {max(zs):.12g}"

    # t2.geo-style mixed 2D+3D mesh:
    # 3D extruded unit box [0,1]^3 (hex, entity vol 1 with bounding surface 2) + standalone 2D plate
    # on z=0 attached along shared edge (1,2) extending to y=-0.2 (surface 1, NOT bounding vol 1).
    box_pts = [
        (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0),
        (0.0, 0.0, 1.0), (1.0, 0.0, 1.0), (1.0, 1.0, 1.0), (0.0, 1.0, 1.0),
    ]
    plate_extra_pts = [(0.0, -0.2, 0.0), (1.0, -0.2, 0.0)]

    for deg in (15.0, 30.0, 45.0):
        all_pts = _rot_3d(box_pts + plate_extra_pts, deg, deg * 0.5)
        vol_pts = all_pts[:8]
        # Verify the rotated standalone 2D triangle centroid genuinely falls INSIDE the 3D AABB
        # (the exact case that caused false positives under the old AABB check).
        tri_c = tuple(sum(all_pts[idx][k] for idx in (0, 1, 9)) / 3.0 for k in range(3))
        vmins = [min(p[k] for p in vol_pts) for k in range(3)]
        vmaxs = [max(p[k] for p in vol_pts) for k in range(3)]
        assert all(vmins[k] < tri_c[k] < vmaxs[k] for k in range(3)), (
            f"rot {deg} deg: expected standalone centroid {tri_c} inside 3D AABB {vmins}..{vmaxs}"
        )

        nids = "\n".join(str(k) for k in range(1, 11))
        coords = "\n".join(f"{x:.15g} {y:.15g} {z:.15g}" for x, y, z in all_pts)
        msh_hex_mixed = (
            "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
            "$Entities\n0 0 2 1\n"
            f"1 {_bbox_str([all_pts[0], all_pts[1], all_pts[8], all_pts[9]])} 0 0\n"
            f"2 {_bbox_str(all_pts[:4])} 0 0\n"
            f"1 {_bbox_str(vol_pts)} 0 1 2\n"
            "$EndEntities\n"
            f"$Nodes\n1 10 1 10\n3 1 0 10\n{nids}\n{coords}\n$EndNodes\n"
            "$Elements\n3 4 1 4\n"
            "2 1 2 2\n1 1 2 10\n2 1 10 9\n"
            "2 2 3 1\n3 1 2 3 4\n"
            "3 1 5 1\n4 1 2 3 4 5 6 7 8\n"
            "$EndElements\n"
        ).encode()
        s_hex = inspect_tool._msh41_summary(msh_hex_mixed)
        assert s_hex is not None and s_hex["valid"] is True, f"rotated hex mixed {deg} deg failed: {s_hex}"

        # Same mixed 2D+3D check with a tetrahedral 3D volume (6 tets filling the unit cube)
        tets = [
            (1, 2, 3, 7), (1, 3, 4, 7), (1, 4, 8, 7),
            (1, 8, 5, 7), (1, 5, 6, 7), (1, 6, 2, 7),
        ]
        tet_rows = "\n".join(f"{5 + k} {' '.join(str(v) for v in t)}" for k, t in enumerate(tets))
        msh_tet_mixed = (
            "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
            "$Entities\n0 0 2 1\n"
            f"1 {_bbox_str([all_pts[0], all_pts[1], all_pts[8], all_pts[9]])} 0 0\n"
            f"2 {_bbox_str(all_pts[:4])} 0 0\n"
            f"1 {_bbox_str(vol_pts)} 0 1 2\n"
            "$EndEntities\n"
            f"$Nodes\n1 10 1 10\n3 1 0 10\n{nids}\n{coords}\n$EndNodes\n"
            "$Elements\n3 10 1 10\n"
            "2 1 2 2\n1 1 2 10\n2 1 10 9\n"
            "2 2 2 2\n3 1 2 3\n4 1 3 4\n"
            f"3 1 4 6\n{tet_rows}\n"
            "$EndElements\n"
        ).encode()
        s_tet = inspect_tool._msh41_summary(msh_tet_mixed)
        assert s_tet is not None and s_tet["valid"] is True, f"rotated tet mixed {deg} deg failed: {s_tet}"

    # Omitted non-conforming contact surface on the 3D outer boundary MUST fail at 0, 15, 30, 45 deg
    # (including a small finely-meshed contact patch far from the 3D face's centroid and vertices).
    tet_base = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)]
    tiny_contact = [(0.05, 0.05, 0.0), (0.15, 0.05, 0.0), (0.05, 0.15, 0.0)]
    for deg in (0.0, 15.0, 30.0, 45.0):
        rot_pts = _rot_3d(tet_base + tiny_contact, deg, deg * 0.5)
        nids = "\n".join(str(k) for k in range(1, 8))
        coords = "\n".join(f"{x:.15g} {y:.15g} {z:.15g}" for x, y, z in rot_pts)
        msh_nonconf = (
            "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
            '$PhysicalNames\n2\n2 2 "contact"\n3 1 "sink"\n$EndPhysicalNames\n'
            "$Entities\n0 0 2 1\n"
            f"1 {_bbox_str(rot_pts[4:])} 1 2 0\n"
            f"2 {_bbox_str(rot_pts[:4])} 0 0\n"
            f"1 {_bbox_str(rot_pts[:4])} 1 1 1 2\n"
            "$EndEntities\n"
            f"$Nodes\n1 7 1 7\n3 1 0 7\n{nids}\n{coords}\n$EndNodes\n"
            "$Elements\n2 2 1 2\n"
            "2 1 2 1\n1 5 6 7\n"
            "3 1 4 1\n2 1 2 3 4\n"
            "$EndElements\n"
        ).encode()
        s_nc = inspect_tool._msh41_summary(msh_nonconf)
        assert s_nc is not None and s_nc["valid"] is False, f"nonconf at {deg} deg unexpectedly passed"
        assert any("disconnected/non-conforming" in e for e in s_nc["errors"])

        # Non-conforming contact quad omitted from $Entities on a rotated hex outer quad face -> INVALID
        hex_contact = [(0.1, 0.1, 0.0), (0.4, 0.1, 0.0), (0.4, 0.4, 0.0), (0.1, 0.4, 0.0)]
        h_pts = _rot_3d(box_pts + hex_contact, deg, deg * 0.5)
        h_nids = "\n".join(str(k) for k in range(1, 13))
        h_coords = "\n".join(f"{x:.15g} {y:.15g} {z:.15g}" for x, y, z in h_pts)
        msh_hex_nc = (
            "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
            '$PhysicalNames\n2\n2 2 "contact"\n3 1 "sink"\n$EndPhysicalNames\n'
            "$Entities\n0 0 2 1\n"
            f"1 {_bbox_str(h_pts[8:])} 1 2 0\n"
            f"2 {_bbox_str(h_pts[:8])} 0 0\n"
            f"1 {_bbox_str(h_pts[:8])} 1 1 1 2\n"
            "$EndEntities\n"
            f"$Nodes\n1 12 1 12\n3 1 0 12\n{h_nids}\n{h_coords}\n$EndNodes\n"
            "$Elements\n2 2 1 2\n"
            "2 1 3 1\n1 9 10 11 12\n"
            "3 1 5 1\n2 1 2 3 4 5 6 7 8\n"
            "$EndElements\n"
        ).encode()
        s_hnc = inspect_tool._msh41_summary(msh_hex_nc)
        assert s_hnc is not None and s_hnc["valid"] is False, f"hex nonconf at {deg} deg unexpectedly passed"
        assert any("disconnected/non-conforming" in e for e in s_hnc["errors"])


def test_imgcheck_rejects_ppm_and_jpeg_disguised_as_png(tmp_path):
    import shutil
    import subprocess

    ref_p = tmp_path / "ref.png"
    _write_rgb_png(ref_p, 32, 32, lambda x, y: (40, 120, 200) if (8 <= x < 24 and 8 <= y < 24) else (255, 255, 255))

    # Binary PPM (P6) with identical pixels saved under a .png extension -> MUST FAIL
    ppm_body = bytearray()
    for y in range(32):
        for x in range(32):
            ppm_body.extend((40, 120, 200) if (8 <= x < 24 and 8 <= y < 24) else (255, 255, 255))
    ppm_as_png = tmp_path / "ppm_wrong.png"
    ppm_as_png.write_bytes(b"P6\n32 32\n255\n" + bytes(ppm_body))
    rc_ppm, msg_ppm = inspect_tool.imgcheck_files(ppm_as_png, ref_p)
    assert rc_ppm == 1 and "unreadable image" in msg_ppm

    # JPEG with identical pixels saved under a .png extension -> MUST FAIL
    if shutil.which("convert"):
        jpg_src = tmp_path / "same.jpg"
        subprocess.run(["convert", str(ref_p), str(jpg_src)], check=True)
        jpg_as_png = tmp_path / "jpg_wrong.png"
        jpg_as_png.write_bytes(jpg_src.read_bytes())
        rc_jpg, msg_jpg = inspect_tool.imgcheck_files(jpg_as_png, ref_p)
        assert rc_jpg == 1 and "unreadable image" in msg_jpg


def test_msh41_rejects_internal_cavity_and_missing_interior_tet_while_preserving_valid_meshes():
    # Build a 3x3x3 subdivided cube of positive-volume tetrahedra (each unit sub-cube split into 6 Kuhn tets)
    # so the center sub-cube (1,1,1) has strictly interior tets with all 4 faces shared and no outer vertices.
    n = 3
    nodes: dict[tuple[int, int, int], int] = {}
    coords: list[tuple[int, float, float, float]] = []
    nid = 1
    for ix in range(n + 1):
        for iy in range(n + 1):
            for iz in range(n + 1):
                nodes[(ix, iy, iz)] = nid
                coords.append((nid, float(ix), float(iy), float(iz)))
                nid += 1

    # 6 positive-volume tets decomposing [0,1]^3 consistently across shared faces (Kuhn triangulation)
    kuhn_rel = [
        ((0, 0, 0), (1, 0, 0), (1, 1, 0), (1, 1, 1)),
        ((0, 0, 0), (1, 1, 0), (0, 1, 0), (1, 1, 1)),
        ((0, 0, 0), (0, 1, 0), (0, 1, 1), (1, 1, 1)),
        ((0, 0, 0), (0, 1, 1), (0, 0, 1), (1, 1, 1)),
        ((0, 0, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1)),
        ((0, 0, 0), (1, 0, 1), (1, 0, 0), (1, 1, 1)),
    ]
    all_tets: list[tuple[int, int, int, int]] = []
    center_tet_indices: list[int] = []
    for ix in range(n):
        for iy in range(n):
            for iz in range(n):
                for rel in kuhn_rel:
                    tet = tuple(nodes[(ix + dx, iy + dy, iz + dz)] for dx, dy, dz in rel)
                    if (ix, iy, iz) == (1, 1, 1):
                        center_tet_indices.append(len(all_tets))
                    all_tets.append(tet)

    # Extract exact outer boundary triangles (volume faces with incidence 1)
    from collections import Counter
    fc: Counter[tuple[int, int, int]] = Counter()
    for t in all_tets:
        for f in ((0, 1, 2), (0, 1, 3), (1, 2, 3), (0, 2, 3)):
            fc[tuple(sorted((t[f[0]], t[f[1]], t[f[2]])))] += 1
    outer_tris = [k for k, c in fc.items() if c == 1]

    def build_cube_msh(tets_list, tris_list):
        lines = [
            "$MeshFormat", "4.1 0 8", "$EndMeshFormat",
            "$Nodes", f"1 {len(coords)} 1 {len(coords)}", f"3 1 0 {len(coords)}",
            *[str(k) for k, *_ in coords],
            *[f"{x} {y} {z}" for _, x, y, z in coords],
            "$EndNodes",
        ]
        blocks = []
        eid = 1
        if tris_list:
            b = [f"2 1 2 {len(tris_list)}"]
            for tri in tris_list:
                b.append(f"{eid} {tri[0]} {tri[1]} {tri[2]}")
                eid += 1
            blocks.append(b)
        b3 = [f"3 1 4 {len(tets_list)}"]
        for tet in tets_list:
            b3.append(f"{eid} {tet[0]} {tet[1]} {tet[2]} {tet[3]}")
            eid += 1
        blocks.append(b3)
        total_e = eid - 1
        lines += ["$Elements", f"{len(blocks)} {total_e} 1 {total_e}"]
        for blk in blocks:
            lines.extend(blk)
        lines.append("$EndElements")
        return ("\n".join(lines) + "\n").encode()

    # 1. Complete closed solid with full 2D boundary shell -> VALID
    assert inspect_tool._msh41_summary(build_cube_msh(all_tets, outer_tris))["valid"] is True

    # 2. Deleting a strictly interior tet from closed solid -> INVALID
    del_idx = center_tet_indices[0]
    tets_missing_one = all_tets[:del_idx] + all_tets[del_idx + 1:]
    s_closed_hole = inspect_tool._msh41_summary(build_cube_msh(tets_missing_one, outer_tris))
    assert s_closed_hole is not None and s_closed_hole["valid"] is False
    assert any("missing from closed 2D boundary surfaces" in e for e in s_closed_hole["errors"])

    # 3. Deleting the same strictly interior tet when NO 2D surfaces (or only partial z=0 surface) exist -> INVALID
    assert inspect_tool._msh41_summary(build_cube_msh(all_tets, []))["valid"] is True
    s_nosurf_hole = inspect_tool._msh41_summary(build_cube_msh(tets_missing_one, []))
    assert s_nosurf_hole is not None and s_nosurf_hole["valid"] is False
    assert any("undeclared internal cavity" in e for e in s_nosurf_hole["errors"])

    z0_tris = [t for t in outer_tris if all(coords[nid_ - 1][3] == 0.0 for nid_ in t)]
    assert inspect_tool._msh41_summary(build_cube_msh(all_tets, z0_tris))["valid"] is True
    s_partial_hole = inspect_tool._msh41_summary(build_cube_msh(tets_missing_one, z0_tris))
    assert s_partial_hole is not None and s_partial_hole["valid"] is False
    assert any("undeclared internal cavity" in e for e in s_partial_hole["errors"])

    # 4. Valid intentional hollow solid (center 1x1x1 sub-cube removed WITH its inner 2D cavity surfaces declared) -> VALID
    hollow_tets = [t for idx, t in enumerate(all_tets) if idx not in set(center_tet_indices)]
    hfc: Counter[tuple[int, int, int]] = Counter()
    for t in hollow_tets:
        for f in ((0, 1, 2), (0, 1, 3), (1, 2, 3), (0, 2, 3)):
            hfc[tuple(sorted((t[f[0]], t[f[1]], t[f[2]])))] += 1
    hollow_all_bnd_tris = [k for k, c in hfc.items() if c == 1]
    assert inspect_tool._msh41_summary(build_cube_msh(hollow_tets, hollow_all_bnd_tris))["valid"] is True

    # 5. All valid harvest ASCII MSH 4.1 files STILL pass 100%, while deleting an interior tet from
    #    a 3D harvest mesh (mshread_topo_41a/in.msh) is rejected!
    harvest_root = Path(__file__).resolve().parents[1] / "tests/verifier/harvest"
    invalid_names = {"msh41_bad_entities", "msh41_truncated_nodes", "msh41_unknown_node"}
    checked = 0
    for p in sorted(harvest_root.rglob("*.msh")):
        data = p.read_bytes()
        if not data.startswith((b"$MeshFormat\n4.1 0 ", b"$MeshFormat\r\n4.1 0 ")):
            continue
        s = inspect_tool._msh41_summary(data)
        if p.parent.name in invalid_names:
            assert s is not None and s["valid"] is False
        else:
            assert s is not None and s["valid"] is True, f"{p}: {s}"
            checked += 1
    assert checked >= 24

    topo_p = harvest_root / "features/io/mshread_topo_41a/in.msh"
    topo_parsed = inspect_tool._parse_msh41_full(topo_p.read_bytes())
    t3 = topo_parsed["elements_by_dim"][3]
    tfc: Counter[tuple[int, int, int]] = Counter()
    for _et, ns in t3:
        for f in ((0, 1, 2), (0, 1, 3), (1, 2, 3), (0, 2, 3)):
            tfc[tuple(sorted((ns[f[0]], ns[f[1]], ns[f[2]])))] += 1
    interior_tet_ns = next(
        ns for _et, ns in t3 if all(tfc[tuple(sorted((ns[f[0]], ns[f[1]], ns[f[2]])))] == 2 for f in ((0, 1, 2), (0, 1, 3), (1, 2, 3), (0, 2, 3)))
    )
    # Remove that interior tet from the file text (updating $Elements header and owning block count)
    topo_lines = topo_p.read_text().splitlines()
    target_toks = [str(v) for v in interior_tet_ns]
    el_start = topo_lines.index("$Elements")
    el_end = topo_lines.index("$EndElements")
    eh = topo_lines[el_start + 1].split()
    eh[1] = str(int(eh[1]) - 1)
    rebuilt_el = ["$Elements", " ".join(eh)]
    j = el_start + 2
    removed = False
    while j < el_end:
        bp = topo_lines[j].split()
        cnt = int(bp[3])
        block_rows = topo_lines[j + 1 : j + 1 + cnt]
        j += 1 + cnt
        new_rows = []
        for row in block_rows:
            rtoks = row.split()
            if not removed and int(bp[0]) == 3 and len(rtoks) == 5 and rtoks[1:] == target_toks:
                removed = True
                continue
            new_rows.append(row)
        bp[3] = str(len(new_rows))
        rebuilt_el.append(" ".join(bp))
        rebuilt_el.extend(new_rows)
    rebuilt_el.append("$EndElements")
    assert removed
    mutated_topo = topo_lines[:el_start] + rebuilt_el + topo_lines[el_end + 1:]
    s_topo_del = inspect_tool._msh41_summary(("\n".join(mutated_topo) + "\n").encode())
    assert s_topo_del is not None and s_topo_del["valid"] is False
    assert any("internal cavity" in e or "non-manifold" in e for e in s_topo_del["errors"])


def test_xcheck_rejects_wrong_abaqus_physics_types_and_accepts_gmsh_inp_types(tmp_path):
    msh_p = tmp_path / "tet_tri_line.msh"
    msh_p.write_text(
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$Nodes\n1 4 1 4\n3 1 0 4\n1\n2\n3\n4\n"
        "0 0 0\n1 0 0\n0 1 0\n0 0 1\n$EndNodes\n"
        "$Elements\n3 3 1 3\n"
        "1 1 1 1\n1 1 2\n"
        "2 1 2 1\n2 1 2 3\n"
        "3 1 4 1\n3 1 2 3 4\n"
        "$EndElements\n"
    )
    inp_nodes = "*NODE\n1, 0, 0, 0\n2, 1, 0, 0\n3, 0, 1, 0\n4, 0, 0, 1\n"

    # Valid Gmsh structural Abaqus codes (T3D2/B31, CPS3/S3, C3D4) -> PASS
    for line_t, tri_t in (("T3D2", "CPS3"), ("B31", "S3")):
        inp_ok = tmp_path / f"ok_{line_t}_{tri_t}.inp"
        inp_ok.write_text(
            inp_nodes
            + f"*ELEMENT, type={line_t}\n1, 1, 2\n"
            + f"*ELEMENT, type={tri_t}\n2, 1, 2, 3\n"
            + "*ELEMENT, type=C3D4\n3, 1, 2, 3, 4\n"
        )
        rc, msg = inspect_tool.xcheck_files(msh_p, inp_ok)
        assert rc == 0 and "OK: xcheck passed" in msg

    # Heat-transfer DC3D4 replacing C3D4 -> FAIL
    inp_dc3d4 = tmp_path / "dc3d4.inp"
    inp_dc3d4.write_text(
        inp_nodes
        + "*ELEMENT, type=T3D2\n1, 1, 2\n"
        + "*ELEMENT, type=CPS3\n2, 1, 2, 3\n"
        + "*ELEMENT, type=DC3D4\n3, 1, 2, 3, 4\n"
    )
    rc_dc, msg_dc = inspect_tool.xcheck_files(msh_p, inp_dc3d4)
    assert rc_dc == 1 and "incompatible .inp element type 'DC3D4' for MSH type 4" in msg_dc

    # Heat-transfer DS3 replacing CPS3 -> FAIL
    inp_ds3 = tmp_path / "ds3.inp"
    inp_ds3.write_text(
        inp_nodes
        + "*ELEMENT, type=T3D2\n1, 1, 2\n"
        + "*ELEMENT, type=DS3\n2, 1, 2, 3\n"
        + "*ELEMENT, type=C3D4\n3, 1, 2, 3, 4\n"
    )
    rc_ds, msg_ds = inspect_tool.xcheck_files(msh_p, inp_ds3)
    assert rc_ds == 1 and "incompatible .inp element type 'DS3' for MSH type 2" in msg_ds

    # Quadratic tet10 (MSH type 11): C3D10 passes, heat-transfer DC3D10 fails
    msh_o2 = tmp_path / "tet10.msh"
    msh_o2.write_bytes(_make_o2_tet_msh(include_tri=False))
    o2_coords = [
        (1, 0.0, 0.0, 0.0), (2, 1.0, 0.0, 0.0), (3, 0.0, 1.0, 0.0), (4, 0.0, 0.0, 1.0),
        (5, 0.5, 0.0, 0.0), (6, 0.5, 0.5, 0.0), (7, 0.0, 0.5, 0.0),
        (8, 0.0, 0.0, 0.5), (9, 0.0, 0.5, 0.5), (10, 0.5, 0.0, 0.5),
    ]
    o2_nodes_txt = "*NODE\n" + "\n".join(f"{k}, {x}, {y}, {z}" for k, x, y, z in o2_coords) + "\n"
    inp_c3d10 = tmp_path / "c3d10.inp"
    inp_c3d10.write_text(o2_nodes_txt + "*ELEMENT, type=C3D10\n1, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10\n")
    assert inspect_tool.xcheck_files(msh_o2, inp_c3d10)[0] == 0

    inp_dc3d10 = tmp_path / "dc3d10.inp"
    inp_dc3d10.write_text(o2_nodes_txt + "*ELEMENT, type=DC3D10\n1, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10\n")
    rc_dc10, msg_dc10 = inspect_tool.xcheck_files(msh_o2, inp_dc3d10)
    assert rc_dc10 == 1 and "incompatible .inp element type 'DC3D10' for MSH type 11" in msg_dc10


def test_qa08_opt_numdiff_rejects_nbpartitions_and_mismatched_keys(tmp_path):
    """QA-08: numdiff --opt exempts ONLY explicit read-only count/quality keys with identical names,
    never persistent user settings like Mesh.NbPartitions."""
    ref_opt = tmp_path / "ref.opt"
    sub_part = tmp_path / "sub_part.opt"
    sub_stats = tmp_path / "sub_stats.opt"
    sub_swap = tmp_path / "sub_swap.opt"

    ref_opt.write_text("Mesh.NbPartitions = 2;\nMesh.NbNodes = 100;\nMesh.NbTetrahedra = 300;\nMesh.MinQuality = 0.25;\n")
    sub_part.write_text("Mesh.NbPartitions = 6;\nMesh.NbNodes = 100;\nMesh.NbTetrahedra = 300;\nMesh.MinQuality = 0.25;\n")
    sub_stats.write_text("Mesh.NbPartitions = 2;\nMesh.NbNodes = 120;\nMesh.NbTetrahedra = 340;\nMesh.MinQuality = 0.31;\n")
    sub_swap.write_text("Mesh.NbPartitions = 2;\nMesh.NbTetrahedra = 100;\nMesh.NbNodes = 300;\nMesh.MinQuality = 0.25;\n")

    rc_p, msg_p = inspect_tool.numdiff_files(sub_part, ref_opt, opt_mode=True)
    assert rc_p == 1 and "mesh-stats-only" not in msg_p

    rc_sw, msg_sw = inspect_tool.numdiff_files(sub_swap, ref_opt, opt_mode=True)
    assert rc_sw == 1 and "mesh-stats-only" not in msg_sw

    rc_st, msg_st = inspect_tool.numdiff_files(sub_stats, ref_opt, opt_mode=True)
    assert rc_st == 1 and "DIFF (mesh-stats-only): 3 mesh-stat difference(s)" in msg_st


def test_pos_numdiff_accepts_decimal_spelling_of_equal_real_coords(tmp_path):
    """10_post_plugins: parsed .pos coordinates/values compare equal across '1.0' vs '1'."""
    p_ref = tmp_path / "ref.pos"
    p_sub = tmp_path / "sub.pos"
    p_bad = tmp_path / "bad.pos"
    p_ref.write_text('View "iso" {\nSP(1,0,0){165.133};\n};\n')
    p_sub.write_text('View "iso" {\nSP(1.0,0.0,0){165.133};\n};\n')
    p_bad.write_text('View "iso" {\nSP(2.0,0,0){165.133};\n};\n')

    assert inspect_tool.numdiff_files(p_sub, p_ref)[0] == 0
    assert inspect_tool.numdiff_files(p_bad, p_ref)[0] == 1


def test_msh41_curved_nonplanar_vs_flat_face_perturbation_and_partition_dim():
    """02_mesh_part & 14_assembly_partition: distinguish flat-face-only midnode perturbation
    from genuinely curved non-planar CAD features, and expose partition_dim + vol_measure."""
    # Two coplanar quadratic triangles on y=0 sharing edge (1, 3); perturb ONLY their shared midnode 6 in y
    flat_perturbed = (
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$Nodes\n1 9 1 9\n2 1 0 9\n"
        "1\n2\n3\n4\n5\n6\n7\n8\n9\n"
        "0 0 0\n1 0 0\n1 0 1\n0 0 1\n"
        "0.5 0 0\n0.5 0.005 0.5\n0 0 0.5\n"
        "1 0 0.5\n0.5 0 1\n"
        "$EndNodes\n"
        "$Elements\n1 2 1 2\n2 1 9 2\n"
        "1 1 2 3 5 8 6\n"
        "2 1 3 4 6 9 7\n"
        "$EndElements\n"
    ).encode()
    s_flat = inspect_tool._msh41_summary(flat_perturbed)
    assert s_flat is not None and s_flat["valid"] is True
    assert s_flat["curved_mid_edges"] == 1
    assert s_flat["curved_nonplanar_edges"] == 0
    assert s_flat["curved_flat_face_edges"] == 1
    assert s_flat["curved_feature_clusters"] == 0

    # Surface-only partitioned MSH reports partition_dim == 2 and omits vol_measure
    surf_part = (
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$PartitionedEntities\n2\n0\n0 0 2 0\n"
        "1 2 1 1 1 0 0 0 1 1 0 0 0\n"
        "2 2 1 1 2 0 0 0 1 1 0 0 0\n"
        "$EndPartitionedEntities\n"
        "$Nodes\n1 4 1 4\n2 1 0 4\n1\n2\n3\n4\n0 0 0\n1 0 0\n1 1 0\n0 1 0\n$EndNodes\n"
        "$Elements\n2 2 1 2\n2 1 2 1\n1 1 2 3\n2 2 2 1\n2 1 3 4\n$EndElements\n"
    ).encode()
    s_sp = inspect_tool._msh41_summary(surf_part)
    assert s_sp is not None and s_sp["valid"] is True
    assert s_sp["max_dim"] == 2
    assert s_sp["partition_dim"] == 2
    assert "vol_measure" not in s_sp


def test_inspect_stdout_truncation_keeps_head_and_tail(tmp_path, monkeypatch, capsys):
    """06_size_fields: stdout exceeding MAX_STDOUT keeps both bounded head and tail chunks."""
    sub_dir = tmp_path / "sub"
    sub_dir.mkdir()
    big = sub_dir / "big.txt"
    big.write_bytes(b"HEAD_MARKER\n" + (b"x" * 2000) + b"\nTAIL_MARKER\n")

    monkeypatch.setitem(inspect_tool.ALLOWED_ROOTS, "sub", str(sub_dir))
    monkeypatch.setattr(inspect_tool, "INSPECT_DIR", str(tmp_path / "insp"))
    monkeypatch.setattr(inspect_tool, "MAX_STDOUT", 200)
    rc = inspect_tool.main(["cat", str(big)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "HEAD_MARKER" in out
    assert "TAIL_MARKER" in out
    assert "middle bytes omitted" in out


def test_qa15_opt_mask_protects_quoted_creation_date_values(tmp_path):
    """QA-15: CreationDate mask never hides persistent quoted option strings."""
    f_ref = tmp_path / "ref.opt"
    f_sub = tmp_path / "sub.opt"
    f_ref.write_text('General.OptionsFileName = "CreationDate_a.opt";\n')
    f_sub.write_text('General.OptionsFileName = "CreationDate_b.opt";\n')
    rc, msg = inspect_tool.numdiff_files(f_sub, f_ref, opt_mode=True)
    assert rc == 1 and "DIFF:" in msg


def test_02_curved_cylinder_axial_quad_not_misclassified_as_flat_face():
    """02_mesh_part: coplanar axial-quad chord on a non-planar cylindrical CAD surface entity
    must be classified as curved_nonplanar_edges (NOT curved_flat_face_edges)."""
    import math

    # Surface 1: flat planar cap on z=0 (4 corners)
    # Surface 2: cylindrical arc of radius 1 from theta=0 to pi/2 across z in [0, 1], with two
    # triangles forming an axial quad whose shared diagonal has midnode projected onto the cylinder!
    # Also include a third point at theta=pi/2 so surface 2's corner vertices are genuinely non-planar.
    r = 1.0
    th1 = math.pi / 4.0
    th2 = math.pi / 2.0
    th_mid = th1 / 2.0
    nodes = [
        # Planar surface 1 (z=0)
        (1, 0.0, 0.0, 0.0), (2, 1.0, 0.0, 0.0), (3, 1.0, 1.0, 0.0), (4, 0.0, 1.0, 0.0),
        (5, 0.5, 0.0, 0.0), (6, 1.0, 0.5, 0.0), (7, 0.5, 0.5, 0.0), (8, 0.5, 1.0, 0.0), (9, 0.0, 0.5, 0.0),
        # Cylindrical surface 2 corners: (th=0,z=0)=2, (th=th1,z=0)=10, (th=th1,z=1)=11, (th=0,z=1)=12, (th=th2,z=0)=13
        (10, r * math.cos(th1), r * math.sin(th1), 0.0),
        (11, r * math.cos(th1), r * math.sin(th1), 1.0),
        (12, 1.0, 0.0, 1.0),
        (13, r * math.cos(th2), r * math.sin(th2), 0.0),
        # Cylindrical midnodes: 14 on (2,10), 15 on (10,11), 16 on (2,11) diagonal (coplanar quad!), 17 on (11,12), 18 on (2,12)
        (14, r * math.cos(th_mid), r * math.sin(th_mid), 0.0),
        (15, r * math.cos(th1), r * math.sin(th1), 0.5),
        (16, r * math.cos(th_mid), r * math.sin(th_mid), 0.5),  # curved diagonal midnode!
        (17, r * math.cos(th_mid), r * math.sin(th_mid), 1.0),
        (18, 1.0, 0.0, 0.5),
        # Midnodes for 3rd tri (10,13,11) making surface 2 non-planar
        (19, r * math.cos(0.75 * th2), r * math.sin(0.75 * th2), 0.0),
        (20, r * math.cos(0.75 * th2), r * math.sin(0.75 * th2), 0.5),
    ]
    lines = [
        "$MeshFormat", "4.1 0 8", "$EndMeshFormat",
        "$Nodes", f"1 {len(nodes)} 1 {len(nodes)}", f"2 1 0 {len(nodes)}",
        *[str(k) for k, *_ in nodes],
        *[f"{x} {y} {z}" for _, x, y, z in nodes],
        "$EndNodes",
        "$Elements", "2 5 1 5",
        "2 1 9 2",
        "1 1 2 3 5 6 7",
        "2 1 3 4 7 8 9",
        "2 2 9 3",
        "3 2 10 11 14 15 16",
        "4 2 11 12 16 17 18",
        "5 10 13 11 19 20 15",
        "$EndElements",
    ]
    s = inspect_tool._msh41_summary(("\n".join(lines) + "\n").encode())
    assert s is not None and s["valid"] is True, s
    assert s["curved_nonplanar_edges"] >= 3
    assert s["curved_flat_face_edges"] == 0


def test_qa13_inspect_allows_partition_interface_edge_rejects_dup_tet():
    """QA-13 in inspect_tool: allow distinct lower-dim partitioned interface curves sharing an edge,
    while still rejecting duplicate top-dim elements."""
    msh_ok = (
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
    ).encode()
    s_ok = inspect_tool._msh41_summary(msh_ok)
    assert s_ok is not None and s_ok["valid"] is True, s_ok

    msh_dup_top = msh_ok.replace(b"4 1 3 4\n", b"4 1 2 3\n")
    s_dup = inspect_tool._msh41_summary(msh_dup_top)
    assert s_dup is not None and s_dup["valid"] is False


def test_qa06_empty_model_and_truncated_msh_return_structured_invalid(tmp_path):
    """QA-06: empty-model MSH (no $Elements) and truncated MSH must not raise UnboundLocalError
    in inspect_tool._parse_msh41_full, numdiff_files, or xcheck_files."""
    empty_msh = (
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$Entities\n0 0 0 0\n$EndEntities\n"
    )
    trunc_msh = (
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$Nodes\n1 3 1 3\n2 1 0 3\n1\n2\n3\n0 0 0\n1 0 0\n0 1 0\n$EndNodes\n"
    )
    valid_msh = (
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$Nodes\n1 3 1 3\n2 1 0 3\n1\n2\n3\n0 0 0\n1 0 0\n0 1 0\n$EndNodes\n"
        "$Elements\n1 1 1 1\n2 1 2 1\n1 1 2 3\n$EndElements\n"
    )
    valid_inp = (
        "*NODE\n1, 0, 0, 0\n2, 1, 0, 0\n3, 0, 1, 0\n"
        "*ELEMENT, type=CPS3\n1, 1, 2, 3\n"
    )
    f_empty = tmp_path / "empty.msh"
    f_trunc = tmp_path / "trunc.msh"
    f_valid = tmp_path / "valid.msh"
    f_inp = tmp_path / "valid.inp"
    f_empty.write_text(empty_msh)
    f_trunc.write_text(trunc_msh)
    f_valid.write_text(valid_msh)
    f_inp.write_text(valid_inp)

    for label, fp in (("empty", f_empty), ("trunc", f_trunc)):
        s = inspect_tool._msh41_summary(fp.read_bytes())
        assert s is not None and s["valid"] is False and s["status"] == "INVALID", (label, s)
        assert s["errors"], (label, s)

        rc, msg = inspect_tool.numdiff_files(fp, f_valid)
        assert rc == 1 and "INVALID" in msg, (label, rc, msg)

        rc_x, msg_x = inspect_tool.xcheck_files(fp, f_inp)
        assert rc_x != 0 and ("INVALID" in msg_x or "FAIL" in msg_x), (label, rc_x, msg_x)


def test_v6_assembly_volume_interface_conformity_detects_nonconforming_coincident_faces():
    """14_assembly_partition/assembly-conformity-evidence: report shared conforming faces across
    distinct volume entities and detect duplicate nonconforming coincident interface faces."""
    # Two adjacent unit-tetrahedron volumes sharing triangle face (1,2,3) with SAME node IDs
    conf_msh = (
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$Nodes\n1 5 1 5\n3 1 0 5\n1\n2\n3\n4\n5\n"
        "0 0 0\n1 0 0\n0 1 0\n0 0 1\n0 0 -1\n$EndNodes\n"
        "$Elements\n2 2 1 2\n"
        "3 1 4 1\n1 1 2 3 4\n"
        "3 2 4 1\n2 1 3 2 5\n$EndElements\n"
    ).encode()
    sc = inspect_tool._msh41_summary(conf_msh)
    assert sc is not None and sc["valid"] is True
    vi = sc["volume_interface_conformity"]
    assert vi == {
        "volumes": 2,
        "shared_faces": 1,
        "shared_vol_pairs": 1,
        "nonconforming_coincident_faces": 0,
        "unmatched_internal_faces": 0,
    }, vi

    # Same two tetrahedra with DUPLICATE coincident interface nodes (6,7,8) -> nonconforming!
    nonconf_msh = (
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$Nodes\n1 8 1 8\n3 1 0 8\n1\n2\n3\n4\n5\n6\n7\n8\n"
        "0 0 0\n1 0 0\n0 1 0\n0 0 1\n0 0 -1\n0 0 0\n1 0 0\n0 1 0\n$EndNodes\n"
        "$Elements\n2 2 1 2\n"
        "3 1 4 1\n1 1 2 3 4\n"
        "3 2 4 1\n2 6 8 7 5\n$EndElements\n"
    ).encode()
    sn = inspect_tool._msh41_summary(nonconf_msh)
    assert sn is not None and sn["valid"] is False
    vi2 = sn["volume_interface_conformity"]
    assert vi2["shared_faces"] == 0 and vi2["nonconforming_coincident_faces"] == 2, vi2


def test_msh41_rejects_one_sided_split_on_shared_internal_surface():
    """14_assembly_partition/assembly-conformity-evidence: one-sided subdivision of an internal
    shared surface triangle (hanging node) must fail validity and report unmatched internal faces."""
    # Two volumes (1 and 2) sharing internal surface 6 bounded by both volumes in $Entities.
    # Volume 1's tet (1,2,3,4) is split at the centroid node 6 of triangle (1,2,3) into 3 sub-tets
    # and 3 sub-triangles on surface 6, while Volume 2's tet (1,3,2,5) remains unsplit -> hanging node!
    one_sided_msh = (
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$Entities\n0 0 1 2\n"
        "6 0 0 0 1 1 0 0 0\n"
        "1 0 0 0 1 1 1 0 1 6\n"
        "2 0 0 -1 1 1 0 0 1 -6\n"
        "$EndEntities\n"
        "$Nodes\n1 6 1 6\n3 1 0 6\n1\n2\n3\n4\n5\n6\n"
        "0 0 0\n1 0 0\n0 1 0\n0 0 1\n0 0 -1\n0.333333 0.333333 0\n$EndNodes\n"
        "$Elements\n3 7 1 7\n"
        "2 6 2 3\n1 1 2 6\n2 2 3 6\n3 3 1 6\n"
        "3 1 4 3\n4 1 2 6 4\n5 2 3 6 4\n6 3 1 6 4\n"
        "3 2 4 1\n7 1 3 2 5\n$EndElements\n"
    ).encode()
    s = inspect_tool._msh41_summary(one_sided_msh)
    assert s is not None and s["valid"] is False, s
    vi = s["volume_interface_conformity"]
    assert vi["unmatched_internal_faces"] == 3 and vi["nonconforming_coincident_faces"] >= 3, vi


def test_xcheck_rejects_inverted_tet_orientation_in_inp_and_unv(tmp_path):
    """03_export_clip/solver-orientation: xcheck must verify tetrahedron corner orientation
    (even permutation) in INP C3D4 and UNV 111, rejecting odd-permutation corner swaps."""
    msh_p = tmp_path / "mesh.msh"
    msh_p.write_text(
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        "$Nodes\n1 4 1 4\n3 1 0 4\n1\n2\n3\n4\n"
        "0 0 0\n1 0 0\n0 1 0\n0 0 1\n$EndNodes\n"
        "$Elements\n1 1 1 1\n3 1 4 1\n1 1 2 3 4\n$EndElements\n"
    )
    # Valid INP (exact orientation) & valid even-permutation INP (2,3,1,4)
    inp_ok = tmp_path / "ok.inp"
    inp_ok.write_text(
        "*NODE\n1, 0, 0, 0\n2, 1, 0, 0\n3, 0, 1, 0\n4, 0, 0, 1\n"
        "*ELEMENT, type=C3D4, ELSET=V1\n1, 2, 3, 1, 4\n"
    )
    rc, msg = inspect_tool.xcheck_files(msh_p, inp_ok)
    assert rc == 0, msg

    # Inverted INP (swapping corners 1 and 2 -> odd permutation)
    inp_inv = tmp_path / "inv.inp"
    inp_inv.write_text(
        "*NODE\n1, 0, 0, 0\n2, 1, 0, 0\n3, 0, 1, 0\n4, 0, 0, 1\n"
        "*ELEMENT, type=C3D4, ELSET=V1\n1, 2, 1, 3, 4\n"
    )
    rc, msg = inspect_tool.xcheck_files(msh_p, inp_inv)
    assert rc == 1 and "inverted" in msg.lower(), (rc, msg)

    def _make_unv(tet_nodes: tuple[int, int, int, int]) -> str:
        n1, n2, n3, n4 = tet_nodes
        return (
            "    -1\n  2411\n"
            "         1         1         1        11\n   0.0000000000000000E+00   0.0000000000000000E+00   0.0000000000000000E+00\n"
            "         2         1         1        11\n   1.0000000000000000E+00   0.0000000000000000E+00   0.0000000000000000E+00\n"
            "         3         1         1        11\n   0.0000000000000000E+00   1.0000000000000000E+00   0.0000000000000000E+00\n"
            "         4         1         1        11\n   0.0000000000000000E+00   0.0000000000000000E+00   1.0000000000000000E+00\n"
            "    -1\n    -1\n  2412\n"
            "         1       111         1         1         7         4\n"
            f"         {n1}         {n2}         {n3}         {n4}\n"
            "    -1\n"
        )

    unv_ok = tmp_path / "ok.unv"
    unv_ok.write_text(_make_unv((2, 3, 1, 4)))
    rc, msg = inspect_tool.xcheck_files(msh_p, unv_ok)
    assert rc == 0, msg

    unv_inv = tmp_path / "inv.unv"
    unv_inv.write_text(_make_unv((2, 1, 3, 4)))
    rc, msg = inspect_tool.xcheck_files(msh_p, unv_inv)
    assert rc == 1 and "inverted" in msg.lower(), (rc, msg)







