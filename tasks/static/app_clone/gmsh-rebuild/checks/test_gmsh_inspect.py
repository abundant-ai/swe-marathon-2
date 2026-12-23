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
