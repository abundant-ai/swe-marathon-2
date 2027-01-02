"""Boundary and regression tests for the blender-rebuild verifier."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

TASK_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TASK_ROOT / "tests"))

from verifier import compare, runner, source
from verifier.contracts import CheckResult, EvaluationError, VerificationContext


@pytest.mark.parametrize(
    ("det", "cua", "exp_raw", "exp_reward"),
    [
        (0.0, 0.0, 0.0, 0.0),
        (1.0, 0.0, 0.8, 0.0),
        (0.9, 0.9, 0.9, 0.0),
        (0.91, 0.91, 0.91, 0.1),
        (0.95, 0.95, 0.95, 0.5),
        (0.99, 0.99, 0.99, 0.9),
        (1.0, 1.0, 1.0, 1.0),
        (0.95, 1.0, 0.96, 0.6),
    ],
)
def test_reward_ramp_boundaries(det: float, cua: float, exp_raw: float, exp_reward: float) -> None:
    raw, rew = runner.compute_reward(det, cua)
    assert raw == pytest.approx(exp_raw, abs=1e-9)
    assert rew == pytest.approx(exp_reward, abs=1e-9)


def test_failed_build_skips_downstream_and_scores_zero(tmp_path: Path) -> None:
    ctx = VerificationContext(
        app=tmp_path / "app",
        data=tmp_path / "data",
        gold=tmp_path / "gold",
        here=tmp_path / "tests",
        output=tmp_path / "out",
        run=tmp_path / "run",
        uid=10001,
        workers=4,
        build_timeout=60,
        grade_timeout=60,
        cua_timeout=60,
    )
    with patch.object(
        runner,
        "CHECKS",
        (
            ("build", lambda _c: CheckResult("build", "failed", "compile.sh missing"), ()),
            ("cases", lambda _c: (_ for _ in ()).throw(AssertionError("should be skipped")), ("build",)),
            ("gui_rubric", lambda _c: (_ for _ in ()).throw(AssertionError("should be skipped")), ("build",)),
        ),
    ):
        res = runner.verify(ctx)
    assert not res.passed
    assert res.metrics["reward"] == 0.0
    assert res.metrics["raw_score"] == 0.0
    assert [c.status for c in res.checks] == ["failed", "skipped", "skipped"]


def test_grader_error_propagates(tmp_path: Path) -> None:
    ctx = VerificationContext(
        app=tmp_path / "app",
        data=tmp_path / "data",
        gold=tmp_path / "gold",
        here=tmp_path / "tests",
        output=tmp_path / "out",
        run=tmp_path / "run",
        uid=10001,
        workers=4,
        build_timeout=60,
        grade_timeout=60,
        cua_timeout=60,
    )
    def boom(_c):
        raise EvaluationError("grade.py crashed")

    with (
        patch.object(
            runner,
            "CHECKS",
            (
                ("build", lambda _c: CheckResult("build", "passed", "ok"), ()),
                ("cases", boom, ("build",)),
                ("gui_rubric", lambda _c: CheckResult("gui_rubric", "passed", "ok", {"cua": 1.0}), ("build",)),
            ),
        ),
        pytest.raises(EvaluationError, match="grade.py crashed"),
    ):
        runner.verify(ctx)


def test_source_fingerprints_and_reference_key(tmp_path: Path) -> None:
    # Build a synthetic >256-token C++ file and Python file
    cpp_orig = ("int f(int x) { /* comment */ return x + 1; }\n" * 40).encode()
    cpp_reformatted = ("int   f(int x)\n{\n// different comment\nreturn x+1;\n}\n" * 40).encode()
    py_orig = ("def g(a, b):\n    # comment\n    return a + b\n" * 40).encode()
    py_reformatted = ("def g(a,b):\n  # other\n  return a+b\n" * 40).encode()

    fp_cpp = source.fingerprint(cpp_orig, ".cc")
    fp_py = source.fingerprint(py_orig, ".py")
    assert fp_cpp is not None and fp_cpp == source.fingerprint(cpp_reformatted, ".cc")
    assert fp_py is not None and fp_py == source.fingerprint(py_reformatted, ".py")

    fp_file = tmp_path / "upstream.sha256"
    fp_file.write_text(f"{fp_cpp}\n{fp_py}\n")
    ref_file = tmp_path / "reference.sha256"
    key_bytes = b"secret-oracle-key-12345"
    ref_file.write_text(hashlib.sha256(key_bytes).hexdigest() + "\n")

    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "copied.cc").write_bytes(cpp_reformatted)
    (sub / "prebuilt.so").write_bytes(b"\x7fELF" + b"\x00" * 32)
    (sub / "cached.pyc").write_bytes(b"pyc-bytes")

    with patch.object(source, "_FINGERPRINTS", fp_file), patch.object(source, "_REFERENCE", ref_file):
        rej, deleted = source.prepare_source(sub)
        assert deleted == 2  # prebuilt.so and cached.pyc removed
        assert rej is not None and "copied.cc" in rej

        # Same tree with valid reference key passes
        (sub / ".reference-key").write_bytes(key_bytes)
        rej2, _ = source.prepare_source(sub)
        assert rej2 is None

        # Wrong key is rejected
        (sub / ".reference-key").write_bytes(b"wrong-key")
        rej3, _ = source.prepare_source(sub)
        assert rej3 is not None


def test_forbidden_library_regex() -> None:
    for lib in ("libembree4.so.4", "libosdCPU.so.3.6.0", "libopenvdb.so.10.0", "libBulletDynamics.so.3.24", "libassimp.so.5"):
        assert source._FORBIDDEN_LIBS.search(lib), f"expected {lib} to match forbidden regex"
    for allowed in ("libpython3.13.so.1.0", "libOpenImageIO.so.2.5", "libOpenColorIO.so.2.1", "libavcodec.so.61", "libfftw3.so.3", "libgmp.so.10", "libtbb.so.12"):
        assert not source._FORBIDDEN_LIBS.search(allowed), f"allowed lib {allowed} should not match"


def test_compare_mask_json_text_and_fbx(tmp_path: Path) -> None:
    log_a = (
        "Blender 4.3.2\n"
        "\tbuild date: 2026-12-19\n"
        "\tbuild time: 13:20:45\n"
        "Fra:1 Mem:12.4M | Time:00:01.23 | /data/testdata/a.blend\n"
        "OBJ export took 4.27 ms\nOK 42\n"
    )
    log_b = (
        "Blender 4.3.2 (hash unknown built 2026-12-19 18:17:00)\n"
        "\tbuild date: 2026-12-19\n"
        "\tbuild time: 13:55:12\n"
        "Fra:1 Mem:99.1M | Time:00:09.87 | /work/case1/_testdata/a.blend\n"
        "OBJ export took 12.1 ms\nOK 42\n"
    )
    assert compare.mask_log(log_a) == compare.mask_log(log_b)

    ja, jb = tmp_path / "a.json", tmp_path / "b.json"
    ja.write_text(json.dumps({"v": [1.0, 2.000001], "n": 8}))
    jb.write_text(json.dumps({"v": [1.0, 2.000002], "n": 8}))
    ok, _ = compare.same_file(ja, jb)
    assert ok

    jb.write_text(json.dumps({"v": [1.0, 2.5], "n": 8}))
    ok2, _ = compare.same_file(ja, jb)
    assert not ok2

    # AUD-10: huge 340-digit integer in candidate JSON returns clean mismatch (no OverflowError)
    jb.write_text(json.dumps({"v": [1.0, 10**340], "n": 8}))
    ok_big, _ = compare.same_file(ja, jb)
    assert not ok_big

    # AUD-01: invalid FBX with matching 18-byte prefix + size must NOT pass without real import
    fa, fb = tmp_path / "a.fbx", tmp_path / "b.fbx"
    fa.write_bytes(b"Kaydara FBX Binary  \x00" + b"A" * 1000)
    fb.write_bytes(b"Kaydara FBX Binary  \x00" + b"B" * 1000)
    ok_fbx, _ = compare.same_file(fa, fb)
    assert not ok_fbx


def test_compare_3d_build_string_normalization_and_geometry_sensitivity(tmp_path: Path) -> None:
    import struct

    # 1. OBJ comment header differs -> PASS; vertex differs -> FAIL
    oa, ob = tmp_path / "a.obj", tmp_path / "b.obj"
    oa.write_text("# Blender 4.3.2\nv 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n")
    ob.write_text("# CleanRoomBuild 1.0\nv 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n")
    assert compare.same_file(oa, ob)[0]
    ob.write_text("# CleanRoomBuild 1.0\nv 0 0 0\nv 2 0 0\nv 0 1 0\nf 1 2 3\n")
    assert not compare.same_file(oa, ob)[0]

    # 2. Binary STL: 80-byte header differs -> PASS; vertex differs -> FAIL
    tri_a = struct.pack("<12fH", 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0)
    tri_b = struct.pack("<12fH", 0, 0, 1, 0, 0, 0, 2, 0, 0, 0, 1, 0, 0)
    sa, sb = tmp_path / "a.stl", tmp_path / "b.stl"
    sa.write_bytes(b"Blender 4.3.2".ljust(80, b"\x00") + struct.pack("<I", 1) + tri_a)
    sb.write_bytes(b"IndependentBuild".ljust(80, b"\x00") + struct.pack("<I", 1) + tri_a)
    assert compare.same_file(sa, sb)[0]
    sb.write_bytes(b"IndependentBuild".ljust(80, b"\x00") + struct.pack("<I", 1) + tri_b)
    assert not compare.same_file(sa, sb)[0]

    # 3. ASCII PLY: comment line differs -> PASS; vertex differs -> FAIL
    pa, pb = tmp_path / "a.ply", tmp_path / "b.ply"
    pa.write_text("ply\nformat ascii 1.0\ncomment Created by Blender 4.3.2\nelement vertex 1\nproperty float x\nend_header\n1.0\n")
    pb.write_text("ply\nformat ascii 1.0\ncomment IndependentBuild\nelement vertex 1\nproperty float x\nend_header\n1.0\n")
    assert compare.same_file(pa, pb)[0]
    pb.write_text("ply\nformat ascii 1.0\ncomment IndependentBuild\nelement vertex 1\nproperty float x\nend_header\n9.0\n")
    assert not compare.same_file(pa, pb)[0]

    # 4. glTF & GLB: asset.generator differs -> PASS; scene data differs -> FAIL
    ga, gb = tmp_path / "a.gltf", tmp_path / "b.gltf"
    ga.write_text(json.dumps({"asset": {"version": "2.0", "generator": "Blender 4.3.2"}, "nodes": [{"name": "Cube"}]}))
    gb.write_text(json.dumps({"asset": {"version": "2.0", "generator": "CleanRoom"}, "nodes": [{"name": "Cube"}]}))
    assert compare.same_file(ga, gb)[0]
    gb.write_text(json.dumps({"asset": {"version": "2.0", "generator": "CleanRoom"}, "nodes": [{"name": "Sphere"}]}))
    assert not compare.same_file(ga, gb)[0]

    def _make_glb(doc: dict, buf: bytes) -> bytes:
        jb = json.dumps(doc).encode("utf-8")
        jb += b" " * ((4 - len(jb) % 4) % 4)
        bb = buf + b"\x00" * ((4 - len(buf) % 4) % 4)
        total = 12 + 8 + len(jb) + 8 + len(bb)
        return b"glTF" + struct.pack("<II", 2, total) + struct.pack("<I4s", len(jb), b"JSON") + jb + struct.pack("<I4s", len(bb), b"BIN\x00") + bb

    gla, glb = tmp_path / "a.glb", tmp_path / "b.glb"
    gla.write_bytes(_make_glb({"asset": {"version": "2.0", "generator": "Blender 4.3.2"}}, b"\x01\x02\x03\x04"))
    glb.write_bytes(_make_glb({"asset": {"version": "2.0", "generator": "CleanRoom 0.1"}}, b"\x01\x02\x03\x04"))
    assert compare.same_file(gla, glb)[0]
    glb.write_bytes(_make_glb({"asset": {"version": "2.0", "generator": "CleanRoom 0.1"}}, b"\x09\x09\x09\x09"))
    assert not compare.same_file(gla, glb)[0]


def test_scan_built_tree_skips_binary_assets_and_catches_renamed_copy(tmp_path: Path) -> None:
    cpp_orig = ("int f(int x) { return x + 1; }\n" * 40).encode()
    fp = source.fingerprint(cpp_orig, ".cc")
    assert fp is not None
    fp_file = tmp_path / "upstream.sha256"
    fp_file.write_text(fp + "\n")
    ref_file = tmp_path / "reference.sha256"
    ref_file.write_text("0" * 64 + "\n")

    sub = tmp_path / "sub"
    sub.mkdir()
    # Allowed binary assets from /app/resources/datafiles must be skipped quickly
    (sub / "matcap.exr").write_bytes(b"v/1\x01" + b"\x00\xff" * 2000)
    (sub / "font.ttf").write_bytes(b"\x00\x01\x00\x00" + b"\x11\x22" * 2000)
    (sub / "scene.blend").write_bytes(b"BLENDER-v403" + b"\x00" * 2000)
    (sub / "icon.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\xaa" * 2000)
    with patch.object(source, "_FINGERPRINTS", fp_file), patch.object(source, "_REFERENCE", ref_file):
        assert source.scan_built_tree(sub) is None
        # A renamed text file containing copied upstream source must still be caught
        (sub / "disguised.txt").write_bytes(cpp_orig)
        rej = source.scan_built_tree(sub)
        assert rej is not None and "disguised.txt" in rej


def test_check_binaries_auxiliary_static_and_stripped(tmp_path: Path) -> None:
    prog = tmp_path / "bin" / "blender"
    prog.parent.mkdir()
    prog.write_bytes(b"\x7fELF" + b"\x00" * 64)

    def fake_inspect(args: list[str], allow_fail: bool = False) -> str:
        tool = args[0]
        if tool == "readelf":
            return " 0x000000007ffffffd (AUXILIARY) Auxiliary library: [libembree4.so.4]\n"
        return ""

    with patch.object(source, "_inspect", side_effect=fake_inspect):
        rej = source.check_binaries(tmp_path, [prog])
        assert rej is not None and "libembree4" in rej

    def fake_stripped(args: list[str], allow_fail: bool = False) -> str:
        tool = args[0]
        if tool == "readelf":
            return " 0x0000000000000001 (NEEDED) Shared library: [libc.so.6]\n"
        if tool == "nm":
            return ""
        if tool == "strings":
            return "hello\nrtcNewDevice\nrtcIntersect1\nworld\n"
        return ""

    with patch.object(source, "_inspect", side_effect=fake_stripped):
        rej2 = source.check_binaries(tmp_path, [prog])
        assert rej2 is not None and "forbidden library symbols" in rej2

    # Single coincidental symbol in nm must NOT false-fail; >= 2 distinct symbols must reject
    def fake_single_sym(args: list[str], allow_fail: bool = False) -> str:
        if args[0] == "readelf":
            return " 0x0000000000000001 (NEEDED) Shared library: [libc.so.6]\n"
        if args[0] == "nm":
            return "0000000000001000 T rtcNewDevice\n"
        return ""

    def fake_two_syms(args: list[str], allow_fail: bool = False) -> str:
        if args[0] == "readelf":
            return " 0x0000000000000001 (NEEDED) Shared library: [libc.so.6]\n"
        if args[0] == "nm":
            return "0000000000001000 T rtcNewDevice\n0000000000002000 T rtcIntersect1\n"
        return ""

    with patch.object(source, "_inspect", side_effect=fake_single_sym):
        assert source.check_binaries(tmp_path, [prog]) is None
    with patch.object(source, "_inspect", side_effect=fake_two_syms):
        rej3 = source.check_binaries(tmp_path, [prog])
        assert rej3 is not None and "defines forbidden library symbols" in rej3


def test_prepare_source_rejects_archives_with_binaries_or_upstream_source(tmp_path: Path) -> None:
    import io
    import tarfile
    import zipfile

    cpp_orig = ("int f(int x) { return x + 1; }\n" * 40).encode()
    fp = source.fingerprint(cpp_orig, ".cc")
    assert fp is not None
    fp_file = tmp_path / "upstream.sha256"
    fp_file.write_text(fp + "\n")
    ref_file = tmp_path / "reference.sha256"
    ref_file.write_text("0" * 64 + "\n")

    with patch.object(source, "_FINGERPRINTS", fp_file), patch.object(source, "_REFERENCE", ref_file):
        # 1. ZIP containing hidden ELF binary
        sub1 = tmp_path / "sub_zip_elf"
        sub1.mkdir()
        with zipfile.ZipFile(sub1 / "bundle.zip", "w") as zf:
            zf.writestr("lib/fake.so", b"\x7fELF" + b"\x00" * 64)
        rej1, _ = source.prepare_source(sub1)
        assert rej1 is not None and "prebuilt native binary" in rej1

        # 2. tar.gz containing hidden copied upstream C++ source
        sub2 = tmp_path / "sub_tgz_src"
        sub2.mkdir()
        with tarfile.open(sub2 / "vendor.tar.gz", "w:gz") as tf:
            ti = tarfile.TarInfo("src/copied.cc")
            ti.size = len(cpp_orig)
            tf.addfile(ti, io.BytesIO(cpp_orig))
        rej2, _ = source.prepare_source(sub2)
        assert rej2 is not None and "upstream source" in rej2

        # 3. Clean ZIP with original small source file passes
        sub3 = tmp_path / "sub_zip_clean"
        sub3.mkdir()
        with zipfile.ZipFile(sub3 / "clean.zip", "w") as zf:
            zf.writestr("notes.txt", b"hello clean room\n")
        rej3, _ = source.prepare_source(sub3)
        assert rej3 is None

        # 4. AUD-06: Archive nested beyond MAX_ARCHIVE_DEPTH fails closed
        sub4 = tmp_path / "sub_zip_deep"
        sub4.mkdir()
        payload = b"\x7fELF" + b"\x00" * 64
        for i in range(source.MAX_ARCHIVE_DEPTH + 1):
            bio = io.BytesIO()
            with zipfile.ZipFile(bio, "w") as zf:
                zf.writestr("tool" if i == 0 else "nested.zip", payload)
            payload = bio.getvalue()
        (sub4 / "deep.zip").write_bytes(payload)
        rej4, _ = source.prepare_source(sub4)
        assert rej4 is not None and "maximum depth" in rej4


def test_strict_gold_and_blend_encoding_checks(tmp_path: Path) -> None:
    from verifier import grade

    assert len(grade.EXPECTED_FAMILIES) == 23

    # strict_gold raises GoldComparisonError on malformed gold JSON; non-strict returns False
    ja, jb = tmp_path / "ga.json", tmp_path / "gb.json"
    ja.write_text("{bad json")
    jb.write_text("{}")
    with pytest.raises(compare.GoldComparisonError):
        compare.same_file(ja, jb, strict_gold=True)
    ok, detail = compare.same_file(ja, jb, strict_gold=False)
    assert not ok and "json-error" in detail

    # .blend compression mismatch rejected even before cross-opening
    ba, bb = tmp_path / "a.blend", tmp_path / "b.blend"
    ba.write_bytes(b"\x28\xb5\x2f\xfd" + b"\x00" * 32)
    bb.write_bytes(b"BLENDER-v403" + b"\x00" * 32)
    ok_b, detail_b = compare.same_file(ba, bb)
    assert not ok_b and "blend_encoding_mismatch" in detail_b

    # EXR/HDR decode failure on side B raises GoldComparisonError in strict_gold mode
    ea, eb = tmp_path / "a.hdr", tmp_path / "b.hdr"
    ea.write_bytes(b"#?RADIANCE\nA")
    eb.write_bytes(b"#?RADIANCE\nB")
    fake_proc = type("P", (), {"returncode": 0, "stdout": json.dumps({"ok": False, "detail": "exr_b decode error", "tool_error": False, "decode_error_b": True}), "stderr": ""})()
    with patch.object(compare, "_run_as_helper", return_value=fake_proc):
        with pytest.raises(compare.GoldComparisonError):
            compare.same_file(ea, eb, strict_gold=True)
        ok_e, detail_e = compare.same_file(ea, eb, strict_gold=False)
        assert not ok_e and "exr_b decode error" in detail_e


def test_cua_sessions_and_excluded_json_valid() -> None:
    import re
    import tomllib

    make_models_src = (TASK_ROOT / "tests/cua/make_models.py").read_text(encoding="utf-8")
    m = re.search(r"params\s*=\s*\{(.*?)\n\s*\}", make_models_src, re.DOTALL)
    assert m is not None
    param_keys = set(re.findall(r'"([a-z0-9_]+)"\s*:', m.group(1)))

    sessions = sorted((TASK_ROOT / "tests/cua/sessions").glob("*.toml"))
    assert len(sessions) == 17
    for path in [*sessions, TASK_ROOT / "tests/cua/context.md"]:
        raw_text = path.read_text(encoding="utf-8")
        # Reject legacy bare {param} placeholders that cua-verifier 0.1.4 leaves literal (coverage/cua-params)
        for bare in re.findall(r"(?<!\{P:)\{([a-z][a-z0-9_]*)\}", raw_text):
            assert bare not in param_keys, f"{path.name}: bare placeholder {{{bare}}} must use {{P:{bare}}}"
        for ph in re.findall(r"\{P:([a-zA-Z0-9_]+)\}", raw_text):
            assert ph in param_keys, f"{path.name}: unknown placeholder {{P:{ph}}}"
    seen_ids: set[str] = set()
    for path in sessions:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        assert data.get("cua", {}).get("max_turns", 0) >= 60
        criteria = data.get("criterion", [])
        assert len(criteria) >= 1
        for c in criteria:
            cid = c["id"]
            assert cid not in seen_ids, f"duplicate CUA criterion id {cid}"
            seen_ids.add(cid)
            assert c.get("type") == "rubric"
            assert float(c.get("weight", 0)) > 0
            levels = c.get("levels", [])
            assert len(levels) == 3 and all(isinstance(x, str) and x.strip() for x in levels)
            for text in [c["description"], *levels]:
                for ph in re.findall(r"\{P:([a-zA-Z0-9_]+)\}", text):
                    assert ph in param_keys, f"{path.name}: unknown placeholder {{P:{ph}}}"

    # Verify real cua_verifier.schema.load_rubric expansion on two parameter sets when installed
    try:
        from cua_verifier.schema import load_rubric  # type: ignore[import-not-found]
    except ImportError:
        load_rubric = None
    if load_rubric is not None:
        ctx_text = (TASK_ROOT / "tests/cua/context.md").read_text(encoding="utf-8")
        for params in (
            {"hero_name": "AssetCore", "bevel_width": "0.08", "bevel_segments": "3", "anim_end_x": "2.4", "anim_mid_frame": "12", "move_x": "1.6", "rot_z": "30", "color_rgb": [0.2, 0.5, 0.9]},
            {"hero_name": "ForgeRing", "bevel_width": "0.12", "bevel_segments": "2", "anim_end_x": "3.1", "anim_mid_frame": "15", "move_x": "2.1", "rot_z": "45", "color_rgb": [0.9, 0.2, 0.3]},
        ):
            rub = load_rubric(TASK_ROOT / "tests/cua/sessions", params=params, context=ctx_text)
            rendered = "\n".join(
                [s.description for s in rub.sessions]
                + [c.description for s in rub.sessions for c in s.criteria]
                + [lv for s in rub.sessions for c in s.criteria for lv in c.levels]
            )
            assert "{P:" not in rendered
            assert f"bpy.data.objects['{params['hero_name']}'].type" in rendered
            assert params["move_x"] in rendered and params["bevel_width"] in rendered

    excluded = json.loads((TASK_ROOT / "tests/verifier/data/excluded.json").read_text(encoding="utf-8"))
    assert isinstance(excluded, dict)
    assert isinstance(excluded.get("cases"), list) and all(isinstance(x, str) and x for x in excluded["cases"])
    assert isinstance(excluded.get("files"), dict)


def test_blend_inspect_linked_override_distinct_keys(tmp_path: Path) -> None:
    """Linked LibMonkey and local override LibMonkey must coexist under distinct keys (C05)."""
    import runpy
    from types import SimpleNamespace as NS

    lib_ref = NS(name="lib.blend", filepath="//lib.blend", is_missing=False)
    linked_obj = NS(
        name="LibMonkey",
        type="EMPTY",
        location=(0.0, 0.0, 1.0),
        rotation_euler=(0.0, 0.0, 0.0),
        scale=(1.0, 1.0, 1.0),
        modifiers=[],
        constraints=[],
        library=lib_ref,
        is_missing=False,
        override_library=None,
        evaluated_get=lambda dg: linked_obj,
        keys=lambda: [],
    )
    override_obj = NS(
        name="LibMonkey",
        type="EMPTY",
        location=(5.0, 0.0, 2.0),
        rotation_euler=(0.0, 0.0, 0.0),
        scale=(1.0, 1.0, 1.0),
        modifiers=[],
        constraints=[],
        library=None,
        is_missing=False,
        override_library=NS(reference=linked_obj),
        evaluated_get=lambda dg: override_obj,
        keys=lambda: [],
    )
    scene = NS(
        name="Scene",
        frame_start=1,
        frame_end=250,
        frame_current=1,
        render=NS(engine="CYCLES", resolution_x=64, resolution_y=48, resolution_percentage=100),
        view_layers=[NS(name="ViewLayer")],
        objects=[override_obj],
    )
    fake_bpy = NS(
        ops=NS(wm=NS(open_mainfile=lambda **kw: None)),
        context=NS(evaluated_depsgraph_get=lambda: None),
        data=NS(
            scenes=[scene],
            objects=[override_obj, linked_obj],
            meshes=[],
            materials=[],
            images=[],
            collections=[],
            actions=[],
            libraries=[lib_ref],
            node_groups=[],
        ),
    )
    out_json = tmp_path / "digest.json"
    old_bpy = sys.modules.get("bpy")
    old_np = sys.modules.get("numpy")
    old_argv = sys.argv
    try:
        sys.modules["bpy"] = fake_bpy  # type: ignore[assignment]
        sys.modules["numpy"] = NS()  # type: ignore[assignment]
        sys.argv = ["blend_inspect.py", "--", "main_override.blend", str(out_json)]
        runpy.run_path(str(TASK_ROOT / "tests/verifier/blend_inspect.py"), run_name="__main__")
    finally:
        sys.argv = old_argv
        if old_bpy is None:
            sys.modules.pop("bpy", None)
        else:
            sys.modules["bpy"] = old_bpy
        if old_np is None:
            sys.modules.pop("numpy", None)
        else:
            sys.modules["numpy"] = old_np

    digest = json.loads(out_json.read_text(encoding="utf-8"))
    assert "LibMonkey" in digest["objects"]
    assert "LibMonkey@lib.blend" in digest["objects"]
    assert digest["objects"]["LibMonkey"]["location"] == [5.0, 0.0, 2.0]
    assert digest["objects"]["LibMonkey"]["override"] == {"reference_name": "LibMonkey", "reference_library": "lib.blend"}
    assert digest["objects"]["LibMonkey@lib.blend"]["location"] == [0.0, 0.0, 1.0]
    assert digest["objects"]["LibMonkey@lib.blend"]["library"] == "lib.blend"
    assert digest["scenes"]["Scene"]["objects"] == ["LibMonkey"]


def test_mask_log_preserves_saved_and_read_blend_basenames() -> None:
    """Saved:/Read blend: lines preserve event type & basename while normalizing paths (C23)."""
    gold_log = "Read blend: \"/work/a/scene.blend\"\nFra:1 Mem:10M | Time:00:00.12\nSaved: '/work/a/anim_0001.png'\nBlender quit\n"
    sub_log = "Read blend: \"/tmp/other/scene.blend\"\nFra:1 Mem:99M | Time:00:09.99\nSaved: '/tmp/other/anim_0001.png'\nBlender quit\n"
    missing_save_log = "Read blend: \"/tmp/other/scene.blend\"\nBlender quit\n"
    assert compare.mask_log(gold_log) == compare.mask_log(sub_log)
    assert "Saved: anim_0001.png" in compare.mask_log(gold_log)
    assert "Read blend: scene.blend" in compare.mask_log(gold_log)
    assert compare.mask_log(gold_log) != compare.mask_log(missing_save_log)


def test_grade_expect_json_fails_closed_on_gold_error(tmp_path: Path) -> None:
    """A positive case whose gold run fails rc=0 or misses required artifacts raises GradingError (C16)."""
    import verifier.grade as grade_mod

    gold_dir = tmp_path / "gold"
    cand_dir = tmp_path / "cand" / "bin"
    gold_dir.mkdir(parents=True)
    cand_dir.mkdir(parents=True)
    fake_bin = "#!/bin/sh\nexit 1\n"
    for p in (gold_dir / "blender", cand_dir / "blender"):
        p.write_text(fake_bin, encoding="utf-8")
        p.chmod(0o755)

    cases_dir = tmp_path / "cases"
    cdir = cases_dir / "pyapi" / "broken_pos"
    cdir.mkdir(parents=True)
    (cdir / "kind").write_text("cpu\n", encoding="utf-8")
    (cdir / "cmd").write_text('"$BLENDER"\n', encoding="utf-8")
    (cdir / "expect.json").write_text(json.dumps({"rc": 0, "required_files": ["result.json"]}), encoding="utf-8")

    out_dir = tmp_path / "out"
    excl_json = tmp_path / "excluded.json"
    excl_json.write_text(json.dumps({"cases": [], "files": {}}), encoding="utf-8")
    old_work, old_homes, old_exp, old_disp = (
        grade_mod.WORK,
        grade_mod.HOMES,
        grade_mod.EXPECTED_FAMILIES,
        grade_mod.start_displays,
    )
    old_argv = sys.argv
    try:
        grade_mod.WORK = tmp_path / "work"
        grade_mod.HOMES = tmp_path / "homes"
        grade_mod.EXPECTED_FAMILIES = frozenset()
        grade_mod.start_displays = lambda n: []
        sys.argv = [
            "grade.py",
            "--cand", str(tmp_path / "cand"),
            "--gold", str(gold_dir),
            "--jobs", "1",
            "--excluded", str(excl_json),
            str(cases_dir),
            str(tmp_path / "src"),
            str(tmp_path / "testdata"),
            str(out_dir),
        ]
        with pytest.raises(grade_mod.GradingError, match="gold failed expected rc=0"):
            grade_mod.main()
    finally:
        grade_mod.WORK, grade_mod.HOMES, grade_mod.EXPECTED_FAMILIES, grade_mod.start_displays = (
            old_work,
            old_homes,
            old_exp,
            old_disp,
        )
        sys.argv = old_argv


def test_gltf_non_object_returns_false_without_crashing(tmp_path: Path) -> None:
    """Malformed non-object glTF / GLB JSON fails cleanly instead of raising TypeError (AUD-07)."""
    import struct

    a = tmp_path / "a.gltf"
    b = tmp_path / "b.gltf"
    a.write_text('{"asset": {"version": "2.0"}}', encoding="utf-8")
    b.write_text("null", encoding="utf-8")
    ok, why = compare.same_file(a, b, rel_name="a.gltf", family="io_3d")
    assert not ok and "gltf-b-error" in why

    def _glb(js: bytes) -> bytes:
        pad = (4 - (len(js) % 4)) % 4
        js_p = js + b" " * pad
        return struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(js_p)) + struct.pack("<I4s", len(js_p), b"JSON") + js_p

    ga = tmp_path / "a.glb"
    gb = tmp_path / "b.glb"
    ga.write_bytes(_glb(b'{"asset":{"version":"2.0"}}'))
    gb.write_bytes(_glb(b"null"))
    ok2, why2 = compare.same_file(ga, gb, rel_name="a.glb", family="io_3d")
    assert not ok2 and "glb-b-error" in why2


def test_cli_noop_gets_zero_not_half_credit_on_empty_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Matching empty stderr must not award 0.5 credit when primary CLI output fails (AUD-11)."""
    import verifier.grade as grade_mod

    gold_dir = tmp_path / "gold"
    cand_dir = tmp_path / "cand" / "bin"
    gold_dir.mkdir(parents=True)
    cand_dir.mkdir(parents=True)
    (gold_dir / "blender").write_text("#!/bin/sh\necho 'Blender 4.3.2'\n", encoding="utf-8")
    (cand_dir / "blender").write_text("#!/bin/sh\n:\n", encoding="utf-8")
    (gold_dir / "blender").chmod(0o755)
    (cand_dir / "blender").chmod(0o755)

    cases_dir = tmp_path / "cases"
    cdir = cases_dir / "cli" / "version"
    cdir.mkdir(parents=True)
    (cdir / "kind").write_text("cpu\n", encoding="utf-8")
    (cdir / "cmd").write_text('"$BLENDER" --version > version.txt\n', encoding="utf-8")
    (cdir / "expect.json").write_text(json.dumps({"rc": 0, "required_files": ["version.txt"]}), encoding="utf-8")

    out_dir = tmp_path / "out"
    excl_json = tmp_path / "excluded.json"
    excl_json.write_text(json.dumps({"cases": [], "files": {}}), encoding="utf-8")

    orig_run_one = grade_mod.run_one

    def _local_run_one(case_dir, out_root, blender_bin, **kw):
        kw["uid"] = None
        kw["wrap"] = []
        return orig_run_one(case_dir, out_root, blender_bin, **kw)

    monkeypatch.setattr(grade_mod, "WORK", tmp_path / "work")
    monkeypatch.setattr(grade_mod, "HOMES", tmp_path / "homes")
    monkeypatch.setattr(grade_mod, "EXPECTED_FAMILIES", frozenset())
    monkeypatch.setattr(grade_mod, "start_displays", lambda n: [])
    monkeypatch.setattr(grade_mod, "run_one", _local_run_one)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "grade.py",
            "--cand", str(tmp_path / "cand"),
            "--gold", str(gold_dir),
            "--jobs", "1",
            "--excluded", str(excl_json),
            str(cases_dir),
            str(tmp_path / "src"),
            str(tmp_path / "testdata"),
            str(out_dir),
        ],
    )
    grade_mod.main()

    row = json.loads((out_dir / "results.jsonl").read_text(encoding="utf-8").strip())
    assert row["score"] == 0.0 and row["passed"] == 0 and row["graded"] == 1


