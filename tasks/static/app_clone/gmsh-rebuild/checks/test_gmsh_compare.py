"""compare.py: masks, numeric tolerance, and binary meshes read in lockstep (never masked)."""
import struct
from pathlib import Path

import compare


def same(tmp_path, name, a: bytes, b: bytes) -> bool:
    pa, pb = tmp_path / "a", tmp_path / "b"
    pa.write_bytes(a)
    pb.write_bytes(b)
    return compare.same_file(name, Path(pa), Path(pb))


def test_masks_times_and_paths(tmp_path):
    a = b"Info : Done meshing 2D (Wall 0.01s, CPU 0.01s)\nInfo : /opt/gold/bin\n"
    b = b"Info : Done meshing 2D (Wall 0.52s, CPU 0.49s)\nInfo : /app/rebuild/bin\n"
    assert same(tmp_path, "<log>", a, b)


def test_text_numbers(tmp_path):
    assert same(tmp_path, "o.msh", b"1 0.5 0.25\n", b"1 0.5000000001 0.25\n")
    assert not same(tmp_path, "o.msh", b"1 0.5 0.25\n", b"1 0.5001 0.25\n")
    assert not same(tmp_path, "o.msh", b"1 0.5 0.25\n", b"2 0.5 0.25\n")
    assert not same(tmp_path, "o.msh", b"1 0.5 0.25\n", b"1 1e999 0.25\n")       # overflow is not close
    assert not same(tmp_path, "o.msh", b"1 1e999 0.25\n", b"1 -1e999 0.25\n")


def test_whole_numbers_are_exact(tmp_path):
    """Tags, counts and indices get no tolerance: at 1e-6 relative, node 1000001 would pass for 1000000."""
    assert not same(tmp_path, "o.msh", b"1000000 0.5 0.25\n", b"1000001 0.5 0.25\n")
    assert not same(tmp_path, "<log>", b"Info : 4000000 nodes 8000000 elements\n", b"Info : 4000001 nodes 8000000 elements\n")
    assert same(tmp_path, "o.msh", b"1000000 2500000.5\n", b"1000000 2500000.6\n")          # a real: within 1e-6
    assert same(tmp_path, "o.msh", b"7 3\n", b"7 2.9999999999999996\n")                    # a real printed as 3
    assert same(tmp_path, "o.msh", b"-1.4 0 0.5\n", b"-1.4 -0 0.5000000000001\n")           # a zero that drifted in sign
    # a whole number spelt as a real is another format, not round-off
    assert not same(tmp_path, "o.msh", b"2 6 \"My surface\"\n", b"2.0 6 \"My surface\"\n")
    assert not same(tmp_path, "o.msh", b"1 0.5 0.25\n", b"1e0 0.5 0.25\n")
    assert not same(tmp_path, "o.msh", b"0.5 1e+06\n", b"0.5 1000000\n")


def test_memory_lines_keep_their_words(tmp_path):
    assert same(tmp_path, "<log>", b"Info : Peak memory 177.508Mb at 0x7f00a1\n", b"Info : Peak memory 12.1Mb at 0x55d2ee\n")
    assert same(tmp_path, "<log>", b"total memory > 0: True\n", b"total memory > 0: True\n")
    assert not same(tmp_path, "<log>", b"total memory > 0: True\n", b"total memory > 0: False\n")
    assert not same(tmp_path, "<log>", b"memory>0 True\n", b"memory>0 ERROR not implemented\n")


def test_truncated_gzip_is_not_the_same_file(tmp_path):
    import gzip
    whole = gzip.compress(b"<svg/>\n", mtime=0)
    other = gzip.compress(b"<svg/>\n", mtime=5)          # same content, another header: compared unpacked
    assert same(tmp_path, "o.svgz", whole, other)
    assert not same(tmp_path, "o.svgz", whole, other[:-8])


def test_program_path_is_masked_wherever_the_executable_is(tmp_path):
    gold = b"Info : Running '/opt/gold/bin/gmsh t1.geo -2 -o out.msh' [Gmsh 4.15.2]\n"
    assert same(tmp_path, "<log>", gold, b"Info : Running '/app/rebuild/bin/gmsh t1.geo -2 -o out.msh' [Gmsh 4.15.2]\n")
    assert same(tmp_path, "<log>", gold, b"Info : Running '/app/rebuild/libexec/gmsh t1.geo -2 -o out.msh' [Gmsh 4.15.2]\n")
    # a launcher may start an executable of any name
    assert same(tmp_path, "<log>", gold, b"Info : Running '/app/rebuild/libexec/gmsh-core t1.geo -2 -o out.msh' [Gmsh 4.15.2]\n")
    assert same(tmp_path, "<log>", gold, b"Info : Running '/app/rebuild/bin/gmsh-real t1.geo -2 -o out.msh' [Gmsh 4.15.2]\n")
    usage = b"Usage: /opt/gold/bin/gmsh [options] [files]\n"
    assert same(tmp_path, "<log>", usage, b"Usage: /app/rebuild/libexec/gmsh-core [options] [files]\n")
    assert not same(tmp_path, "<log>", usage, b"Usage: /app/rebuild/libexec/gmsh-core [wrong]\n")
    assert not same(tmp_path, "<log>", gold, b"Info : Running '/app/rebuild/bin/gmsh-real t1.geo -3 -o out.msh' [Gmsh 4.15.2]\n")
    # the executable's own path may be anything, in an option file or printed by a script
    opt = b'General.ExecutableFileName = "/opt/gold/bin/gmsh";\nGeneral.FileName = "a.geo";\n'
    assert same(tmp_path, "o.opt", opt, b'General.ExecutableFileName = "/app/rebuild/libexec/gmsh-core";\nGeneral.FileName = "a.geo";\n')
    assert not same(tmp_path, "o.opt", opt, b'General.ExecutableFileName = "/opt/gold/bin/gmsh";\nGeneral.FileName = "b.geo";\n')
    api = b"General.ExecutableFileName = '/usr/bin/python3.13'\nGeneral.FileName = ''\n"
    assert same(tmp_path, "<log>", api, b"General.ExecutableFileName = '/app/rebuild/bin/gmsh'\nGeneral.FileName = ''\n")
    assert not same(tmp_path, "<log>", api, b"General.ExecutableFileName = '/usr/bin/python3.13'\nGeneral.FileName = 'x'\n")
    # a file of the working folder, named in full or relative to it
    rd = b"Info    : Reading 't1.geo'...\n"
    assert same(tmp_path, "<log>", rd, b"Info    : Reading '/work/cli__2_t1/t1.geo'...\n")
    assert not same(tmp_path, "<log>", rd, b"Info    : Reading '/work/cli__2_t1/t2.geo'...\n")
    assert not same(tmp_path, "<log>", rd, b"Info    : Reading '/srv/t1.geo'...\n")
    # the name is free only there: any other path under the submission is compared as written
    assert not same(tmp_path, "<log>", b"Info : Reading '/opt/gold/bin/gmsh'\n", b"Info : Reading '/app/rebuild/bin/gmsh-real'\n")
    assert not same(tmp_path, "<log>", gold, b"Info : Running '/app/rebuild/bin/gmsh t2.geo -2 -o out.msh' [Gmsh 4.15.2]\n")
    assert not same(tmp_path, "<log>", gold, b"Info : Running '/usr/bin/gmsh t1.geo -2 -o out.msh' [Gmsh 4.15.2]\n")


def msh2(tags, coords, elements=b"\x01\x00\x00\x00"):
    nodes = b"".join(struct.pack("<i3d", t, *c) for t, c in zip(tags, coords))
    return (b"$MeshFormat\n2.2 1 8\n" + struct.pack("<i", 1) + b"\n$EndMeshFormat\n$Nodes\n"
            + str(len(tags)).encode() + b"\n" + nodes + b"\n$EndNodes\n$Elements\n1\n" + elements
            + b"\n$EndElements\n")


def test_binary_msh_roundoff_passes(tmp_path):
    a = msh2([1, 2], [(0.1, 0.2, 0.3), (1.5, 2.5, 3.5)])
    b = msh2([1, 2], [(0.1 * (1 + 1e-12), 0.2, 0.3), (1.5, 2.5, 3.5 * (1 - 1e-13))])
    assert a != b and same(tmp_path, "out.msh", a, b)


def test_binary_msh_tag_or_coordinate_change_fails(tmp_path):
    a = msh2([1, 2], [(0.1, 0.2, 0.3), (1.5, 2.5, 3.5)])
    assert not same(tmp_path, "out.msh", a, msh2([1, 3], [(0.1, 0.2, 0.3), (1.5, 2.5, 3.5)]))
    assert not same(tmp_path, "out.msh", a, msh2([1, 2], [(0.1, 0.2, 0.3), (1.5, 2.5, 3.6)]))
    assert not same(tmp_path, "out.msh", a, msh2([1, 2], [(0.1, 0.2, 0.3), (1.5, 2.5, 3.5)], b"\x02\x00\x00\x00"))


def test_binary_never_masked(tmp_path):
    # binary payload bytes that happen to look like a masked time ("0.5s") must still match exactly
    a = b"\x00\x01 0.5s \x00"
    b = b"\x00\x01 9.9s \x00"
    assert not same(tmp_path, "out.dat", a, b)


