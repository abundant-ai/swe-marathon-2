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

    fa, fb = tmp_path / "a.fbx", tmp_path / "b.fbx"
    fa.write_bytes(b"Kaydara FBX Binary  \x00" + b"A" * 1000)
    fb.write_bytes(b"Kaydara FBX Binary  \x00" + b"B" * 1000)
    ok_fbx, _ = compare.same_file(fa, fb)
    assert ok_fbx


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
    assert len(sessions) == 16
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
                for ph in re.findall(r"\{([a-zA-Z0-9_]+)\}", text):
                    assert ph in param_keys, f"{path.name}: unknown placeholder {{{ph}}}"

    excluded = json.loads((TASK_ROOT / "tests/verifier/data/excluded.json").read_text(encoding="utf-8"))
    assert isinstance(excluded, dict)
    assert isinstance(excluded.get("cases"), list) and all(isinstance(x, str) and x for x in excluded["cases"])
    assert isinstance(excluded.get("files"), dict)