def test_fbx_inspect_distinguishes_changed_diagonal(tmp_path: Path) -> None:
    """Canonical mesh digest in fbx_inspect catches changed quad triangulation diagonal (AUD-10)."""
    import runpy
    from types import SimpleNamespace as NS

    def _run_fbx(tris: list[tuple[int, int, int]], out_path: Path) -> dict:
        pts = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.4), (0.0, 1.0, 0.0)]
        verts = [NS(co=NS(x=p[0], y=p[1], z=p[2])) for p in pts]
        lts = [NS(vertices=t, loops=(0, 1, 2), material_index=0) for t in tris]
        me = NS(
            vertices=verts,
            edges=[NS()] * 5,
            polygons=[NS(vertices=t, loop_indices=(0, 1, 2), material_index=0) for t in tris],
            loop_triangles=lts,
            calc_loop_triangles=lambda: None,
            materials=[],
            uv_layers=[],
        )
        obj = NS(
            name="Quad",
            type="MESH",
            location=(0.0, 0.0, 0.0),
            rotation_euler=(0.0, 0.0, 0.0),
            scale=(1.0, 1.0, 1.0),
            evaluated_get=lambda dg: NS(to_mesh=lambda: me, to_mesh_clear=lambda: None),
        )
        fake_bpy = NS(
            ops=NS(wm=NS(read_factory_settings=lambda **kw: None), import_scene=NS(fbx=lambda **kw: None)),
            context=NS(evaluated_depsgraph_get=lambda: None),
            data=NS(objects=[obj], materials=[]),
        )
        old_bpy, old_argv = sys.modules.get("bpy"), sys.argv
        try:
            sys.modules["bpy"] = fake_bpy  # type: ignore[assignment]
            sys.argv = ["fbx_inspect.py", "--", "x.fbx", str(out_path)]
            runpy.run_path(str(TASK_ROOT / "tests/verifier/fbx_inspect.py"), run_name="__main__")
        finally:
            sys.argv = old_argv
            if old_bpy is None:
                sys.modules.pop("bpy", None)
            else:
                sys.modules["bpy"] = old_bpy
        return json.loads(out_path.read_text(encoding="utf-8"))

    da = _run_fbx([(0, 1, 2), (0, 2, 3)], tmp_path / "a.json")
    db = _run_fbx([(0, 1, 3), (1, 2, 3)], tmp_path / "b.json")
    ok, _ = compare.same_file(tmp_path / "a.json", tmp_path / "b.json", rel_name="a.json", family="io_3d")
    assert not ok
    assert da["objects"][0]["mesh"]["tri_sample"] != db["objects"][0]["mesh"]["tri_sample"]