def test_binary_stl(tmp_path):
    def stl(v):
        return b"Created by Gmsh".ljust(80, b" ") + struct.pack("<I", 1) + struct.pack("<12f", *v) + b"\x00\x00"
    v = [0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0]
    w = list(v); w[3] = 1e-13
    assert same(tmp_path, "out.stl", stl(v), stl(w))
    w[3] = 0.1
    assert not same(tmp_path, "out.stl", stl(v), stl(w))


def test_binary_vtk(tmp_path):
    def vtk(p, cells):
        return (b"# vtk DataFile Version 2.0\nm\nBINARY\nDATASET UNSTRUCTURED_GRID\nPOINTS 2 double\n"
                + struct.pack(">6d", *p) + b"\nCELLS 1 3\n" + struct.pack(">3i", 2, *cells) + b"\n")
    p = [0.1, 0.2, 0.3, 1, 2, 3]
    q = list(p); q[0] = 0.1 * (1 + 1e-12)
    assert same(tmp_path, "out.vtk", vtk(p, (0, 1)), vtk(q, (0, 1)))
    assert not same(tmp_path, "out.vtk", vtk(p, (0, 1)), vtk(p, (1, 0)))


def test_step_file_name_preserves_nonvolatile_metadata(tmp_path):
    a = b"FILE_NAME('shape.step','2020-01-01T00:00:00',('someone'),('org'),'pp 1','harvest','none');\n"
    b = b"FILE_NAME('/work/c/shape.step','2026-12-23T06:00:00',('someone'),('org'),'pp 1','harvest','none');\n"
    assert same(tmp_path, "shape.step", a, b)
    # multiline STEP FILE_NAME
    ml_a = b"FILE_NAME(\n  'a.step',\n  '2020-01-01T00:00:00',\n  ('Author'),\n  ('Org'),\n  'OCC 7.8',\n  'Gmsh',\n  'None');\n"
    ml_b = b"FILE_NAME(\n  'b.step',\n  '2026-12-23T06:00:00',\n  ('Author'),\n  ('Org'),\n  'OCC 7.8',\n  'Gmsh',\n  'None');\n"
    assert same(tmp_path, "shape.step", ml_a, ml_b)
    # changing nonvolatile metadata must fail
    wrong_org = b"FILE_NAME('shape.step','2026-12-23T06:00:00',('someone'),('WRONG'),'pp 1','harvest','none');\n"
    wrong_sys = b"FILE_NAME('shape.step','2026-12-23T06:00:00',('someone'),('org'),'pp 1','other','none');\n"
    assert not same(tmp_path, "shape.step", a, wrong_org)
    assert not same(tmp_path, "shape.step", a, wrong_sys)


def test_bare_gmsh_usage_and_running_masked(tmp_path):
    gold_u = b"Usage: /opt/gold/bin/gmsh [options] [files]\n"
    assert same(tmp_path, "<log>", gold_u, b"Usage: gmsh [options] [files]\n")
    assert not same(tmp_path, "<log>", gold_u, b"Usage: gmsh-wrong [options] [files]\n")
    gold_r = b"Info : Running '/opt/gold/bin/gmsh t1.geo -2' [Gmsh 4.15.2]\n"
    assert same(tmp_path, "<log>", gold_r, b"Info : Running 'gmsh t1.geo -2' [Gmsh 4.15.2]\n")


def test_hxt_timing_mask_does_not_hide_counts(tmp_path):
    assert same(tmp_path, "<log>", b"Info : tTet = 0.012\n", b"Info : tTet = 0.456\n")
    assert not same(tmp_path, "<log>", b"Info : triangles = 123\n", b"Info : triangles = 999\n")
    assert not same(tmp_path, "<log>", b"Info : tets = 10\n", b"Info : tets = 20\n")


def test_memory_mask_preserves_trailing_counts(tmp_path):
    assert same(tmp_path, "<log>", b"Info : Memory 50.5Mb, 404 nodes\n", b"Info : Memory 99.1Mb, 404 nodes\n")
    assert not same(tmp_path, "<log>", b"Info : Memory 50.5Mb, 404 nodes\n", b"Info : Memory 50.5Mb, 999 nodes\n")


def test_opt_build_options_and_cputime_masked(tmp_path):
    a = b'General.BuildOptions = "64Bit OpenCASCADE";\nMesh.CpuTime = 0.221;\nMesh.Algorithm = 6;\n'
    b = b'General.BuildOptions = "64Bit CleanRoom";\nMesh.CpuTime = 1.987;\nMesh.Algorithm = 6;\n'
    assert same(tmp_path, "o.opt", a, b)
    c = b'General.BuildOptions = "64Bit CleanRoom";\nMesh.CpuTime = 1.987;\nMesh.Algorithm = 5;\n'
    assert not same(tmp_path, "o.opt", a, c)


def test_unv_fortran_d_exponent_and_zero_formatting(tmp_path):
    assert same(tmp_path, "o.unv", b"  1.0000000000000000D+00  2.5000000000000000D-01\n",
                b"  9.9999999999999989D-01  2.5000000100000000D-01\n")
    assert not same(tmp_path, "o.unv", b"  2.5000000000000000D-01\n", b"  2.6000000000000000D-01\n")
    assert not same(tmp_path, "<log>", b"Mesh 3D\n", b"Mesh 2D\n")
    # 0 vs 0.0 / -0.0 is allowed; nonzero whole vs float remains rejected
    assert same(tmp_path, "o.msh", b"1 0 0.5\n", b"1 0.0 0.5\n")
    assert same(tmp_path, "o.msh", b"1 0 0.5\n", b"1 -0.0 0.5\n")
    assert not same(tmp_path, "o.msh", b"2 0 0.5\n", b"2.0 0 0.5\n")


def test_yuv_comparison(tmp_path):
    base = bytes([100] * 2000)
    near = bytes([102] * 2000)
    one_outlier = bytes([250]) + bytes([100] * 1999)
    many_outliers = bytes([250] * 10) + bytes([100] * 1990)
    assert same(tmp_path, "f.yuv", base, near)
    assert same(tmp_path, "f.yuv", base, one_outlier)
    assert not same(tmp_path, "f.yuv", base, many_outliers)
    assert not same(tmp_path, "f.yuv", base, base[:-1])


def test_multiframe_gif_checks_all_frames(tmp_path, monkeypatch):
    class FakeProc:
        def __init__(self, stdout="", stderr="", returncode=0):
            self.stdout, self.stderr, self.returncode = stdout, stderr, returncode

    class FakeBox:
        def __init__(self, files):
            self.td = str(tmp_path / "box")
            Path(self.td).mkdir(exist_ok=True)
            self.frame_diffs = {"a_f-0000.png": "0\n", "a_f-0001.png": "500\n"}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def run(self, argv, **kw):
            if argv[0] == "identify":
                fmt = argv[argv.index("-format") + 1] if "-format" in argv else "%w %h\n"
                if argv[-1].endswith(".gif"):
                    return FakeProc(stdout="GIF 10 10\nGIF 10 10\n" if "%m" in fmt else "10 10\n10 10\n")
                return FakeProc(stdout="PNG 10 10\n" if "%m" in fmt else "10 10\n")
            if argv[0] == "convert" and "-coalesce" in argv:
                out_pat = argv[-1].split(":", 1)[-1]
                tag = out_pat.split("_")[0]
                for i in range(2):
                    (Path(self.td) / f"{tag}_f-{i:04d}.png").write_bytes(b"p")
                return FakeProc()
            if argv[0] == "compare":
                key = argv[5]
                if key.startswith("_norm_a_") and key.endswith(".png"):
                    key = key[len("_norm_a_"):-len(".png")]
                return FakeProc(stderr=self.frame_diffs.get(key, "0\n"))
            return FakeProc()

    monkeypatch.setattr(compare, "_Box", FakeBox)
    pa, pb = tmp_path / "a.gif", tmp_path / "b.gif"
    pa.write_bytes(b"GIF89a_1")
    pb.write_bytes(b"GIF89a_2")
    # Frame 1 has 500 differing pixels out of 100 -> must fail even though frame 0 had 0 diffs!
    assert not compare.same_image(pa, pb)
    # Verify both frames passing actually returns True (guard against early exit in FakeBox)
    orig_init = FakeBox.__init__

    def zero_init(self, files):
        orig_init(self, files)
        self.frame_diffs = {"a_f-0000.png": "0\n", "a_f-0001.png": "0\n"}

    monkeypatch.setattr(FakeBox, "__init__", zero_init)
    assert compare.same_image(pa, pb)


def test_status_bar_mask_leaves_buttons_unmasked():
    # Status-bar controls sit at x=50..255; STATUS_BAR must start at x >= 260 and end <= 850
    coords = compare.STATUS_BAR.split()[1:]
    x0, y0 = map(int, coords[0].split(","))
    x1, y1 = map(int, coords[1].split(","))
    assert x0 >= 255 and x1 <= 860 and 670 <= y0 < y1 <= 700


