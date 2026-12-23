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
    # Build a synthetic MSH 4.1 order-2 file with 1000 nodes
    lines = ["$MeshFormat", "4.1 0 8", "$EndMeshFormat", "$PhysicalNames", "1", '3 1 "sink"', "$EndPhysicalNames"]
    lines += ["$Nodes", "1 1000 1 1000", "3 1 0 1000"]
    lines += [str(i) for i in range(1, 1001)]
    for i in range(1, 1001):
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
        'General.BuildOptions = "64Bit OCC";\nMesh.Algorithm = 6;\n'
    )
    b.write_text(
        "General.GraphicsWidth = 810;\nGeneral.PositionX = 900;\nMesh.CpuTime = 0.512;\n"
        "Mesh.NbNodes = 1280;\nMesh.NbTriangles = 540;\nMesh.MinQuality = 0.45;\nMesh.AvgQuality = 0.87;\n"
        'General.BuildOptions = "64Bit Clean";\nMesh.Algorithm = 6;\n'
    )
    rc, msg = inspect_tool.numdiff_files(a, b, opt_mode=True)
    assert rc == 0 and msg.startswith("OK:")

    c = tmp_path / "c.opt"
    c.write_text(b.read_text().replace("Mesh.Algorithm = 6;", "Mesh.Algorithm = 5;"))
    rc2, msg2 = inspect_tool.numdiff_files(a, c, opt_mode=True)
    assert rc2 == 1 and "DIFF:" in msg2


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