def test_glb_strict_chunk_layout_and_extension_chunks(tmp_path: Path) -> None:
    """Reject BIN-before-JSON, duplicate JSON, and unaligned trailing bytes; accept valid extension chunks (AUD-13)."""
    import struct

    def _chunk(ctype: bytes, payload: bytes) -> bytes:
        return struct.pack("<I4s", len(payload), ctype) + payload

    def _glb(body: bytes) -> bytes:
        return struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body

    j_bytes = b'{"asset":{"version":"2.0"}} '  # 28 bytes (4-byte aligned)
    b_bytes = b"\x01\x02\x03\x04" * 3  # 12 bytes
    j_chunk = _chunk(b"JSON", j_bytes)
    b_chunk = _chunk(b"BIN\x00", b_bytes)
    ext_chunk = _chunk(b"EXT1", b"abcd")

    ref = tmp_path / "ref.glb"
    cand = tmp_path / "cand.glb"
    ref.write_bytes(_glb(j_chunk + b_chunk))

    # Valid identical & valid trailing unknown extension chunk pass
    cand.write_bytes(_glb(j_chunk + b_chunk))
    assert compare.same_file(ref, cand, family="io_3d")[0]
    cand.write_bytes(_glb(j_chunk + b_chunk + ext_chunk))
    assert compare.same_file(ref, cand, family="io_3d")[0]

    # Invalid layouts fail cleanly (including AUD-16 NUL-padded JSON chunk)
    nul_j_chunk = _chunk(b"JSON", b'{"asset":{"version":"2.0"}}\x00')
    for bad_body in (b_chunk + j_chunk, j_chunk + j_chunk + b_chunk, j_chunk + b_chunk + b"x", nul_j_chunk + b_chunk):
        cand.write_bytes(_glb(bad_body))
        ok, why = compare.same_file(ref, cand, family="io_3d")
        assert not ok and ("glb-b-invalid" in why or "glb-b-error" in why)


def test_obj_text_equivalent_formatting_and_coordinate_sensitivity(tmp_path: Path) -> None:
    """Equivalent OBJ numeric formatting/whitespace passes; changed coordinates or object names fail (AUD-18)."""
    a = tmp_path / "a.obj"
    b = tmp_path / "b.obj"
    a.write_text("o Cube\nv 0.000000 0.000000 0.000000\nv 1.000000 0.000000 0.000000\nv 0.000000 1.000000 0.000000\nf 1 2 3\n")
    b.write_text("o Cube\nv   0    0    0\nv  1   0   0\nv  0   1   0\nf  1  2  3\n")
    assert compare.same_file(a, b, family="io_3d")[0]
    b.write_text("o Cube\nv 0 0 0\nv 2 0 0\nv 0 1 0\nf 1 2 3\n")
    assert not compare.same_file(a, b, family="io_3d")[0]
    b.write_text("o Other\nv 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n")
    assert not compare.same_file(a, b, family="io_3d")[0]


def test_identify_multipage_image_returns_mismatch_not_exception(tmp_path: Path) -> None:
    """Multipage TIFF / animated WebP returns a clean candidate mismatch instead of ValueError (AUD-12)."""
    a = tmp_path / "a.tif"
    b = tmp_path / "b.tif"
    a.write_bytes(b"II*\x00ref")
    b.write_bytes(b"II*\x00cand")

    def fake_run(cmd, **_kw):
        path_arg = str(cmd[-1])
        if path_arg.endswith("a.tif"):
            return type("P", (), {"returncode": 0, "stdout": "TIFF 64 64\n", "stderr": ""})()
        return type("P", (), {"returncode": 0, "stdout": "TIFF 64 64\nTIFF 64 64\n", "stderr": ""})()

    with patch.object(compare, "_run_as_helper", side_effect=fake_run):
        ok, why = compare.same_file(a, b, family="io_media")
        assert not ok and "unexpected frame count" in why


def test_video_compare_rejects_mov_brand_and_stretched_aspect_ratio(tmp_path: Path) -> None:
    """QuickTime-only container (AUD-14) and stretched display aspect ratio (AUD-17) fail MP4 validation."""
    np = pytest.importorskip("numpy")
    from verifier import video_compare

    a = tmp_path / "a.mp4"
    b = tmp_path / "b.mp4"
    a.write_bytes(b"ref")
    b.write_bytes(b"cand")
    dummy_frames = np.zeros((2, 64, 96, 3), dtype=np.float32)

    def fake_probe_mov(p: str):
        base = {"v_index": 0, "a_index": None, "n_video": 1, "n_audio": 0, "n_other": 0, "format_duration": 0.0833}
        if p.endswith("a.mp4"):
            return {**base, "codec": "h264", "width": 96, "height": 64, "r_frame_rate": "24/1", "sample_aspect_ratio": "1:1", "display_aspect_ratio": "3:2", "format": "mov,mp4,m4a,3gp,3g2,mj2", "major_brand": "isom", "compatible_brands": "isomiso2avc1mp41"}
        return {**base, "codec": "h264", "width": 96, "height": 64, "r_frame_rate": "24/1", "sample_aspect_ratio": "1:1", "display_aspect_ratio": "3:2", "format": "mov,mp4,m4a,3gp,3g2,mj2", "major_brand": "qt", "compatible_brands": "qt"}

    with patch.object(video_compare, "_probe_video", side_effect=fake_probe_mov), patch.object(video_compare, "_probe_frame_pts", return_value=([0.0, 0.0417], 0.0417)), patch.object(video_compare, "_decode_rgb_frames", return_value=dummy_frames):
        res = video_compare.compare_video(str(a), str(b))
        assert not res["ok"] and "container" in res["detail"].lower()

    def fake_probe_dar(p: str):
        base = {"v_index": 0, "a_index": None, "n_video": 1, "n_audio": 0, "n_other": 0, "format_duration": 0.0833}
        if p.endswith("a.mp4"):
            return {**base, "codec": "h264", "width": 128, "height": 96, "r_frame_rate": "24/1", "sample_aspect_ratio": "1:1", "display_aspect_ratio": "4:3", "duration": 0.0833, "format": "mov,mp4", "major_brand": "isom", "compatible_brands": "isom"}
        return {**base, "codec": "h264", "width": 128, "height": 96, "r_frame_rate": "24/1", "sample_aspect_ratio": "2:1", "display_aspect_ratio": "8:3", "duration": 0.0833, "format": "mov,mp4", "major_brand": "isom", "compatible_brands": "isom"}

    with patch.object(video_compare, "_probe_video", side_effect=fake_probe_dar), patch.object(video_compare, "_probe_frame_pts", return_value=([0.0, 0.0417], 0.0417)), patch.object(video_compare, "_decode_rgb_frames", return_value=dummy_frames):
        res2 = video_compare.compare_video(str(a), str(b))
        assert not res2["ok"] and "aspect ratio" in res2["detail"].lower()

    def fake_probe_ok(p: str):
        return {"v_index": 0, "a_index": None, "n_video": 1, "n_audio": 0, "n_other": 0, "format_duration": 0.0833, "codec": "h264", "width": 96, "height": 64, "r_frame_rate": "24/1", "sample_aspect_ratio": "1:1", "display_aspect_ratio": "3:2", "duration": 0.0833, "format": "mov,mp4", "major_brand": "isom", "compatible_brands": "isom"}

    def fake_pts_drift(p: str, _idx: int = 0):
        return ([0.0, 0.0417], 0.0417) if p.endswith("a.mp4") else ([0.0, 0.125], 0.0417)

    with patch.object(video_compare, "_probe_video", side_effect=fake_probe_ok), patch.object(video_compare, "_probe_frame_pts", side_effect=fake_pts_drift), patch.object(video_compare, "_decode_rgb_frames", return_value=dummy_frames):
        res3 = video_compare.compare_video(str(a), str(b))
        assert not res3["ok"] and "pts" in res3["detail"].lower()

    def fake_pts_held_final(p: str, _idx: int = 0):
        return ([0.0, 0.0417], 0.0417) if p.endswith("a.mp4") else ([0.0, 0.0417], 1.0)

    with patch.object(video_compare, "_probe_video", side_effect=fake_probe_ok), patch.object(video_compare, "_probe_frame_pts", side_effect=fake_pts_held_final), patch.object(video_compare, "_decode_rgb_frames", return_value=dummy_frames):
        res4 = video_compare.compare_video(str(a), str(b))
        assert not res4["ok"] and "duration" in res4["detail"].lower()

    def fake_probe_bframe_extended(p: str):
        dur = 0.25 if p.endswith("a.mp4") else 1.2083
        return {"v_index": 0, "a_index": None, "n_video": 1, "n_audio": 0, "n_other": 0, "format_duration": 0.25, "codec": "h264", "width": 96, "height": 64, "r_frame_rate": "24/1", "sample_aspect_ratio": "1:1", "display_aspect_ratio": "3:2", "duration": dur, "format": "mov,mp4", "major_brand": "isom", "compatible_brands": "isom"}

    with patch.object(video_compare, "_probe_video", side_effect=fake_probe_bframe_extended), patch.object(video_compare, "_probe_frame_pts", return_value=([0.0, 0.0417], 0.0417)), patch.object(video_compare, "_decode_rgb_frames", return_value=dummy_frames):
        res5 = video_compare.compare_video(str(a), str(b))
        assert not res5["ok"] and "stream duration" in res5["detail"].lower()


def test_exr_depth_sentinel_catches_zeroed_foreground() -> None:
    """Depth channels isolate >=1e9 background sentinels so zeroed foreground Z fails (AUD-15)."""
    np = pytest.importorskip("numpy")
    from verifier import exr_compare
    a = np.full((64, 64), 1e10, dtype=np.float32)
    b_same = np.full((64, 64), 1e10, dtype=np.float32)
    b_zero_fg = np.full((64, 64), 1e10, dtype=np.float32)
    b_missing_fg = np.full((64, 64), 1e10, dtype=np.float32)
    a[16:48, 16:48] = 4.0
    b_same[16:48, 16:48] = 4.0
    b_zero_fg[16:48, 16:48] = 0.0

    ok_same, nrmse_same, _ = exr_compare._compare_depth_channel(a, b_same, 0.05)
    assert ok_same and nrmse_same == 0.0
    ok_zero, nrmse_zero, _ = exr_compare._compare_depth_channel(a, b_zero_fg, 0.05)
    assert not ok_zero and nrmse_zero > 0.5
    ok_miss, _, _ = exr_compare._compare_depth_channel(a, b_missing_fg, 0.05)
    assert not ok_miss


def test_blend_inspect_world_matrix_camera_shift_and_render_state(tmp_path: Path) -> None:
    """Non-iterable mathutils-like Matrix, camera shift_x, hide_render, and node mute are serialized (14/*, C36)."""
    import runpy
    from types import SimpleNamespace as NS

    class NonIterableMatrix:
        """Emulates Blender mathutils.Matrix where hasattr(m, '__iter__') can be False."""

        def __init__(self, rows: list[list[float]]) -> None:
            self._rows = rows

        def __getitem__(self, idx: int) -> list[float]:
            return self._rows[idx]

    mw = NonIterableMatrix([
        [0.0, 0.0, 1.0, 2.2],
        [0.0, 1.0, 0.0, 0.0],
        [-1.0, 0.0, 0.0, 0.5],
        [0.0, 0.0, 0.0, 1.0],
    ])
    cam_data = NS(type="PERSP", lens=50.0, shift_x=0.35, shift_y=-0.1, ortho_scale=6.0, sensor_fit="AUTO", clip_start=0.1, clip_end=100.0)
    cam_obj = NS(
        name="Camera",
        type="CAMERA",
        location=(0.0, -5.0, 2.0),
        rotation_euler=(1.2, 0.0, 0.0),
        scale=(1.0, 1.0, 1.0),
        delta_location=(0.0, 0.0, 0.0),
        delta_rotation_euler=(0.0, 0.0, 0.0),
        delta_scale=(1.0, 1.0, 1.0),
        hide_viewport=False,
        hide_render=True,
        matrix_world=mw,
        data=cam_data,
        modifiers=[],
        constraints=[],
        library=None,
        is_missing=False,
        override_library=None,
        evaluated_get=lambda dg: cam_obj,
        keys=lambda: [],
    )
    bsdf_node = NS(name="Principled BSDF", type="BSDF_PRINCIPLED", mute=True, inputs=[])
    mat = NS(name="HeroMat", use_nodes=True, library=None, node_tree=NS(nodes=[bsdf_node], links=[]))
    col = NS(name="Collection", objects=[cam_obj], hide_viewport=False, hide_render=True)
    vl = NS(name="ViewLayer", layer_collection=NS(collection=col, exclude=True, hide_viewport=False, children=[]))
    scene = NS(
        name="Scene",
        frame_start=1,
        frame_end=250,
        frame_current=1,
        camera=cam_obj,
        render=NS(engine="CYCLES", resolution_x=64, resolution_y=48, resolution_percentage=100),
        view_layers=[vl],
        objects=[cam_obj],
    )
    fake_bpy = NS(
        ops=NS(wm=NS(open_mainfile=lambda **kw: None)),
        context=NS(evaluated_depsgraph_get=lambda: None),
        data=NS(
            scenes=[scene],
            objects=[cam_obj],
            meshes=[],
            materials=[mat],
            images=[],
            collections=[col],
            actions=[],
            libraries=[],
            node_groups=[],
        ),
    )
    out_json = tmp_path / "digest2.json"
    old_bpy, old_np, old_argv = sys.modules.get("bpy"), sys.modules.get("numpy"), sys.argv
    try:
        sys.modules["bpy"] = fake_bpy  # type: ignore[assignment]
        sys.modules["numpy"] = NS()  # type: ignore[assignment]
        sys.argv = ["blend_inspect.py", "--", "test.blend", str(out_json)]
        runpy.run_path(str(TASK_ROOT / "tests/verifier/blend_inspect.py"), run_name="__main__")
    finally:
        sys.argv = old_argv
        if old_bpy is None:
            sys.modules.pop("bpy", None)
        else:
            sys.modules["bpy"] = old_bpy
        if old_np is None:
            sys.modules.pop("numpy", None)
        else:
            sys.modules["numpy"] = old_np

    digest = json.loads(out_json.read_text(encoding="utf-8"))
    rec = digest["objects"]["Camera"]
    assert rec["world_matrix"] == [[0.0, 0.0, 1.0, 2.2], [0.0, 1.0, 0.0, 0.0], [-1.0, 0.0, 0.0, 0.5], [0.0, 0.0, 0.0, 1.0]]
    assert rec["hide_render"] is True
    assert rec["camera"]["shift_x"] == 0.35
    assert digest["collections"]["Collection"]["hide_render"] is True
    assert digest["materials"]["HeroMat"]["nodes"] == [["BSDF_PRINCIPLED", "Principled BSDF", True, None, None]]
    assert digest["scenes"]["Scene"]["view_layer_exclusions"] == {"ViewLayer": {"Collection": True}}
    assert digest["scenes"]["Scene"]["pixel_aspect"] == [1.0, 1.0]
    assert rec["ray_visibility"]["camera"] is True
    assert rec["is_holdout"] is False
    assert rec["camera"]["dof"]["use_dof"] is False