def test_msh_inp_unv_reject_float_in_integer_fields(tmp_path):
    msh_ref = (
        b"$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        b"$Nodes\n1 4 1 4\n3 1 0 4\n1\n2\n3\n4\n"
        b"0 0 0\n1 0 0\n0 1 0\n0 0 1\n$EndNodes\n"
        b"$Elements\n1 1 1 1\n3 1 4 1\n1 1 2 3 4\n$EndElements\n"
    )
    # Floating-point round-off in coordinates is accepted
    msh_coord = msh_ref.replace(b"1 0 0\n", b"0.9999999999999999 1e-16 0\n")
    assert same(tmp_path, "out.msh", msh_ref, msh_coord)
    # Invalid float in element tag or connectivity ID must be rejected
    assert not same(tmp_path, "out.msh", msh_ref, msh_ref.replace(b"1 1 2 3 4", b"1.00000001 1 2 3 4"))
    assert not same(tmp_path, "out.msh", msh_ref, msh_ref.replace(b"1 1 2 3 4", b"1 0.9999999 2 3 4"))

    inp_ref = b"*NODE\n1, 0, 0, 0\n2, 1, 0, 0\n*ELEMENT, type=T3D2\n1, 1, 2\n"
    assert not same(tmp_path, "out.inp", inp_ref, inp_ref.replace(b"1, 1, 2", b"1.00000001, 1, 2"))

    unv_ref = b"    -1\n  2411\n1 1 1 11\n0 0 0\n    -1\n    -1\n  2412\n1 11 1 1 1 2\n1 2\n    -1\n"
    assert not same(tmp_path, "out.unv", unv_ref, unv_ref.replace(b"1 2\n", b"1.00000001 2\n"))


def test_5000_digit_integer_does_not_crash(tmp_path):
    big = b"9" * 5000 + b"\n"
    assert not same(tmp_path, "out.txt", b"1\n", big)
    assert same(tmp_path, "out.txt", big, b"+" + big)
    assert not same(tmp_path, "out.txt", b"1.0\n", b"1." + b"0" * 2000 + b"1\n")


def test_truncated_binary_stl_returns_false_cleanly(tmp_path):
    v = [0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0]
    good = b"Created by Gmsh".ljust(80, b" ") + struct.pack("<I", 1) + struct.pack("<12f", *v) + b"\x00\x00"
    truncated = good[:-10]
    assert not same(tmp_path, "out.stl", good, truncated)
    assert not same(tmp_path, "out.stl", truncated, good)


def test_memory_mask_linear_time_no_redos():
    import time

    payload = b"Info : Memory usage: " + b"1" * 5000 + b"\n"
    t0 = time.monotonic()
    out = compare.mask(payload)
    elapsed = time.monotonic() - t0
    assert elapsed < 0.2, f"mask() took {elapsed:.3f}s on 5000-digit memory line"
    assert out.startswith(b"Info : Memory usage: N")


def test_relative_dot_slash_path_normalized(tmp_path):
    assert same(tmp_path, "<log>", b"Info    : Reading 't1.geo'...\n", b"Info    : Reading './t1.geo'...\n")
    assert not same(tmp_path, "<log>", b"Info    : Reading 't1.geo'...\n", b"Info    : Reading '../t1.geo'...\n")


def test_synthetic_deleted_and_gmsh_rcs_exact_only(tmp_path):
    assert same(tmp_path, "<deleted>", b"sq.geo\n", b"sq.geo\n")
    assert not same(tmp_path, "<deleted>", b"sq1.geo\n", b"sq1.00000001.geo\n")
    assert same(tmp_path, "<gmsh_rcs>", b"0\n0\n", b"0\n0\n")
    assert not same(tmp_path, "<gmsh_rcs>", b"0\n0\n", b"1\n0\n")


def test_msh41_periodic_affine_16_and_msh30_entities_and_nodedata_vtk(tmp_path):
    # MSH 4.1 $Periodic uses `16 <16 floats>` (not `Affine <16 floats>`)
    msh41_per = (
        b"$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        b"$Periodic\n1\n0 1 2\n"
        b"16 1 0 0 0 0 1 0 0 0 0 1 1 0 0 0 1\n"
        b"1\n1 2\n$EndPeriodic\n"
    )
    msh41_per_tol = msh41_per.replace(
        b"16 1 0 0 0 0 1 0 0 0 0 1 1 0 0 0 1",
        b"16 0.9999999999999999 1e-16 0 0 0 1 0 0 0 0 1 1 0 0 0 1",
    )
    assert same(tmp_path, "per41.msh", msh41_per, msh41_per_tol)
    assert not same(tmp_path, "per41.msh", msh41_per, msh41_per.replace(b"\n1 2\n", b"\n1.00000001 2\n"))
    assert not same(tmp_path, "per41.msh", msh41_per, msh41_per.replace(b"16 1 ", b"16.00000001 1 "))

    # MSH 3.0 $Entities has no bounding-box floats (e.g., vertex line `1 0`)
    msh30 = (
        b"$MeshFormat\n3 0 8\n$EndMeshFormat\n"
        b"$Entities\n2 1 0 0\n1 0\n2 0\n1 2 1 2 0\n$EndEntities\n"
        b"$Nodes\n2\n1 0 0 0 1 0\n2 1 0 0 2 0\n$EndNodes\n"
        b"$Elements\n1\n1 1 1 2 1 2\n$EndElements\n"
    )
    assert same(tmp_path, "m3.msh", msh30, msh30.replace(b"2 1 0 0 2 0", b"2 0.9999999999999999 0 0 2 0"))
    assert not same(tmp_path, "m3.msh", msh30, msh30.replace(b"1 2 1 2 0", b"1.00000001 2 1 2 0"))

    # $NodeData / $ElementNodeData: float tolerance on values, exact integers on IDs
    nd = (
        b"$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        b'$NodeData\n1\n"T"\n1\n0\n3\n0\n1\n2\n1 0.5\n2 1.0\n$EndNodeData\n'
    )
    assert same(tmp_path, "nd.msh", nd, nd.replace(b"1 0.5\n", b"1 0.5000000001\n"))
    assert not same(tmp_path, "nd.msh", nd, nd.replace(b"1 0.5\n", b"1.00000001 0.5\n"))

    # ASCII VTK: float tolerance on POINTS, exact integers on CELLS / CELL_TYPES
    vtk = (
        b"# vtk DataFile Version 2.0\ntest\nASCII\nDATASET UNSTRUCTURED_GRID\n"
        b"POINTS 2 double\n0 0 0\n1 0 0\n"
        b"CELLS 1 3\n2 0 1\nCELL_TYPES 1\n3\n"
    )
    assert same(tmp_path, "a.vtk", vtk, vtk.replace(b"1 0 0\n", b"0.9999999999999999 0 0\n"))
    assert not same(tmp_path, "a.vtk", vtk, vtk.replace(b"2 0 1\n", b"2 0 1.00000001\n"))
    assert not same(tmp_path, "a.vtk", vtk, vtk.replace(b"CELL_TYPES 1\n3\n", b"CELL_TYPES 1\n3.00000001\n"))


def test_multimember_gzip_and_trailing_garbage(tmp_path):
    import gzip

    single = gzip.compress(b"<svg><g/></svg>\n", mtime=0)
    multi_same = gzip.compress(b"<svg>", mtime=1) + gzip.compress(b"<g/></svg>\n", mtime=2)
    multi_extra = gzip.compress(b"<svg><g/></svg>\n", mtime=1) + gzip.compress(b"<!-- extra -->", mtime=2)
    trailing_junk = single + b"not-gzip-junk"

    assert same(tmp_path, "o.svgz", single, multi_same)
    assert not same(tmp_path, "o.svgz", single, multi_extra)
    assert not same(tmp_path, "o.svgz", single, trailing_junk)


def test_gunzip_rejects_gzip_bomb_before_flush(monkeypatch):
    import gzip
    import zlib

    bomb = gzip.compress(b"\x00" * (2 << 20), mtime=0)  # 2 MiB payload compressed to ~2 KiB
    monkeypatch.setattr(compare, "MAX_EXPANDED", 65536)

    orig_decompressobj = zlib.decompressobj
    flush_called = False

    class GuardedDecompressor:
        def __init__(self, wbits):
            self._d = orig_decompressobj(wbits)

        def decompress(self, data, max_length=0):
            return self._d.decompress(data, max_length)

        def flush(self, *args, **kwargs):
            nonlocal flush_called
            flush_called = True
            return self._d.flush(*args, **kwargs)

        @property
        def unconsumed_tail(self):
            return self._d.unconsumed_tail

        @property
        def eof(self):
            return self._d.eof

        @property
        def unused_data(self):
            return self._d.unused_data

    monkeypatch.setattr(zlib, "decompressobj", GuardedDecompressor)
    assert compare._gunzip(bomb) is None
    assert not flush_called