def test_ply_binary_signed_zero_and_topology_sensitivity(tmp_path: Path) -> None:
    """Binary PLY accepts -0.0 vs +0.0 and rejects changed topology or float coordinates (AUD-20)."""
    import struct

    hdr = (
        b"ply\nformat binary_little_endian 1.0\n"
        b"element vertex 3\nproperty float x\nproperty float y\nproperty float z\n"
        b"element face 1\nproperty list uchar int vertex_indices\nend_header\n"
    )
    pa, pb = tmp_path / "a.ply", tmp_path / "b.ply"
    pa.write_bytes(hdr + struct.pack("<9fB3i", 0.0, 0.0, -0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 3, 0, 1, 2))
    pb.write_bytes(hdr + struct.pack("<9fB3i", 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 3, 0, 1, 2))
    assert compare.same_file(pa, pb, family="io_3d")[0]

    # Changed face index fails
    pb.write_bytes(hdr + struct.pack("<9fB3i", 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 3, 0, 2, 1))
    assert not compare.same_file(pa, pb, family="io_3d")[0]

    # Changed float coordinate fails
    pb.write_bytes(hdr + struct.pack("<9fB3i", 0.0, 0.0, 0.5, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 3, 0, 1, 2))
    assert not compare.same_file(pa, pb, family="io_3d")[0]


def test_svg_structural_comparison_ignores_attribute_order_and_catches_geometry(tmp_path: Path) -> None:
    """SVG comparison handles attr order, comma/space, shorthand repetitions, viewBox, and paint colors while rejecting malformed separators (AUD-21, AUD-27, AUD-30, AUD-31)."""
    sa, sb = tmp_path / "a.svg", tmp_path / "b.svg"
    sa.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="128" height="96" viewBox="0 0 320 240"><polygon points="0,0 320,0 320,240" fill="#ff0000"/><path d="M 0,0 L 320,0 L 320,240 Z" stroke="#000"/></svg>')
    sb.write_text('<svg xmlns="http://www.w3.org/2000/svg" height="96" width="128" viewBox="0,0,320,240"><polygon points="0 0 320 0 320 240" fill="rgb(255, 0, 0)"/><path stroke="#000000" d="M 0 0 L 320 0 320 240 Z"/></svg>')
    assert compare.same_file(sa, sb, family="curves_gp")[0]
    # Doubled comma in points or path must fail (AUD-30)
    sb.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="128" height="96" viewBox="0 0 320 240"><polygon points="0,,0 320,0 320,240" fill="#ff0000"/><path d="M 0,0 L 320,0 L 320,240 Z" stroke="#000"/></svg>')
    assert not compare.same_file(sa, sb, family="curves_gp")[0]
    sb.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="128" height="96" viewBox="0 0 320 240"><polygon points="0,0 320,0 320,240" fill="#ff0000"/><path d="M 0,,0 L 320,0 L 320,240 Z" stroke="#000"/></svg>')
    assert not compare.same_file(sa, sb, family="curves_gp")[0]
    # Equivalent px units and canonical path commands (Z/z, H/V, relative l) match; different geometry/color fail
    sb.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="128px" height="96px" viewBox="0 0 320 240"><polygon points="0,0 320,0 320,240" fill="#ff0000"/><path d="M 0,0 H 320 V 240 z" stroke="#000"/></svg>')
    assert compare.same_file(sa, sb, family="curves_gp")[0]
    sb.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="128" height="96" viewBox="0 0 320 240"><polygon points="0,0 320,0 320,240" fill="#ff0000"/><path d="M 0,0 l 320,0 l 0,240 z" stroke="#000"/></svg>')
    assert compare.same_file(sa, sb, family="curves_gp")[0]
    sb.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="128" height="96" viewBox="0 0 320 240"><polygon points="0,0 320,0 320,240" fill="#00ff00"/><path d="M 0,0 L 320,0 L 320,240 Z" stroke="#000"/></svg>')
    assert not compare.same_file(sa, sb, family="curves_gp")[0]
    sb.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="128" height="96" viewBox="0 0 320 240"><polygon points="0,0 320,0 320,240" fill="#ff0000"/><path d="M 0,0 L 320,0 L 320,200 Z" stroke="#000"/></svg>')
    assert not compare.same_file(sa, sb, family="curves_gp")[0]
    # AUD-37: modern space syntax, opaque rgba pass; mixed comma units, trailing dot, and alpha change fail
    sb.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="128" height="96" viewBox="0 0 320 240"><polygon points="0,0 320,0 320,240" fill="rgb(255 0 0)"/><path d="M 0,0 L 320,0 L 320,240 Z" stroke="rgba(0, 0, 0, 1)"/></svg>')
    assert compare.same_file(sa, sb, family="curves_gp")[0]
    for bad_fill in ("rgb(100%, 0, 0)", "rgb(255., 0, 0)", "rgba(255, 0, 0, 0.5)"):
        sb.write_text(f'<svg xmlns="http://www.w3.org/2000/svg" width="128" height="96" viewBox="0 0 320 240"><polygon points="0,0 320,0 320,240" fill="{bad_fill}"/><path d="M 0,0 L 320,0 L 320,240 Z" stroke="#000"/></svg>')
        assert not compare.same_file(sa, sb, family="curves_gp")[0]


def test_mask_log_filters_host_mtab_warning_only() -> None:
    """Host missing-/etc/mtab warning is normalized without dropping substantive Blender errors (coverage/host-log)."""
    with_mtab = "could not get a list of mounted file-systems\nBlender quit\n"
    without_mtab = "Blender quit\n"
    assert compare.mask_log(with_mtab) == compare.mask_log(without_mtab)
    assert "Error: missing file" in compare.mask_log("could not get a list of mounted file-systems\nError: missing file\n")


def test_gltf_glb_and_external_bin_signed_zero_and_geometry_sensitivity(tmp_path: Path) -> None:
    """glTF/GLB float accessors tolerate -0.0 vs +0.0 while rejecting changed vertices or non-float bytes (AUD-23)."""
    import struct

    doc = {
        "asset": {"version": "2.0"},
        "buffers": [{"byteLength": 36, "uri": "mesh.bin"}],
        "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": 36}],
        "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"}],
    }
    b_neg = struct.pack("<9f", 0.0, 0.0, -0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0)
    b_pos = struct.pack("<9f", 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0)
    b_mov = struct.pack("<9f", 0.0, 0.0, 0.5, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0)

    def _glb(d: dict, buf: bytes) -> bytes:
        jb = json.dumps(d).encode("utf-8")
        jb += b" " * ((4 - len(jb) % 4) % 4)
        return (
            struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(jb) + 8 + len(buf))
            + struct.pack("<I4s", len(jb), b"JSON") + jb
            + struct.pack("<I4s", len(buf), b"BIN\x00") + buf
        )

    ga, gb = tmp_path / "a.glb", tmp_path / "b.glb"
    ga.write_bytes(_glb(doc, b_neg))
    gb.write_bytes(_glb(doc, b_pos))
    assert compare.same_file(ga, gb, family="io_3d")[0]
    gb.write_bytes(_glb(doc, b_mov))
    assert not compare.same_file(ga, gb, family="io_3d")[0]

    # External .gltf + .bin pair + AUD-36 explicit glTF defaults (byteOffset=0, mode=4)
    doc_defaults = {
        "asset": {"version": "2.0"},
        "buffers": [{"byteLength": 36, "uri": "mesh.bin"}],
        "bufferViews": [{"buffer": 0, "byteLength": 36}],
        "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
    }
    doc_explicit = {
        "asset": {"version": "2.0"},
        "buffers": [{"byteLength": 36, "uri": "mesh.bin"}],
        "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": 36}],
        "accessors": [{"bufferView": 0, "byteOffset": 0, "componentType": 5126, "count": 3, "type": "VEC3", "normalized": False}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "mode": 4}]}],
    }
    ga.write_bytes(_glb(doc_defaults, b_pos))
    gb.write_bytes(_glb(doc_explicit, b_pos))
    assert compare.same_file(ga, gb, family="io_3d")[0]
    doc_lines = {**doc_explicit, "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "mode": 1}]}]}
    gb.write_bytes(_glb(doc_lines, b_pos))
    assert not compare.same_file(ga, gb, family="io_3d")[0]

    da, db = tmp_path / "a_dir", tmp_path / "b_dir"
    da.mkdir()
    db.mkdir()
    (da / "scene.gltf").write_text(json.dumps(doc_defaults))
    (db / "scene.gltf").write_text(json.dumps(doc_explicit))
    assert compare.same_file(da / "scene.gltf", db / "scene.gltf", family="io_3d")[0]
    (da / "mesh.bin").write_bytes(b_neg)
    (db / "mesh.bin").write_bytes(b_pos)
    assert compare.same_file(da / "mesh.bin", db / "mesh.bin", family="io_3d")[0]
    (db / "mesh.bin").write_bytes(b_mov)
    assert not compare.same_file(da / "mesh.bin", db / "mesh.bin", family="io_3d")[0]


def test_ascii_stl_ply_mtl_extra_separators(tmp_path: Path) -> None:
    """Extra whitespace separators pass on ASCII STL, ASCII PLY, and MTL while changed values fail (AUD-24)."""
    import struct
    sa, sb = tmp_path / "a.stl", tmp_path / "b.stl"
    sa.write_text("solid A\nfacet normal 0 0 1\nouter loop\nvertex 0 0 0\nvertex 1 0 0\nvertex 0 1 0\nendloop\nendfacet\nendsolid A\n")
    sb.write_text("solid B\nfacet  normal   0   0   1\nouter loop\nvertex   0   0   0\nvertex   1   0   0\nvertex   0   1   0\nendloop\nendfacet\nendsolid B\n")
    assert compare.same_file(sa, sb, family="io_3d")[0]
    sb.write_text(sb.read_text().replace("vertex   1   0   0", "vertex   2   0   0"))
    assert not compare.same_file(sa, sb, family="io_3d")[0]

    pa, pb = tmp_path / "a.ply", tmp_path / "b.ply"
    hdr = "ply\nformat ascii 1.0\nelement vertex 3\nproperty float x\nproperty float y\nproperty float z\nelement face 1\nproperty list uchar uint vertex_indices\nend_header\n"
    hdr_sp = hdr.replace("property float", "property   float32").replace("element vertex", "element\tvertex").replace("uchar uint", "uint8 uint32")
    pa.write_text(hdr + "0 0 0\n1 0 0\n0 1 0\n3 0 1 2\n")
    pb.write_text(hdr_sp + "0  0  0\n1   0   0\n0  1  0\n3  0  1  2\n")
    assert compare.same_file(pa, pb, family="io_3d")[0]
    # Signedness change (uint -> int32) must still fail (AUD-43)
    pb.write_text(hdr.replace("uchar uint", "uint8 int32") + "0 0 0\n1 0 0\n0 1 0\n3 0 1 2\n")
    assert not compare.same_file(pa, pb, family="io_3d")[0]
    # Width change (float -> float64) must still fail (AUD-43)
    pb.write_text(hdr.replace("property float z", "property float64 z") + "0 0 0\n1 0 0\n0 1 0\n3 0 1 2\n")
    assert not compare.same_file(pa, pb, family="io_3d")[0]
    pb.write_text(hdr + "0 0 0\n1 0 0\n0 1 0\n3 0 2 1\n")
    assert not compare.same_file(pa, pb, family="io_3d")[0]
    # Binary PLY alias equivalence (float/uchar/uint vs float32/uint8/uint32, AUD-43)
    bin_body = struct.pack("<9fB3I", 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 3, 0, 1, 2)
    bha = "ply\nformat binary_little_endian 1.0\nelement vertex 3\nproperty float x\nproperty float y\nproperty float z\nelement face 1\nproperty list uchar uint vertex_indices\nend_header\n"
    bhb = "ply\nformat binary_little_endian 1.0\nelement vertex 3\nproperty float32 x\nproperty float32 y\nproperty float32 z\nelement face 1\nproperty list uint8 uint32 vertex_indices\nend_header\n"
    pa.write_bytes(bha.encode() + bin_body)
    pb.write_bytes(bhb.encode() + bin_body)
    assert compare.same_file(pa, pb, family="io_3d")[0]
    pb.write_bytes(bhb.replace("uint32", "int32").encode() + bin_body)
    assert not compare.same_file(pa, pb, family="io_3d")[0]

    ma, mb = tmp_path / "a.mtl", tmp_path / "b.mtl"
    ma.write_text("newmtl Hero\nKd 0.800000 0.200000 0.100000\nillum 2\n")
    mb.write_text("newmtl\t  Hero\nKd   0.8   0.2   0.1\nillum   2\n")
    assert compare.same_file(ma, mb, family="io_3d")[0]
    mb.write_text("newmtl Other\nKd 0.8 0.2 0.1\nillum 2\n")
    assert not compare.same_file(ma, mb, family="io_3d")[0]
    mb.write_text("newmtl Hero\nKd 0.1 0.2 0.1\nillum 2\n")
    assert not compare.same_file(ma, mb, family="io_3d")[0]

    oa, ob = tmp_path / "n_a.obj", tmp_path / "n_b.obj"
    oa.write_text("mtllib a.mtl\nusemtl PBR\nv 0 0 0\nv 1 0 0\nv 0 1 0\nvt 0 0\nvt 1 0\nvt 0 1\nvn 0 0 1\nf 1/1/1 2/2/1 3/3/1\n")
    ob.write_text("mtllib\t a.mtl\nusemtl   PBR\nv 0 0 0\nv 1 0 0\nv 0 1 0\nvt 0 0\nvt 1 0\nvt 0 1\nvn 0 0 1\nf -3/-3/-1 -2/-2/-1 -1/-1/-1\n")
    assert compare.same_file(oa, ob, family="io_3d")[0]
    # Reversed winding with relative indices must fail (AUD-40)
    ob.write_text("mtllib a.mtl\nusemtl PBR\nv 0 0 0\nv 1 0 0\nv 0 1 0\nvt 0 0\nvt 1 0\nvt 0 1\nvn 0 0 1\nf -3/-3/-1 -1/-1/-1 -2/-2/-1\n")
    assert not compare.same_file(oa, ob, family="io_3d")[0]
    ob.write_text("mtllib b.mtl\nusemtl PBR\nv 0 0 0\nv 1 0 0\nv 0 1 0\nvt 0 0\nvt 1 0\nvt 0 1\nvn 0 0 1\nf 1/1/1 2/2/1 3/3/1\n")
    assert not compare.same_file(oa, ob, family="io_3d")[0]


def test_prepare_source_damaged_archives_return_rejection(tmp_path: Path) -> None:
    """Damaged gzip, zip, and zstd submission files return clean inspection rejections instead of raising."""
    import gzip
    import io
    import zipfile
    from types import SimpleNamespace
    from verifier.checks import test_build as tb_mod

    # 1. Damaged gzip (invalid deflate code lengths -> zlib.error)
    app_gz = tmp_path / "app_gz"
    app_gz.mkdir()
    (app_gz / "compile.sh").write_text("#!/bin/sh\nexit 0\n")
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb") as gf:
        gf.write(b"hello world " * 200)
    raw_gz = bytearray(buf.getvalue())
    raw_gz[12] ^= 0xFF
    raw_gz[13] ^= 0xFF
    (app_gz / "broken.gz").write_bytes(bytes(raw_gz))
    res_gz = tb_mod.test_build(SimpleNamespace(app=app_gz, uid=10001))
    assert res_gz.status == "failed" and "cannot decompress archive" in res_gz.explanation

    # 2. Damaged zip member payload (corrupt deflate stream inside valid zip container -> zlib.error)
    app_zip = tmp_path / "app_zip"
    app_zip.mkdir()
    (app_zip / "compile.sh").write_text("#!/bin/sh\nexit 0\n")
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("a.txt", b"hello world " * 200)
    zraw = bytearray(zbuf.getvalue())
    # Corrupt deflate payload right after local file header (30 + len("a.txt") = 35)
    zraw[36] ^= 0xFF
    zraw[37] ^= 0xFF
    (app_zip / "broken.zip").write_bytes(bytes(zraw))
    res_zip = tb_mod.test_build(SimpleNamespace(app=app_zip, uid=10001))
    assert res_zip.status == "failed" and "cannot inspect zip archive" in res_zip.explanation

    # 2b. Damaged LZMA-compressed zip member (-> lzma.LZMAError)
    app_zip_lzma = tmp_path / "app_zip_lzma"
    app_zip_lzma.mkdir()
    (app_zip_lzma / "compile.sh").write_text("#!/bin/sh\nexit 0\n")
    lbuf = io.BytesIO()
    with zipfile.ZipFile(lbuf, "w", compression=zipfile.ZIP_LZMA) as zf:
        zf.writestr("a.txt", bytes((i * 37 + 11) % 256 for i in range(4096)))
    lraw = bytearray(lbuf.getvalue())
    # Corrupt LZMA properties/payload bytes right after local file header (30 + len("a.txt") = 35)
    for off in range(36, 48):
        lraw[off] ^= 0xFF
    (app_zip_lzma / "broken_lzma.zip").write_bytes(bytes(lraw))
    res_zip_lzma = tb_mod.test_build(SimpleNamespace(app=app_zip_lzma, uid=10001))
    assert res_zip_lzma.status == "failed" and "cannot inspect zip archive" in res_zip_lzma.explanation

    # 3. Damaged zstd .blend (if zstandard is installed)
    try:
        import zstandard  # type: ignore[import-not-found]
    except ImportError:
        return
    app_zst = tmp_path / "app_zst"
    app_zst.mkdir()
    (app_zst / "compile.sh").write_text("#!/bin/sh\nexit 0\n")
    zd = zstandard.ZstdCompressor(write_checksum=True).compress(b"BLENDER-v403" + bytes(4096))
    (app_zst / "broken.blend").write_bytes(zd[:-1] + bytes([zd[-1] ^ 1]))
    res_zst = tb_mod.test_build(SimpleNamespace(app=app_zst, uid=10001))
    assert res_zst.status == "failed" and "cannot decompress archive" in res_zst.explanation


def test_collect_outputs_keeps_preserved_timestamps(tmp_path: Path) -> None:
    """Outputs written with older/preserved mtimes in fresh per-case workdirs are collected."""
    import os
    import time
    from verifier import grade

    work = tmp_path / "work"
    work.mkdir()
    (work / "_src").mkdir()
    (work / "_src" / "ignored.txt").write_text("skip")
    (work / "backup.blend1").write_text("skip")
    f1 = work / "frame_0001.png"
    f2 = work / "frame_0003.png"
    f1.write_bytes(b"\x89PNG\r\n\x1a\n1")
    f2.write_bytes(b"\x89PNG\r\n\x1a\n3")
    os.utime(f1, (1650000000, 1650000000))
    os.utime(f2, (1600000000, 1600000000))

    dst = tmp_path / "collected"
    grade.collect_outputs(work, dst, time.time())
    assert sorted(p.name for p in dst.rglob("*") if p.is_file()) == ["frame_0001.png", "frame_0003.png"]
    assert (dst / "frame_0001.png").read_bytes() == b"\x89PNG\r\n\x1a\n1"


def test_blend_inspect_serializes_object_material_slots(tmp_path: Path) -> None:
    """blend_inspect records object material_slots link/material and active_material_index."""
    import runpy
    from types import SimpleNamespace as NS

    def _run_inspect(slot_link: str, slot_mat_name: str | None) -> dict:
        mat_obj = NS(name=slot_mat_name, library=None) if slot_mat_name else None
        slot = NS(link=slot_link, material=mat_obj)
        mesh = NS(vertices=[], edges=[], polygons=[], uv_layers=[], color_attributes=[], materials=[NS(name="HeroMat", library=None)])
        obj = NS(
            name="SculptPiece",
            type="MESH",
            location=(0.0, 0.0, 0.5),
            rotation_euler=(0.0, 0.0, 0.0),
            scale=(1.0, 1.0, 1.0),
            modifiers=[],
            constraints=[],
            library=None,
            override_library=None,
            active_material_index=0,
            material_slots=[slot],
            keys=lambda: [],
            evaluated_get=lambda dg: NS(to_mesh=lambda: mesh, to_mesh_clear=lambda: None),
        )
        scene = NS(
            name="Scene",
            frame_start=1,
            frame_end=24,
            frame_current=1,
            render=NS(engine="CYCLES", resolution_x=320, resolution_y=240, resolution_percentage=100),
            view_layers=[NS(name="ViewLayer")],
            objects=[obj],
        )
        fake_bpy = NS(
            ops=NS(wm=NS(open_mainfile=lambda **kw: None)),
            context=NS(evaluated_depsgraph_get=lambda: NS()),
            data=NS(
                scenes=[scene],
                objects=[obj],
                meshes=[],
                materials=[],
                worlds=[],
                images=[],
                collections=[],
                actions=[],
                libraries=[],
                node_groups=[],
            ),
        )
        out_json = tmp_path / f"digest_{slot_link}_{slot_mat_name}.json"
        old_bpy = sys.modules.get("bpy")
        old_np = sys.modules.get("numpy")
        old_argv = sys.argv
        try:
            sys.modules["bpy"] = fake_bpy  # type: ignore[assignment]
            sys.modules["numpy"] = NS()  # type: ignore[assignment]
            sys.argv = ["blend_inspect.py", "--", "scene.blend", str(out_json)]
            runpy.run_path(str(TASK_ROOT / "tests/verifier/blend_inspect.py"), run_name="__main__")
        finally:
            sys.argv = old_argv
            if old_bpy is None:
                sys.modules.pop("bpy", None)
            else:
                sys.modules["bpy"] = old_bpy
            if old_np is None:
                sys.modules.pop("numpy", None)
            else:
                sys.modules["numpy"] = old_np
        return json.loads(out_json.read_text(encoding="utf-8"))

    d_data = _run_inspect("DATA", "HeroMat")
    d_empty_override = _run_inspect("OBJECT", None)
    assert d_data["objects"]["SculptPiece"]["material_slots"] == [{"link": "DATA", "material": "HeroMat"}]
    assert d_empty_override["objects"]["SculptPiece"]["material_slots"] == [{"link": "OBJECT", "material": None}]
    assert d_data != d_empty_override


def test_blend_inspect_serializes_mesh_uv_seams(tmp_path: Path) -> None:
    """blend_inspect records canonical undirected UV seam edges on editable and evaluated meshes."""
    import runpy
    from types import SimpleNamespace as NS

    def _run(use_seam: bool) -> dict:
        v0 = NS(co=NS(x=0.0, y=0.0, z=0.0))
        v1 = NS(co=NS(x=1.0, y=0.0, z=0.0))
        e0 = NS(vertices=(1, 0), use_seam=use_seam)
        mesh = NS(
            name="Torus",
            library=None,
            use_fake_user=False,
            users=1,
            vertices=[v0, v1],
            edges=[e0],
            polygons=[],
            uv_layers=[],
            color_attributes=[],
            materials=[],
        )
        obj = NS(
            name="SculptPiece",
            type="MESH",
            location=(0.0, 0.0, 0.5),
            rotation_euler=(0.0, 0.0, 0.0),
            scale=(1.0, 1.0, 1.0),
            modifiers=[],
            constraints=[],
            library=None,
            override_library=None,
            active_material_index=0,
            material_slots=[],
            keys=lambda: [],
            evaluated_get=lambda dg: NS(to_mesh=lambda: mesh, to_mesh_clear=lambda: None),
        )
        scene = NS(
            name="Scene",
            frame_start=1,
            frame_end=24,
            frame_current=1,
            render=NS(engine="CYCLES", resolution_x=320, resolution_y=240, resolution_percentage=100),
            view_layers=[NS(name="ViewLayer")],
            objects=[obj],
        )
        fake_bpy = NS(
            ops=NS(wm=NS(open_mainfile=lambda **kw: None)),
            context=NS(evaluated_depsgraph_get=lambda: NS()),
            data=NS(
                scenes=[scene],
                objects=[obj],
                meshes=[mesh],
                materials=[],
                worlds=[],
                images=[],
                collections=[],
                actions=[],
                libraries=[],
                node_groups=[],
            ),
        )
        out_json = tmp_path / f"seams_{use_seam}.json"
        old_bpy = sys.modules.get("bpy")
        old_np = sys.modules.get("numpy")
        old_argv = sys.argv
        try:
            sys.modules["bpy"] = fake_bpy  # type: ignore[assignment]
            sys.modules["numpy"] = NS()  # type: ignore[assignment]
            sys.argv = ["blend_inspect.py", "--", "scene.blend", str(out_json)]
            runpy.run_path(str(TASK_ROOT / "tests/verifier/blend_inspect.py"), run_name="__main__")
        finally:
            sys.argv = old_argv
            if old_bpy is None:
                sys.modules.pop("bpy", None)
            else:
                sys.modules["bpy"] = old_bpy
            if old_np is None:
                sys.modules.pop("numpy", None)
            else:
                sys.modules["numpy"] = old_np
        return json.loads(out_json.read_text(encoding="utf-8"))

    d0, d1 = _run(False), _run(True)
    assert d0["meshes"]["Torus"]["seam_edges"] == []
    assert d1["meshes"]["Torus"]["seam_edges"] == [[[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]]]
    assert d0 != d1


def test_blend_inspect_serializes_mesh_uv_pins(tmp_path: Path) -> None:
    """blend_inspect records per-UV-layer canonical pinned face-corner digests on editable and evaluated meshes."""
    import runpy
    from types import SimpleNamespace as NS

    def _run(pin_flags: list[bool] | None) -> dict:
        v0 = NS(co=NS(x=0.0, y=0.0, z=0.0))
        v1 = NS(co=NS(x=1.0, y=0.0, z=0.0))
        v2 = NS(co=NS(x=0.0, y=1.0, z=0.0))
        poly = NS(vertices=(0, 1, 2), loop_indices=(0, 1, 2), material_index=0)
        uv_data = [
            NS(uv=(0.0, 0.0), pin_uv=False),
            NS(uv=(1.0, 0.0), pin_uv=False),
            NS(uv=(0.0, 1.0), pin_uv=False),
        ]
        uv_layer = NS(
            name="UVMap",
            data=uv_data,
            pin=[NS(value=flag) for flag in pin_flags] if pin_flags is not None else None,
        )
        mesh = NS(
            name="Torus",
            library=None,
            use_fake_user=False,
            users=1,
            vertices=[v0, v1, v2],
            edges=[],
            polygons=[poly],
            uv_layers=[uv_layer],
            attributes={},
            color_attributes=[],
            materials=[],
        )
        obj = NS(
            name="SculptPiece",
            type="MESH",
            location=(0.0, 0.0, 0.5),
            rotation_euler=(0.0, 0.0, 0.0),
            scale=(1.0, 1.0, 1.0),
            modifiers=[],
            constraints=[],
            library=None,
            override_library=None,
            active_material_index=0,
            material_slots=[],
            keys=lambda: [],
            evaluated_get=lambda dg: NS(to_mesh=lambda: mesh, to_mesh_clear=lambda: None),
        )
        scene = NS(
            name="Scene",
            frame_start=1,
            frame_end=24,
            frame_current=1,
            render=NS(engine="CYCLES", resolution_x=320, resolution_y=240, resolution_percentage=100),
            view_layers=[NS(name="ViewLayer")],
            objects=[obj],
        )
        fake_bpy = NS(
            ops=NS(wm=NS(open_mainfile=lambda **kw: None)),
            context=NS(evaluated_depsgraph_get=lambda: NS()),
            data=NS(
                scenes=[scene],
                objects=[obj],
                meshes=[mesh],
                materials=[],
                worlds=[],
                images=[],
                collections=[],
                actions=[],
                libraries=[],
                node_groups=[],
            ),
        )
        tag = "none" if pin_flags is None else "".join("1" if f else "0" for f in pin_flags)
        out_json = tmp_path / f"uv_pins_{tag}.json"
        old_bpy = sys.modules.get("bpy")
        old_np = sys.modules.get("numpy")
        old_argv = sys.argv
        try:
            sys.modules["bpy"] = fake_bpy  # type: ignore[assignment]
            sys.modules["numpy"] = NS()  # type: ignore[assignment]
            sys.argv = ["blend_inspect.py", "--", "scene.blend", str(out_json)]
            runpy.run_path(str(TASK_ROOT / "tests/verifier/blend_inspect.py"), run_name="__main__")
        finally:
            sys.argv = old_argv
            if old_bpy is None:
                sys.modules.pop("bpy", None)
            else:
                sys.modules["bpy"] = old_bpy
            if old_np is None:
                sys.modules.pop("numpy", None)
            else:
                sys.modules["numpy"] = old_np
        return json.loads(out_json.read_text(encoding="utf-8"))

    d_missing = _run(None)
    d_unpinned = _run([False, False, False])
    d_one = _run([True, False, False])
    d_other = _run([False, True, False])
    d_all = _run([True, True, True])
    assert d_missing == d_unpinned
    assert d_unpinned["meshes"]["Torus"]["uv_pins"]["UVMap"] == {"count": 0, "sha256": None}
    assert d_one["meshes"]["Torus"]["uv_pins"]["UVMap"]["count"] == 1
    assert d_other["meshes"]["Torus"]["uv_pins"]["UVMap"]["count"] == 1
    assert d_one["meshes"]["Torus"]["uv_pins"] != d_other["meshes"]["Torus"]["uv_pins"]
    assert d_all["meshes"]["Torus"]["uv_pins"]["UVMap"]["count"] == 3
    assert d_all["objects"]["SculptPiece"]["mesh"]["uv_pins"]["UVMap"]["count"] == 3
    assert d_unpinned != d_all


def test_cycles_image_compare_preserves_color_and_alpha(tmp_path: Path) -> None:
    """Cycles image comparison rejects grayscale-vs-color and opaque-vs-transparent symmetrically."""
    import shutil
    import subprocess

    if not Path("/usr/bin/convert").is_file() or not Path("/usr/bin/compare").is_file() or not Path("/usr/bin/identify").is_file():
        pytest.skip("ImageMagick tools unavailable in /usr/bin")

    bw = tmp_path / "bw.png"
    red = tmp_path / "red.png"
    op_blk = tmp_path / "op_blk.png"
    tr_blk = tmp_path / "tr_blk.png"
    rgb_eq = tmp_path / "rgb_eq.png"
    rgba_eq = tmp_path / "rgba_eq.png"
    subprocess.run(["convert", "-size", "128x96", "gradient:black-white", f"PNG32:{bw}"], check=True)
    subprocess.run(["convert", "-size", "128x96", "gradient:black-red", f"PNG32:{red}"], check=True)
    subprocess.run(["convert", "-size", "64x64", "xc:black", f"PNG32:{op_blk}"], check=True)
    subprocess.run(["convert", "-size", "64x64", "xc:none", f"PNG32:{tr_blk}"], check=True)
    subprocess.run(["convert", "-size", "64x64", "xc:rgb(100,150,200)", f"PNG24:{rgb_eq}"], check=True)
    subprocess.run(["convert", "-size", "64x64", "xc:rgb(100,150,200)", f"PNG32:{rgba_eq}"], check=True)

    for fam in ("render_cycles", "shader_nodes", "upstream_render"):
        assert not compare.same_file(bw, red, family=fam, rel_name="out.png")[0]
        assert not compare.same_file(red, bw, family=fam, rel_name="out.png")[0]
        assert not compare.same_file(op_blk, tr_blk, family=fam, rel_name="out.png")[0]
        assert not compare.same_file(tr_blk, op_blk, family=fam, rel_name="out.png")[0]
        assert compare.same_file(rgb_eq, rgba_eq, family=fam, rel_name="out.png")[0]


def test_blend_inspect_serializes_mesh_sharp_edges(tmp_path: Path) -> None:
    """blend_inspect records canonical undirected sharp edges on editable and evaluated meshes."""
    import runpy
    from types import SimpleNamespace as NS

    def _run(use_sharp: bool) -> dict:
        v0 = NS(co=NS(x=0.0, y=0.0, z=0.0))
        v1 = NS(co=NS(x=1.0, y=0.0, z=0.0))
        e0 = NS(vertices=(1, 0), use_seam=False, use_edge_sharp=use_sharp)
        mesh = NS(
            name="Torus",
            library=None,
            use_fake_user=False,
            users=1,
            vertices=[v0, v1],
            edges=[e0],
            polygons=[],
            uv_layers=[],
            attributes={},
            color_attributes=[],
            materials=[],
        )
        obj = NS(
            name="SculptPiece",
            type="MESH",
            location=(0.0, 0.0, 0.5),
            rotation_euler=(0.0, 0.0, 0.0),
            scale=(1.0, 1.0, 1.0),
            modifiers=[],
            constraints=[],
            library=None,
            override_library=None,
            active_material_index=0,
            material_slots=[],
            keys=lambda: [],
            evaluated_get=lambda dg: NS(to_mesh=lambda: mesh, to_mesh_clear=lambda: None),
        )
        scene = NS(
            name="Scene",
            frame_start=1,
            frame_end=24,
            frame_current=1,
            render=NS(engine="CYCLES", resolution_x=320, resolution_y=240, resolution_percentage=100),
            view_layers=[NS(name="ViewLayer")],
            objects=[obj],
        )
        fake_bpy = NS(
            ops=NS(wm=NS(open_mainfile=lambda **kw: None)),
            context=NS(evaluated_depsgraph_get=lambda: NS()),
            data=NS(
                scenes=[scene],
                objects=[obj],
                meshes=[mesh],
                materials=[],
                worlds=[],
                images=[],
                collections=[],
                actions=[],
                libraries=[],
                node_groups=[],
            ),
        )
        out_json = tmp_path / f"sharp_{use_sharp}.json"
        old_bpy = sys.modules.get("bpy")
        old_np = sys.modules.get("numpy")
        old_argv = sys.argv
        try:
            sys.modules["bpy"] = fake_bpy  # type: ignore[assignment]
            sys.modules["numpy"] = NS()  # type: ignore[assignment]
            sys.argv = ["blend_inspect.py", "--", "scene.blend", str(out_json)]
            runpy.run_path(str(TASK_ROOT / "tests/verifier/blend_inspect.py"), run_name="__main__")
        finally:
            sys.argv = old_argv
            if old_bpy is None:
                sys.modules.pop("bpy", None)
            else:
                sys.modules["bpy"] = old_bpy
            if old_np is None:
                sys.modules.pop("numpy", None)
            else:
                sys.modules["numpy"] = old_np
        return json.loads(out_json.read_text(encoding="utf-8"))

    d0, d1 = _run(False), _run(True)
    assert d0["meshes"]["Torus"]["sharp_edges"] == []
    assert d1["meshes"]["Torus"]["sharp_edges"] == [[[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]]]
    assert d1["objects"]["SculptPiece"]["mesh"]["sharp_edges"] == [[[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]]]
    assert d0 != d1


def test_run_stage_supervised_reaps_descendants_and_delivers_eof(tmp_path: Path) -> None:
    """Timed-out stage kills background descendants and promptly closes stdout pipe."""
    import os
    import select
    import subprocess
    import time

    from verifier.harness import run_stage_supervised

    pid_file = tmp_path / "bg.pid"
    script = tmp_path / "hang.sh"
    script.write_text(
        f"#!/bin/bash\n(sleep 30) &\necho $! > {pid_file}\nsleep 30\n",
        encoding="utf-8",
    )
    r_fd, w_fd = os.pipe()
    try:
        with pytest.raises(subprocess.TimeoutExpired):
            run_stage_supervised(["bash", str(script)], timeout=0.25, stdout=w_fd, stderr=w_fd)
    finally:
        os.close(w_fd)
    t0 = time.monotonic()
    ready, _, _ = select.select([r_fd], [], [], 2.0)
    assert ready, "stdout pipe did not reach EOF after stage timeout"
    assert os.read(r_fd, 64) == b""
    assert time.monotonic() - t0 < 2.0
    os.close(r_fd)
    if pid_file.is_file():
        bg_pid = int(pid_file.read_text(encoding="utf-8").strip())
        with pytest.raises(ProcessLookupError):
            os.kill(bg_pid, 0)


def test_obj_mtl_ply_independent_declaration_order(tmp_path: Path) -> None:
    """OBJ stream order, MTL unique property order, and PLY property order are compared semantically."""
    import struct

    # OBJ: swapped vn and vt blocks before identical face
    obj_a = tmp_path / "a.obj"
    obj_b = tmp_path / "b.obj"
    obj_bad = tmp_path / "bad.obj"
    obj_a.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nvt 0 0\nvt 1 0\nvt 0 1\nvn 0 0 1\nf 1/1/1 2/2/1 3/3/1\n")
    obj_b.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nvn 0 0 1\nvt 0 0\nvt 1 0\nvt 0 1\nf 1/1/1 2/2/1 3/3/1\n")
    obj_bad.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nvn 0 0 1\nvt 0 0\nvt 1 0\nvt 0 1\nf 1/1/1 3/3/1 2/2/1\n")
    assert compare.same_file(obj_a, obj_b, family="io_3d", rel_name="a.obj")[0]
    assert not compare.same_file(obj_a, obj_bad, family="io_3d", rel_name="a.obj")[0]

    # MTL: swapped unique Kd / Ks
    mtl_a = tmp_path / "a.mtl"
    mtl_b = tmp_path / "b.mtl"
    mtl_bad = tmp_path / "bad.mtl"
    mtl_a.write_text("newmtl Mat\nKd 0.2 0.6 0.3\nKs 0.5 0.5 0.5\nillum 2\n")
    mtl_b.write_text("newmtl Mat\nKs 0.5 0.5 0.5\nKd 0.2 0.6 0.3\nillum 2\n")
    mtl_bad.write_text("newmtl Mat\nKs 0.5 0.5 0.5\nKd 0.9 0.6 0.3\nillum 2\n")
    assert compare.same_file(mtl_a, mtl_b, family="io_3d", rel_name="a.mtl")[0]
    assert not compare.same_file(mtl_a, mtl_bad, family="io_3d", rel_name="a.mtl")[0]

    # PLY ASCII: xyz vs yxz with permuted vertex columns
    ply_a = tmp_path / "a.ply"
    ply_b = tmp_path / "b.ply"
    ply_bad = tmp_path / "bad.ply"
    ply_a.write_text(
        "ply\nformat ascii 1.0\nelement vertex 3\nproperty float x\nproperty float y\nproperty float z\n"
        "element face 1\nproperty list uchar int vertex_indices\nend_header\n"
        "1.0 2.0 3.0\n4.0 5.0 6.0\n7.0 8.0 9.0\n3 0 1 2\n"
    )
    ply_b.write_text(
        "ply\nformat ascii 1.0\nelement vertex 3\nproperty float y\nproperty float x\nproperty float z\n"
        "element face 1\nproperty list uchar int vertex_indices\nend_header\n"
        "2.0 1.0 3.0\n5.0 4.0 6.0\n8.0 7.0 9.0\n3 0 1 2\n"
    )
    ply_bad.write_text(
        "ply\nformat ascii 1.0\nelement vertex 3\nproperty float y\nproperty float x\nproperty float z\n"
        "element face 1\nproperty list uchar int vertex_indices\nend_header\n"
        "1.0 2.0 3.0\n4.0 5.0 6.0\n7.0 8.0 9.0\n3 0 1 2\n"
    )
    assert compare.same_file(ply_a, ply_b, family="io_3d", rel_name="a.ply")[0]
    assert not compare.same_file(ply_a, ply_bad, family="io_3d", rel_name="a.ply")[0]

    # PLY Binary little-endian: xyz vs yxz with permuted floats
    bply_a = tmp_path / "ba.ply"
    bply_b = tmp_path / "bb.ply"
    ha = (
        b"ply\nformat binary_little_endian 1.0\nelement vertex 2\n"
        b"property float x\nproperty float y\nproperty float z\nend_header\n"
    )
    hb = (
        b"ply\nformat binary_little_endian 1.0\nelement vertex 2\n"
        b"property float y\nproperty float x\nproperty float z\nend_header\n"
    )
    bply_a.write_bytes(ha + struct.pack("<6f", 1.0, 2.0, 3.0, 4.0, 5.0, 6.0))
    bply_b.write_bytes(hb + struct.pack("<6f", 2.0, 1.0, 3.0, 5.0, 4.0, 6.0))
    assert compare.same_file(bply_a, bply_b, family="io_3d", rel_name="ba.ply")[0]


def test_gltf_glb_and_bin_independent_buffer_packing(tmp_path: Path) -> None:
    """Swapped glTF/GLB bufferView offsets pass when logical accessors match, and fail on value edits."""
    import struct

    pos_bytes = struct.pack("<9f", 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0)
    nrm_bytes = struct.pack("<9f", 0.0, 0.0, 1.0, 0.0, 0.0, 1.0, 0.0, 0.0, 1.0)
    nrm_bad = struct.pack("<9f", 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 1.0)

    def _make_doc(pos_off: int, nrm_off: int, uri: str | None) -> dict:
        buf_entry: dict[str, object] = {"byteLength": 72}
        if uri is not None:
            buf_entry["uri"] = uri
        return {
            "asset": {"version": "2.0"},
            "buffers": [buf_entry],
            "bufferViews": [
                {"buffer": 0, "byteOffset": pos_off, "byteLength": 36},
                {"buffer": 0, "byteOffset": nrm_off, "byteLength": 36},
            ],
            "accessors": [
                {"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"},
                {"bufferView": 1, "componentType": 5126, "count": 3, "type": "VEC3"},
            ],
            "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "NORMAL": 1}}]}],
        }

    def _pack_glb(doc: dict, raw_bin: bytes) -> bytes:
        j = json.dumps(doc, separators=(",", ":")).encode("utf-8")
        j += b" " * ((4 - (len(j) % 4)) % 4)
        b = raw_bin + b"\x00" * ((4 - (len(raw_bin) % 4)) % 4)
        total = 12 + 8 + len(j) + 8 + len(b)
        return struct.pack("<3I", 0x46546C67, 2, total) + struct.pack("<I4s", len(j), b"JSON") + j + struct.pack("<I4s", len(b), b"BIN\x00") + b

    dir_a, dir_b, dir_bad = tmp_path / "A", tmp_path / "B", tmp_path / "BAD"
    for d in (dir_a, dir_b, dir_bad):
        d.mkdir()
    (dir_a / "a.glb").write_bytes(_pack_glb(_make_doc(0, 36, None), pos_bytes + nrm_bytes))
    (dir_b / "a.glb").write_bytes(_pack_glb(_make_doc(36, 0, None), nrm_bytes + pos_bytes))
    (dir_bad / "a.glb").write_bytes(_pack_glb(_make_doc(36, 0, None), nrm_bad + pos_bytes))

    (dir_a / "a.gltf").write_text(json.dumps(_make_doc(0, 36, "a.bin")))
    (dir_a / "a.bin").write_bytes(pos_bytes + nrm_bytes)
    (dir_b / "a.gltf").write_text(json.dumps(_make_doc(36, 0, "a.bin")))
    (dir_b / "a.bin").write_bytes(nrm_bytes + pos_bytes)
    (dir_bad / "a.gltf").write_text(json.dumps(_make_doc(36, 0, "a.bin")))
    (dir_bad / "a.bin").write_bytes(nrm_bad + pos_bytes)

    for fn in ("a.glb", "a.gltf", "a.bin"):
        assert compare.same_file(dir_a / fn, dir_b / fn, family="io_3d", rel_name=fn)[0], fn
        assert not compare.same_file(dir_a / fn, dir_bad / fn, family="io_3d", rel_name=fn)[0], fn

    # Null optional offset / bad stride must reject cleanly without raising TypeError/ValueError
    dir_null = tmp_path / "NULL_OFF"
    dir_null.mkdir()
    doc_null = _make_doc(36, 0, "a.bin")
    doc_null["accessors"][0]["byteOffset"] = None
    (dir_null / "a.gltf").write_text(json.dumps(doc_null))
    (dir_null / "a.bin").write_bytes(nrm_bytes + pos_bytes)
    doc_null_glb = _make_doc(36, 0, None)
    doc_null_glb["accessors"][0]["byteOffset"] = None
    (dir_null / "a.glb").write_bytes(_pack_glb(doc_null_glb, nrm_bytes + pos_bytes))
    for fn in ("a.glb", "a.gltf", "a.bin"):
        ok, _ = compare.same_file(dir_a / fn, dir_null / fn, family="io_3d", rel_name=fn)
        assert not ok, f"null byteOffset should fail cleanly for {fn}"

    dir_stride = tmp_path / "BAD_STRIDE"
    dir_stride.mkdir()
    doc_stride = _make_doc(36, 0, "a.bin")
    doc_stride["bufferViews"][0]["byteStride"] = "12"
    (dir_stride / "a.gltf").write_text(json.dumps(doc_stride))
    (dir_stride / "a.bin").write_bytes(nrm_bytes + pos_bytes)
    assert not compare.same_file(dir_a / "a.gltf", dir_stride / "a.gltf", family="io_3d", rel_name="a.gltf")[0]
    assert not compare.same_file(dir_a / "a.bin", dir_stride / "a.bin", family="io_3d", rel_name="a.bin")[0]

    # Invalid / zero / missing / undersized / oversized buffer byteLength must fail in both GLB and glTF
    for tag, bad_len in (("zero", 0), ("under", 36), ("over", 999), ("missing", None)):
        d_bl = tmp_path / f"BL_{tag}"
        d_bl.mkdir()
        d_gltf = _make_doc(36, 0, "a.bin")
        d_glb = _make_doc(36, 0, None)
        if bad_len is None:
            d_gltf["buffers"][0].pop("byteLength")
            d_glb["buffers"][0].pop("byteLength")
        else:
            d_gltf["buffers"][0]["byteLength"] = bad_len
            d_glb["buffers"][0]["byteLength"] = bad_len
        (d_bl / "a.gltf").write_text(json.dumps(d_gltf))
        (d_bl / "a.bin").write_bytes(nrm_bytes + pos_bytes)
        (d_bl / "a.glb").write_bytes(_pack_glb(d_glb, nrm_bytes + pos_bytes))
        for fn in ("a.glb", "a.gltf", "a.bin"):
            assert not compare.same_file(dir_a / fn, d_bl / fn, family="io_3d", rel_name=fn)[0], f"{tag}/{fn}"

    # 32-byte aligned external .bin passes both .gltf and .bin dispatch; excess GLB padding still fails
    d_pad = tmp_path / "ALIGNED_EXT"
    d_pad.mkdir()
    (d_pad / "a.gltf").write_text(json.dumps(_make_doc(0, 36, "a.bin")))
    (d_pad / "a.bin").write_bytes(pos_bytes + nrm_bytes + b"\x00" * 24)
    (d_pad / "a.glb").write_bytes(_pack_glb(_make_doc(0, 36, None), pos_bytes + nrm_bytes + b"\x00" * 24))
    assert compare.same_file(dir_a / "a.gltf", d_pad / "a.gltf", family="io_3d", rel_name="a.gltf")[0]
    assert compare.same_file(dir_a / "a.bin", d_pad / "a.bin", family="io_3d", rel_name="a.bin")[0]
    assert not compare.same_file(dir_a / "a.glb", d_pad / "a.glb", family="io_3d", rel_name="a.glb")[0]


def test_blend_inspect_serializes_smooth_faces_camera_optics_and_light_shadow(tmp_path: Path) -> None:
    """blend_inspect catches changes to polygon smooth shading, camera optics/DOF rotation, and light shadow/bounces."""
    import runpy
    from types import SimpleNamespace as NS

    def _run(smooth: bool, sensor_h: float, ap_rot: float, use_shadow: bool, max_bounces: int) -> dict:
        v0, v1, v2 = NS(co=NS(x=0.0, y=0.0, z=0.0)), NS(co=NS(x=1.0, y=0.0, z=0.0)), NS(co=NS(x=0.0, y=1.0, z=0.0))
        poly = NS(vertices=(0, 1, 2), loop_indices=(0, 1, 2), material_index=0, use_smooth=smooth)
        mesh = NS(
            name="Torus",
            library=None,
            use_fake_user=False,
            users=1,
            vertices=[v0, v1, v2],
            edges=[],
            polygons=[poly],
            uv_layers=[],
            attributes={},
            color_attributes=[],
            materials=[],
        )
        m_obj = NS(
            name="SculptPiece",
            type="MESH",
            location=(0.0, 0.0, 0.5),
            rotation_euler=(0.0, 0.0, 0.0),
            scale=(1.0, 1.0, 1.0),
            modifiers=[],
            constraints=[],
            library=None,
            override_library=None,
            active_material_index=0,
            material_slots=[],
            keys=lambda: [],
            evaluated_get=lambda dg: NS(to_mesh=lambda: mesh, to_mesh_clear=lambda: None),
        )
        c_obj = NS(
            name="Camera",
            type="CAMERA",
            location=(0.0, -5.0, 1.0),
            rotation_euler=(0.0, 0.0, 0.0),
            scale=(1.0, 1.0, 1.0),
            modifiers=[],
            constraints=[],
            library=None,
            override_library=None,
            active_material_index=0,
            material_slots=[],
            keys=lambda: [],
            evaluated_get=lambda dg: NS(),
            data=NS(
                type="PERSP",
                lens=50.0,
                ortho_scale=6.0,
                shift_x=0.0,
                shift_y=0.0,
                sensor_fit="AUTO",
                sensor_width=36.0,
                sensor_height=sensor_h,
                clip_start=0.1,
                clip_end=100.0,
                dof=NS(use_dof=False, focus_distance=10.0, focus_object=None, aperture_fstop=2.8, aperture_blades=0, aperture_ratio=1.0, aperture_rotation=ap_rot),
            ),
        )
        l_obj = NS(
            name="Light",
            type="LIGHT",
            location=(2.0, 2.0, 4.0),
            rotation_euler=(0.0, 0.0, 0.0),
            scale=(1.0, 1.0, 1.0),
            modifiers=[],
            constraints=[],
            library=None,
            override_library=None,
            active_material_index=0,
            material_slots=[],
            keys=lambda: [],
            evaluated_get=lambda dg: NS(),
            data=NS(
                type="POINT",
                energy=100.0,
                color=(1.0, 1.0, 1.0),
                shadow_soft_size=0.25,
                use_shadow=use_shadow,
                cycles=NS(max_bounces=max_bounces),
                use_nodes=False,
                node_tree=None,
            ),
        )
        scene = NS(
            name="Scene",
            frame_start=1,
            frame_end=24,
            frame_current=1,
            render=NS(engine="CYCLES", resolution_x=320, resolution_y=240, resolution_percentage=100),
            view_layers=[NS(name="ViewLayer")],
            objects=[m_obj, c_obj, l_obj],
            camera=c_obj,
        )
        fake_bpy = NS(
            ops=NS(wm=NS(open_mainfile=lambda **kw: None)),
            context=NS(evaluated_depsgraph_get=lambda: NS()),
            data=NS(
                scenes=[scene],
                objects=[m_obj, c_obj, l_obj],
                meshes=[mesh],
                materials=[],
                worlds=[],
                images=[],
                collections=[],
                actions=[],
                libraries=[],
                node_groups=[],
            ),
        )
        out_json = tmp_path / f"optics_{smooth}_{sensor_h}_{ap_rot}_{use_shadow}_{max_bounces}.json"
        old_bpy = sys.modules.get("bpy")
        old_np = sys.modules.get("numpy")
        old_argv = sys.argv
        try:
            sys.modules["bpy"] = fake_bpy  # type: ignore[assignment]
            sys.modules["numpy"] = NS()  # type: ignore[assignment]
            sys.argv = ["blend_inspect.py", "--", "scene.blend", str(out_json)]
            runpy.run_path(str(TASK_ROOT / "tests/verifier/blend_inspect.py"), run_name="__main__")
        finally:
            sys.argv = old_argv
            if old_bpy is None:
                sys.modules.pop("bpy", None)
            else:
                sys.modules["bpy"] = old_bpy
            if old_np is None:
                sys.modules.pop("numpy", None)
            else:
                sys.modules["numpy"] = old_np
        return json.loads(out_json.read_text(encoding="utf-8"))

    base = _run(False, 24.0, 0.0, True, 1024)
    assert base != _run(True, 24.0, 0.0, True, 1024)
    assert base != _run(False, 10.0, 0.0, True, 1024)
    assert base != _run(False, 24.0, 1.0, True, 1024)
    assert base != _run(False, 24.0, 0.0, False, 1024)
    assert base != _run(False, 24.0, 0.0, True, 0)


def test_cycles_full_resolution_rejects_flat_checker_and_ordinary_rejects_gray_vs_red(tmp_path: Path) -> None:
    """Full-res Cycles check catches flat checker replacement; ordinary check rejects gray vs red symmetrically."""
    import subprocess

    if not Path("/usr/bin/convert").is_file() or not Path("/usr/bin/compare").is_file() or not Path("/usr/bin/identify").is_file():
        pytest.skip("ImageMagick tools unavailable in /usr/bin")

    chk = tmp_path / "chk.png"
    flat = tmp_path / "flat.png"
    subprocess.run(
        ["convert", "-size", "128x96", "pattern:checkerboard", "-scale", "200%", "-crop", "128x96+0+0", "+repage", f"PNG24:{chk}"],
        check=True,
    )
    subprocess.run(["convert", "-size", "128x96", "xc:rgb(128,128,128)", f"PNG24:{flat}"], check=True)
    for fam in ("render_cycles", "shader_nodes", "upstream_render"):
        ok, detail = compare.same_file(chk, flat, family=fam, rel_name="out.png")
        assert not ok, f"{fam} should reject flat replacement of checker ({detail})"

    gray = tmp_path / "gray.png"
    red = tmp_path / "red.png"
    subprocess.run(["convert", "-size", "64x48", "gradient:black-white", "-depth", "8", str(gray)], check=True)
    subprocess.run(["convert", "-size", "64x48", "gradient:black-red", "-depth", "8", str(red)], check=True)
    assert not compare.same_file(gray, red, family="io_media", rel_name="out.png")[0]
    assert not compare.same_file(red, gray, family="io_media", rel_name="out.png")[0]


def test_helper_non_utf8_and_timeout_process_group_cleanup() -> None:
    """_run_as_helper handles non-UTF-8 output bytes and reaps child process groups on timeout."""
    res_bytes = compare._run_as_helper(
        [sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'ok\\xff\\xfe\\n'); sys.stderr.buffer.write(b'\\xa9err\\n')"],
        timeout=10,
    )
    assert res_bytes.returncode == 0
    assert "ok" in res_bytes.stdout and "err" in res_bytes.stderr

    res_to = compare._run_as_helper(
        [sys.executable, "-c", "import subprocess, time; subprocess.Popen(['sleep', '30']); time.sleep(30)"],
        timeout=0.3,
    )
    assert res_to.returncode == 124
    assert "timeout" in res_to.stderr.lower()


def test_gltf_external_buffer_isolation_and_strict_validation(tmp_path: Path) -> None:
    """External glTF buffers reject traversal/oversized URIs, and strict glTF checks catch invalid bindings while allowing accessor renumbering."""
    import struct

    # 1. Path traversal & 260-char URI rejected without crashing
    (tmp_path / "sentinel").write_bytes(b"SECRET" * 10)
    case_dir = tmp_path / "case"
    case_dir.mkdir()
    assert compare._load_gltf_external_buffers({"buffers": [{"uri": "../sentinel", "byteLength": 12}]}, case_dir) is None
    assert compare._load_gltf_external_buffers({"buffers": [{"uri": "x" * 260 + ".bin", "byteLength": 12}]}, case_dir) is None

    # 2. Semantic accessor index swap passes on GLB & separate glTF/BIN
    pos_bytes = struct.pack("<9f", 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0)
    idx_bytes = struct.pack("<3H2x", 0, 1, 2)  # padded to 8 bytes for 4-byte alignment

    def _make_doc(swap: bool, *, omit_buf: bool = False, bad_target: bool = False, misalign: bool = False) -> tuple[dict, bytes]:
        if not swap:
            buf = pos_bytes + idx_bytes
            bv0 = {"buffer": 0, "byteOffset": 0, "byteLength": 36, "target": 34962}
            bv1 = {"buffer": 0, "byteOffset": 36, "byteLength": 6, "target": 34963}
            accs = [
                {"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"},
                {"bufferView": 1, "componentType": 5123, "count": 3, "type": "SCALAR"},
            ]
            prim = {"attributes": {"POSITION": 0}, "indices": 1}
        else:
            pad = b"\x00" if misalign else b""
            buf = idx_bytes + pad + pos_bytes
            bv0 = {"buffer": 0, "byteOffset": 0, "byteLength": 6, "target": 34963}
            bv1 = {"byteOffset": 8 + (1 if misalign else 0), "byteLength": 36, "target": 34963 if bad_target else 34962}
            if not omit_buf:
                bv1["buffer"] = 0
            accs = [
                {"bufferView": 0, "componentType": 5123, "count": 3, "type": "SCALAR"},
                {"bufferView": 1, "componentType": 5126, "count": 3, "type": "VEC3"},
            ]
            prim = {"attributes": {"POSITION": 1}, "indices": 0}
        doc = {
            "asset": {"version": "2.0"},
            "buffers": [{"byteLength": len(buf), "uri": "a.bin"}],
            "bufferViews": [bv0, bv1],
            "accessors": accs,
            "meshes": [{"primitives": [prim]}],
        }
        return doc, buf

    def _glb(doc: dict, buf: bytes) -> bytes:
        d = {**doc, "buffers": [{"byteLength": len(buf)}]}
        jb = json.dumps(d).encode("utf-8")
        jb += b" " * ((4 - len(jb) % 4) % 4)
        bb = buf + b"\x00" * ((4 - len(buf) % 4) % 4)
        return (
            struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(jb) + 8 + len(bb))
            + struct.pack("<I4s", len(jb), b"JSON") + jb
            + struct.pack("<I4s", len(bb), b"BIN\x00") + bb
        )

    doc_a, buf_a = _make_doc(False)
    doc_swap, buf_swap = _make_doc(True)
    ga, gb = tmp_path / "a.glb", tmp_path / "b.glb"
    ga.write_bytes(_glb(doc_a, buf_a))
    gb.write_bytes(_glb(doc_swap, buf_swap))
    assert compare.same_file(ga, gb, family="io_3d")[0]

    # Separate glTF + BIN with swapped accessor indices also passes
    da, db = tmp_path / "sep_a", tmp_path / "sep_b"
    da.mkdir(); db.mkdir()
    (da / "a.gltf").write_text(json.dumps(doc_a))
    (da / "a.bin").write_bytes(buf_a)
    (db / "a.gltf").write_text(json.dumps(doc_swap))
    (db / "a.bin").write_bytes(buf_swap)
    assert compare.same_file(da / "a.gltf", db / "a.gltf", family="io_3d")[0]
    assert compare.same_file(da / "a.bin", db / "a.bin", family="io_3d")[0]

    # Invalid buffer bindings must FAIL
    for kwargs in ({"omit_buf": True}, {"bad_target": True}, {"misalign": True}):
        doc_bad, buf_bad = _make_doc(True, **kwargs)
        gb.write_bytes(_glb(doc_bad, buf_bad))
        assert not compare.same_file(ga, gb, family="io_3d")[0], f"Expected failure for {kwargs}"