def test_msh1_parametric_nodes_and_msh3_entity_tags_exact_ints(tmp_path):
    # MSH 1 ($NOD/$ELM): float tolerance on coordinates, exact integers on node IDs and $ELM
    msh1 = (
        b"$NOD\n2\n1 0 0 0\n2 1 0 0\n$ENDNOD\n"
        b"$ELM\n1\n1 1 1 1 2 1 2\n$ENDELM\n"
    )
    assert same(tmp_path, "m1.msh", msh1, msh1.replace(b"2 1 0 0", b"2 0.9999999999999999 0 0"))
    assert not same(tmp_path, "m1.msh", msh1, msh1.replace(b"2 1 0 0", b"2.00000001 1 0 0"))
    assert not same(tmp_path, "m1.msh", msh1, msh1.replace(b"1 1 1 1 2 1 2", b"1 1 1 1 2 1 2.00000001"))

    # MSH 2 $ParametricNodes: exact integers on node ID, entity dim, entity tag; float tolerance on xyz & u/v
    msh2_param = (
        b"$MeshFormat\n2.2 0 8\n$EndMeshFormat\n"
        b"$ParametricNodes\n2\n"
        b"1 0 0 0 0 1\n"
        b"2 1 0 0 1 2 0.5\n"
        b"$EndParametricNodes\n"
        b"$Elements\n1\n1 1 2 1 1 1 2\n$EndElements\n"
    )
    assert same(tmp_path, "p2.msh", msh2_param, msh2_param.replace(b"0.5", b"0.5000000001"))
    assert not same(tmp_path, "p2.msh", msh2_param, msh2_param.replace(b"2 1 0 0 1 2 0.5", b"2.00000001 1 0 0 1 2 0.5"))
    assert not same(tmp_path, "p2.msh", msh2_param, msh2_param.replace(b"2 1 0 0 1 2 0.5", b"2 1 0 0 1 2.00000001 0.5"))

    # MSH 3 $Nodes: exact integers on node ID, entity tag, entity dim; float tolerance on xyz & u
    msh3 = (
        b"$MeshFormat\n3 0 8\n$EndMeshFormat\n"
        b"$Nodes\n2\n"
        b"1 0 0 0 1 0\n"
        b"2 1 0 0 2 1 0.5\n"
        b"$EndNodes\n"
        b"$Elements\n1\n1 1 1 2 1 2\n$EndElements\n"
    )
    assert same(tmp_path, "m3p.msh", msh3, msh3.replace(b"0.5", b"0.5000000001"))
    assert not same(tmp_path, "m3p.msh", msh3, msh3.replace(b"2 1 0 0 2 1 0.5", b"2 1 0 0 2.00000001 1 0.5"))
    assert not same(tmp_path, "m3p.msh", msh3, msh3.replace(b"2 1 0 0 2 1 0.5", b"2 1 0 0 2 1.00000001 0.5"))


def test_usr_local_bin_gmsh_and_spaces_in_rebuild_path_masked(tmp_path):
    gold_run = b"Info    : Running '/opt/gold/bin/gmsh t1.geo -2 -o out.msh' [Gmsh 4.15.2]\n"
    assert same(tmp_path, "<log>", gold_run, b"Info    : Running '/usr/local/bin/gmsh t1.geo -2 -o out.msh' [Gmsh 4.15.2]\n")
    assert same(tmp_path, "<log>", gold_run, b"Info    : Running '/app/rebuild/my build/bin/gmsh t1.geo -2 -o out.msh' [Gmsh 4.15.2]\n")
    assert same(tmp_path, "<log>", gold_run, b"Info    : Running '/app/rebuild/my dir/gmsh-core t1.geo -2 -o out.msh' [Gmsh 4.15.2]\n")
    # CLI args must still be compared (never swallowed by space-tolerant path rule)
    assert not same(tmp_path, "<log>", gold_run, b"Info    : Running '/app/rebuild/my build/bin/gmsh t2.geo -2 -o out.msh' [Gmsh 4.15.2]\n")
    assert not same(tmp_path, "<log>", gold_run, b"Info    : Running '/app/rebuild/libexec/foo /tmp/bar/gmsh t1.geo -2 -o out.msh' [Gmsh 4.15.2]\n")
    # Usage and standalone /usr/local/bin/gmsh
    gold_use = b"Usage: /opt/gold/bin/gmsh [options] [files]\n"
    assert same(tmp_path, "<log>", gold_use, b"Usage: /usr/local/bin/gmsh [options] [files]\n")
    assert same(tmp_path, "<log>", gold_use, b"Usage: /app/rebuild/my dir/gmsh [options] [files]\n")
    assert same(tmp_path, "<log>", b"Info : Reading '/opt/gold/bin/gmsh'\n", b"Info : Reading '/usr/local/bin/gmsh'\n")
    # /usr/bin/gmsh remains unmasked
    assert not same(tmp_path, "<log>", gold_run, b"Info    : Running '/usr/bin/gmsh t1.geo -2 -o out.msh' [Gmsh 4.15.2]\n")


def test_running_path_mask_no_redos_and_arbitrary_basename_with_spaces(tmp_path):
    import time

    # Adversarial space-heavy inputs must complete in linear time (no catastrophic backtracking)
    for payload in (
        b"Running '/app/rebuild/" + b" " * 10000 + b"/",
        b"Running '/app/rebuild/a" + b" " * 10000 + b"/",
        b"Running '/app/rebuild/" + b"a " * 5000 + b"/",
    ):
        t0 = time.perf_counter()
        compare.mask(payload)
        elapsed_ms = (time.perf_counter() - t0) * 1000
        assert elapsed_ms < 50.0, f"mask() took {elapsed_ms:.2f}ms on adversarial path"

    # Arbitrary executable basename under spaced /app/rebuild/... directories masks identically to gold
    gold_run = b"Info    : Running '/opt/gold/bin/gmsh t1.geo -2 -o out.msh' [Gmsh 4.15.2]\n"
    assert same(tmp_path, "<log>", gold_run, b"Info    : Running '/app/rebuild/my dir/solver t1.geo -2 -o out.msh' [Gmsh 4.15.2]\n")
    assert not same(tmp_path, "<log>", gold_run, b"Info    : Running '/app/rebuild/my dir/solver t2.geo -2 -o out.msh' [Gmsh 4.15.2]\n")
    gold_use = b"Usage: /opt/gold/bin/gmsh [options] [files]\n"
    assert same(tmp_path, "<log>", gold_use, b"Usage: /app/rebuild/my dir/solver [options] [files]\n")

    # Relative path CLI argument after standard /app/rebuild/bin/gmsh must NOT be swallowed
    gold_sub = b"Info    : Running '/opt/gold/bin/gmsh sub/t1.geo -2' [Gmsh 4.15.2]\n"
    assert same(tmp_path, "<log>", gold_sub, b"Info    : Running '/app/rebuild/bin/gmsh sub/t1.geo -2' [Gmsh 4.15.2]\n")
    assert not same(tmp_path, "<log>", b"Info    : Running '/opt/gold/bin/gmsh -2' [Gmsh 4.15.2]\n",
                    b"Info    : Running '/app/rebuild/bin/gmsh sub/t1.geo -2' [Gmsh 4.15.2]\n")


def test_inp_nset_elset_and_vtk_points_reject_non_integer_floats(tmp_path):
    inp = (
        b"*NODE\n1, 0, 0, 0\n2, 1, 0, 0\n"
        b"*ELEMENT, type=T3D2, ELSET=Line1\n1, 1, 2\n"
        b"*NSET, NSET=Boundary\n1, 2\n"
        b"*ELSET, ELSET=AllElems\n1\n"
        b"*ELSET, ELSET=GroupRef\nLine1\n"
    )
    assert same(tmp_path, "m.inp", inp, inp.replace(b"2, 1, 0, 0", b"2, 0.9999999999999999, 0, 0"))
    assert not same(tmp_path, "m.inp", inp, inp.replace(b"*NSET, NSET=Boundary\n1, 2\n", b"*NSET, NSET=Boundary\n1.0000001, 2\n"))
    assert not same(tmp_path, "m.inp", inp, inp.replace(b"*ELSET, ELSET=AllElems\n1\n", b"*ELSET, ELSET=AllElems\n1.0000001\n"))

    vtk = (
        b"# vtk DataFile Version 2.0\ntest\nASCII\nDATASET UNSTRUCTURED_GRID\n"
        b"POINTS 2 double\n0 0 0\n1 0 0\n"
        b"CELLS 1 3\n2 0 1\nCELL_TYPES 1\n3\n"
        b"POINT_DATA 2\nSCALARS s double 1\nLOOKUP_TABLE default\n0.0\n1.0\n"
    )
    assert same(tmp_path, "m.vtk", vtk, vtk.replace(b"1.0\n", b"1.0000000001\n"))
    assert not same(tmp_path, "m.vtk", vtk, vtk.replace(b"POINTS 2 double", b"POINTS 2.0000001 double"))
    assert not same(tmp_path, "m.vtk", vtk, vtk.replace(b"POINT_DATA 2", b"POINT_DATA 2.0000001"))

    # Verify 0 false rejections across all bundled .vtk fixtures
    harvest_dir = Path(__file__).resolve().parents[1] / "tests/verifier/harvest"
    vtk_fixtures = sorted(harvest_dir.rglob("*.vtk"))
    assert vtk_fixtures
    for vf in vtk_fixtures:
        data = vf.read_bytes()
        assert compare._vtk_ascii_integers_exact(data, data), f"false rejection on {vf}"


def test_memory_usage_whitespace_mask_linear_time():
    import time

    for payload in (
        b"Memory usage" + b" " * 16000 + b"X",
        b"Memory" + b" " * 16000 + b"X",
        b"Memory" + b" " * 8000 + b"usage" + b" " * 8000 + b"X",
    ):
        t0 = time.perf_counter()
        out = compare.mask(payload)
        elapsed_ms = (time.perf_counter() - t0) * 1000
        assert out == payload
        assert elapsed_ms < 50.0, f"mask() took {elapsed_ms:.2f}ms on whitespace memory payload"

    # Valid memory header variants still mask their leading number
    assert compare.mask(b"Memory usage: 12.5") == b"Memory usage: N"
    assert compare.mask(b"Memory usage 12.5") == b"Memory usage N"
    assert compare.mask(b"Memory: 12.5") == b"Memory: N"
    assert compare.mask(b"Memory 12.5") == b"Memory N"