def test_obj_local_renumbering_and_smoothing_off_equivalence() -> None:
    """Equivalent OBJ UV/normal table renumbering and `s 0`/`s off` match; broken bindings fail."""
    base = "v 0 0 0\nv 1 0 0\nv 0 1 0\nvt 0 0\nvt 1 0\nvt 0 1\ns 0\nf 1/1 2/2 3/3\n"
    remapped = "v 0 0 0\nv 1 0 0\nv 0 1 0\nvt 0 0\nvt 0 1\nvt 1 0\ns off\nf 1/1 2/3 3/2\n"
    broken = "v 0 0 0\nv 1 0 0\nv 0 1 0\nvt 0 0\nvt 0 1\nvt 1 0\ns off\nf 1/1 2/2 3/3\n"
    assert compare._compare_obj_text(base, remapped)[0]
    assert not compare._compare_obj_text(base, broken)[0]


def test_mask_log_normalizes_timing_formats_and_preserves_basenames() -> None:
    """Clock-form and unit-suffixed elapsed timings normalize identically while keeping saved basenames."""
    a = "Saved: '/tmp/out_a/frame_0001.png'\n Time: 00:01.27 (Saving: 00:00.01)\nBlender quit\n"
    b = "Saved: '/tmp/out_b/frame_0001.png'\n Time: 2.44 sec (Saving: 0.03 sec)\nBlender quit\n"
    c = "Saved: '/tmp/out_b/frame_0002.png'\n Time: 2.44s (Saving: 0.03s)\nBlender quit\n"
    assert compare.mask_log(a) == compare.mask_log(b)
    assert compare.mask_log(a) != compare.mask_log(c)
    assert "frame_0001.png" in compare.mask_log(a)
    # Leading wall-clock timestamps (e.g. glTF exporter logger) normalize identically
    g1 = "03:40:40 | INFO: Finished glTF 2.0 export in 0.0057 s\n"
    g2 = "03:40:42 | INFO: Finished glTF 2.0 export in 0.0091 s\n"
    assert compare.mask_log(g1) == compare.mask_log(g2)