def test_running_path_mask_preserves_subpath_cli_args(tmp_path):
    import time

    assert compare.mask(b"Running '/app/rebuild/bin/solver sub/t1.geo -2'") == (
        b"Running 'GMSH_PREFIX/gmsh sub/t1.geo -2'"
    )
    assert compare.mask(b"Running '/app/rebuild/Release Build/gmsh sub/t1.geo -2'") == (
        b"Running 'GMSH_PREFIX/gmsh sub/t1.geo -2'"
    )
    assert compare.mask(b"Running '/app/rebuild/my dir/solver -2'") == (
        b"Running 'GMSH_PREFIX/gmsh -2'"
    )
    assert compare.mask(b"Running '/app/rebuild/my dir/solver sub/t1.geo -2'") == (
        b"Running 'GMSH_PREFIX/gmsh sub/t1.geo -2'"
    )

    gold_sub = b"Info    : Running '/opt/gold/bin/gmsh sub/t1.geo -2' [Gmsh 4.15.2]\n"
    assert same(tmp_path, "<log>", gold_sub, b"Info    : Running '/app/rebuild/bin/solver sub/t1.geo -2' [Gmsh 4.15.2]\n")
    assert same(tmp_path, "<log>", gold_sub, b"Info    : Running '/app/rebuild/Release Build/gmsh sub/t1.geo -2' [Gmsh 4.15.2]\n")
    assert not same(tmp_path, "<log>", gold_sub, b"Info    : Running '/app/rebuild/bin/solver sub/t2.geo -2' [Gmsh 4.15.2]\n")
    assert not same(tmp_path, "<log>", gold_sub, b"Info    : Running '/app/rebuild/Release Build/gmsh sub/t2.geo -2' [Gmsh 4.15.2]\n")
    assert not same(tmp_path, "<log>", b"Info    : Running '/opt/gold/bin/gmsh -2' [Gmsh 4.15.2]\n",
                    b"Info    : Running '/app/rebuild/bin/solver sub/t1.geo -2' [Gmsh 4.15.2]\n")

    t0 = time.perf_counter()
    compare.mask(b"Running '/app/rebuild/" + b" " * 10000 + b"/")
    elapsed_ms = (time.perf_counter() - t0) * 1000
    assert elapsed_ms < 50.0, f"mask() took {elapsed_ms:.2f}ms on spaced Running payload"


def test_running_and_usage_nested_spaced_dirs_and_subpath_args(tmp_path):
    import time

    gold_flag = b"Info    : Running '/opt/gold/bin/gmsh -2' [Gmsh 4.15.2]\n"
    gold_sub = b"Info    : Running '/opt/gold/bin/gmsh sub/t1.geo -2' [Gmsh 4.15.2]\n"
    gold_usage = b"Usage: /opt/gold/bin/gmsh [options] [files]\n"

    # Nested directories with spaces for arbitrary basenames (gmsh_cli, solver, gmsh)
    for exe in (
        b"/app/rebuild/build/Release Build/gmsh_cli",
        b"/app/rebuild/build/Release Build/solver",
        b"/app/rebuild/build/Release Build/gmsh",
    ):
        assert (
            compare.mask(b"Running '" + exe + b" -2'")
            == b"Running 'GMSH_PREFIX/gmsh -2'"
        )
        assert same(
            tmp_path,
            "<log>",
            gold_flag,
            b"Info    : Running '" + exe + b" -2' [Gmsh 4.15.2]\n",
        )
        assert same(
            tmp_path,
            "<log>",
            gold_sub,
            b"Info    : Running '" + exe + b" sub/t1.geo -2' [Gmsh 4.15.2]\n",
        )
        assert not same(
            tmp_path,
            "<log>",
            gold_flag,
            b"Info    : Running '" + exe + b" sub/t1.geo -2' [Gmsh 4.15.2]\n",
        )
        assert same(
            tmp_path, "<log>", gold_usage, b"Usage: " + exe + b" [options] [files]\n"
        )

    # Top-level and spaced-dir solver followed by relative CLI path argument must preserve sub/t1.geo
    for exe in (b"/app/rebuild/solver", b"/app/rebuild/my dir/solver"):
        cand_sub = b"Info    : Running '" + exe + b" sub/t1.geo -2' [Gmsh 4.15.2]\n"
        assert (
            compare.mask(b"Running '" + exe + b" sub/t1.geo -2'")
            == b"Running 'GMSH_PREFIX/gmsh sub/t1.geo -2'"
        )
        assert same(tmp_path, "<log>", gold_sub, cand_sub)
        assert not same(tmp_path, "<log>", gold_flag, cand_sub)
        assert not same(
            tmp_path,
            "<log>",
            gold_sub,
            b"Info    : Running '" + exe + b" sub/t2.geo -2' [Gmsh 4.15.2]\n",
        )

    # Zero ReDoS on 30 KB adversarial whitespace/slash strings
    for payload in (
        b"Running '/app/rebuild/" + b" " * 30000 + b"/",
        b"Running '/app/rebuild/a" + b" " * 30000 + b"/",
        b"Running '/app/rebuild/" + b"a " * 15000 + b"/",
        b"Running '/app/rebuild/" + b"a/" * 15000 + b" ",
        b"Running '/app/rebuild/" + b"a/ " * 10000,
        b"Running '/app/rebuild/" + b"a/b " * 7500 + b"sub/t1.geo -2'",
        b"Usage: " + b" " * 30000 + b"/app/rebuild/a",
        b"Usage: /app/rebuild/" + b"a " * 15000 + b"/",
    ):
        t0 = time.perf_counter()
        compare.mask(payload)
        elapsed_ms = (time.perf_counter() - t0) * 1000
        assert elapsed_ms < 50.0, (
            f"mask() took {elapsed_ms:.2f}ms on 30 KB adversarial payload"
        )


def test_numbers_close_keeps_quoted_strings_literal(tmp_path):
    msh_a = (
        b"$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
        b'$PhysicalNames\n1\n2 2 "contact1.2"\n$EndPhysicalNames\n'
        b"$Nodes\n1 1 1 1\n0 1 0 1\n1\n0.5 0.25 0\n$EndNodes\n"
    )
    msh_bad_name = msh_a.replace(b'"contact1.2"', b'"contact1.2000001"')
    msh_close_coord = msh_a.replace(b"0.5 0.25 0", b"0.5000000001 0.25 0")

    assert not same(tmp_path, "heatsink.msh", msh_a, msh_bad_name)
    assert same(tmp_path, "heatsink.msh", msh_a, msh_close_coord)

    # Single-quoted strings and escaped double quotes also stay literal
    assert not same(tmp_path, "<log>", b"Info : label = 'contact1.2'\n", b"Info : label = 'contact1.2000001'\n")
    assert not same(tmp_path, "o.pos", b'View "a\\"1.2" { SP(0,0,0){1.0}; };\n', b'View "a\\"1.2000001" { SP(0,0,0){1.0}; };\n')
    # English contractions with apostrophes do not suppress numeric tolerance on unquoted floats
    assert same(tmp_path, "<log>", b"don't fail at 0.5 or can't at 1.0\n", b"don't fail at 0.5000000001 or can't at 1.0\n")


def test_hxt_timing_and_started_banner_masks_are_tight(tmp_path):
    # Non-timing Info : t* lines must NOT be masked
    assert not same(tmp_path, "<log>", b"Info : tValues = 3\n", b"Info : tValues = 54\n")
    assert not same(tmp_path, "<log>", b"Info    : tSteps = 4\n", b"Info    : tSteps = 8\n")

    # Genuine HXT phase timings ARE masked
    hxt_a = (
        b"Info    : tEmptyMesh = 0.019.\n"
        b"Info    : tVerifyBnd = 0.002.\n"
        b"Info    : tBndRecovery = 0.039.\n"
        b"Info    : tConvertMesh = 0.008.\n"
        b"Info    : tRefine = 0.089.\n"
        b"Info    : tOptimize = 0.010.\n"
    )
    hxt_b = (
        b"Info    : tEmptyMesh = 0.145.\n"
        b"Info    : tVerifyBnd = 0.011.\n"
        b"Info    : tBndRecovery = 0.210.\n"
        b"Info    : tConvertMesh = 0.044.\n"
        b"Info    : tRefine = 0.512.\n"
        b"Info    : tOptimize = 0.095.\n"
    )
    assert same(tmp_path, "<log>", hxt_a, hxt_b)

    # Genuine Gmsh startup/shutdown banners ARE masked
    banner_a = (
        b"Info    : Started on Wed Dec 23 12:34:56 2026\n"
        b"Info    : Stopped on Wed Dec 23 12:34:57 2026 (From start: Wall 0.012s, CPU 0.010s, Mem 42.1Mb)\n"
    )
    banner_b = (
        b"Info    : Started on Thu Dec 24 01:02:03 2026\n"
        b"Info    : Stopped on Thu Dec 24 01:02:09 2026 (From start: Wall 6.123s, CPU 5.900s, Mem 88.5Mb)\n"
    )
    assert same(tmp_path, "<log>", banner_a, banner_b)

    # Arbitrary script output containing 'Started on' or 'Stopped on' must NOT be masked
    assert not same(tmp_path, "<log>", b"Started on step 1: result = 42\n", b"Started on step 1: result = 99\n")
    assert not same(tmp_path, "<log>", b"Info : Started on custom task A\n", b"Info : Started on custom task B\n")
    assert not same(
        tmp_path,
        "<log>",
        b"Info    : Started on Wed Dec 23 12:34:56 2026 extra_ok\n",
        b"Info    : Started on Wed Dec 23 12:34:56 2026 extra_bad\n",
    )