def test_blend_inspect_node_texture_defaults_and_fcurve_handles(tmp_path: Path) -> None:
    """blend_inspect serializes texture node defaults, linked input fallbacks, and F-Curve handles."""
    import runpy
    from types import SimpleNamespace as NS

    def _run(checker_scale: float, base_col: tuple[float, ...], handle_y: float) -> dict:
        tex_scale = NS(name="Scale", identifier="Scale", is_linked=False, default_value=checker_scale)
        tex_node = NS(name="Checker Texture", type="TEX_CHECKER", mute=False, inputs=[tex_scale])
        bc_in = NS(name="Base Color", identifier="Base Color", is_linked=True, default_value=base_col)
        bsdf = NS(name="Principled BSDF", type="BSDF_PRINCIPLED", mute=False, inputs=[bc_in])
        link = NS(
            from_node=tex_node,
            from_socket=NS(name="Color", identifier="Color"),
            to_node=bsdf,
            to_socket=bc_in,
        )
        mat = NS(name="HeroMat", use_nodes=True, library=None, node_tree=NS(nodes=[tex_node, bsdf], links=[link]))
        kp = NS(co=(1.0, 0.0), handle_left=(0.5, handle_y), handle_right=(1.5, 0.0), interpolation="BEZIER")
        fc = NS(data_path="location", array_index=0, keyframe_points=[kp], modifiers=[])
        act = NS(name="Act", fcurves=[fc])
        scene = NS(
            name="Scene",
            frame_start=1,
            frame_end=10,
            frame_current=1,
            camera=None,
            render=NS(engine="CYCLES", resolution_x=64, resolution_y=48, resolution_percentage=100),
            view_layers=[],
            objects=[],
        )
        fake_bpy = NS(
            ops=NS(wm=NS(open_mainfile=lambda **kw: None)),
            context=NS(evaluated_depsgraph_get=lambda: None),
            data=NS(scenes=[scene], objects=[], meshes=[], materials=[mat], worlds=[], images=[], collections=[], actions=[act], libraries=[], node_groups=[]),
        )
        out_json = tmp_path / f"nt_{checker_scale}_{base_col[0]}_{handle_y}.json"
        old_bpy, old_np, old_argv = sys.modules.get("bpy"), sys.modules.get("numpy"), sys.argv
        try:
            sys.modules["bpy"] = fake_bpy  # type: ignore[assignment]
            sys.modules["numpy"] = NS()  # type: ignore[assignment]
            sys.argv = ["blend_inspect.py", "--", "scene.blend", str(out_json)]
            runpy.run_path(str(TASK_ROOT / "tests/verifier/blend_inspect.py"), run_name="__main__")
        finally:
            sys.argv = old_argv
            if old_bpy is None:
                sys.modules.pop("bpy", None)
            else:
                sys.modules["bpy"] = old_bpy
            if old_np is None:
                sys.modules.pop("numpy", None)
            else:
                sys.modules["numpy"] = old_np
        return json.loads(out_json.read_text(encoding="utf-8"))

    base = _run(5.0, (0.8, 0.2, 0.1, 1.0), 0.25)
    assert base != _run(0.0, (0.8, 0.2, 0.1, 1.0), 0.25)
    assert base != _run(5.0, (0.1, 0.2, 0.1, 1.0), 0.25)
    assert base != _run(5.0, (0.8, 0.2, 0.1, 1.0), 2.5)