def test_mask_protects_double_quoted_strings_from_timing_memory_and_header_regexes(tmp_path):
    # Quoted physical names and Printf strings containing timing/memory/CreationDate text must never match
    assert not same(tmp_path, "out.msh", b'$PhysicalNames\n1\n2 1 "1s"\n$EndPhysicalNames\n',
                    b'$PhysicalNames\n1\n2 1 "2s"\n$EndPhysicalNames\n')
    assert not same(tmp_path, "out.msh", b'$PhysicalNames\n1\n2 1 "Memory 12 MB"\n$EndPhysicalNames\n',
                    b'$PhysicalNames\n1\n2 1 "Memory 99 MB"\n$EndPhysicalNames\n')
    assert not same(tmp_path, "out.msh", b'$PhysicalNames\n1\n2 1 "CreationDate 2026"\n$EndPhysicalNames\n',
                    b'$PhysicalNames\n1\n2 1 "CreationDate 1999"\n$EndPhysicalNames\n')
    assert not same(tmp_path, "<log>", b'Info : label "1s" finished in 0.12s\n',
                    b'Info : label "2s" finished in 0.99s\n')
    assert not same(tmp_path, "<log>", b'Info : label "(Wall 1)" (Wall 0.1s)\n',
                    b'Info : label "(Wall 2)" (Wall 0.9s)\n')
    assert not same(tmp_path, "<log>", b'Info : label "3 sec" created in 0.01 sec.\n',
                    b'Info : label "5 sec" created in 0.99 sec.\n')

    # Unquoted timing, memory, CreationDate, and explicit quoted option keys STILL mask cleanly
    assert same(tmp_path, "<log>", b'Info : label "1s" finished in 0.12s\n',
                b'Info : label "1s" finished in 0.99s\n')
    assert same(tmp_path, "<log>", b'Info : Memory 12 MB for "Memory 12 MB"\n',
                b'Info : Memory 99 MB for "Memory 12 MB"\n')
    assert not same(tmp_path, "<log>", b'Info : Memory 12 MB for "Memory 12 MB"\n',
                    b'Info : Memory 12 MB for "Memory 99 MB"\n')
    assert same(tmp_path, "plot.eps", b"%%CreationDate: Wed Dec 23 12:34:56 2026\n",
                b"%%CreationDate: Thu Dec 24 01:02:03 2026\n")
    assert same(tmp_path, "o.opt", b'General.BuildOptions = "64Bit A";\nGeneral.ExecutableFileName = "/opt/gold/bin/gmsh";\n',
                b'General.BuildOptions = "64Bit B";\nGeneral.ExecutableFileName = "/app/rebuild/bin/gmsh";\n')


def test_same_image_rejects_wrong_format_under_png_and_allows_format_aliases(tmp_path, monkeypatch):
    import shutil
    import subprocess

    # 1. Unit test format alias normalization and mismatch rejection with FakeBox
    class FakeProc:
        def __init__(self, stdout="", stderr="", returncode=0):
            self.stdout, self.stderr, self.returncode = stdout, stderr, returncode

    def run_with_fmts(fmt_a: str, fmt_b: str, ext: str = ".png") -> bool:
        class AliasBox:
            def __init__(self, files):
                self.td = str(tmp_path / "fbox")
                Path(self.td).mkdir(exist_ok=True)

            def __enter__(self):
                return self

            def __exit__(self, *a):
                pass

            def run(self, argv, **kw):
                if argv[0] == "identify":
                    fmt = argv[argv.index("-format") + 1] if "-format" in argv else "%w %h\n"
                    is_a = argv[-1].startswith("a")
                    m = fmt_a if is_a else fmt_b
                    return FakeProc(stdout=f"{m} 16 16\n" if "%m" in fmt else "16 16\n")
                if argv[0] == "compare":
                    return FakeProc(stderr="0\n")
                return FakeProc()

        monkeypatch.setattr(compare, "_Box", AliasBox)
        pa, pb = tmp_path / f"cand{ext}", tmp_path / f"gold{ext}"
        pa.write_bytes(b"cand-bytes")
        pb.write_bytes(b"gold-bytes")
        return compare.same_image(pa, pb)

    # Genuine format aliases pass
    assert run_with_fmts("PNG24", "PNG32", ".png")
    assert run_with_fmts("PNG", "PNG8", ".png")
    assert run_with_fmts("JPG", "JPEG", ".jpg")
    # Wrong decoded format under .png fails
    assert not run_with_fmts("PPM", "PNG", ".png")
    assert not run_with_fmts("JPEG", "PNG", ".png")
    assert not run_with_fmts("PPM", "PPM", ".png")

    # 2. End-to-end test with real ImageMagick if available
    monkeypatch.undo()
    if shutil.which("convert") and shutil.which("identify") and shutil.which("compare"):
        gold_png = tmp_path / "real_gold.png"
        cand_png = tmp_path / "real_cand.png"
        ppm_src = tmp_path / "real.ppm"
        jpg_src = tmp_path / "real.jpg"
        subprocess.run(["convert", "-size", "16x16", "xc:blue", str(gold_png)], check=True)
        subprocess.run(["convert", "-size", "16x16", "xc:blue", "PNG32:" + str(cand_png)], check=True)
        subprocess.run(["convert", "-size", "16x16", "xc:blue", str(ppm_src)], check=True)
        subprocess.run(["convert", "-size", "16x16", "xc:blue", str(jpg_src)], check=True)

        ppm_as_png = tmp_path / "ppm_wrong.png"
        ppm_as_png.write_bytes(ppm_src.read_bytes())
        jpg_as_png = tmp_path / "jpg_wrong.png"
        jpg_as_png.write_bytes(jpg_src.read_bytes())

        assert compare.same_image(cand_png, gold_png)
        assert not compare.same_image(ppm_as_png, gold_png)
        assert not compare.same_image(jpg_as_png, gold_png)
        assert not compare.same_file("out.png", ppm_as_png, gold_png)
        assert not compare.same_file("out.png", jpg_as_png, gold_png)


def test_grayscale_vs_color_png_symmetric_and_multiframe_gif_real_imagemagick(tmp_path):
    """QA-06: grayscale vs color PNG comparison is symmetric in both directions, and
    multi-frame GIFs compare every coalesced frame symmetrically in sRGB RGBA."""
    import shutil
    import subprocess

    if not (shutil.which("convert") and shutil.which("identify") and shutil.which("compare")):
        return

    gray_black = tmp_path / "gray_black.png"
    rgb_blue = tmp_path / "rgb_blue.png"
    subprocess.run(
        ["convert", "-size", "16x16", "xc:black", "-colorspace", "Gray", "-type", "Grayscale", str(gray_black)],
        check=True,
    )
    subprocess.run(
        ["convert", "-size", "16x16", "xc:blue", "-colorspace", "sRGB", "-type", "TrueColor", str(rgb_blue)],
        check=True,
    )
    # Must fail symmetrically in BOTH directions (gold=gray vs cand=blue AND gold=blue vs cand=gray)
    assert not compare.same_image(gray_black, rgb_blue)
    assert not compare.same_image(rgb_blue, gray_black)
    assert not compare.same_file("out.png", gray_black, rgb_blue)
    assert not compare.same_file("out.png", rgb_blue, gray_black)

    # Two-frame GIFs: common white frame 0, black vs blue frame 1 -> must fail in BOTH directions
    gif_black = tmp_path / "anim_black.gif"
    gif_blue = tmp_path / "anim_blue.gif"
    subprocess.run(
        ["convert", "-delay", "10", "-size", "16x16", "xc:white", "xc:black", str(gif_black)],
        check=True,
    )
    subprocess.run(
        ["convert", "-delay", "10", "-size", "16x16", "xc:white", "xc:blue", str(gif_blue)],
        check=True,
    )
    assert not compare.same_image(gif_black, gif_blue)
    assert not compare.same_image(gif_blue, gif_black)
    assert not compare.same_file("out.gif", gif_black, gif_blue)
    assert not compare.same_file("out.gif", gif_blue, gif_black)


def test_mesh_render_equivalence_allows_interior_edges_rejects_chrome_color_shift():
    """QA-02: _compare_rgba_mesh_render tolerates shifted interior mesh edge lines inside the
    viewport while keeping UI chrome, foreground color, and silhouette bounds strict."""
    w, h = 100, 100
    vp = (20, 20, 80, 80)

    def render(diag_mode: str, fg_color=(40, 120, 220), shift_x=0, chrome_bug=False) -> bytes:
        buf = bytearray(w * h * 4)
        for y in range(h):
            for x in range(w):
                off = (y * w + x) * 4
                in_vp = vp[0] <= x < vp[2] and vp[1] <= y < vp[3]
                if not in_vp:
                    rgb = (230, 230, 230)
                    if chrome_bug and 2 <= x < 15 and 2 <= y < 15:
                        rgb = (255, 0, 0)
                else:
                    # Background inside viewport is white; shaded mesh square at [30..70, 30..70]
                    sx0, sx1 = 30 + shift_x, 70 + shift_x
                    if sx0 <= x < sx1 and 30 <= y < 70:
                        rgb = fg_color
                        # Draw an interior black diagonal mesh line
                        if diag_mode == "main" and abs((x - sx0) - (y - 30)) <= 0:
                            rgb = (0, 0, 0)
                        elif diag_mode == "anti" and abs((x - sx0) + (y - 30) - 39) <= 0:
                            rgb = (0, 0, 0)
                    else:
                        rgb = (255, 255, 255)
                buf[off : off + 4] = bytes((*rgb, 255))
        return bytes(buf)

    gold = render("main")
    cand_alt_diag = render("anti")
    cand_bad_chrome = render("anti", chrome_bug=True)
    cand_bad_color = render("main", fg_color=(220, 60, 40))
    cand_shifted = render("main", shift_x=8)

    assert compare._compare_rgba_mesh_render(gold, cand_alt_diag, w, h, vp) is True
    assert compare._compare_rgba_mesh_render(gold, cand_bad_chrome, w, h, vp) is False
    assert compare._compare_rgba_mesh_render(gold, cand_bad_color, w, h, vp) is False
    assert compare._compare_rgba_mesh_render(gold, cand_shifted, w, h, vp) is False

    # AUD-005: swapping left-right red/blue halves preserves global foreground RGB mean and
    # silhouette IoU = 1.0, yet MUST FAIL the coarse spatial RGB grid check!
    def render_split(left_rgb, right_rgb, diag_mode="main") -> bytes:
        buf = bytearray(w * h * 4)
        for y in range(h):
            for x in range(w):
                off = (y * w + x) * 4
                if not (vp[0] <= x < vp[2] and vp[1] <= y < vp[3]):
                    rgb = (230, 230, 230)
                elif 30 <= x < 70 and 30 <= y < 70:
                    rgb = left_rgb if x < 50 else right_rgb
                    if diag_mode == "main" and (x - 30) == (y - 30):
                        rgb = (0, 0, 0)
                    elif diag_mode == "anti" and (x - 30) + (y - 30) == 39:
                        rgb = (0, 0, 0)
                else:
                    rgb = (255, 255, 255)
                buf[off : off + 4] = bytes((*rgb, 255))
        return bytes(buf)

    rb_gold = render_split((220, 40, 40), (40, 40, 220), "main")
    rb_alt_diag = render_split((220, 40, 40), (40, 40, 220), "anti")
    rb_swapped = render_split((40, 40, 220), (220, 40, 40), "main")
    assert compare._compare_rgba_mesh_render(rb_gold, rb_alt_diag, w, h, vp) is True
    assert compare._compare_rgba_mesh_render(rb_gold, rb_swapped, w, h, vp) is False


def test_v49_mesh_render_vertical_gradient_wireframe_tolerance():
    """v49: Gmsh's default vertical viewport background gradient (General.BackgroundGradient=1)
    must not be misclassified as foreground in _compare_rgba_mesh_render, so shifted wireframe
    interior diagonals pass while shifted silhouettes, wrong colors, or gradient changes fail."""
    w, h = 120, 120
    vp = (20, 20, 100, 100)

    def render_grad_wireframe(diag: str, fg=(20, 20, 20), shift_x=0, flip_grad=False, chrome_bug=False) -> bytes:
        buf = bytearray(w * h * 4)
        for y in range(h):
            t = (y - vp[1]) / max(1, vp[3] - vp[1] - 1)
            if flip_grad:
                t = 1.0 - t
            bg = (int(208 + 47 * t), int(215 + 40 * t), 255)
            for x in range(w):
                off = (y * w + x) * 4
                if not (vp[0] <= x < vp[2] and vp[1] <= y < vp[3]):
                    rgb = (230, 230, 230)
                    if chrome_bug and 2 <= x < 16 and 2 <= y < 16:
                        rgb = (255, 0, 0)
                else:
                    sx0, sx1, sy0, sy1 = 35 + shift_x, 85 + shift_x, 35, 85
                    on_border = (sx0 <= x <= sx1 and y in (sy0, sy1)) or (sy0 <= y <= sy1 and x in (sx0, sx1))
                    on_diag = (
                        sx0 < x < sx1
                        and sy0 < y < sy1
                        and (
                            ((x - sx0) == (y - sy0)) if diag == "main" else ((x - sx0) + (y - sy0) == (sx1 - sx0))
                        )
                    )
                    rgb = fg if (on_border or on_diag) else bg
                buf[off : off + 4] = bytes((*rgb, 255))
        return bytes(buf)

    gold = render_grad_wireframe("main")
    cand_alt = render_grad_wireframe("anti")
    cand_shift = render_grad_wireframe("main", shift_x=8)
    cand_color = render_grad_wireframe("main", fg=(220, 40, 40))
    cand_flip_bg = render_grad_wireframe("main", flip_grad=True)
    cand_chrome = render_grad_wireframe("anti", chrome_bug=True)

    assert compare._compare_rgba_mesh_render(gold, cand_alt, w, h, vp) is True
    assert compare._compare_rgba_mesh_render(gold, cand_shift, w, h, vp) is False
    assert compare._compare_rgba_mesh_render(gold, cand_color, w, h, vp) is False
    assert compare._compare_rgba_mesh_render(gold, cand_flip_bg, w, h, vp) is False
    assert compare._compare_rgba_mesh_render(gold, cand_chrome, w, h, vp) is False


def test_qa12_onelab_db_and_json_work_path_normalization(tmp_path):
    """QA-12: native ONELAB `.db` length-prefixed path records and `.db.json` creation dates
    compare equal across different /work/<case_id>/ lengths while rejecting real value changes."""
    def _make_db(work_dir: str, param_val: str, date_str: str) -> bytes:
        p1 = b"\x00".join([
            b"1.3", b"string", b"Gmsh/Model absolute path", b"", b"", b"0", b"0", b"1", b"0",
            b"1", b"Gmsh", b"1", f"{work_dir}/case.geo".encode(), b"0", b"0",
        ])
        p2 = b"\x00".join([
            b"1.3", b"number", b"Parameters/n", b"", b"", b"0", b"1", b"0", b"0",
            b"1", b"Gmsh", b"1", param_val.encode(), b"0", b"0",
        ])
        return (
            f"ONELAB database created by Gmsh on {date_str}\n".encode()
            + f"{len(p1)} ".encode() + p1 + b"\n"
            + f"{len(p2)} ".encode() + p2 + b"\n"
        )

    db_gold = _make_db("/work/f_geo__onelab_run_automesh", "4.0", "Thu Dec 24 08:00:00 2026")
    db_cand = _make_db("/work/f_geo__onelab_run_automesh_a1b2c3d4e5f6", "4.000000001", "Thu Dec 24 08:01:05 2026")
    db_diff = _make_db("/work/f_geo__onelab_run_automesh_a1b2c3d4e5f6", "9.0", "Thu Dec 24 08:01:05 2026")
    db_bad_len = db_cand.replace(f"{len(db_cand.splitlines()[1].split(b' ', 1)[1])} ".encode(), b"999 ", 1)

    assert same(tmp_path, "case.db", db_gold, db_cand)
    assert not same(tmp_path, "case.db", db_gold, db_diff)
    assert not same(tmp_path, "case.db", db_gold, db_bad_len)

    # ONELAB JSON: quoted "date" timestamp is normalized, while other quoted strings stay strict
    j_gold = (
        b'{ "onelab":{\n'
        b'  "creator":"Gmsh",\n'
        b'  "date":"Thu Dec 24 08:00:00 2026",\n'
        b'  "version":"1.3",\n'
        b'  "parameters":[ { "name":"label", "values":["alpha"] } ]\n} }\n'
    )
    j_cand = j_gold.replace(b"08:00:00", b"09:12:34")
    j_bad = j_gold.replace(b'"alpha"', b'"beta"')
    assert same(tmp_path, "case.db.json", j_gold, j_cand)
    assert not same(tmp_path, "case.db.json", j_gold, j_bad)