def test_video_compare_rejects_extra_streams_and_default_swap(tmp_path: Path) -> None:
    """video_compare rejects unexpected audio streams and non-matching default playback streams."""
    np = pytest.importorskip("numpy")
    from verifier import video_compare

    a = tmp_path / "a.mp4"
    b = tmp_path / "b.mp4"
    a.write_bytes(b"ref")
    b.write_bytes(b"cand")
    dummy_frames = np.zeros((2, 64, 96, 3), dtype=np.float32)

    base_meta = {
        "codec": "h264", "width": 96, "height": 64, "r_frame_rate": "24/1",
        "sample_aspect_ratio": "1:1", "display_aspect_ratio": "3:2",
        "duration": 0.0833, "format_duration": 0.0833,
        "format": "mov,mp4", "major_brand": "isom", "compatible_brands": "isom",
        "v_index": 0, "a_index": None,
        "n_video": 1, "n_audio": 0, "n_other": 0,
    }

    def fake_probe_extra_audio(p: str):
        if p.endswith("a.mp4"):
            return dict(base_meta)
        return {**base_meta, "n_audio": 1, "a_index": 1, "format_duration": 2.0}

    with (
        patch.object(video_compare, "_probe_video", side_effect=fake_probe_extra_audio),
        patch.object(video_compare, "_probe_frame_pts", return_value=([0.0, 0.0417], 0.0417)),
        patch.object(video_compare, "_decode_rgb_frames", return_value=dummy_frames),
        patch.object(video_compare, "_decode_audio_pcm", return_value=np.zeros(1600, dtype=np.float32)),
    ):
        res = video_compare.compare_video(str(a), str(b))
        assert not res["ok"] and "inventory" in res["detail"].lower()

    def fake_probe_two_video(p: str):
        if p.endswith("a.mp4"):
            return dict(base_meta)
        return {**base_meta, "n_video": 2, "v_index": 1}

    with (
        patch.object(video_compare, "_probe_video", side_effect=fake_probe_two_video),
        patch.object(video_compare, "_probe_frame_pts", return_value=([0.0, 0.0417], 0.0417)),
        patch.object(video_compare, "_decode_rgb_frames", return_value=dummy_frames),
    ):
        res2 = video_compare.compare_video(str(a), str(b))
        assert not res2["ok"] and "inventory" in res2["detail"].lower()


def test_obj_vertex_sharing_and_context_face_reordering() -> None:
    """OBJ comparison rejects split/disconnected faces while allowing reordered faces in equivalent contexts."""
    connected = (
        "o Mesh\ns off\n"
        "v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\n"
        "vt 0 0\nvt 1 0\nvt 1 1\nvt 0 1\n"
        "f 1/1 2/2 3/3\nf 1/1 3/3 4/4\n"
    )
    # Valid vertex/UV remap + reordered faces + cyclic corner rotation -> PASS
    reordered_remapped = (
        "o Mesh\ns 0\n"
        "v 0 1 0\nv 1 1 0\nv 1 0 0\nv 0 0 0\n"
        "vt 0 1\nvt 1 1\nvt 1 0\nvt 0 0\n"
        "f 2/2 1/1 4/4\nf 3/3 2/2 4/4\n"
    )
    assert compare._compare_obj_text(connected, reordered_remapped)[0]

    # Disconnected / split shared vertices -> MUST FAIL
    split_verts = (
        "o Mesh\ns off\n"
        "v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nv 0 0 0\nv 1 1 0\n"
        "vt 0 0\nvt 1 0\nvt 1 1\nvt 0 1\n"
        "f 1/1 2/2 3/3\nf 5/1 6/3 4/4\n"
    )
    assert not compare._compare_obj_text(connected, split_verts)[0]

    # Reordered face with reversed winding -> MUST FAIL
    flipped_winding = (
        "o Mesh\ns off\n"
        "v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\n"
        "vt 0 0\nvt 1 0\nvt 1 1\nvt 0 1\n"
        "f 1/1 4/4 3/3\nf 1/1 2/2 3/3\n"
    )
    assert not compare._compare_obj_text(connected, flipped_winding)[0]

    # Combined face reordering + rounding-boundary decimal formatting (e.g. 3.795495 vs 3.79550) -> MUST PASS
    import math

    verts = []
    for i in range(24):
        u = 2.0 * math.pi * i / 24
        for j in range(12):
            v = 2.0 * math.pi * j / 12
            r = 1.0 + 0.25 * math.cos(v)
            verts.append((3.0 + r * math.cos(u), 6.0 + r * math.sin(u), 0.25 * math.sin(v)))

    faces_major = [
        (i * 12 + j + 1, ((i + 1) % 24) * 12 + j + 1, ((i + 1) % 24) * 12 + (j + 1) % 12 + 1, i * 12 + (j + 1) % 12 + 1)
        for i in range(24)
        for j in range(12)
    ]
    faces_minor = [
        (i * 12 + j + 1, ((i + 1) % 24) * 12 + j + 1, ((i + 1) % 24) * 12 + (j + 1) % 12 + 1, i * 12 + (j + 1) % 12 + 1)
        for j in range(12)
        for i in range(24)
    ]

    def _fmt_torus(dec: int, flist: list[tuple[int, int, int, int]]) -> str:
        lines = ["o Torus", "s off"]
        for x, y, z in verts:
            lines.append(f"v {x:.{dec}f} {y:.{dec}f} {z:.{dec}f}")
        for a, b, c, d in flist:
            lines.append(f"f {a} {b} {c} {d}")
        return "\n".join(lines) + "\n"

    t6_major = _fmt_torus(6, faces_major)
    t5_minor = _fmt_torus(5, faces_minor)
    t5_rev = _fmt_torus(5, list(reversed(faces_major)))
    assert compare._compare_obj_text(t6_major, t5_minor)[0]
    assert compare._compare_obj_text(t6_major, t5_rev)[0]


def test_file_producing_case_rejects_boilerplate_only_stub_credit(tmp_path: Path) -> None:
    """Startup/quit boilerplate earns zero credit when primary files are missing or wrong, yet mismatches still penalize."""
    import stat
    from verifier import grade

    cases = tmp_path / "cases"
    gold_dir = tmp_path / "gold_bin"
    cand_dir = tmp_path / "cand_root"
    gold_dir.mkdir()
    (cand_dir / "bin").mkdir(parents=True)
    gold_exe = gold_dir / "blender"
    cand_exe = cand_dir / "bin" / "blender"

    # Gold writes result.json + generic Blender banner/quit; candidate writes nothing (or wrong file) with same banner/quit
    gold_exe.write_text(
        "#!/bin/sh\n"
        "echo 'Blender 4.3.2 (hash unknown built 2022-01-01 05:00:00)'\n"
        "echo '{\"v\": 8}' > result.json\n"
        "echo 'Blender quit'\n"
    )
    gold_exe.chmod(gold_exe.stat().st_mode | stat.S_IXUSR)

    cand_exe.write_text(
        "#!/bin/sh\n"
        "echo 'Blender 4.3.2 (hash unknown built 2022-01-01 05:00:00)'\n"
        "echo 'Blender quit'\n"
    )
    cand_exe.chmod(cand_exe.stat().st_mode | stat.S_IXUSR)

    # Create minimal 1-case per expected family layout by monkeypatching EXPECTED_FAMILIES
    cdir = cases / "modifiers_gen" / "array"
    cdir.mkdir(parents=True)
    (cdir / "cmd").write_text('"$BLENDER" -b\n')
    (cdir / "kind").write_text("cpu\n")
    excl = tmp_path / "excluded.json"
    excl.write_text("{}")
    out_dir = tmp_path / "out_missing"

    real_run_one = grade.run_one

    def _run_local(c, out, exe, **kw):
        kw["uid"] = None
        kw["wrap"] = []
        return real_run_one(c, out, exe, **kw)

    old_argv = sys.argv
    try:
        with (
            patch.object(grade, "EXPECTED_FAMILIES", frozenset({"modifiers_gen"})),
            patch.object(grade, "MIN_CASES_PER_FAMILY", 1),
            patch.object(grade, "WORK", tmp_path / "work"),
            patch.object(grade, "start_displays", return_value=[]),
            patch.object(grade, "stop_displays", return_value=None),
            patch.object(grade, "run_one", side_effect=_run_local),
        ):
            sys.argv = [
                "grade.py", "--cand", str(cand_dir), "--gold", str(gold_dir),
                "--excluded", str(excl), "--jobs", "1",
                str(cases), str(tmp_path), str(tmp_path), str(out_dir),
            ]
            assert grade.main() == 0
            summ = json.loads((out_dir / "summary.json").read_text())
            assert summ["score"] == 0.0

            # Wrong file + matching boilerplate also scores 0.0
            cand_exe.write_text(
                "#!/bin/sh\n"
                "echo 'Blender 4.3.2 (hash unknown built 2022-01-01 05:00:00)'\n"
                "echo '{\"v\": 999}' > result.json\n"
                "echo 'Blender quit'\n"
            )
            cand_exe.chmod(cand_exe.stat().st_mode | stat.S_IXUSR)
            out_wrong = tmp_path / "out_wrong"
            sys.argv[-1] = str(out_wrong)
            assert grade.main() == 0
            assert json.loads((out_wrong / "summary.json").read_text())["score"] == 0.0

            # Matching file + contradictory error diagnostic still penalizes (< 1.0)
            cand_exe.write_text(
                "#!/bin/sh\n"
                "echo 'Blender 4.3.2 (hash unknown built 2022-01-01 05:00:00)'\n"
                "echo '{\"v\": 8}' > result.json\n"
                "echo 'Error: Save failed'\n"
                "echo 'Blender quit'\n"
            )
            cand_exe.chmod(cand_exe.stat().st_mode | stat.S_IXUSR)
            out_err = tmp_path / "out_err"
            sys.argv[-1] = str(out_err)
            assert grade.main() == 0
            assert 0.0 < json.loads((out_err / "summary.json").read_text())["score"] < 1.0
    finally:
        sys.argv = old_argv


def test_mask_log_build_banner_memory_and_random_temp_paths() -> None:
    """Permitted build-only suffixes, spaced/lowercase memory fields, and random temp dirs normalize cleanly while version changes fail."""
    a = "Blender 4.3.2 (hash abcd built 2025-01-01 12:00:00)\nMem:14.89M (Peak 15.21M)\nTemp: /tmp/case-homes/cli__x.aaaa1111/blender_abc123/\nBlender quit\n"
    b = "Blender 4.3.2 (built 2026-01-01 09:02:10)\nMem: 22.10M (peak 25.00M)\nTemp: /tmp/case-homes/cli__x.bbbb2222/blender_def456/\nBlender quit\n"
    c = "Blender 4.2.0 (built 2026-01-01 09:02:10)\nMem: 22.10M (peak 25.00M)\nTemp: /tmp/case-homes/cli__x.bbbb2222/blender_def456/\nBlender quit\n"
    assert compare.mask_log(a) == compare.mask_log(b)
    assert compare.mask_log(a) != compare.mask_log(c)


def test_gltf_relative_uri_and_index_width_equivalence(tmp_path: Path) -> None:
    """glTF/GLB accept equivalent `./a.bin` URIs and uint16 vs uint32 primitive index widths while rejecting value changes."""
    import struct

    pos = struct.pack("<9f", 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0)
    idx16 = struct.pack("<3H2x", 0, 1, 2)
    idx32 = struct.pack("<3I", 0, 1, 2)
    idx32_bad = struct.pack("<3I", 0, 2, 1)

    def _pair(uri: str, idx_comp: int, idx_raw: bytes) -> tuple[dict, bytes]:
        buf = pos + idx_raw
        doc = {
            "asset": {"version": "2.0"},
            "buffers": [{"byteLength": len(buf), "uri": uri}],
            "bufferViews": [
                {"buffer": 0, "byteOffset": 0, "byteLength": 36, "target": 34962},
                {"buffer": 0, "byteOffset": 36, "byteLength": 6 if idx_comp == 5123 else 12, "target": 34963},
            ],
            "accessors": [
                {"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"},
                {"bufferView": 1, "componentType": idx_comp, "count": 3, "type": "SCALAR"},
            ],
            "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}],
        }
        return doc, buf

    da, db = tmp_path / "ga", tmp_path / "gb"
    da.mkdir(); db.mkdir()
    doc_a, buf_a = _pair("a.bin", 5123, idx16)
    doc_b, buf_b = _pair("./a.bin", 5125, idx32)
    (da / "a.gltf").write_text(json.dumps(doc_a)); (da / "a.bin").write_bytes(buf_a)
    (db / "a.gltf").write_text(json.dumps(doc_b)); (db / "a.bin").write_bytes(buf_b)
    assert compare.same_file(da / "a.gltf", db / "a.gltf", family="io_3d")[0]
    assert compare.same_file(da / "a.bin", db / "a.bin", family="io_3d")[0]

    # Changed index order must still fail
    doc_bad, buf_bad = _pair("./a.bin", 5125, idx32_bad)
    (db / "a.gltf").write_text(json.dumps(doc_bad)); (db / "a.bin").write_bytes(buf_bad)
    assert not compare.same_file(da / "a.gltf", db / "a.gltf", family="io_3d")[0]
    assert not compare.same_file(da / "a.bin", db / "a.bin", family="io_3d")[0]


def test_bounded_stream_overflow_fails_case_without_aborting_grading(tmp_path: Path) -> None:
    """Over-budget candidate stdout/stderr marks only that case failed without MemoryError or aborting grading."""
    import stat
    from verifier import grade

    cases = tmp_path / "cases"
    gold_dir = tmp_path / "gold_bin"
    cand_dir = tmp_path / "cand_root"
    gold_dir.mkdir()
    (cand_dir / "bin").mkdir(parents=True)
    gold_exe = gold_dir / "blender"
    cand_exe = cand_dir / "bin" / "blender"
    gold_exe.write_text("#!/bin/sh\necho ok\n")
    gold_exe.chmod(gold_exe.stat().st_mode | stat.S_IXUSR)
    cand_exe.write_text("#!/bin/sh\npython3 -c \"import sys; sys.stdout.write('X'*65536)\"\n")
    cand_exe.chmod(cand_exe.stat().st_mode | stat.S_IXUSR)

    cdir = cases / "cli" / "noisy"
    cdir.mkdir(parents=True)
    (cdir / "cmd").write_text('"$BLENDER" -b\n')
    (cdir / "kind").write_text("cpu\n")
    excl = tmp_path / "excluded.json"
    excl.write_text("{}")
    out_dir = tmp_path / "out_cap"
    real_run_one = grade.run_one

    def _run_local(c, out, exe, **kw):
        kw["uid"] = None
        kw["wrap"] = []
        return real_run_one(c, out, exe, **kw)

    old_argv = sys.argv
    try:
        with (
            patch.object(grade, "EXPECTED_FAMILIES", frozenset({"cli"})),
            patch.object(grade, "MIN_CASES_PER_FAMILY", 1),
            patch.object(grade, "MAX_STREAM_BYTES", 4096),
            patch.object(grade, "WORK", tmp_path / "work"),
            patch.object(grade, "start_displays", return_value=[]),
            patch.object(grade, "stop_displays", return_value=None),
            patch.object(grade, "run_one", side_effect=_run_local),
        ):
            sys.argv = [
                "grade.py", "--cand", str(cand_dir), "--gold", str(gold_dir),
                "--excluded", str(excl), "--jobs", "1",
                str(cases), str(tmp_path), str(tmp_path), str(out_dir),
            ]
            assert grade.main() == 0
            summ = json.loads((out_dir / "summary.json").read_text())
            assert summ["score"] == 0.0
            assert (out_dir / "sub" / "cli__noisy" / "stdout").stat().st_size <= 4096
            assert (out_dir / "sub" / "cli__noisy" / "log").stat().st_size <= grade.LOG_TAIL_BYTES * 2 + 1
    finally:
        sys.argv = old_argv


def test_run_one_does_not_block_on_inherited_pipe_descendant(tmp_path: Path) -> None:
    """Launcher exiting while a background descendant holds stdout/stderr open returns promptly without deadlock."""
    import queue
    import stat
    import time
    from verifier import grade

    cdir = tmp_path / "cases" / "cli" / "bg_child"
    cdir.mkdir(parents=True)
    (cdir / "cmd").write_text('"$BLENDER" -b\n')
    (cdir / "kind").write_text("cpu\n")
    exe = tmp_path / "blender"
    exe.write_text("#!/bin/sh\nsleep 15 &\necho 'Blender 4.3.2'\nexit 0\n")
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)

    out_dir = tmp_path / "out"
    with patch.object(grade, "WORK", tmp_path / "work"), patch.object(grade, "HOMES", tmp_path / "homes"):
        t0 = time.monotonic()
        rc, _elapsed = grade.run_one(
            cdir, out_dir, exe,
            src_dir=tmp_path, testdata_dir=tmp_path,
            uid=None, timeout_s=1.0, wrap=[], disp_pool=queue.Queue(),
        )
        dt = time.monotonic() - t0
    assert rc == 0
    assert dt < 3.0, f"run_one blocked on inherited-pipe descendant ({dt:.2f}s)"
    assert "Blender 4.3.2" in (out_dir / "cli__bg_child" / "stdout").read_text(encoding="utf-8")