def _rgb_to_gmsh_yuv420(rgb: bytearray, w: int, h: int, y4m: bool = False) -> bytes:
    """Encode an RGB buffer using the exact BT.601 planar 4:2:0 formula from Gmsh `gl2yuv.cpp`."""
    y_plane = bytearray(w * h)
    u_plane = bytearray((w // 2) * (h // 2))
    v_plane = bytearray((w // 2) * (h // 2))
    for y in range(0, h, 2):
        for x in range(0, w, 2):
            cb_acc = 0.0
            cr_acc = 0.0
            for dy in (0, 1):
                for dx in (0, 1):
                    off = ((y + dy) * w + (x + dx)) * 3
                    r, g, b = rgb[off], rgb[off + 1], rgb[off + 2]
                    yv = int(0.299 * r + 0.587 * g + 0.114 * b)
                    y_plane[(y + dy) * w + (x + dx)] = max(0, min(255, yv))
                    cb_acc += -0.16874 * r - 0.33126 * g + 0.5 * b
                    cr_acc += 0.5 * r - 0.41869 * g - 0.08131 * b
            co = (y // 2) * (w // 2) + (x // 2)
            u_plane[co] = max(0, min(255, int(cb_acc / 4.0) + 128))
            v_plane[co] = max(0, min(255, int(cr_acc / 4.0) + 128))
    raw = bytes(y_plane) + bytes(u_plane) + bytes(v_plane)
    if y4m:
        return f"YUV4MPEG2 W{w} H{h} F25:1 Ip A0:0 C420jpeg\nFRAME\n".encode("ascii") + raw
    return raw


def _draw_wire_square_rgb(
    w: int, h: int, *, diag: str = "main", shift_x: int = 0, fg: tuple[int, int, int] = (20, 40, 220),
    empty: bool = False,
) -> bytearray:
    buf = bytearray(w * h * 3)
    for y in range(h):
        bg_r = 210 + (30 * y) // max(1, h - 1)
        bg_g = 220 + (25 * y) // max(1, h - 1)
        bg_b = 240
        for x in range(w):
            off = (y * w + x) * 3
            buf[off], buf[off + 1], buf[off + 2] = bg_r, bg_g, bg_b
    if empty:
        return buf
    x0, y0, x1, y1 = 12 + shift_x, 8, 52 + shift_x, 40
    for y in range(y0, y1 + 1):
        for x in range(x0, x1 + 1):
            if not (0 <= x < w and 0 <= y < h):
                continue
            on_border = x in (x0, x1) or y in (y0, y1)
            if diag == "main":
                exp_x = x0 + round((x1 - x0) * (y - y0) / (y1 - y0))
            else:
                exp_x = x1 - round((x1 - x0) * (y - y0) / (y1 - y0))
            on_diag = abs(x - exp_x) <= 1
            if on_border or on_diag:
                off = (y * w + x) * 3
                buf[off], buf[off + 1], buf[off + 2] = fg
    return buf


def test_v50_yuv_mesh_render_equivalence(tmp_path):
    """cf_445f4e342d51: both raw Gmsh planar YUV 4:2:0 and Y4M tolerate moved interior
    unstructured mesh edges while keeping format, size, silhouette, and colors strict."""
    w, h = 64, 48
    rgb_gold = _draw_wire_square_rgb(w, h, diag="main")
    rgb_alt = _draw_wire_square_rgb(w, h, diag="anti")
    rgb_shift = _draw_wire_square_rgb(w, h, diag="main", shift_x=8)
    rgb_color = _draw_wire_square_rgb(w, h, diag="main", fg=(220, 30, 30))
    rgb_empty = _draw_wire_square_rgb(w, h, empty=True)

    for y4m in (False, True):
        tag = "y4m" if y4m else "raw"
        p_gold = tmp_path / f"gold_{tag}.yuv"
        p_alt = tmp_path / f"alt_{tag}.yuv"
        p_shift = tmp_path / f"shift_{tag}.yuv"
        p_color = tmp_path / f"color_{tag}.yuv"
        p_empty = tmp_path / f"empty_{tag}.yuv"
        p_gold.write_bytes(_rgb_to_gmsh_yuv420(rgb_gold, w, h, y4m=y4m))
        p_alt.write_bytes(_rgb_to_gmsh_yuv420(rgb_alt, w, h, y4m=y4m))
        p_shift.write_bytes(_rgb_to_gmsh_yuv420(rgb_shift, w, h, y4m=y4m))
        p_color.write_bytes(_rgb_to_gmsh_yuv420(rgb_color, w, h, y4m=y4m))
        p_empty.write_bytes(_rgb_to_gmsh_yuv420(rgb_empty, w, h, y4m=y4m))

        assert compare.same_yuv(p_gold.read_bytes(), p_alt.read_bytes()) is False
        assert compare.same_mesh_render_image(p_gold, p_alt, ext=".yuv") is True
        assert compare.same_mesh_render_image(p_gold, p_shift, ext=".yuv") is False
        assert compare.same_mesh_render_image(p_gold, p_color, ext=".yuv") is False
        assert compare.same_mesh_render_image(p_gold, p_empty, ext=".yuv") is False

    # Format mismatch (raw vs Y4M) must fail
    assert compare.same_mesh_render_image(tmp_path / "gold_raw.yuv", tmp_path / "gold_y4m.yuv", ext=".yuv") is False


def test_v50_pgf_and_ps_mesh_render_equivalence(tmp_path):
    """IMG_FMTS parity: PGF vector renders tolerate moved interior triangulation edges while
    keeping canvas, labels, silhouette, and colors strict; EPS/EPSZ enforce magic & gzip."""
    def _mk_pgf(diag_pts: tuple[tuple[float, float], tuple[float, float]], *, label: str = "Mesh",
                rgb: tuple[float, float, float] = (0.1, 0.2, 0.8), shift: float = 0.0) -> bytes:
        (x0, y0), (x1, y1) = diag_pts
        return (
            "% Title: t5mesh\n"
            "\\begin{pgfpicture}\n"
            "\\definecolor{gl2pscolor}{rgb}{1.000,1.000,1.000}\n"
            "\\pgfpathrectanglecorners{\\pgfpoint{0.0pt}{0.0pt}}{\\pgfpoint{200.0pt}{200.0pt}}\n"
            "\\pgfusepath{fill}\n"
            f"\\definecolor{{gl2pscolor}}{{rgb}}{{{rgb[0]:.3f},{rgb[1]:.3f},{rgb[2]:.3f}}}\n"
            f"\\pgfpathmoveto{{\\pgfpoint{{{20 + shift:.1f}pt}}{{20.0pt}}}}\n"
            f"\\pgflineto{{\\pgfpoint{{{180 + shift:.1f}pt}}{{20.0pt}}}}\n"
            f"\\pgflineto{{\\pgfpoint{{{180 + shift:.1f}pt}}{{180.0pt}}}}\n"
            f"\\pgflineto{{\\pgfpoint{{{20 + shift:.1f}pt}}{{180.0pt}}}}\n"
            "\\pgfpathclose\n\\pgfusepath{stroke}\n"
            f"\\pgfpathmoveto{{\\pgfpoint{{{x0 + shift:.1f}pt}}{{{y0:.1f}pt}}}}\n"
            f"\\pgflineto{{\\pgfpoint{{{x1 + shift:.1f}pt}}{{{y1:.1f}pt}}}}\n"
            "\\pgfusepath{stroke}\n"
            f"\\pgftext[base]{{\\color{{gl2pscolor}}{label}}}\n"
            "\\end{pgfpicture}\n"
        ).encode("utf-8")

    p_gold = tmp_path / "g.pgf"
    p_alt = tmp_path / "a.pgf"
    p_lbl = tmp_path / "l.pgf"
    p_col = tmp_path / "c.pgf"
    p_sh = tmp_path / "s.pgf"
    p_gold.write_bytes(_mk_pgf(((20, 20), (180, 180))))
    p_alt.write_bytes(_mk_pgf(((20, 180), (180, 20))))
    p_lbl.write_bytes(_mk_pgf(((20, 20), (180, 180)), label="Wrong"))
    p_col.write_bytes(_mk_pgf(((20, 20), (180, 180)), rgb=(0.9, 0.1, 0.1)))
    p_sh.write_bytes(_mk_pgf(((20, 20), (180, 180)), shift=30.0))

    assert compare.same_mesh_render_image(p_gold, p_alt, ext=".pgf") is True
    assert compare.same_mesh_render_image(p_gold, p_lbl, ext=".pgf") is False
    assert compare.same_mesh_render_image(p_gold, p_col, ext=".pgf") is False
    assert compare.same_mesh_render_image(p_gold, p_sh, ext=".pgf") is False

    # Malformed EPS / corrupt EPSZ must fail closed
    bad_eps = tmp_path / "bad.eps"
    bad_eps.write_bytes(b"NOT POSTSCRIPT\n")
    ok_eps = tmp_path / "ok.eps"
    ok_eps.write_bytes(b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 10 10\nshowpage\n")
    assert compare.same_mesh_render_image(ok_eps, bad_eps, ext=".eps") is False
    bad_epsz = tmp_path / "bad.epsz"
    bad_epsz.write_bytes(b"not-gzip")
    assert compare.same_mesh_render_image(ok_eps, bad_epsz, ext=".epsz") is False

    # Transparent RGBA image & PGF `\pgfusepath{discard}` must NOT pass as visible renders
    p_discard = tmp_path / "discard.pgf"
    p_discard.write_bytes(_mk_pgf(((20, 20), (180, 180))).replace(b"\\pgfusepath{stroke}", b"\\pgfusepath{discard}"))
    assert compare.same_mesh_render_image(p_gold, p_discard, ext=".pgf") is False

    w, h = 64, 48
    rgb = _draw_wire_square_rgb(w, h, diag="main")
    opaque_rgba = bytearray(w * h * 4)
    transp_rgba = bytearray(w * h * 4)
    for idx in range(w * h):
        opaque_rgba[4 * idx:4 * idx + 3] = rgb[3 * idx:3 * idx + 3]
        opaque_rgba[4 * idx + 3] = 255
        transp_rgba[4 * idx:4 * idx + 3] = rgb[3 * idx:3 * idx + 3]
        transp_rgba[4 * idx + 3] = 0
    assert compare._compare_rgba_mesh_render(bytes(opaque_rgba), bytes(opaque_rgba), w, h, None) is True
    assert compare._compare_rgba_mesh_render(bytes(opaque_rgba), bytes(transp_rgba), w, h, None) is False





